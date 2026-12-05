# 记账助手 · 应用镜像
# 同一镜像同时承载两个服务，由 docker-compose.yml 用不同 command 启动：
#   backend  → uvicorn app.main:app  (8000)
#   frontend → python frontend/app.py (7860)
#
# 说明（评审环境优先，取舍理由写在此处，便于答辩解释）：
# - 基础镜像 python:3.11-slim：体积小、无需编译；依赖多为纯 wheel，构建快。
# - 安装 tzdata：slim 默认 UTC，缺时区数据会让 date.today() 在北京时间 0~8 点算成前一天，
#   直接导致「本月/上月」查账区间错位。
# - 容器以 root 运行：评审多用 `./data` 挂载宿主机目录，非 root 用户在 Linux 上会因
#   目录属主写不进 finance.db。可复现性优先于容器内最小权限。
# - 健康检查用 python 标准库而非 curl：slim 镜像不带 curl。

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    DB_PATH=/app/data/finance.db

WORKDIR /app

# pip 源：默认走清华镜像（国内评审环境安装快，避免直连 pypi 卡住）。
# 需要官方源时：docker compose build --build-arg PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG INSTALL_LOCAL_OCR=1
# Debian apt 源：默认官方源。国内网络访问 deb.debian.org 常出现 502 / 超时，
# 此时用镜像源重建即可（README「Docker 启动」一节有说明）：
#   docker compose build --build-arg APT_MIRROR=mirrors.tuna.tsinghua.edu.cn
ARG APT_MIRROR=""
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 依赖单独一层：只改业务代码不会触发重装。
# 两份 requirements 同名，拷到 /tmp 下改名安装，避免覆盖。
COPY requirements.txt /tmp/backend-requirements.txt
COPY frontend/requirements.txt /tmp/frontend-requirements.txt
COPY requirements-ocr.txt /tmp/ocr-requirements.txt
# apt 与 pip 都带重试：构建机网络抖动不该让人卡在第一步。
# 另一个坑：很多校园/公司网络封了 80 端口，而 Debian 镜像源默认是 http://，
# 于是 `apt-get update` 报 502 / Connection refused（看起来像源挂了）。这里统一改成 https。
RUN set -eux; \
    host="${APT_MIRROR:-deb.debian.org}"; \
    for f in /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list; do \
        [ -f "$f" ] || continue; \
        sed -i \
            -e "s|http://deb.debian.org|https://${host}|g" \
            -e "s|https://deb.debian.org|https://${host}|g" \
            -e "s|http://security.debian.org|https://${host}|g" \
            -e "s|https://security.debian.org|https://${host}|g" \
            "$f"; \
    done; \
    echo "apt 源主机：${host}（https）"; \
    i=1; \
    while [ "$i" -le 3 ]; do \
        if apt-get update; then break; fi; \
        echo "apt-get update 第 ${i} 次失败，重试…"; \
        i=$((i + 1)); \
        sleep 3; \
    done; \
    apt-get install -y --no-install-recommends tzdata; \
    if [ "$INSTALL_LOCAL_OCR" = "1" ]; then \
        apt-get install -y --no-install-recommends libglib2.0-0 libgl1; \
    fi; \
    ln -snf /usr/share/zoneinfo/$TZ /etc/localtime; \
    echo $TZ > /etc/timezone; \
    rm -rf /var/lib/apt/lists/*; \
    pip install --upgrade pip --retries 5 --timeout 60; \
    if [ "$INSTALL_LOCAL_OCR" = "1" ]; then \
        pip install --retries 5 --timeout 60 \
            -r /tmp/backend-requirements.txt -r /tmp/frontend-requirements.txt -r /tmp/ocr-requirements.txt; \
    else \
        pip install --retries 5 --timeout 60 \
            -r /tmp/backend-requirements.txt -r /tmp/frontend-requirements.txt; \
    fi; \
    rm -f /tmp/backend-requirements.txt /tmp/frontend-requirements.txt /tmp/ocr-requirements.txt

COPY . .

# 数据目录固定 /app/data，compose 挂载到宿主机 ./data 持久化
RUN mkdir -p /app/data

EXPOSE 8000 7860 7861

# 健康检查不写在镜像里：本镜像被两个服务复用，探针端口各不相同
# （backend 探 8000，frontend 跑 7860）。写死在此会让前端容器永远显示 unhealthy，
# 因此统一在 docker-compose.yml 的 backend 服务内声明。

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
