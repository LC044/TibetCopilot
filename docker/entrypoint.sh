#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="/app"
DATA_DIR="${ROOT_DIR}/data"
PORT="${COPILOT_PORT:-8000}"
HTTPS_PORT="${COPILOT_HTTPS_PORT:-8443}"
ENABLE_HTTPS="${ENABLE_HTTPS:-true}"
AUTO_DOWNLOAD_OFFLINE_MODELS="${AUTO_DOWNLOAD_OFFLINE_MODELS:-false}"

mkdir -p "${DATA_DIR}/certs" "${DATA_DIR}/models" "${DATA_DIR}/trips"

# 当宿主机通过 Volume 挂载空 /app/data 目录时，自动补齐 schema.sql 种子文件
if [ -f "${ROOT_DIR}/seed/schema.sql" ]; then
    cp -f "${ROOT_DIR}/seed/schema.sql" "${DATA_DIR}/schema.sql"
fi

# 首次启动自动初始化 G5 + G318 离线路书数据库
if [ ! -f "${DATA_DIR}/g318_roadbook.db" ]; then
    echo "[TibetCopilot] 初始化 G5 + G318 离线路书与多旅程数据库..."
    /app/backend/.venv/bin/python "${ROOT_DIR}/scripts/build_g318_roadbook.py"
fi

# 可选：启动时自动拉取 sherpa-onnx 全套离线语音模型
if [ "${AUTO_DOWNLOAD_OFFLINE_MODELS}" = "true" ]; then
    bash "${ROOT_DIR}/scripts/setup_local_models.sh" || echo "[提示] 离线模型自动下载部分失败，继续以在线/混合模式启动"
fi

CERT_PEM="${DATA_DIR}/certs/lan_cert.pem"
KEY_PEM="${DATA_DIR}/certs/lan_key.pem"

if [ "${ENABLE_HTTPS}" = "true" ]; then
    if [ ! -f "${CERT_PEM}" ] || [ ! -f "${KEY_PEM}" ]; then
        SAN_LIST="DNS:localhost,DNS:copilot.local,IP:127.0.0.1"
        if [ -n "${HOST_LAN_IP:-}" ]; then
            SAN_LIST="${SAN_LIST},IP:${HOST_LAN_IP}"
        fi
        echo "[TibetCopilot] 生成局域网自签名 HTTPS 证书 (${SAN_LIST}) 以支持副驾平板无线麦克风与北斗 GPS..."
        openssl req -x509 -newkey rsa:2048 -nodes \
            -keyout "${KEY_PEM}" \
            -out "${CERT_PEM}" \
            -days 3650 \
            -subj "/CN=TibetCopilot-LAN" \
            -addext "subjectAltName=${SAN_LIST}" >/dev/null 2>&1
    fi
fi

cd "${ROOT_DIR}/backend"

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

if [ "${ENABLE_HTTPS}" = "true" ] && [ -f "${CERT_PEM}" ] && [ -f "${KEY_PEM}" ]; then
    DISPLAY_IP="${HOST_LAN_IP:-<NAS局域网IP>}"
    echo "=== TibetCopilot V4 容器主控已启动 ==="
    echo "  - HTTP 桌面/局域网访问 : http://${DISPLAY_IP}:${PORT}"
    echo "  - HTTPS 副驾平板全功能  : https://${DISPLAY_IP}:${HTTPS_PORT}/?autogps=1"
    exec /app/backend/.venv/bin/python -c "
import asyncio, os, uvicorn
from app.main import app

port = int(os.environ.get('COPILOT_PORT', '8000'))
https_port = int(os.environ.get('COPILOT_HTTPS_PORT', '8443'))
cert_pem = '${CERT_PEM}'
key_pem = '${KEY_PEM}'

async def _serve_dual():
    s1 = uvicorn.Server(uvicorn.Config(app, host='0.0.0.0', port=port, lifespan='on'))
    s2 = uvicorn.Server(uvicorn.Config(app, host='0.0.0.0', port=https_port, ssl_certfile=cert_pem, ssl_keyfile=key_pem, lifespan='off'))
    s2.install_signal_handlers = lambda: None

    async def _sync_exit():
        while not s1.should_exit and not s2.should_exit:
            await asyncio.sleep(0.25)
        s1.should_exit = True
        s2.should_exit = True

    watcher = asyncio.create_task(_sync_exit())
    try:
        await asyncio.gather(s1.serve(), s2.serve())
    finally:
        watcher.cancel()

asyncio.run(_serve_dual())
"
else
    echo "=== TibetCopilot V4 容器主控已启动 (HTTP :${PORT}) ==="
    exec /app/backend/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT}"
fi
