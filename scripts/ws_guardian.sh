#!/bin/bash
# ws_trigger守护进程 - 替代每分钟cron启动
# [P0-WS-Fix 2026-12-24 苏摩111]
WORKDIR="/root/.openclaw/workspace/trading-system"
LOCKFILE="/tmp/brahma_ws_trigger.pid"
LOGFILE="$WORKDIR/logs/ws_trigger.log"

# 检查是否已运行
if [ -f "$LOCKFILE" ]; then
    PID=$(cat "$LOCKFILE")
    if kill -0 "$PID" 2>/dev/null; then
        exit 0  # 进程存活，直接退出（无日志，零噪声）
    fi
fi

# 启动新进程
cd "$WORKDIR"
nohup python3 scripts/brahma_ws_trigger.py >> "$LOGFILE" 2>&1 &
echo $! > "$LOCKFILE"
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] ws_trigger启动 PID=$!" >> "$LOGFILE"
