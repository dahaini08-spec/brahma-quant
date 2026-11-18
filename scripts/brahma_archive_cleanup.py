#!/usr/bin/env python3
"""
brahma_archive_cleanup.py — 日志和JSONL归档清理
[FIX 2026-11-18 苏摩111] P2磁盘管理
策略:
  - logs/*.log > 2MB → 保留最后10000行（循环日志）
  - data/*.jsonl > 2000行 → 保留最后1500行
  - 不删除任何 .json（状态文件）
"""
import pathlib, sys, shutil

BASE = pathlib.Path(__file__).parent.parent
MAX_LOG_LINES = 10000
MAX_JSONL_LINES = 1500
JSONL_THRESHOLD = 2000
LOG_SIZE_MB = 2.0
DISK_ALERT_PCT = 80   # [P3 2026-11-18 苏摩111] 超过80%触发激进清理

# 检查磁盘使用率
_du = shutil.disk_usage('/')
_disk_pct = int(_du.used / _du.total * 100)
AGGRESSIVE = _disk_pct >= DISK_ALERT_PCT
if AGGRESSIVE:
    print(f'[archive] ⚠️ 磁盘{_disk_pct}%≥{DISK_ALERT_PCT}% 触发激进模式: 阈值减半')
    MAX_LOG_LINES = 5000
    MAX_JSONL_LINES = 800
    LOG_SIZE_MB = 1.0

freed_mb = 0.0
actions = []

# 1. 轮转大日志
for f in (BASE / 'logs').glob('*.log'):
    try:
        size_mb = f.stat().st_size / 1024 / 1024
        if size_mb > LOG_SIZE_MB:
            lines = f.read_bytes().decode('utf-8', errors='replace').splitlines()
            if len(lines) > MAX_LOG_LINES:
                kept = lines[-MAX_LOG_LINES:]
                old_size = f.stat().st_size
                f.write_text('\n'.join(kept) + '\n', encoding='utf-8')
                freed = (old_size - f.stat().st_size) / 1024 / 1024
                freed_mb += freed
                actions.append(f'  log {f.name}: {len(lines)}→{len(kept)}行 -{freed:.1f}MB')
    except Exception as e:
        actions.append(f'  WARN {f.name}: {e}')

# 2. 轮转大 JSONL
for f in (BASE / 'data').glob('*.jsonl'):
    try:
        lines = f.read_text(encoding='utf-8', errors='replace').strip().splitlines()
        if len(lines) > JSONL_THRESHOLD:
            kept = lines[-MAX_JSONL_LINES:]
            old_size = f.stat().st_size
            f.write_text('\n'.join(kept) + '\n', encoding='utf-8')
            freed = (old_size - f.stat().st_size) / 1024 / 1024
            freed_mb += freed
            actions.append(f'  jsonl {f.name}: {len(lines)}→{len(kept)}条 -{freed:.2f}MB')
    except Exception as e:
        actions.append(f'  WARN {f.name}: {e}')

print(f'[archive] 总释放: {freed_mb:.1f}MB')
for a in actions:
    print(a)
if not actions:
    print('  OK 无需归档')
