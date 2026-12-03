#!/usr/bin/env bash
set -e

# 单端口平台：接口只监听容器内部，页面监听平台分配的端口。
uvicorn app.api:app --host 127.0.0.1 --port 8000 &
api_pid=$!
(
    while kill -0 "$api_pid" 2>/dev/null; do
        # 已退出但未回收的进程仍会通过 kill -0，需检查 Linux 进程状态。
        read -r _ _ state _ < "/proc/$api_pid/stat" || break
        [ "$state" = Z ] && break
        sleep 1
    done
    kill -TERM "$$"
) &
export API_URL=http://127.0.0.1:8000
# HF 单容器经平台代理上传文件时，Streamlit 的 XSRF/CORS 校验会返回 403。
exec streamlit run ui/app.py --server.headless true --server.address 0.0.0.0 --server.port "${PORT:-8501}" --server.enableXsrfProtection false --server.enableCORS false
