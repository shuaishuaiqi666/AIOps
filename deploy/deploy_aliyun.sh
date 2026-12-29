#!/usr/bin/env bash
# Lightweight single-node deployment script for Ubuntu 22.04 (2C2G friendly)
# Runs Django + built Vue 3 SPA on port 8090 without disturbing existing Nginx/AIFriends services.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/aiops-agent}"
REPO_URL="${REPO_URL:-https://github.com/shuaishuaiqi666/AIOps.git}"
PORT="${PORT:-8090}"

echo "=== [1/5] Sync repository to ${APP_DIR} ==="
if [ -d "${APP_DIR}/.git" ]; then
  git -C "${APP_DIR}" pull --ff-only origin main
else
  git clone "${REPO_URL}" "${APP_DIR}"
fi

cd "${APP_DIR}"

echo "=== [2/5] Setup Python venv & install dependencies ==="
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
PYPI_URL="http://mirrors.cloud.aliyuncs.com/pypi/simple/"
PYPI_HOST="mirrors.cloud.aliyuncs.com"
if ! curl -fsS --connect-timeout 3 "${PYPI_URL}" >/dev/null 2>&1; then
  PYPI_URL="https://mirrors.aliyun.com/pypi/simple/"
  PYPI_HOST="mirrors.aliyun.com"
fi
echo "Using PyPI mirror: ${PYPI_URL}"
.venv/bin/pip install --upgrade pip -i "${PYPI_URL}" --trusted-host "${PYPI_HOST}" -q
.venv/bin/pip install -r requirements.txt -i "${PYPI_URL}" --trusted-host "${PYPI_HOST}"

echo "=== [3/5] Configure .env and run Django migrations ==="
if [ ! -f ".env" ]; then
  cp .env.example .env
  sed -i 's/DJANGO_DEBUG=true/DJANGO_DEBUG=false/' .env
  sed -i 's/DJANGO_ALLOWED_HOSTS=.*/DJANGO_ALLOWED_HOSTS=*/' .env
fi
.venv/bin/python backend/manage.py migrate --noinput

echo "=== [4/5] Build Vue 3 frontend (if node/npm available and dist missing) ==="
if [ ! -f "frontend/dist/index.html" ] && command -v npm >/dev/null 2>&1; then
  (cd frontend && npm install --registry=https://registry.npmmirror.com && npm run build)
fi

echo "=== [5/5] Configure & start systemd service (port ${PORT}) ==="
cat <<EOF | sudo tee /etc/systemd/system/aiops-agent.service >/dev/null
[Unit]
Description=AIOps Agent Platform (Django + Vue3 SPA)
After=network.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}/backend
EnvironmentFile=${APP_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/gunicorn --workers 1 --threads 4 --timeout 60 --bind 0.0.0.0:${PORT} config.wsgi:application
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now aiops-agent
sleep 2
systemctl is-active aiops-agent
curl -fsS "http://127.0.0.1:${PORT}/api/health/" && echo ""
echo "=== Deployment Complete: http://<YOUR_SERVER_IP>:${PORT}/ ==="
