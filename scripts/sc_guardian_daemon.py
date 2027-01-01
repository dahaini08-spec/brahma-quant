#!/usr/bin/env python3
"""
sc_guardian_daemon.py — sc永久守护守护进程
[P0-scGuardian 2027-01-01 苏摩111]

解决: /etc/cron.d在容器重启后丢失问题
方案: 自身以双fork方式持续运行，每30s检测sc存活
触发: brahma_crontab.txt每2分钟调用一次保证存活
"""
import subprocess, os, time, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
LOG  = BASE / 'logs' / 'sc_guardian.log'

def _log(msg):
    ts = time.strftime('%H:%M:%S')
    line = f"[SCG {ts}] {msg}\n"
    with open(LOG, 'a') as f: f.write(line)

def _sc_alive():
    r = subprocess.run(['pgrep','-x','supercronic'], capture_output=True)
    return r.returncode == 0

def _revive_sc():
    SC   = str(BASE / 'supercronic')
    CRON = str(BASE / 'brahma_crontab.txt')
    SCLOG= str(BASE / 'logs' / 'supercronic.log')
    pid = os.fork()
    if pid == 0:
        os.setsid()
        p2 = os.fork()
        if p2 == 0:
            os.chdir(str(BASE))
            with open(SCLOG, 'ab') as f:
                subprocess.Popen([SC, CRON], stdout=f, stderr=f,
                                 close_fds=True, start_new_session=True)
        os._exit(0)
    os.waitpid(pid, 0)
    time.sleep(2)
    return _sc_alive()

if __name__ == '__main__':
    if not _sc_alive():
        ok = _revive_sc()
        _log(f"sc复活: {'✅' if ok else '❌'}")
    else:
        _log("sc运行中✅ 无需操作")
