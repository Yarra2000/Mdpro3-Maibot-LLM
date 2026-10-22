#!/bin/sh
# 给 Docker 里的 MaiBot 加一个「宿主机端口 → 容器闸门」的转发容器。
#
# 用法：
#   sh tools/install_gate_proxy.sh [宿主端口] [Docker 网络] [MaiBot 容器名]
# 默认：
#   sh tools/install_gate_proxy.sh 17920 1panel-network maim-bot-core
#
# 为什么需要它：插件在容器内监听 17920，但容器创建时没有 -p 17920:17920，
# 宿主机/群友就连不进来。这个脚本起一个 alpine/socat 旁路容器，把宿主 17920
# 转给同一 Docker 网络里的 maim-bot-core:17920。目标用容器名，重建 MaiBot 后
# IP 变了也不用改；--restart unless-stopped 让它随 Docker 自启。

set -eu

PORT="${1:-17920}"
NETWORK="${2:-1panel-network}"
TARGET="${3:-maim-bot-core}"
NAME="maibot-ygo-gate"

docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d \
  --name "$NAME" \
  --restart unless-stopped \
  --network "$NETWORK" \
  -p "${PORT}:${PORT}" \
  alpine/socat "TCP-LISTEN:${PORT},fork,reuseaddr" "TCP:${TARGET}:${PORT}"

echo "已启动 $NAME：宿主 0.0.0.0:${PORT} -> ${TARGET}:${PORT}（网络 ${NETWORK}）"
docker port "$NAME"
