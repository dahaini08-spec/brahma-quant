#!/usr/bin/env python3
"""
brahma_sre_agent.py · 系统稳定工程师 #21
[整合新员工 2026-12-28 苏摩111]

职责: 梵天7×24稳定性守护
  ① RAM<400MB → 内存警报
  ② OOM间隔<4H → OOM频繁警报
  ③ sc进程死亡 → 触发watchdog复活
  ④ gateway重启次数异常 → 不稳定警报
  ⑤ Swap=0 → 每日提醒一次

触发: supercronic */5 * * * *
"""
import subprocess, time, json, os
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
STATE_PATH = BASE / 'data' / 'sre_state.json'
LOG = BASE / 'logs' / 'sre_agent.log'

def _log(msg):
    ts = datetime.now(timezone.utc).strftime('%H:%M UTC')
    line = f"[sre {ts}] {msg}"
    print(line)
    try:
        with open(LOG, 'a') as f:
            f.write(line + '\n')
    except Exception:
        pass

def _push(msg: str, priority: str = 'P1') -> bool:
    try:
        cmd = ['openclaw', 'message', 'send',
               '-t', '73295708',
               '--channel', 'jarvis',
               '-m', msg]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return r.returncode == 0
    except Exception as e:
        _log(f"推送失败: {e}")
        return False

def load_state() -> dict:
    try:
        if STATE_PATH.exists():
            return json.loads(STATE_PATH.read_text())
    except Exception:
        pass
    return {}

def save_state(state: dict):
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=2))
    except Exception:
        pass

def check_memory(state: dict, now: float) -> dict:
    """① 内存检查"""
    with open('/proc/meminfo') as f:
        mem = {l.split(':')[0]: int(l.split()[1])
               for l in f if ':' in l}
    avail_mb = mem['MemAvailable'] // 1024
    total_mb = mem['MemTotal'] // 1024
    swap_mb  = mem.get('SwapTotal', 0) // 1024
    used_pct = (total_mb - avail_mb) / total_mb * 100

    state['ram_avail_mb'] = avail_mb
    state['ram_used_pct'] = round(used_pct, 1)
    state['swap_mb'] = swap_mb

    # ① RAM < 400MB → 警报
    last_mem_alert = float(state.get('last_mem_alert', 0))
    if avail_mb < 400 and now - last_mem_alert > 1800:  # 30min冷却
        _push(
            f"🔴 #21 SRE内存警报\n"
            f"RAM可用={avail_mb}MB < 400MB阈值\n"
            f"总量={total_mb}MB 使用率={used_pct:.0f}%\n"
            f"建议: 检查gateway进程/降低spawn频率\n"
            f"🌿 姓赵不宣 | 梵天SRE"
        )
        state['last_mem_alert'] = now
        _log(f"内存警报触发 avail={avail_mb}MB")
    elif avail_mb < 600:
        _log(f"内存偏低 avail={avail_mb}MB ⚠️")
    else:
        _log(f"内存正常 avail={avail_mb}MB ✅")

    # ⑤ Swap=0 每日提醒
    last_swap_remind = float(state.get('last_swap_remind', 0))
    if swap_mb == 0 and now - last_swap_remind > 86400:  # 24H冷却
        _push(
            f"⚠️ #21 SRE提醒 · Swap未安装\n"
            f"Swap=0MB → gateway OOM风险持续\n"
            f"解决方案:\n"
            f"sudo fallocate -l 2G /swapfile\n"
            f"sudo chmod 600 /swapfile\n"
            f"sudo mkswap /swapfile\n"
            f"sudo swapon /swapfile\n"
            f"🌿 姓赵不宣 | 梵天SRE"
        )
        state['last_swap_remind'] = now
        _log("Swap=0 每日提醒已推送")
    return state

def check_supercronic(state: dict, now: float) -> dict:
    """③ supercronic存活检查"""
    r = subprocess.run(['pgrep', '-x', 'supercronic'],
                       capture_output=True)
    sc_alive = r.returncode == 0

    if not sc_alive:
        _log("supercronic死亡 → 触发watchdog复活")
        subprocess.Popen(
            ['bash', str(BASE / 'scripts' / 'supercronic_watchdog.sh')],
            stdout=open(BASE / 'logs' / 'watchdog.log', 'a'),
            stderr=subprocess.STDOUT
        )
        state['sc_deaths'] = int(state.get('sc_deaths', 0)) + 1
        state['last_sc_death'] = now
    else:
        state['sc_alive'] = True
        _log("supercronic ✅")
    return state

def check_gateway_stability(state: dict, now: float) -> dict:
    """④ gateway重启次数检测（通过进程启动时间）"""
    try:
        r = subprocess.run(
            ['ps', '-o', 'etimes=', '-p',
             subprocess.run(['pgrep', '-f', 'gateway'],
                            capture_output=True, text=True).stdout.split()[0]],
            capture_output=True, text=True, timeout=5
        )
        uptime_s = int(r.stdout.strip()) if r.stdout.strip().isdigit() else 0
        state['gateway_uptime_min'] = uptime_s // 60

        # 记录重启历史
        restarts = state.get('gateway_restarts', [])
        last_uptime = float(state.get('last_gateway_uptime', 999999))
        if last_uptime > 0 and uptime_s < last_uptime * 0.5 and uptime_s < 300:
            restarts.append(now)
            restarts = [t for t in restarts if now - t < 86400]  # 保留24H内
            state['gateway_restarts'] = restarts
            _log(f"检测到gateway重启 (uptime={uptime_s}s) 今日共{len(restarts)}次")

            last_gw_alert = float(state.get('last_gw_alert', 0))
            if len(restarts) >= 3 and now - last_gw_alert > 3600:
                _push(
                    f"🔴 #21 SRE · gateway不稳定\n"
                    f"24H内重启{len(restarts)}次 ≥ 3次阈值\n"
                    f"uptime={uptime_s//60}min\n"
                    f"根因: RAM不足/OOM → 安装Swap可根治\n"
                    f"🌿 姓赵不宣 | 梵天SRE"
                )
                state['last_gw_alert'] = now

        state['last_gateway_uptime'] = uptime_s
    except Exception as e:
        _log(f"gateway检查失败: {e}")
    return state

def check_oom_frequency(state: dict, now: float) -> dict:
    """② OOM频率检测（通过dmesg）"""
    try:
        r = subprocess.run(
            ['dmesg', '--time-format=iso', '-T'],
            capture_output=True, text=True, timeout=5
        )
        oom_lines = [l for l in r.stdout.split('\n')
                     if 'oom' in l.lower() or 'Out of memory' in l]
        if oom_lines:
            state['recent_oom_count'] = len(oom_lines)
            last_oom_alert = float(state.get('last_oom_alert', 0))
            if len(oom_lines) > 2 and now - last_oom_alert > 7200:
                _push(
                    f"🔴 #21 SRE · OOM频繁警报\n"
                    f"最近检测到{len(oom_lines)}次OOM事件\n"
                    f"根治方案: Swap 2GB\n"
                    f"sudo fallocate -l 2G /swapfile\n"
                    f"🌿 姓赵不宣 | 梵天SRE"
                )
                state['last_oom_alert'] = now
                _log(f"OOM警报 count={len(oom_lines)}")
    except Exception:
        pass
    return state

def run():
    now = time.time()
    state = load_state()
    _log(f"SRE检查开始 RAM={state.get('ram_avail_mb','?')}MB")

    state = check_memory(state, now)
    state = check_supercronic(state, now)
    state = check_gateway_stability(state, now)
    state = check_oom_frequency(state, now)

    state['last_check'] = now
    save_state(state)
    _log("SRE检查完成")

if __name__ == '__main__':
    run()
