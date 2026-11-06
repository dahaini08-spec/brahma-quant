#!/usr/bin/env python3
"""
liq_engine.py — 统一清算结构引擎
[封印 2026-11-06 苏摩111] P3阶段二
合并: oi_heatmap_builder.py + liq_data_keeper.py
每30min统一刷新：先建热力图，再提取结构写入state
"""
import sys, os, json, time, subprocess
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts'))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pathlib import Path

def _log(msg): print(f"[liq_engine {time.strftime('%H:%M:%S')}] {msg}", flush=True)

def run():
    _log("=== 统一清算引擎 启动 ===")
    # Step1: 刷新热力图
    try:
        r = subprocess.run(['python3','scripts/oi_heatmap_builder.py','--symbols','BTC','ETH'],
            capture_output=True, text=True, cwd='.', timeout=60)
        _log(f"  {'✅' if r.returncode==0 else '⚠️'} oi_heatmap_builder")
    except Exception as e:
        _log(f"  ❌ {e}"); return
    # Step2: 提取清算结构写入state
    try:
        from liq_data_keeper import run as ldk_run
        results = ldk_run()
        for sym, rv in results.items():
            if isinstance(rv, dict) and 'liq_wall' in rv:
                _log(f"  ✅ {sym}: wall={rv['liq_wall']} pool={rv['liq_pool']}")
    except Exception as e:
        _log(f"  ❌ liq_data_keeper: {e}")
    _log("=== 完成 ===")

if __name__ == '__main__':
    run()
