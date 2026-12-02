#!/usr/bin/env bash
# Kunci akses API (token per orang), batas skala Function, dan akses Data Factory untuk anggota tim.
#   TOKEN_NAMES="dosen jonnathan rasyid raihan" bash infra/98_akses_token.sh
#   ADF_MEMBER=email@contoh.com bash infra/98_akses_token.sh      # undang guest + Data Factory Contributor
source "$(dirname "$0")/_common.sh"

log "1/3 Token akses API (function key per orang; cabut: az functionapp keys delete ... --key-name NAMA)"
for n in ${TOKEN_NAMES:-dosen jonnathan rasyid raihan}; do
  if az functionapp keys list -g "$RG" -n "$FUNC" --query "functionKeys.\"$n\"" -o tsv 2>/dev/null | grep -q .; then
    ok "token '$n' sudah ada"
  else
    az functionapp keys set -g "$RG" -n "$FUNC" --key-type functionKeys --key-name "$n" -o none && ok "token '$n' dibuat"
  fi
done
echo "  Lihat nilai token: Portal > $FUNC > Functions > App keys (bagikan per orang, jangan ditaruh di kode)."

log "2/3 Batas skala Function App (mencegah biaya melonjak bila API dibanjiri)"
for m in ${MAX_INSTANCES:-2 40}; do
  if az functionapp scale config set -g "$RG" -n "$FUNC" --maximum-instance-count "$m" -o none 2>/tmp/scale.err; then ok "maksimum instance = $m"; break
  else warn "maksimum $m ditolak: $(head -c 160 /tmp/scale.err)"; fi
done

if [[ -n "${ADF_MEMBER:-}" ]]; then
  log "3/3 Akses Data Factory untuk $ADF_MEMBER"
  source "$(dirname "$0")/_invite.sh"
  U="$(uid "$ADF_MEMBER")"
  if [[ -z "$U" ]]; then warn "gagal menemukan/mengundang $ADF_MEMBER"; else
    ADF_ID="$(az datafactory show -g "$RG" -n "$ADF" --query id -o tsv)"
    assign "$U" "Data Factory Contributor" "$ADF_ID" User
    assign "$U" "Reader" "$(az group show -n "$RG" --query id -o tsv)" User
    ok "$ADF_MEMBER: Data Factory Contributor di $ADF (+ Reader resource group). Ia perlu menerima undangan di email dulu."
  fi
fi
