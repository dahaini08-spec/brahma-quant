#!/usr/bin/env python3
"""
brahma_watchdog_daemon.py — supercronic双叉守护进程
[封印 2026-12-16 苏摩111]

接入位置: crontab */2 * * * *
功能:
  1. 检测supercronic是否存活
  2. 死亡则自动拉起
  3. 推送Jarvis告警(死亡+复活)
  4. 记录死亡次数到状态文件

根因历史:
  2026-12-16 supercronic死亡11次 watchdog_daemon文件不存在→无守护
  supercronic_watchdog.sh存在但未注册到crontab
"""
import os, sys, json, time, subprocess, signal
from pathlib import Path

BASE = Path(__file__).parent.parent
LOG  = BASE / 'logs' / 'brahma_watchdog_daemon.log'
STAT = BASE / 'data' / 'watchdog_state.json'
SCRON = BASE / 'supercronic'
CTAB  = BASE / 'config' / 'brahma-trading.cron'

# Jarvis推送配置
JARVIS_USER_ID = '73295708'
THREAD_ID      = '01a1ed80-5524-7065-b797-de90aba136ab'

def log(msg):
    ts = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    line = f'[{ts}] {msg}'
    print(line)
    try:
        LOG.parent.mkdir(exist_ok=True)
        with open(LOG, 'a') as f:
            f.write(line + '\n')
    except Exception:
        pass

def is_supercronic_alive():
    try:
        result = subprocess.run(
            ['pgrep', '-f', 'supercronic.*brahma-trading'],
            capture_output=True, text=True
        )
        pids = [p.strip() for p in result.stdout.strip().split('\n') if p.strip()]
        for pid in pids:
            try:
                exe = os.readlink(f'/proc/{pid}/exe')
                if 'supercronic' in exe:
                    return True, int(pid)
            except Exception:
                pass
        # 二次检查
        result2 = subprocess.run(
            ['pgrep', '-f', 'supercronic'],
            capture_output=True, text=True
        )
        pids2 = [p.strip() for p in result2.stdout.strip().split('\n') if p.strip()]
        for pid in pids2:
            try:
                exe = os.readlink(f'/proc/{pid}/exe')
                if 'supercronic' in exe:
                    return True, int(pid)
            except Exception:
                pass
        return False, 0
    except Exception as e:
        log(f'检测失败: {e}')
        return False, 0

def restart_supercronic():
    try:
        log_sc = BASE / 'logs' / 'supercronic.log'
        log_sc.parent.mkdir(exist_ok=True)
        with open(log_sc, 'a') as lf:
            proc = subprocess.Popen(
                [str(SCRON), str(CTAB)],
                stdout=lf, stderr=lf,
                start_new_session=True,
                close_fds=True
            )
        time.sleep(2)
        alive, pid = is_supercronic_alive()
        if alive:
            log(f'✅ supercronic重启成功 PID={pid}')
            return True, pid
        else:
            log(f'❌ supercronic重启失败')
            return False, 0
    except Exception as e:
        log(f'重启异常: {e}')
        return False, 0

def push_jarvis(msg):
    """推送Jarvis告警"""
    try:
        sys.path.insert(0, str(BASE / 'scripts'))
        # 通过openclaw message工具发送
        cmd = [
            'openclaw', 'message', 'send',
            '--channel', 'jarvis',
            '--to', f'{JARVIS_USER_ID}:thread:{THREAD_ID}',
            '--message', msg
        ]
        subprocess.run(cmd, capture_output=True, timeout=10)
    except Exception:
        pass

def load_state():
    try:
        if STAT.exists():
            return json.loads(STAT.read_text())
    except Exception:
        pass
    return {'death_count': 0, 'last_death': 0, 'last_restart': 0, 'last_alert': 0}

def save_state(state):
    try:
        STAT.parent.mkdir(exist_ok=True)
        STAT.write_text(json.dumps(state, indent=2))
    except Exception:
        pass

def main():
    alive, pid = is_supercronic_alive()

    if alive:
        log(f'HEARTBEAT_OK supercronic running PID={pid}')
        return

    # supercronic死亡
    state = load_state()
    state['death_count'] = state.get('death_count', 0) + 1
    state['last_death'] = int(time.time())
    log(f'⚠️ supercronic dead (第{state["death_count"]}次) → 拉起中...')

    # 拉起
    ok, new_pid = restart_supercronic()
    if ok:
        state['last_restart'] = int(time.time())
        save_state(state)
        # 告警推送(每小时最多1次避免刷屏)
        now = time.time()
        if now - state.get('last_alert', 0) > 3600:
            state['last_alert'] = now
            push_jarvis(
                f'⚠️ supercronic dead → 已自动重启 PID={new_pid} '
                f'(今日第{state["death_count"]}次) | brahma_watchdog_daemon'
            )
        log(f'✅ 守护完成 新PID={new_pid}')
    else:
        save_state(state)
        push_jarvis(f'🚨 supercronic dead 且重启失败! 今日第{state["death_count"]}次 需人工干预')
        log('❌ 守护失败 已推送告警')

if __name__ == '__main__':
    main()
