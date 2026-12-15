#!/usr/bin/env bash
set -e

# 单端口平台由 API 同时托管前端静态文件。
exec uvicorn app.api:app --host 0.0.0.0 --port "${PORT:-8000}"
