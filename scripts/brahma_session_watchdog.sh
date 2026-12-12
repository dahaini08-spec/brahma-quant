#!/bin/bash
# brahma_session_watchdog.sh — Session健康监控
# [稳定运营设计 2026-12-12 苏摩111]
# 监测transcript大小 → 预警 → 避免OOM重启
#
# 根因: transcript>40MB时每次gateway重启需加载全量
#       内存不足→fallback重启→恶性循环
# 解法: 主动监测，提前告警，让苏摩主动新session

LOG=/tmp/brahma_watchdog.log
JARVIS_TO="73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"

echo "[watchdog] $(date -u '+%H:%M:%S UTC') 检查中..." >> $LOG

python3 << 'PYEOF' >> $LOG 2>&1
import os, json, subprocess, time
from pathlib import Path

# 1. Transcript大小检查
sessions_dir = Path('/root/.openclaw/agents/main/sessions')
transcripts = sorted(sessions_dir.glob('*.jsonl'), key=lambda f: f.stat().st_mtime, reverse=True)

latest_mb = 0
latest_name = ''
if transcripts:
    latest = transcripts[0]
    latest_mb = latest.stat().st_size / 1024 / 1024
    latest_name = latest.name[:40]

# 2. 内存状态
mem = {}
for line in open('/proc/meminfo').readlines():
    k, v = line.split(':')[0], line.split(':')[1].strip().split()[0]
    mem[k] = int(v)
avail_mb = mem.get('MemAvailable', 0) / 1024
rss_mb = 0
try:
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit(): continue
        cmdline = (proc / 'cmdline').read_bytes().replace(b'\x00', b' ').decode(errors='ignore')
        if 'dist/index.js gateway' in cmdline:
            status = (proc / 'status').read_text()
            for line in status.splitlines():
                if 'VmRSS' in line:
                    rss_mb = int(line.split()[1]) / 1024
except: pass

# 3. 今日重启次数
restart_count = 0
log_path = Path(f'/tmp/openclaw/openclaw-{time.strftime("%Y-%m-%d")}.log')
if log_path.exists():
    restart_count = log_path.read_text().count('markInterruptedStartupRun')

print(f'[watchdog] transcript={latest_mb:.0f}MB RSS={rss_mb:.0f}MB avail={avail_mb:.0f}MB restart={restart_count}')

# 4. 判断告警级别
alert = None
if latest_mb > 60:
    alert = ('RED', f'🔴 Session危险警告!\ntranscript={latest_mb:.0f}MB RSS={rss_mb:.0f}MB\n重启次数={restart_count}次\n\n强烈建议立即新开session\n新session=transcript清零=重启归零')
elif latest_mb > 30:
    alert = ('YELLOW', f'🟡 Session预警\ntranscript={latest_mb:.0f}MB RSS={rss_mb:.0f}MB 重启={restart_count}次\n建议: 完成当前任务后新开session')
elif avail_mb < 300:
    alert = ('RED', f'🔴 内存危险!\n可用={avail_mb:.0f}MB RSS={rss_mb:.0f}MB\n重启={restart_count}次\n建议立即新session')

if alert:
    level, msg = alert
    full_msg = f'⚠️ 梵天系统健康警报 {time.strftime("%H:%M UTC")}\n{msg}\n\ntranscript={latest_mb:.0f}MB avail={avail_mb:.0f}MB'
    result = subprocess.run([
        'openclaw', 'message', 'send',
        '-t', '73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab',
        '--channel', 'jarvis',
        '-m', full_msg
    ], capture_output=True, text=True, timeout=10)
    print(f'[watchdog] 推送{level}警报 exit={result.returncode}')
else:
    print(f'[watchdog] HEARTBEAT_OK 系统健康')

PYEOF

echo "[watchdog] $(date -u '+%H:%M:%S UTC') done" >> $LOG
