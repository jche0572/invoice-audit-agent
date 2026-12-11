FROM python:3.12-slim

WORKDIR /app

# APP_LANG=en 构建英文版（英文界面、英文制度、澳元标准和英文样例发票）；默认中文版。
ARG APP_LANG=zh
ENV APP_LANG=${APP_LANG}

# 生成中文样例 PDF 需要文泉驿字体。
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/*

# 安装项目依赖，避免在镜像中保留 pip 缓存。
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 构建时生成样例和查重历史；运行时目录归非 root 用户所有。
COPY . .
RUN python -m data.generate \
    && mkdir -p /app/data/runtime \
    && useradd --create-home --uid 1000 app \
    && chown -R app:app /app/data/runtime

USER app
EXPOSE 8000 8501
CMD ["scripts/start.sh"]
