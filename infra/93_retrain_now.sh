#!/usr/bin/env bash
# Picu retrain di Azure ML sekarang lewat Function (kode training ikut versi yang terakhir di-deploy).
source "$(dirname "$0")/_common.sh"
load_func_host
KEY="$(az functionapp keys list -g "$RG" -n "$FUNC" --query functionKeys.default -o tsv)"
curl -s -X POST "https://$FUNC_HOST/api/ml_retrain?code=$KEY" -H "Content-Type: application/json" -d '{"trigger":"manual"}'; echo
ok "Pantau: az ml job list -g $RG -w mlw-$PREFIX-$SUFFIX --max-results 1 -o table"
