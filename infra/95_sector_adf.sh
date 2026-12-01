#!/usr/bin/env bash
# Modul sektor di Data Factory: 2 pipeline + 3 trigger, lalu uji jalan pipeline harian sekali.
#   pl_sector_daily   <- tr_sector_daily (Sen-Jum 18:15 WIB) dan tr_sector_new_report (file baru di bronze/manual/fundamentals/)
#   pl_sector_retrain <- tr_sector_weekly (Sabtu 08:00 WIB)
# Prasyarat: 04_data_factory.sh sudah pernah jalan (linked service ls_func/ls_kv ada).
source "$(dirname "$0")/_common.sh"
ext datafactory
load_func_host
LAKE_ID="$(az storage account show -n "$SA_LAKE" -g "$RG" --query id -o tsv)"
BUILD="$ROOT/build/adf"; mkdir -p "$BUILD"
START="$(date -u +%Y-%m-%dT%H:%M:%S)"
for f in "$ROOT"/adf/pipeline/pl_sector_*.json "$ROOT"/adf/trigger/tr_sector_*.json; do
  out="$BUILD/$(basename "$(dirname "$f")")__$(basename "$f")"
  sed -e "s#__LAKE_ID__#$LAKE_ID#g" -e "s#__START__#$START#g" "$f" > "$out"
done
log "Pipeline sektor"
for n in pl_sector_daily pl_sector_retrain; do
  az datafactory pipeline create -g "$RG" --factory-name "$ADF" -n "$n" --pipeline "@$BUILD/pipeline__$n.json" -o none && ok "$n"
done
log "Trigger sektor"
for n in tr_sector_daily tr_sector_weekly tr_sector_new_report; do
  az datafactory trigger stop -g "$RG" --factory-name "$ADF" -n "$n" -o none 2>/dev/null || true
  az datafactory trigger create -g "$RG" --factory-name "$ADF" -n "$n" --properties "@$BUILD/trigger__$n.json" -o none
  az datafactory trigger start -g "$RG" --factory-name "$ADF" -n "$n" -o none && ok "$n aktif"
done
log "Uji jalan pl_sector_daily"
RUN="$(az datafactory pipeline create-run -g "$RG" --factory-name "$ADF" -n pl_sector_daily --query runId -o tsv)"
for i in $(seq 1 40); do
  ST="$(az datafactory pipeline-run show -g "$RG" --factory-name "$ADF" --run-id "$RUN" --query status -o tsv)"
  [[ "$ST" == "InProgress" || "$ST" == "Queued" ]] || break; sleep 15
done
ok "pl_sector_daily runId=$RUN status=$ST"
az datafactory trigger list -g "$RG" --factory-name "$ADF" --query "[].{nama:name, status:properties.runtimeState}" -o table
