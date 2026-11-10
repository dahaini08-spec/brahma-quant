#!/bin/bash
# supercronic守护脚本 [2026-11-10 苏摩111]
cd /root/.openclaw/workspace/trading-system
cnt=$(ps aux | grep "supercronic.*brahma_crontab" | grep -v grep | wc -l)
if [ "$cnt" -eq "0" ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] supercronic NOT running, restarting..." >> logs/guardian.log
    bash start_supercronic.sh >> logs/guardian.log 2>&1
    sleep 3
    new_cnt=$(ps aux | grep "supercronic.*brahma_crontab" | grep -v grep | wc -l)
    if [ "$new_cnt" -gt "0" ]; then
        pid=$(ps aux | grep "supercronic.*brahma_crontab" | grep -v grep | awk '{print $2}' | head -1)
        echo "[$(date '+%Y-%m-%d %H:%M:%S')] supercronic restarted pid=$pid" >> logs/guardian.log
        echo "supercronic重启成功 pid=$pid"
    else
        echo "[$(date '+%Y-%m-%d %H:%M:%S')] RESTART FAILED" >> logs/guardian.log
        echo "supercronic重启失败，请手动处理"
    fi
else
    echo "HEARTBEAT_OK"
fi
