#!/usr/bin/env bash
# Modul SEKTOR (20 emiten, 6 rasio, stream global): ingest -> Gold -> retrain Azure ML -> unggah dashboard.
# Jalankan setelah `make deploy-func`. Aman diulang.
source "$(dirname "$0")/_common.sh"
HOST="$(az functionapp show -g "$RG" -n "$FUNC" --query defaultHostName -o tsv)"
KEY="$(az functionapp keys list -g "$RG" -n "$FUNC" --query functionKeys.default -o tsv)"

log "1/4 Ingest sektor (laporan kuartalan 18 emiten, harga 2 tahun, 33 simbol stream, berita & geopolitik)"
curl -s -m 600 -X POST "https://$HOST/api/sector_ingest?code=$KEY" -H "Content-Type: application/json" -d '{"retrain": true}' \
  | python3 -c "import json,sys; d=json.load(sys.stdin); r=d.get('result',d); print(json.dumps({k:r.get(k) for k in ('status','emiten','rows_features','quarters','errors','retrain')}, indent=1, default=str)[:1500])"

log "2/4 Cek API sektor & stream"
curl -s -m 120 -H "x-functions-key: $KEY" "https://$HOST/api/sector" | python3 -c "import json,sys; d=json.load(sys.stdin); print('sumber model:', d.get('model_source'), '| prediksi:', len(d.get('predictions',[])), '| skor:', len(d.get('scores',[])))"
curl -s -m 120 -H "x-functions-key: $KEY" "https://$HOST/api/stream" | python3 -c "import json,sys; d=json.load(sys.stdin); g=d.get('geo_risk',{}); print('stream:', len(d.get('quotes',[])), 'simbol | IRG', g.get('value'), g.get('level'), '| error:', d.get('error'))"

log "3/4 Unggah dashboard baru ke Static Website"
bash "$ROOT/infra/96_logos.sh" || echo "  ! unduh logo gagal, lanjut tanpa logo"
TMP="$(mktemp -d)"; cp -r "$ROOT/web/." "$TMP/"
echo "window.TCBA_API_BASE = \"https://$HOST\";" > "$TMP/config.js"
az storage blob upload-batch -s "$TMP" -d '$web' --account-name "$SA_WEB" --auth-mode login --overwrite -o none
URL="$(az storage account show -n "$SA_WEB" -g "$RG" --query primaryEndpoints.web -o tsv)"
ok "Dashboard: $URL"

log "4/4 Job Azure ML sektor terbaru"
az ml job list -g "$RG" -w "$AML_WS" --max-results 5 --query "[?experiment_name=='tcba7-sektor'].{nama:name,status:status,mulai:creation_context.created_at}" -o table || true
