#!/usr/bin/env bash
# Login dashboard: buat akun (username + password acak) dan kunci penanda tangan token.
#   USERS="dosen jonnathan rasyid raihan" bash infra/98b_login.sh
# - Password acak dibuat SEKALI per akun dan disimpan di Key Vault sebagai secret `pwd-<username>`
#   (lihat: Portal > kv-tcba7-5abf1 > Secrets, atau `az keyvault secret show --vault-name ... -n pwd-dosen`).
# - Function hanya menerima HASH password (PBKDF2) lewat secret `dashboard-users`, plus `auth-secret` untuk token.
# - Akun yang sudah ada tidak diubah; RESET=nama untuk membuat ulang password satu akun.
source "$(dirname "$0")/_common.sh"
USERS="${USERS:-dosen jonnathan rasyid raihan}"

log "1/4 Kunci penanda tangan token (auth-secret)"
az keyvault secret show --vault-name "$KV" -n auth-secret -o none 2>/dev/null \
  || az keyvault secret set --vault-name "$KV" -n auth-secret --value "$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" -o none
ok "auth-secret ada"

log "2/4 Akun dashboard: $USERS"
for u in $USERS; do
  if [[ "${RESET:-}" == "$u" ]] || ! az keyvault secret show --vault-name "$KV" -n "pwd-$u" -o none 2>/dev/null; then
    az keyvault secret set --vault-name "$KV" -n "pwd-$u" --value "$(python3 -c 'import secrets;print(secrets.token_urlsafe(10))')" -o none
    ok "akun $u dibuat (password di Key Vault: pwd-$u)"
  else ok "akun $u sudah ada"; fi
done
USERS_JSON="$(for u in $USERS; do printf '%s\t%s\n' "$u" "$(az keyvault secret show --vault-name "$KV" -n "pwd-$u" --query value -o tsv)"; done | python3 -c '
import sys, json, secrets, hashlib, base64
out = {}
for line in sys.stdin:
    u, p = line.rstrip("\n").split("\t", 1)
    s = secrets.token_hex(8)
    h = base64.urlsafe_b64encode(hashlib.pbkdf2_hmac("sha256", p.encode(), s.encode(), 200000)).decode().rstrip("=")
    out[u.lower()] = {"salt": s, "hash": h}
print(json.dumps(out))')"
az keyvault secret set --vault-name "$KV" -n dashboard-users --value "$USERS_JSON" -o none
ok "dashboard-users (hash) disimpan"

log "3/4 App setting Function (referensi Key Vault) + matikan timer versi lama"
VAULT_URI="$(az keyvault show -n "$KV" --query properties.vaultUri -o tsv)"
az functionapp config appsettings set -g "$RG" -n "$FUNC" -o none --settings \
  "AUTH_SECRET=@Microsoft.KeyVault(SecretUri=${VAULT_URI}secrets/auth-secret/)" \
  "DASHBOARD_USERS=@Microsoft.KeyVault(SecretUri=${VAULT_URI}secrets/dashboard-users/)" \
  "AzureWebJobs.realtime_snapshot.Disabled=true"
ok "AUTH_SECRET, DASHBOARD_USERS; timer v1 realtime_snapshot dinonaktifkan"

log "4/4 Uji login (status HTTP saja, password tidak ditampilkan)"
HOST="${FUNC}.azurewebsites.net"
sleep 40
U1="$(echo $USERS | awk '{print $1}')"
P1="$(az keyvault secret show --vault-name "$KV" -n "pwd-$U1" --query value -o tsv)"
for i in 1 2 3 4 5 6; do
  C="$(curl -s -o /tmp/login.json -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
       -d "{\"username\":\"$U1\",\"password\":\"$P1\"}" "https://$HOST/api/login")"
  [[ "$C" == 200 ]] && break; sleep 20
done
TOK="$(python3 -c 'import json;print(json.load(open("/tmp/login.json")).get("token",""))' 2>/dev/null || true)"
echo "  login $U1 benar      : HTTP $C"
echo "  login password salah : HTTP $(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d "{\"username\":\"$U1\",\"password\":\"salah\"}" "https://$HOST/api/login")"
echo "  /api/sector tanpa token : HTTP $(curl -s -o /dev/null -w '%{http_code}' "https://$HOST/api/sector")"
echo "  /api/sector dengan token: HTTP $(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $TOK" "https://$HOST/api/sector")"
rm -f /tmp/login.json
