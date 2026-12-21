#!/bin/bash
# brahma_sc_daemon.sh — supervisord专用supercronic守护
# [P0-supercronic守护 2026-12-21 苏摩111]
# 不使用flock，由supervisord自己控制重启
set -e
cd /root/.openclaw/workspace/trading-system

# 恢复依赖
source /root/.openclaw/workspace/trading-system/startup_hooks.sh 2>/dev/null || true

CRONTAB=/root/.openclaw/workspace/trading-system/brahma_crontab.txt
SC_BIN=/root/.openclaw/workspace/trading-system/supercronic

echo "[sc-daemon] 启动 supercronic PID=$$"
exec $SC_BIN $CRONTAB
