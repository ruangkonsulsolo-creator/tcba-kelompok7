#!/usr/bin/env bash
# Sekali saja (pemilik langganan): identitas untuk CD GitHub Actions dengan login OIDC (federated credential),
# jadi TIDAK ada password/secret Azure yang disimpan di GitHub. Hanya branch main repo ini yang bisa login.
#   REPO=ruangkonsulsolo-creator/tcba-kelompok7 bash infra/99_cd_oidc.sh
source "$(dirname "$0")/_common.sh"
REPO="${REPO:-ruangkonsulsolo-creator/tcba-kelompok7}"
APP_NAME="gh-cd-${PREFIX}"

log "1/3 App registration + service principal ($APP_NAME)"
APP_ID="$(az ad app list --display-name "$APP_NAME" --query '[0].appId' -o tsv)"
[[ -n "$APP_ID" ]] || APP_ID="$(az ad app create --display-name "$APP_NAME" --query appId -o tsv)"
SP_ID="$(az ad sp show --id "$APP_ID" --query id -o tsv 2>/dev/null || az ad sp create --id "$APP_ID" --query id -o tsv)"
ok "appId=$APP_ID"

log "2/3 Federated credential: repo:$REPO:ref:refs/heads/main"
if ! az ad app federated-credential list --id "$APP_ID" --query "[?name=='github-main'].name" -o tsv | grep -q .; then
  az ad app federated-credential create --id "$APP_ID" --parameters "{\"name\":\"github-main\",\"issuer\":\"https://token.actions.githubusercontent.com\",\"subject\":\"repo:$REPO:ref:refs/heads/main\",\"audiences\":[\"api://AzureADTokenExchange\"]}" -o none
fi
ok "federated credential github-main"

log "3/3 Peran minimum untuk deploy"
RG_ID="$(az group show -n "$RG" --query id -o tsv)"
assign "$SP_ID" "Contributor" "$RG_ID"
assign "$SP_ID" "Storage Blob Data Contributor" "$(az storage account show -n "$SA_WEB" -g "$RG" --query id -o tsv)"
assign "$SP_ID" "Key Vault Secrets Officer" "$(az keyvault show -n "$KV" -g "$RG" --query id -o tsv)"
echo
echo "Isi di GitHub > Settings > Secrets and variables > Actions > Variables:"
echo "  AZURE_CLIENT_ID       = $APP_ID"
echo "  AZURE_TENANT_ID       = $TENANT_ID"
echo "  AZURE_SUBSCRIPTION_ID = $SUB_ID"
