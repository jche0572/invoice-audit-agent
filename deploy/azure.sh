#!/usr/bin/env bash
# Deploy the prebuilt English image from GHCR to Azure Container Apps. Run it again to upgrade.
#
# Usage: az login, then bash deploy/azure.sh
# Override the defaults with environment variables, e.g. LOCATION=japaneast bash deploy/azure.sh
# The app name differs from the Chinese edition on main, so the two can share one environment.
# Delete only this app: az containerapp delete --name invoice-audit-en --resource-group invoice-audit-rg
set -euo pipefail

RESOURCE_GROUP="${RESOURCE_GROUP:-invoice-audit-rg}"
LOCATION="${LOCATION:-australiaeast}"
ENVIRONMENT="${ENVIRONMENT:-invoice-audit-env}"
APP="${APP:-invoice-audit-en}"
IMAGE="ghcr.io/jche0572/invoice-audit-agent:${IMAGE_TAG:-en}"

if ! command -v az >/dev/null; then
  echo "Azure CLI not found. Install it first, e.g. brew install azure-cli" >&2
  exit 1
fi
if ! az account show --output none 2>/dev/null; then
  echo "Not signed in to Azure. Run: az login" >&2
  exit 1
fi
echo "Subscription: $(az account show --query name --output tsv)"
echo "Image: $IMAGE"

# Already deployed: a new revision suffix makes Azure pull the image again even if the tag is the same.
if az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" --output none 2>/dev/null; then
  echo "App exists; upgrading..."
  az containerapp update --name "$APP" --resource-group "$RESOURCE_GROUP" \
    --image "$IMAGE" --revision-suffix "r$(date +%Y%m%d%H%M%S)" --output none
else
  # The key is typed locally, never echoed or written to a file, and stored in Azure as a secret.
  if [ -z "${GEMINI_API_KEY:-}" ]; then
    read -r -s -p "Paste your GEMINI_API_KEY (input is hidden): " GEMINI_API_KEY
    echo
  fi
  if [ -z "$GEMINI_API_KEY" ]; then
    echo "No key entered; stopped before creating anything." >&2
    exit 1
  fi

  # New subscriptions must register the service first.
  az provider register --namespace Microsoft.App --wait
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --output none
  # No log workspace, to avoid its cost; live logs still work with az containerapp logs show.
  if ! az containerapp env show --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" --output none 2>/dev/null; then
    az containerapp env create --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" \
      --location "$LOCATION" --logs-destination none --output none
  fi
  # Min 0 replicas: scales to zero when idle, with no compute charge.
  # Max 1 replica: data lives in SQLite inside the container, so replicas would not share it.
  az containerapp create --name "$APP" --resource-group "$RESOURCE_GROUP" \
    --environment "$ENVIRONMENT" --image "$IMAGE" \
    --ingress external --target-port 8000 \
    --cpu 0.5 --memory 1.0Gi --min-replicas 0 --max-replicas 1 \
    --secrets "gemini-key=$GEMINI_API_KEY" \
    --env-vars GEMINI_API_KEY=secretref:gemini-key PORT=8000 --output none
fi

URL="https://$(az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" \
  --query properties.configuration.ingress.fqdn --output tsv)"

# The first start pulls an image of about 1 GB; wait up to 5 minutes.
echo "Waiting for the service: $URL"
for _ in $(seq 1 30); do
  if curl -fsS -m 10 "$URL/health" 2>/dev/null; then
    echo
    echo "Deployed: $URL"
    exit 0
  fi
  sleep 10
done
echo "Not healthy after 5 minutes. Check the logs:" >&2
echo "az containerapp logs show --name $APP --resource-group $RESOURCE_GROUP --tail 50" >&2
exit 1
