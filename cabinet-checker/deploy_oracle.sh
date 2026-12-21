#!/usr/bin/env bash
# ============================================================
# DICOMO 订单平台 + 智能报价工具 · Oracle 永久免费 ARM 一键部署脚本
# 适用：Oracle Cloud Always Free 实例，Ubuntu 22.04 / 24.04 (ARM 或 AMD)
# 用法：把 cabinet-checker 整个文件夹上传到服务器，进入该文件夹后执行：
#       chmod +x deploy_oracle.sh && sudo bash deploy_oracle.sh
# ============================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVICE="dicomo-board"
PORT="${PORT:-5000}"
PY="/usr/bin/python3"

echo "==> [1/7] 安装系统依赖（中文 OCR、中文字体、编译工具）"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 python3-pip python3-venv \
    tesseract-ocr tesseract-ocr-chi-sim fonts-noto-cjk \
    build-essential libgl1 libglib2.0-0

echo "==> [2/7] 确认中文 OCR 与字体"
tesseract --list-langs | grep -q chi_sim && echo "    chi_sim 中文语言包 OK" || { echo "中文包缺失"; exit 1; }
ls /usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc >/dev/null 2>&1 && echo "    中文字体 OK" || echo "    警告：中文字体路径不同，图片生成可能需手动指定"

echo "==> [3/7] 创建 Python 虚拟环境并安装依赖"
cd "$APP_DIR"
if [ ! -d .venv ]; then
    python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "==> [4/7] 创建 systemd 服务（开机自启 + 崩溃自动重启）"
cat > /etc/systemd/system/${SERVICE}.service <<EOF
[Unit]
Description=DICOMO Order Board & Quote Tool
After=network.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/app.py
Environment=PORT=${PORT}
Restart=always
RestartSec=5
User=root

[Install]
WantedBy=multi-user.target
EOF

echo "==> [5/7] 启动服务并设为开机自启"
systemctl daemon-reload
systemctl enable ${SERVICE}
systemctl restart ${SERVICE}
sleep 3

echo "==> [6/7] 健康检查"
if curl -fsS http://127.0.0.1:${PORT}/api/health | grep -q '"ok"'; then
    echo "    服务启动成功 ✅"
else
    echo "    服务未正常响应，查看日志：journalctl -u ${SERVICE} -n 50"
    exit 1
fi

echo "==> [7/7] 完成"
echo ""
echo "============================================================"
echo " 部署完成！接下来在 Oracle 控制台开放端口 ${PORT} 即可访问"
echo " 访问地址： http://<服务器公网IP>:${PORT}/board"
echo " 门店代码： KT2026     管理端： /board/admin  密码 admin888"
echo " 常用命令："
echo "   查看状态  systemctl status ${SERVICE}"
echo "   查看日志  journalctl -u ${SERVICE} -f"
echo "   重启服务  systemctl restart ${SERVICE}"
echo " 重要：登录后请立即修改管理密码 admin888！"
echo "============================================================"
