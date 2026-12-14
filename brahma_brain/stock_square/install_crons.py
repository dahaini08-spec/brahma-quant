#!/usr/bin/env python3
"""
install_crons.py
美股23小时在线 — 一键安装24个时点的cron任务
用法: python3 install_crons.py [--dry-run] [--remove]
苏摩111 封印版 2026-12-14
"""
import subprocess
import argparse
import sys
from pathlib import Path

SCHEDULER = str(Path(__file__).parent / "stock_scheduler.py")
PYTHON    = sys.executable

# 24个时点 → cron表达式（UTC）
# 格式: (slot_key, minute, hour, description)
CRON_JOBS = [
    # ─── 常青型（全天均匀） ───
    ("eg_00:30",    30,  0,  "常青-认知建立"),
    ("eg_02:00",     0,  2,  "常青-ETF vs合约"),
    ("eg_04:00",     0,  4,  "常青-NVDA逻辑"),
    ("eg_06:00",     0,  6,  "常青-TSLA估值"),
    ("eg_08:00",     0,  8,  "常青-MSTR逻辑"),
    ("eg_10:00",     0, 10,  "常青-COIN逻辑"),
    ("eg_11:30",    30, 11,  "常青-23H意义"),
    ("eg_12:00",     0, 12,  "常青-交易计划"),
    # ─── 数据型 ───
    ("data_22:00",   0, 22,  "NVDA亚盘早报"),
    ("data_23:30",  30, 23,  "TSLA资金费率早报"),
    ("data_01:00",   0,  1,  "全板块速报"),
    ("data_13:00",   0, 13,  "NVDA开盘前快报"),
    ("data_13:30",  30, 13,  "TSLA开盘前快报"),
    ("data_14:00",   0, 14,  "COIN/MSTR开盘信号"),
    ("data_15:00",   0, 15,  "AMD/NVDA算力双雄盘中"),
    ("data_16:00",   0, 16,  "TSLA盘中追踪"),
    ("data_18:00",   0, 18,  "META大型科技盘中"),
    ("data_19:30",  30, 19,  "临近收盘OI变化"),
    ("data_20:30",  30, 20,  "美股收盘复盘"),
    ("data_21:30",  30, 21,  "隔夜外盘预判"),
    # ─── 白名单每日刷新（00:00 UTC） ───
    # 观点型不走cron，人工审阅后手动触发
]

CRON_MARKER = "# stock_square_cron"


def build_cron_line(slot_key: str, minute: int, hour: int) -> str:
    return (f"{minute} {hour} * * 1-5 "
            f"cd {Path(SCHEDULER).parent} && {PYTHON} {SCHEDULER} --slot {slot_key} "
            f">> /tmp/stock_square.log 2>&1 "
            f"{CRON_MARKER}:{slot_key}")


def get_current_crontab() -> str:
    try:
        result = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
        return result.stdout
    except:
        return ""


def install(dry_run: bool = False):
    current = get_current_crontab()
    # 移除旧的stock_square_cron行
    lines = [l for l in current.splitlines() if CRON_MARKER not in l]

    # 添加白名单刷新
    lines.append(f"0 0 * * 1-5 cd {Path(SCHEDULER).parent} && {PYTHON} {SCHEDULER} "
                 f"--refresh-whitelist >> /tmp/stock_square.log 2>&1 {CRON_MARKER}:whitelist")

    # 添加24时点
    for slot_key, minute, hour, desc in CRON_JOBS:
        line = build_cron_line(slot_key, minute, hour)
        lines.append(line)
        print(f"  + {slot_key:<20} {hour:02d}:{minute:02d} UTC  {desc}")

    new_crontab = "\n".join(lines) + "\n"

    if dry_run:
        print("\n[DRY-RUN] 新crontab预览:")
        print(new_crontab)
        return

    proc = subprocess.run(["crontab", "-"], input=new_crontab, text=True, capture_output=True)
    if proc.returncode == 0:
        print(f"\n✅ 已安装 {len(CRON_JOBS)+1} 个cron任务")
    else:
        print(f"❌ crontab安装失败: {proc.stderr}")


def remove():
    current = get_current_crontab()
    lines   = [l for l in current.splitlines() if CRON_MARKER not in l]
    new_crontab = "\n".join(lines) + "\n"
    proc = subprocess.run(["crontab", "-"], input=new_crontab, text=True, capture_output=True)
    if proc.returncode == 0:
        print("✅ 已移除所有 stock_square cron任务")
    else:
        print(f"❌ 移除失败: {proc.stderr}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="安装/移除美股广场cron任务")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--remove",  action="store_true")
    args = parser.parse_args()

    if args.remove:
        remove()
    else:
        install(dry_run=args.dry_run)
