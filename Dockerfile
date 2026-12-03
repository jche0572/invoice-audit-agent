FROM python:3.12-slim

WORKDIR /app

# 安装项目依赖，避免在镜像中保留 pip 缓存。
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 构建时生成样例和查重历史；运行时目录归非 root 用户所有。
COPY . .
RUN python -m data.generate \
    && mkdir -p data/runtime \
    && useradd --create-home --uid 10001 app \
    && chown -R app:app data/runtime

USER app
EXPOSE 8000 8501
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
