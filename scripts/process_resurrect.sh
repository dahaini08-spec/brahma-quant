#!/bin/bash
# process_resurrect.sh — 进程复活器 v2.1 [9.23 苏摩111 三方联合修复]
# 根因：nohup进程随exec session死 + gateway重启(SIGKILL)带走全家族
# v2.1：setsid完全脱离控制终端，父进程=init(1)，gateway重启不再带走
# 注意：gateway重启后crontab也会停，所以本脚本由两条路触发：
#   a) supercronic活着：每分钟跑
#   b) supercronic死了：independent_watchdog(若也死)则依赖下次任何人跑exec时手动兜底
# 兜底三：scripts/watchdog_bridge.sh 由OpenClaw cron每5min调用（cron任务独立于gateway）

cd /root/.openclaw/workspace/trading-system

# 1. supercronic [修复 2026-10-29 苏摩111] 改用supercronic_watchdog.sh直接验证
# 原因：start_supercronic.sh有重操作(lightgbm/jesse检查)，2s内未必完成
# watchdog.sh: readlink验证真实二进制 + setsid直接启动 + 验证成功
# [P1-SCDoubleFork 2026-12-30 苏摩111] 双fork确保PPid=1，彻底脱离任何exec session
# 根因: nohup/setsid在某些shell下仍绑定到控制终端，session结束时SIGHUP带走
# 修复: Python双fork = 最强脱离，PPid=1已验证
python3 -c "
import subprocess, os, sys
p = Path = __import__('pathlib').Path
WORK = '/root/.openclaw/workspace/trading-system'
SC   = WORK + '/supercronic'
CRON = WORK + '/brahma_crontab.txt'
LOG  = WORK + '/logs/supercronic.log'
# 检查是否已运行
import subprocess as sp
alive=False
for pid in sp.run(['pgrep','-f','supercronic.*brahma_crontab'],capture_output=True,text=True).stdout.split():
    try:
        import os.path
        if 'supercronic' in open(f'/proc/{pid.strip()}/exe').read() if os.path.exists(f'/proc/{pid.strip()}/exe') else False: alive=True
    except: pass
if alive: sys.exit(0)
# 双fork脱离
pid=os.fork()
if pid==0:
    os.setsid()
    pid2=os.fork()
    if pid2==0:
        os.chdir(WORK)
        with open(LOG,'ab') as log:
            sp.Popen([SC,CRON],stdout=log,stderr=log,close_fds=True,start_new_session=True)
    os._exit(0)
os.waitpid(pid,0)
" 2>/dev/null || bash /root/.openclaw/workspace/trading-system/scripts/supercronic_watchdog.sh >> logs/watchdog.log 2>&1

# 2. CVD采集器
if ! pgrep -f "gex_cvd_refresh" > /dev/null; then
    echo "[$(date -u '+%H:%M')] CVD死 → 拉起(setsid)"
    setsid python3 scripts/gex_cvd_refresh.py --symbols BTC ETH >> logs/cvd_ws.log 2>&1 < /dev/null &
    sleep 1
fi

# 2.5 Web仪表盘（:8899）[2026-10-04 自主决策]
# [Fix-Dashboard 2026-12-31 苏摩111]
# brahma_web_dashboard.py早已删除→改为brahma_dashboard_push.py(轻量推送版)
# 不再重启Web服务，改为检查推送进程是否需要运行
if false; then  # 仪表盘不再作为后台进程运行，由cron每20min推送
    echo "[$(date -u '+%H:%M')] 仪表盘(已禁用)"
    sleep 1
fi

# 3. liqmap采集器
if ! pgrep -f "liqmap_collector" > /dev/null; then
    echo "[$(date -u '+%H:%M')] liqmap死 → 拉起(setsid)"
    setsid python3 brahma_brain/liqmap_collector.py >> logs/liqmap.log 2>&1 < /dev/null &
    sleep 1
fi

# 4. watchdog（单实例锁版本，通配模式）
if ! pgrep -f "bash.*independent_watchdog\.sh" > /dev/null; then
    echo "[$(date -u '+%H:%M')] watchdog死 → 拉起(setsid)"
    setsid bash scripts/independent_watchdog.sh >> logs/watchdog.log 2>&1 < /dev/null &
    sleep 1
fi

# 5. auto_analysis新鲜度兜底 [2026-09-30 苏摩111]
# 根因：gateway重启风暴吃掉14:15班（supercronic死窗口内cron全灭）→ 数据断供到下一偶数小时班
# 本兑底由openclaw bridge每5min调用，supercronic死了也能自愈（破鸡生蛋死锁）
# 单飞：pgrep在跑不重跑 + flock锁防并发；仅当latest超过150min才补跑（正常班2h+30min余量）
LATEST="data/auto_analysis_latest.json"
if [ -f "$LATEST" ]; then
    AGE_MIN=$(( ( $(date +%s) - $(stat -c %Y "$LATEST") ) / 60 ))
    if [ "$AGE_MIN" -gt 150 ] && ! pgrep -f "brahma_manual_analysis" > /dev/null; then
        echo "[$(date -u '+%H:%M')] auto_analysis断供(${AGE_MIN}min) → 兑底补跑(setsid)"
        # [刀3-旧链根治 2026-12-30 苏摩111] brahma_manual_analysis.py已删除 → 主链brahma_read_analysis.py
        setsid bash -c 'flock -n /tmp/brahma_auto_analysis.lock timeout 55 python3 scripts/brahma_read_analysis.py --sym BTC ETH --full >> logs/auto_analysis.log 2>&1' < /dev/null &
    fi
else
    echo "[$(date -u '+%H:%M')] auto_analysis_latest.json缺失 → 兑底补跑(setsid)"
    # [刀3-旧链根治 2026-12-30 苏摩111] brahma_manual_analysis.py已删除 → 主链brahma_read_analysis.py
    setsid bash -c 'flock -n /tmp/brahma_auto_analysis.lock timeout 55 python3 scripts/brahma_read_analysis.py --sym BTC ETH --full >> logs/auto_analysis.log 2>&1' < /dev/null &
fi

# 6. supercronic重启后补发缺失高价值帖型 [Fix3 2026-10-03 苏摩111]
# 根因：supercronic重启时间晚于chart(06:00)/edu/video → 今日帖型全部缺失
# 机制：每次resurrect运行检查今日是否已发，未发则在合适时间窗口补发
CATCHUP_LOG="logs/square_catchup.log"
TODAY_UTC=$(date -u '+%Y-%m-%d')
HOUR_UTC=$(date -u '+%H' | sed 's/^0//')
[ -z "$HOUR_UTC" ] && HOUR_UTC=0

# 检查今日是否已有该帖型
_has_today_post() {
    local marker="$1"
    python3 -c "
import json, sys
from pathlib import Path
lines = Path('data/square_post_log.jsonl').read_text().splitlines() if Path('data/square_post_log.jsonl').exists() else []
today = '$(date -u +%Y-%m-%d)'
found = any('$marker' in l and today in l for l in lines[-200:])
sys.exit(0 if found else 1)
" 2>/dev/null
}

_catchup_post() {
    local script="$1" marker="$2" min_hour="$3" max_hour="$4"
    local stamp="data/.catchup_${marker}_${TODAY_UTC}"
    if [ -f "$stamp" ]; then return; fi
    if [ "$HOUR_UTC" -lt "$min_hour" ] || [ "$HOUR_UTC" -gt "$max_hour" ]; then return; fi
    if _has_today_post "$marker"; then
        touch "$stamp"
        return
    fi
    echo "[catchup $(date -u '+%H:%M')] $marker 今日未发→补发" >> "$CATCHUP_LOG"
    cd /root/.openclaw/workspace/trading-system && timeout 120 python3 $script >> "$CATCHUP_LOG" 2>&1
    touch "$stamp"
}

_catchup_post "scripts/square_chart_poster.py"        "chart_post" 7 22
_catchup_post "scripts/square_video_poster.py"        "video_post" 9 22
_catchup_post "scripts/square/square_edu_poster.py"   "education"  6 22

# 价格预警监控（P0修复 2026-10-10 苏摩111: nohup→setsid，脱离控制终端防gateway重启带走）
# [P0-resurrect fix 2026-12-03 苏摩111] 加入日志新鲜度守卫
# 原因: price_alert_monitor是单次运行脚本(非长驻进程)，pgrep永远找不到进程→每次resurrect都重启
# 修复: 若日志在过去15分钟内有更新 → 进程正常运行中，跳过本次启动
_ALERT_LOG="/root/.openclaw/workspace/trading-system/logs/price_alert.log"
_ALERT_FRESH=false
if [ -f "$_ALERT_LOG" ]; then
    _ALERT_AGE=$(( ( $(date +%s) - $(stat -c %Y "$_ALERT_LOG") ) / 60 ))
    [ "$_ALERT_AGE" -lt 15 ] && _ALERT_FRESH=true
fi
if ! pgrep -f "price_alert_monitor" > /dev/null 2>&1 && ! $_ALERT_FRESH; then
    echo "[resurrect] price_alert_monitor 重启"
    setsid timeout 55 python3 /root/.openclaw/workspace/trading-system/scripts/price_alert_monitor.py \
        >> /root/.openclaw/workspace/trading-system/logs/price_alert.log 2>&1 &
elif $_ALERT_FRESH; then
    : # 日志新鲜(< 15min) → 跳过，防止重复启动
fi

# ══ State自愈层 [封印 2026-10-22 苏摩111] ══════════════════════════════
# 根因：gateway重启后GEX/FVG/liq/HAR-RV字段全归0，需人工补全
# 修复：重启后检测state字段，若缺失自动触发补全（每次resurrect跑一次检查）
_STATE_HEAL_LOCK="/tmp/brahma_state_heal.lock"
_STATE_HEAL_LOG="logs/state_heal.log"

_need_heal() {
    python3 -c "
import json, sys
for sym in ['btc','eth']:
    try:
        d = json.load(open(f'data/brahma_state_{sym}.json'))
        if d.get('zero_flip',0)==0 or d.get('fvg_1h_magnet',0)==0 or d.get('liq_long',0)==0:
            sys.exit(0)  # 需要修复
    except: sys.exit(0)
sys.exit(1)  # 不需要修复
" 2>/dev/null
    return $?
}

if _need_heal && [ ! -f "$_STATE_HEAL_LOCK" ]; then
    touch "$_STATE_HEAL_LOCK"
    echo "[$(date -u '+%H:%M')] state字段缺失 → 自动补全启动" >> "$_STATE_HEAL_LOG"
    (
        # Step1: GEX ZeroFlip
        timeout 30 python3 -c "
from brahma_brain.gex_unified import scan_gex
[scan_gex(s, force=True) for s in ['BTC','ETH']]
print('[heal] GEX完成')
" >> "$_STATE_HEAL_LOG" 2>&1

        # Step2: HAR-RV
        timeout 45 python3 scripts/brahma_state_refresh.py BTC ETH >> "$_STATE_HEAL_LOG" 2>&1
        echo "[heal] HAR-RV完成" >> "$_STATE_HEAL_LOG"

        # Step3: liq_heatmap
        timeout 20 python3 scripts/brahma_liq_map.py --sym BTC >> "$_STATE_HEAL_LOG" 2>&1
        timeout 20 python3 scripts/brahma_liq_map.py --sym ETH >> "$_STATE_HEAL_LOG" 2>&1
        echo "[heal] liq完成" >> "$_STATE_HEAL_LOG"

        # Step4: state_refresh（注入GEX/FVG/liq）
        timeout 60 python3 scripts/brahma_state_refresh.py BTC ETH >> "$_STATE_HEAL_LOG" 2>&1
        echo "[heal] state_refresh完成" >> "$_STATE_HEAL_LOG"

        # Step5: 直接注入liq_long/liq_short/harv/hurst
        timeout 15 python3 -c "
import json, time, urllib.request
from pathlib import Path
BASE = Path('.')
for sym_lower in ['btc','eth']:
    state_f = BASE / f'data/brahma_state_{sym_lower}.json'
    liq_f   = BASE / f'data/liq_heatmap_{sym_lower}usdt.json'
    if not liq_f.exists() or not state_f.exists(): continue
    liq   = json.loads(liq_f.read_text())
    state = json.loads(state_f.read_text())
    ns = float(liq.get('nearest_short_liq',0))
    nl = float(liq.get('nearest_long_liq',0))
    if ns>0: state['liq_short'] = ns
    if nl>0: state['liq_long']  = nl
    harv_f = BASE / 'data/har_rv_cache.json'
    if harv_f.exists():
        harv = json.loads(harv_f.read_text())
        hd = harv.get(sym_lower.upper()+'USDT',{}).get('data',{})
        rv_f = float(hd.get('rv_forecast',0))
        px   = float(state.get('price',0))
        if rv_f>0 and px>0:
            state['harv_lo'] = round(px*(1-rv_f),1)
            state['harv_hi'] = round(px*(1+rv_f),1)
    state_f.write_text(json.dumps(state,ensure_ascii=False,indent=2))
    print(f'[heal] {sym_lower.upper()} liq/harv注入完成')
" >> "$_STATE_HEAL_LOG" 2>&1

        echo "[$(date -u '+%H:%M')] state自愈完成" >> "$_STATE_HEAL_LOG"
        rm -f "$_STATE_HEAL_LOCK"
    ) &
fi
# ══ State自愈层结束 ══════════════════════════════════════════════════════

# [SMC依赖保障 2026-11-10 苏摩111] smartmoneyconcepts重启后需重装
if ! python3 -c "import smartmoneyconcepts" 2>/dev/null; then
    echo "[$(date -u '+%H:%M')] SMC模块缺失 → 自动安装"
    pip install smartmoneyconcepts --break-system-packages -q >> logs/smc_install.log 2>&1
fi

