#!/usr/bin/env python3
"""
brahma_watchdog_daemon.py — supercronic永久守护进程
[2026-11-10 苏摩111 根因修复版]

根因历史：
  9.29: openclaw exec包装器会等子进程组，假后台照样死
  10.28: openclaw isolated cron session结束会kill fork出的子进程
  11.10: openclaw supercronic-guardian cron每5分钟杀死supercronic=凶手

正确方案：
  - 本脚本用 os.setsid() 完全脱离调用方进程组
  - PIDFILE锁防双实例
  - 自己是守护进程，不依赖任何外部调度

启动方式（唯一正确姿势）：
  python3 scripts/brahma_watchdog_daemon.py --start
  
停止：
  python3 scripts/brahma_watchdog_daemon.py --stop
  
状态：
  python3 scripts/brahma_watchdog_daemon.py --status
"""
import os, sys, time, signal, subprocess, argparse
from pathlib import Path

WORKDIR   = Path('/root/.openclaw/workspace/trading-system')
PIDFILE   = WORKDIR / 'logs' / 'brahma_watchdog.pid'  # [2026-11-16 苏摩111] 改持久路径，/tmp被gateway重启清理导致watchdog误判自身不存在
LOGFILE   = WORKDIR / 'logs' / 'guardian.log'
START_SH  = WORKDIR / 'start_supercronic.sh'
INTERVAL  = 300  # 每5分钟检查一次


def _log(msg: str):
    ts = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    line = f'[{ts}] [watchdog] {msg}\n'
    try:
        LOGFILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOGFILE, 'a') as f:
            f.write(line)
    except Exception:
        pass
    print(line, end='')


def _supercronic_running() -> bool:
    try:
        result = subprocess.run(
            ['pgrep', '-f', 'supercronic.*brahma_crontab'],
            capture_output=True, timeout=5
        )
        return result.returncode == 0
    except Exception:
        return False


def _restart_supercronic():
    _log('supercronic NOT running → restarting via supercronic_watchdog.sh')
    try:
        result = subprocess.run(
            ['bash', str(WORKDIR / 'scripts' / 'supercronic_watchdog.sh')],
            capture_output=True, text=True,
            cwd=str(WORKDIR), timeout=30
        )
        output = (result.stdout + result.stderr).strip()
        _log(f'restart result: {output[-200:]}')
    except Exception as e:
        _log(f'restart FAILED: {e}')


def _daemon_loop():
    """真正的守护循环，运行在完全独立的进程中"""
    # 写PID
    PIDFILE.write_text(str(os.getpid()))
    _log(f'watchdog daemon started pid={os.getpid()}')

    # 信号处理
    def _shutdown(sig, frame):
        _log(f'received signal {sig}, shutting down')
        try: PIDFILE.unlink()
        except Exception: pass
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT,  _shutdown)

    while True:
        try:
            if not _supercronic_running():
                _restart_supercronic()
            else:
                _log('HEARTBEAT_OK supercronic alive')
        except Exception as e:
            _log(f'check error: {e}')
        time.sleep(INTERVAL)


def cmd_start():
    # 检查是否已有实例
    if PIDFILE.exists():
        try:
            existing_pid = int(PIDFILE.read_text().strip())
            os.kill(existing_pid, 0)  # 进程存在则不抛异常
            print(f'✅ watchdog already running pid={existing_pid}')
            return
        except (ProcessLookupError, ValueError):
            PIDFILE.unlink(missing_ok=True)

    # fork出完全独立的守护进程
    # 双fork确保完全脱离任何控制终端和进程组
    pid = os.fork()
    if pid > 0:
        # 父进程等一秒确认子进程启动
        time.sleep(2)
        if PIDFILE.exists():
            daemon_pid = PIDFILE.read_text().strip()
            print(f'✅ watchdog daemon started pid={daemon_pid}')
        else:
            print('⚠️ watchdog 启动可能失败，检查 logs/guardian.log')
        return

    # 第一子进程：脱离原进程组
    os.setsid()

    # 第二次fork：确保不会重新获得控制终端
    pid2 = os.fork()
    if pid2 > 0:
        sys.exit(0)

    # 守护进程本体
    os.chdir(str(WORKDIR))
    sys.stdin  = open('/dev/null', 'r')
    sys.stdout = open(str(LOGFILE), 'a')
    sys.stderr = sys.stdout

    _daemon_loop()


def cmd_stop():
    if not PIDFILE.exists():
        print('watchdog未运行')
        return
    try:
        pid = int(PIDFILE.read_text().strip())
        os.kill(pid, signal.SIGTERM)
        PIDFILE.unlink(missing_ok=True)
        print(f'✅ watchdog pid={pid} 已停止')
    except ProcessLookupError:
        print('watchdog进程已不存在')
        PIDFILE.unlink(missing_ok=True)
    except Exception as e:
        print(f'停止失败: {e}')


def cmd_status():
    sc_running = _supercronic_running()
    wd_running = False
    wd_pid = None

    if PIDFILE.exists():
        try:
            wd_pid = int(PIDFILE.read_text().strip())
            os.kill(wd_pid, 0)
            wd_running = True
        except Exception:
            wd_running = False

    print(f'supercronic: {"✅ 运行中" if sc_running else "❌ 未运行"}')
    print(f'watchdog:    {"✅ 运行中 pid="+str(wd_pid) if wd_running else "❌ 未运行"}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='brahma supercronic watchdog')
    parser.add_argument('--start',  action='store_true')
    parser.add_argument('--stop',   action='store_true')
    parser.add_argument('--status', action='store_true')
    args = parser.parse_args()

    if args.start:
        cmd_start()
    elif args.stop:
        cmd_stop()
    elif args.status:
        cmd_status()
    else:
        parser.print_help()
