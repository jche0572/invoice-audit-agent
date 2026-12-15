# ---------- 第一阶段：构建 React 前端 ----------
# 只在镜像构建时按锁文件安装前端依赖，产物是 web/dist 静态文件。
# 静态文件与 CPU 架构无关，固定在构建机架构上编译，多架构构建时省去模拟运行。
FROM --platform=$BUILDPLATFORM node:22-slim AS web

WORKDIR /web
# 前端界面语言随 APP_LANG 在构建时确定（en 为英文版）。
ARG APP_LANG=zh
ENV VITE_APP_LANG=${APP_LANG}
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# ---------- 第二阶段：Python 运行环境 ----------
FROM python:3.12-slim

# GHCR 据此把镜像关联到 GitHub 仓库页面。
LABEL org.opencontainers.image.source="https://github.com/jche0572/invoice-audit-agent"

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
COPY --from=web /web/dist /app/web/dist
RUN python -m data.generate \
    && mkdir -p /app/data/runtime \
    && useradd --create-home --uid 1000 app \
    && chown -R app:app /app/data/runtime

USER app
# API 同时托管前端，单端口即可。
EXPOSE 8000
CMD ["scripts/start.sh"]
