#!/usr/bin/env bash
# Satu pipeline ADF: pl_tcba7 = Bronze -> Silver -> Gold -> [retrain Azure ML + tunggu] -> Scoring.
# Trigger: tr_tcba7_harian (retrain=false) dan dua TRIGGER RETRAIN terpisah (mingguan & laporan baru, retrain=true).
# Pipeline/trigger lama dihentikan (tidak dihapus) dan dipindah ke folder "arsip_v1 (nonaktif)".
#   bash infra/97_pipeline_tunggal.sh            # pasang + uji jalan harian (retrain=false)
#   UJI_RETRAIN=1 bash infra/97_pipeline_tunggal.sh   # + uji jalan dengan retrain=true (±10-15 menit)
source "$(dirname "$0")/_common.sh"
ext datafactory
LAKE_ID="$(az storage account show -n "$SA_LAKE" -g "$RG" --query id -o tsv)"
BUILD="$ROOT/build/adf"; mkdir -p "$BUILD"
START="$(date -u +%Y-%m-%dT%H:%M:%S)"
for f in "$ROOT"/adf/pipeline/pl_tcba7.json "$ROOT"/adf/trigger/tr_tcba7_*.json; do
  sed -e "s#__LAKE_ID__#$LAKE_ID#g" -e "s#__START__#$START#g" "$f" > "$BUILD/$(basename "$f")"
done

log "1/4 Hentikan trigger lama"
for n in tr_daily_weekdays tr_weekly_retrain tr_new_manual_file tr_sector_daily tr_sector_weekly tr_sector_new_report; do
  az datafactory trigger stop -g "$RG" --factory-name "$ADF" -n "$n" -o none 2>/dev/null && ok "$n dihentikan" || true
done

log "2/4 Pindahkan pipeline lama ke folder arsip"
for n in pl_daily_ingest pl_manual_to_parquet pl_weekly_retrain pl_sector_daily pl_sector_retrain; do
  if az datafactory pipeline show -g "$RG" --factory-name "$ADF" -n "$n" -o json > "$BUILD/old_$n.json" 2>/dev/null; then
    python3 - "$BUILD/old_$n.json" <<'PY'
import json, sys
p = sys.argv[1]; j = json.load(open(p))
body = {k: v for k, v in j.items() if k not in ("id", "name", "type", "etag")}
body["folder"] = {"name": "arsip_v1 (nonaktif)"}
body["description"] = "[NONAKTIF - diganti pl_tcba7] " + (body.get("description") or "").replace("[NONAKTIF - diganti pl_tcba7] ", "")
json.dump(body, open(p, "w"))
PY
    az datafactory pipeline create -g "$RG" --factory-name "$ADF" -n "$n" --pipeline "@$BUILD/old_$n.json" -o none && ok "$n -> arsip_v1"
  fi
done

log "3/4 Pipeline tunggal pl_tcba7 + trigger"
az datafactory pipeline create -g "$RG" --factory-name "$ADF" -n pl_tcba7 --pipeline "@$BUILD/pl_tcba7.json" -o none && ok "pl_tcba7"
for n in tr_tcba7_harian tr_tcba7_retrain_mingguan tr_tcba7_retrain_laporan; do
  az datafactory trigger stop -g "$RG" --factory-name "$ADF" -n "$n" -o none 2>/dev/null || true
  az datafactory trigger create -g "$RG" --factory-name "$ADF" -n "$n" --properties "@$BUILD/$n.json" -o none
  az datafactory trigger start -g "$RG" --factory-name "$ADF" -n "$n" -o none && ok "$n aktif"
done

wait_run() {
  local run="$1" st
  for i in $(seq 1 90); do
    st="$(az datafactory pipeline-run show -g "$RG" --factory-name "$ADF" --run-id "$run" --query status -o tsv)"
    [[ "$st" == "InProgress" || "$st" == "Queued" ]] || break; sleep 20
  done
  echo "$st"
}
show_acts() {
  az datafactory activity-run query-by-pipeline-run -g "$RG" --factory-name "$ADF" --run-id "$1" \
    --last-updated-after "$(date -u -d '-3 hour' +%Y-%m-%dT%H:%M:%SZ)" --last-updated-before "$(date -u -d '+1 hour' +%Y-%m-%dT%H:%M:%SZ)" \
    --query "sort_by(value,&activityRunStart)[].{aktivitas:activityName, status:status, detik:to_string(durationInMs)}" -o table
}
log "4/4 Uji jalan pl_tcba7 (retrain=false)"
RUN="$(az datafactory pipeline create-run -g "$RG" --factory-name "$ADF" -n pl_tcba7 --parameters '{"retrain":false,"trigger":"uji"}' --query runId -o tsv)"
ST="$(wait_run "$RUN")"; ok "pl_tcba7 runId=$RUN status=$ST"; show_acts "$RUN"
[[ "$ST" == "Succeeded" ]] || { warn "uji jalan pl_tcba7 tidak Succeeded"; exit 1; }
if [[ "${UJI_RETRAIN:-0}" == "1" ]]; then
  log "Uji jalan pl_tcba7 (retrain=true): ingest -> latih Azure ML -> tunggu -> scoring"
  RUN="$(az datafactory pipeline create-run -g "$RG" --factory-name "$ADF" -n pl_tcba7 --parameters '{"retrain":true,"trigger":"uji_retrain"}' --query runId -o tsv)"
  ok "pl_tcba7 retrain runId=$RUN status=$(wait_run "$RUN")"; show_acts "$RUN"
fi
az datafactory trigger list -g "$RG" --factory-name "$ADF" --query "[].{trigger:name, status:properties.runtimeState}" -o table
