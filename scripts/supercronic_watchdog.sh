#!/bin/bash
# [封印 2026-10-29 苏摩111] supercronic独立watchdog脚本
SCRON="/root/.openclaw/workspace/trading-system/supercronic"
CRONTAB="/root/.openclaw/workspace/trading-system/brahma_crontab.txt"
LOG="/root/.openclaw/workspace/trading-system/logs/supercronic.log"

# 检查supercronic真实进程（通过readlink /proc/pid/exe验证二进制）
SC_ALIVE=false
for pid in $(pgrep -f "supercronic.*brahma_crontab" 2>/dev/null); do
    if readlink "/proc/$pid/exe" 2>/dev/null | grep -q "supercronic"; then
        SC_ALIVE=true
        break
    fi
done

PIDFILE="/root/.openclaw/workspace/trading-system/logs/brahma_supercronic.pid"

if ! $SC_ALIVE; then
    echo "[watchdog $(date -u '+%H:%M UTC')] supercronic死亡 → 拉起"
    setsid "$SCRON" "$CRONTAB" >> "$LOG" 2>&1 < /dev/null &
    sleep 2
    for pid in $(pgrep -f "supercronic.*brahma_crontab" 2>/dev/null); do
        if readlink "/proc/$pid/exe" 2>/dev/null | grep -q "supercronic"; then
            echo $pid > "$PIDFILE"
            echo "[watchdog] 拉起成功 PID=$pid"
            # [缺口B修复 2026-12-28 苏摩111] 复活supercronic后自动重置event-runner error
            sleep 3
            openclaw cron enable aa095d56-05db-41ae-94b3-9d74ab500895 >> "$LOG" 2>&1 || true
            openclaw cron enable 03ecc87e-c613-466c-9043-6df27ed781b8 >> "$LOG" 2>&1 || true
            echo "[watchdog] brahma-event/whale-runner error已重置" >> "$LOG"
            exit 0
        fi
    done
    echo "[watchdog] 拉起失败！"
    exit 1
else
    # 更新PIDFILE（确保与真实PID同步）
    for pid in $(pgrep -f "supercronic.*brahma_crontab" 2>/dev/null); do
        if readlink "/proc/$pid/exe" 2>/dev/null | grep -q "supercronic"; then
            echo $pid > "$PIDFILE"
            break
        fi
    done
    echo "HEARTBEAT_OK"
fi


