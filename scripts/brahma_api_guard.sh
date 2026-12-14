#!/usr/bin/env bash
# brahma_api_guard.sh — API Gateway + ngrok 守护进程
# [梵天400-P2 2026-12-14 苏摩111]
# 灵感: AlphaLab Executor守护模式
# 功能: 检测API/ngrok进程存活，死则自动复活
# 触发: supercronic cron每5min执行

set -euo pipefail
BASE="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$BASE/logs/api_guard.log"
mkdir -p "$BASE/logs"

ts() { date -u '+%Y-%m-%d %H:%M:%S UTC'; }

# ── 1. 检查Flask API ──────────────────────────────────────────────────────
API_PID=$(pgrep -f "brahma_api_gateway" 2>/dev/null | head -1 || echo "")
if [ -z "$API_PID" ]; then
    echo "[$(ts)] [api_guard] Flask API不在运行，复活中..." | tee -a "$LOG"
    cd "$BASE"
    nohup python3 scripts/brahma_api_gateway.py >> "$LOG" 2>&1 &
    sleep 3
    API_PID=$(pgrep -f "brahma_api_gateway" 2>/dev/null | head -1 || echo "")
    if [ -n "$API_PID" ]; then
        echo "[$(ts)] [api_guard] Flask API复活成功 PID=$API_PID" | tee -a "$LOG"
    else
        echo "[$(ts)] [api_guard] Flask API复活失败!" | tee -a "$LOG"
    fi
else
    echo "[$(ts)] [api_guard] Flask API运行中 PID=$API_PID ✅" | tee -a "$LOG"
fi

# ── 2. 检查ngrok tunnel ───────────────────────────────────────────────────
NGROK_PID=$(pgrep -f "ngrok" 2>/dev/null | head -1 || echo "")
NGROK_URL=""

if [ -z "$NGROK_PID" ]; then
    echo "[$(ts)] [api_guard] ngrok不在运行，复活中..." | tee -a "$LOG"
    rm -f /tmp/ngrok_guard.log
    nohup ngrok http 18800 --log /tmp/ngrok_guard.log --log-format json >> "$LOG" 2>&1 &
    sleep 10
    NGROK_URL=$(grep -oE '"url":"https://[^"]+ngrok[^"]+"' /tmp/ngrok_guard.log 2>/dev/null | head -1 | sed 's/"url":"//;s/"//' || echo "")
    if [ -n "$NGROK_URL" ]; then
        echo "[$(ts)] [api_guard] ngrok复活成功 URL=$NGROK_URL" | tee -a "$LOG"
        # 写入SSOT供外部使用
        python3 -c "
import json; from pathlib import Path
state_file = Path('$BASE/data/api_tunnel_state.json')
state_file.write_text(json.dumps({'ngrok_url':'$NGROK_URL','updated_at':$(date +%s)},indent=2))
print('[api_guard] tunnel URL已持久化到api_tunnel_state.json')
" 2>/dev/null || true
    else
        echo "[$(ts)] [api_guard] ngrok复活失败，检查token配置" | tee -a "$LOG"
    fi
else
    # 验证tunnel连通性
    NGROK_URL=$(grep -oE '"url":"https://[^"]+ngrok[^"]+"' /tmp/ngrok_guard.log /tmp/ngrok_new.log /tmp/ngrok2.log /tmp/ngrok3.log 2>/dev/null | tail -1 | sed 's/"url":"//;s/"//' || echo "")
    echo "[$(ts)] [api_guard] ngrok运行中 PID=$NGROK_PID URL=${NGROK_URL:-未知} ✅" | tee -a "$LOG"
fi

# ── 3. 健康检查 ───────────────────────────────────────────────────────────
if [ -n "$NGROK_URL" ]; then
    HTTP_STATUS=$(curl -s -o /dev/null -w "%{http_code}" --max-time 5 "$NGROK_URL/health" 2>/dev/null || echo "000")
    echo "[$(ts)] [api_guard] 健康检查 $NGROK_URL/health → HTTP $HTTP_STATUS" | tee -a "$LOG"
fi

echo "[$(ts)] [api_guard] 守护完成" | tee -a "$LOG"
