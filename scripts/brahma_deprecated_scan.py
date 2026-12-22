#!/usr/bin/env python3
"""brahma_deprecated_scan.py — 每周DEPRECATED引用自检
[防护升级 2026-12-22 苏摩111]
发现活跃引用即推送P0告警
"""
import sys, re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'scripts'))

DEPRECATED = [
    'brahma_deep_analysis', 'brahma_manual_analysis',
    'brahma_daily_report', 'brahma_core', 'brahma_full_analysis',
]
EXEMPT_DIRS = ['archive', 'analysis']

def scan():
    found = []
    for pyf in list((BASE/'scripts').rglob('*.py')) + list((BASE/'brahma_brain').glob('*.py')):
        if any(d in str(pyf) for d in EXEMPT_DIRS): continue
        try:
            content = pyf.read_text(errors='ignore')
            for dep in DEPRECATED:
                # 过滤：只计入真实import语句，排除字符串/命令/测试标签
                live = []
                for _l in content.split('\n'):
                    ls = _l.strip()
                    if dep not in _l: continue
                    if ls.startswith('#') or ls.startswith('"""') or ls.startswith("'"): continue
                    if not ('import' in _l or 'from' in _l): continue
                    if any(x in _l for x in ['import ast', '_ok(', 'command', '→', 'docstring']): continue
                    live.append(ls[:60])
                if live:
                    found.append(f"{pyf.name}: {live[0][:60]}")
        except: pass
    return found

if __name__ == '__main__':
    issues = scan()
    if issues:
        from push_hub import push_jarvis
        msg = "🚨 DEPRECATED引用自检告警\n"
        msg += f"发现 {len(issues)} 处旧模块残留引用:\n"
        for i in issues[:8]: msg += f"  🔴 {i}\n"
        msg += "\n→ 旧脚本渗透风险，请立即修复"
        push_jarvis(msg, priority='P0',
                    dedup_key=f'deprecated_scan_{__import__("time").strftime("%Y%W")}',
                    dedup_ttl=86400*7)
        print(f"[deprecated_scan] 告警推送: {len(issues)}处")
    else:
        print("[deprecated_scan] ✅ 0个DEPRECATED引用")
