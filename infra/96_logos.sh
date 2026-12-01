#!/usr/bin/env bash
# Unduh logo ke-20 emiten (PNG 160x160) ke web/logo/<ticker>.png sebelum web diunggah ke $web.
# Logo dipakai hanya untuk identifikasi emiten di dashboard; bila gagal, dashboard menampilkan lencana ticker.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p web/logo
TICKERS=$(python3 -c "import sys; sys.path.insert(0,'functions'); from tcba import sector_config as C; print(' '.join(C.UNIVERSE))")
ok=0
for t in $TICKERS; do
  f="web/logo/$(echo "$t" | tr 'A-Z' 'a-z').png"
  if curl -sfL -m 20 -o "$f.tmp" "https://assets.stockbit.com/logos/companies/$t.png" && file "$f.tmp" | grep -q "PNG image"; then
    mv "$f.tmp" "$f"; ok=$((ok+1))
  else
    rm -f "$f.tmp"; echo "  ! logo $t tidak tersedia (dashboard memakai lencana ticker)"
  fi
done
echo "✓ $ok logo emiten di web/logo/"
