#!/bin/bash
# sc_watchdog.sh — supercronic永久守护
# [sc崩溃根治 2026-12-29 苏摩111 #21 SRE自审发现]
# 鸡生蛋问题: sc崩→复活cron不跑→无法自愈
# 解法: 独立守护进程，不依赖sc
# 接入: @reboot cron + nohup启动

WORK_DIR="/root/.openclaw/workspace/trading-system"
SC_BIN="$WORK_DIR/supercronic"
SC_CRON="$WORK_DIR/brahma_crontab.txt"
SC_LOG="$WORK_DIR/logs/supercronic.log"
WATCHDOG_LOG="$WORK_DIR/logs/sc_watchdog.log"
JARVIS_USER="73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"

log() { echo "[$(date -u '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$WATCHDOG_LOG"; }

log "sc_watchdog 启动 PID=$$"

consecutive_fails=0

while true; do
    # 检查sc是否运行
    SC_PID=$(pgrep -x supercronic 2>/dev/null | head -1)
    
    if [ -z "$SC_PID" ]; then
        consecutive_fails=$((consecutive_fails + 1))
        log "⚠️ supercronic未运行 (第${consecutive_fails}次检测)"
        
        # 检查RAM
        RAM_AVAIL=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
        log "RAM可用: ${RAM_AVAIL}MB"
        
        if [ "$RAM_AVAIL" -lt 400 ]; then
            log "🔴 RAM<400MB OOM风险，等待30s"
            sleep 30
            continue
        fi
        
        # 复活sc
        cd "$WORK_DIR" && nohup "$SC_BIN" "$SC_CRON" >> "$SC_LOG" 2>&1 &
        NEW_PID=$!
        sleep 2
        
        if pgrep -x supercronic > /dev/null; then
            log "✅ supercronic复活成功 NEW_PID=$NEW_PID RAM=${RAM_AVAIL}MB"
            consecutive_fails=0
            # 推送告警（只在第1次崩溃时推送，避免刷屏）
            if [ "$consecutive_fails" -le 1 ] 2>/dev/null; then
                openclaw message send -t "$JARVIS_USER" --channel jarvis \
                    -m "⚡[#21 SRE watchdog] sc崩溃已自动复活 RAM=${RAM_AVAIL}MB" \
                    > /dev/null 2>&1 || true
            fi
        else
            log "❌ supercronic复活失败"
        fi
    else
        consecutive_fails=0
        # 正常运行，每5min记录一次心跳
        if [ $(($(date +%s) % 300)) -lt 10 ]; then
            RAM_AVAIL=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
            log "💓 sc运行中 PID=$SC_PID RAM=${RAM_AVAIL}MB"
        fi
    fi
    
    sleep 10
done
