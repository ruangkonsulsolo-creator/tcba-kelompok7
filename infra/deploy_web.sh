#!/usr/bin/env bash
# Unggah dashboard (web/) ke Static Website $web, dengan config.js menunjuk ke Function App.
source "$(dirname "$0")/_common.sh"
HOST="$(az functionapp show -g "$RG" -n "$FUNC" --query defaultHostName -o tsv 2>/dev/null)"
HOST="${HOST:-$FUNC.azurewebsites.net}"   # Flex Consumption kadang mengembalikan defaultHostName kosong
bash "$ROOT/infra/96_logos.sh" >/dev/null 2>&1 || echo "  ! unduh logo gagal, lanjut tanpa logo"
TMP="$(mktemp -d)"; cp -r "$ROOT/web/." "$TMP/"
echo "window.TCBA_API_BASE = \"https://$HOST\";" > "$TMP/config.js"
az storage blob upload-batch -s "$TMP" -d '$web' --account-name "$SA_WEB" --auth-mode login --overwrite -o none --only-show-errors
ok "Dashboard: $(az storage account show -n "$SA_WEB" -g "$RG" --query primaryEndpoints.web -o tsv)"
