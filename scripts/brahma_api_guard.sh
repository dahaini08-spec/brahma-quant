#!/usr/bin/env bash
# brahma_api_guard.sh — Flask API 守护（无ngrok）
# [梵天400-P2 2026-12-14 苏摩111 · ngrok退役版]
# 只守护 Flask API (port 18800)，ngrok已废弃
# 触发: supercronic cron */5 * * * *

set -euo pipefail
BASE="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$BASE/logs/api_guard.log"
mkdir -p "$BASE/logs"
ts() { date -u '+%Y-%m-%d %H:%M:%S UTC'; }

# ── Flask API 守护 ────────────────────────────────────────────────────────
API_PID=$(pgrep -f "brahma_api_gateway" 2>/dev/null | head -1 || echo "")

if [ -z "$API_PID" ]; then
    echo "[$(ts)] [api_guard] Flask API不在运行，复活中..." | tee -a "$LOG"
    cd "$BASE"
    nohup python3 scripts/brahma_api_gateway.py >> "$LOG" 2>&1 &
    sleep 3
    API_PID=$(pgrep -f "brahma_api_gateway" 2>/dev/null | head -1 || echo "")
    if [ -n "$API_PID" ]; then
        echo "[$(ts)] [api_guard] Flask API复活成功 PID=$API_PID ✅" | tee -a "$LOG"
    else
        echo "[$(ts)] [api_guard] ❌ Flask API复活失败，请检查logs/api_guard.log" | tee -a "$LOG"
    fi
else
    echo "[$(ts)] [api_guard] Flask API运行中 PID=$API_PID ✅" | tee -a "$LOG"
fi

# ── 美股23小时在线 stock_square KEY守护 ──────────────────────────────────
# [梵天400全局保障 2026-12-14 苏摩111]
# 每5分钟确认KEY已注入环境，防止重启后丢失
STOCK_KEY="${SQUARE_KEY_STOCK:-}"
if [ -z "$STOCK_KEY" ]; then
    # 尝试从bashrc补注
    STOCK_KEY=$(grep "SQUARE_KEY_STOCK" /root/.bashrc 2>/dev/null | tail -1 | sed 's/.*="\(.*\)"/\1/' || echo "")
    if [ -n "$STOCK_KEY" ]; then
        export SQUARE_KEY_STOCK="$STOCK_KEY"
        echo "[$(ts)] [stock_guard] KEY已从bashrc补注 ✅" | tee -a "$LOG"
    else
        echo "[$(ts)] [stock_guard] ⚠️ SQUARE_KEY_STOCK未设置，stock_square将无法发帖" | tee -a "$LOG"
    fi
else
    echo "[$(ts)] [stock_guard] KEY已就位 ✅" | tee -a "$LOG"
fi

# 台账健康检查：今日发帖数是否正常
LEDGER="$BASE/brahma_brain/stock_square/ledger.json"
if [ -f "$LEDGER" ]; then
    TODAY=$(date -u '+%Y-%m-%d')
    LEDGER_DATE=$(python3 -c "import json; d=json.load(open('$LEDGER')); print(d.get('date',''))" 2>/dev/null || echo "")
    if [ "$LEDGER_DATE" = "$TODAY" ]; then
        COUNT=$(python3 -c "import json; d=json.load(open('$LEDGER')); print(d.get('daily_count',0))" 2>/dev/null || echo "0")
        echo "[$(ts)] [stock_guard] 台账正常 今日已发:${COUNT}/24 ✅" | tee -a "$LOG"
    else
        echo "[$(ts)] [stock_guard] 台账日期不符(${LEDGER_DATE} vs ${TODAY})，可能跨日未重置" | tee -a "$LOG"
    fi
fi
