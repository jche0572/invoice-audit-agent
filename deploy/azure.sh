#!/usr/bin/env bash
# 把 GHCR 上的现成镜像部署到 Azure Container Apps；重复运行即为升级。
#
# 用法：先 az login，再运行 bash deploy/azure.sh
# 可用环境变量改默认值，例如：LOCATION=eastasia IMAGE_TAG=sha-xxxxxxx bash deploy/azure.sh
# 删除全部资源：az group delete --name invoice-audit-rg
set -euo pipefail

RESOURCE_GROUP="${RESOURCE_GROUP:-invoice-audit-rg}"
LOCATION="${LOCATION:-australiaeast}"
ENVIRONMENT="${ENVIRONMENT:-invoice-audit-env}"
APP="${APP:-invoice-audit}"
IMAGE="ghcr.io/jche0572/invoice-audit-agent:${IMAGE_TAG:-latest}"

if ! command -v az >/dev/null; then
  echo "没有找到 az 命令，请先安装 Azure CLI：brew install azure-cli" >&2
  exit 1
fi
if ! az account show --output none 2>/dev/null; then
  echo "还没有登录 Azure，请先运行：az login" >&2
  exit 1
fi
echo "订阅：$(az account show --query name --output tsv)"
echo "镜像：$IMAGE"

# 已部署过：换一个新的版本后缀，latest 标签没变也会重新拉取镜像。
if az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" --output none 2>/dev/null; then
  echo "应用已存在，升级到新版本……"
  az containerapp update --name "$APP" --resource-group "$RESOURCE_GROUP" \
    --image "$IMAGE" --revision-suffix "r$(date +%Y%m%d%H%M%S)" --output none
else
  # 密钥只在本机终端输入，不回显、不写入文件；在 Azure 里存为 secret。
  if [ -z "${GEMINI_API_KEY:-}" ]; then
    read -r -s -p "请粘贴 GEMINI_API_KEY（输入时不显示）：" GEMINI_API_KEY
    echo
  fi
  if [ -z "$GEMINI_API_KEY" ]; then
    echo "没有输入密钥，已停止，未创建任何资源。" >&2
    exit 1
  fi

  # 新订阅需要先登记这个服务，首次约 1–2 分钟。
  az provider register --namespace Microsoft.App --wait
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --output none
  # 不建日志工作区，避免产生额外费用；实时日志仍可用 az containerapp logs show 查看。
  if ! az containerapp env show --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" --output none 2>/dev/null; then
    az containerapp env create --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" \
      --location "$LOCATION" --logs-destination none --output none
  fi
  # 最少 0 个实例：没人访问时缩到零，不计算力费用。
  # 最多 1 个实例：数据在容器内的 SQLite 里，多个实例会各存各的。
  az containerapp create --name "$APP" --resource-group "$RESOURCE_GROUP" \
    --environment "$ENVIRONMENT" --image "$IMAGE" \
    --ingress external --target-port 8000 \
    --cpu 0.5 --memory 1.0Gi --min-replicas 0 --max-replicas 1 \
    --secrets "gemini-key=$GEMINI_API_KEY" \
    --env-vars GEMINI_API_KEY=secretref:gemini-key PORT=8000 --output none
fi

URL="https://$(az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" \
  --query properties.configuration.ingress.fqdn --output tsv)"

# 首次要拉取约 1GB 的镜像，最多等 5 分钟。
echo "等待服务启动：$URL"
for _ in $(seq 1 30); do
  if curl -fsS -m 10 "$URL/health" 2>/dev/null; then
    echo
    echo "部署完成：$URL"
    exit 0
  fi
  sleep 10
done
echo "5 分钟内没有启动成功，请查看日志：" >&2
echo "az containerapp logs show --name $APP --resource-group $RESOURCE_GROUP --tail 50" >&2
exit 1
