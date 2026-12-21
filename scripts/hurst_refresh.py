#!/usr/bin/env python3
"""
hurst_refresh.py — Hurst指数多周期刷新
[封印 2026-11-06 苏摩111] 每4H自动运行，写入brahma_state
"""
import sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'brahma_brain'))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pathlib import Path
DATA = Path('data')

def main():
    from hurst_engine import get_hurst
    syms = [('btc','BTCUSDT'), ('eth','ETHUSDT')]
    for sym_lower, sym_upper in syms:
        try:
            t0 = time.time()
            r = get_hurst(sym_upper)
            h_1h = round(float(r.get('H_1H', r.get('H', 0.5)) or 0.5), 4)
            sp = DATA / f'brahma_state_{sym_lower}.json'
            if sp.exists():
                st = json.load(open(sp))
                st['hurst']      = h_1h
                st['hurst_1h']   = h_1h  # [P1-A 2026-12-21 苏摩111] hurst_1h空洞修复
                st['hurst_1d']   = round(float(r.get('H_1D', 0.5)), 4)
                st['hurst_4h']   = round(float(r.get('H_4H', 0.5)), 4)
                st['hurst_15m']  = round(float(r.get('H_15M', 0.5)), 4)
                st['hurst_regime'] = r.get('trend_strength', '')
                sp.write_text(json.dumps(st))
                elapsed = round(time.time()-t0, 1)
                print(f"[hurst_refresh] ✅ {sym_lower.upper()} H={h_1h:.4f} {r.get('trend_strength','')} ({elapsed}s)")
        except Exception as e:
            print(f"[hurst_refresh] ❌ {sym_lower.upper()}: {e}")
            sys.exit(1)

if __name__ == '__main__':
    main()
