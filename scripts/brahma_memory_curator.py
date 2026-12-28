#!/usr/bin/env python3
"""
brahma_memory_curator.py · 记忆整理员 #20
[整合P3 2026-12-28 苏摩111]

功能: 每天04:00 UTC自动运行
  1. 读取当日封印链（git log --since=yesterday）
  2. 生成memory/YYYY-MM-DD.md日报索引
  3. 检测MEMORY.md是否超过12KB硬上限
  4. 推送「今日封印摘要」到苏摩

触发: supercronic 0 4 * * *
"""
import subprocess, time, json, os
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
MEMORY_DIR = Path('/root/.openclaw/workspace/memory')
MEMORY_MD = Path('/root/.openclaw/workspace/MEMORY.md')
LOG = BASE / 'logs' / 'memory_curator.log'

def _log(msg):
    ts = datetime.now(timezone.utc).strftime('%H:%M UTC')
    print(f"[curator {ts}] {msg}")

def _push(msg: str):
    """推送到苏摩"""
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


def get_today_commits() -> list:
    """获取今日封印commit"""
    try:
        r = subprocess.run(
            ['git', 'log', '--oneline', '--since=24 hours ago'],
            capture_output=True, text=True,
            cwd=str(BASE)
        )
        commits = [l.strip() for l in r.stdout.strip().split('\n') if l.strip()]
        return commits
    except Exception:
        return []


def check_memory_size() -> dict:
    """检查MEMORY.md大小"""
    if MEMORY_MD.exists():
        size_kb = MEMORY_MD.stat().st_size / 1024
        over_limit = size_kb > 12
        return {'size_kb': round(size_kb, 1), 'over_limit': over_limit}
    return {'size_kb': 0, 'over_limit': False}


def get_team_bus_summary() -> str:
    """读取团队总线今日摘要"""
    bus_path = BASE / 'data' / 'team_bus.json'
    if not bus_path.exists():
        return "总线未运行"
    try:
        bus = json.loads(bus_path.read_text())
        btc = bus.get('signal_btc', {})
        eth = bus.get('signal_eth', {})
        deal = bus.get('deal_health', {})
        return (
            f"BTC={btc.get('dir','?')} EV={btc.get('ev',0):+.3f}% | "
            f"ETH={eth.get('dir','?')} EV={eth.get('ev',0):+.3f}% | "
            f"单子: BTC={deal.get('BTC',{}).get('health','?')} "
            f"ETH={deal.get('ETH',{}).get('health','?')}"
        )
    except Exception:
        return "总线读取失败"


def write_daily_index(date_str: str, commits: list, mem_info: dict):
    """写入或更新今日memory文件的封印索引"""
    daily_path = MEMORY_DIR / f"{date_str}.md"
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)

    # 生成封印摘要
    commit_lines = '\n'.join(f"  - {c[:70]}" for c in commits[:20]) if commits else "  （今日无commit）"

    header = f"""
## 🤖 记忆整理员 · 04:00 UTC 自动生成 · {date_str}

### 今日封印链（{len(commits)}次commit）
{commit_lines}

### 系统状态
- MEMORY.md: {mem_info['size_kb']}KB {'⚠️超限！' if mem_info['over_limit'] else '✅正常'}
- 团队总线: {get_team_bus_summary()}
"""
    # 追加到日志文件
    if daily_path.exists():
        existing = daily_path.read_text()
        if '记忆整理员' not in existing:
            daily_path.write_text(existing + header)
    else:
        daily_path.write_text(f"# 梵天日志 · {date_str}\n" + header)

    return daily_path


def run():
    _log("记忆整理员启动")
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')

    # 1. 获取今日封印
    commits = get_today_commits()
    _log(f"今日封印: {len(commits)}次commit")

    # 2. 检查MEMORY.md
    mem_info = check_memory_size()
    _log(f"MEMORY.md: {mem_info['size_kb']}KB {'⚠️超限' if mem_info['over_limit'] else '✅'}")

    # 3. 写入日报
    daily_path = write_daily_index(today, commits, mem_info)
    _log(f"日报写入: {daily_path}")

    # 4. 推送摘要
    commit_summary = '\n'.join(f"  {c[:60]}" for c in commits[:5]) if commits else "  （无新封印）"
    msg = (
        f"📋 梵天每日记忆整理 · {today} 04:00 UTC\n\n"
        f"今日封印: {len(commits)}次\n"
        f"{commit_summary}\n"
        f"{'...' if len(commits)>5 else ''}\n\n"
        f"MEMORY.md: {mem_info['size_kb']}KB {'⚠️超12KB请清理' if mem_info['over_limit'] else '✅正常'}\n"
        f"系统: {get_team_bus_summary()}\n\n"
        f"🌿 姓赵不宣 | 梵天自动整理"
    )

    if commits:  # 有封印才推送
        ok = _push(msg)
        _log(f"推送{'✅' if ok else '❌'}")
    else:
        _log("今日无封印，跳过推送")

    _log("记忆整理员完成")


if __name__ == '__main__':
    run()
