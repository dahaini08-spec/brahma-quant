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
