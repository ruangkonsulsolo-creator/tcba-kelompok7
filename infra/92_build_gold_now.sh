#!/usr/bin/env bash
# Jalankan Silver -> Gold sekarang (tanpa menunggu jadwal 17:30 WIB). Sekaligus mencatat perkiraan hari ini
# ke riwayat harian; saat model baru pertama kali dipakai, 30 hari ke belakang ikut dihitung.
source "$(dirname "$0")/_common.sh"
load_func_host
KEY="$(az functionapp keys list -g "$RG" -n "$FUNC" --query functionKeys.default -o tsv)"
log "bronze_to_silver"
curl -s -X POST "https://$FUNC_HOST/api/bronze_to_silver?code=$KEY" -H "Content-Type: application/json" -d '{}' | head -c 400; echo
log "build_gold (+ riwayat prediksi harian)"
curl -s -X POST "https://$FUNC_HOST/api/build_gold?code=$KEY" -H "Content-Type: application/json" -d '{}' \
  | python3 -c "import json,sys;d=json.load(sys.stdin);print(json.dumps({'status':d.get('status'),'prediksi_harian':d.get('prediksi_harian')},indent=1))"
ok "Cek: https://$FUNC_HOST/api/prediksi_harian"
