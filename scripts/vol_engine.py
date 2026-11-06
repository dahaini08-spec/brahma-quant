#!/usr/bin/env python3
"""
vol_engine.py — 统一波动率引擎
[封印 2026-11-06 苏摩111] P3阶段二
合并: hurst_refresh.py + har_rv_refresh.py + vol_beta_engine
每4H统一刷新，写入brahma_state
"""
import sys, os, json, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'brahma_brain'))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pathlib import Path
DATA = Path('data')
SYMS = [('btc','BTCUSDT'), ('eth','ETHUSDT')]

def _log(msg): print(f"[vol_engine {time.strftime('%H:%M:%S')}] {msg}", flush=True)

def run():
    _log("=== 统一波动率引擎 启动 ===")
    for sym_l, sym_u in SYMS:
        sp = DATA / f'brahma_state_{sym_l}.json'
        if not sp.exists(): continue
        st = json.load(open(sp))
        updated = []
        # 1. Hurst多周期
        try:
            from hurst_engine import get_hurst
            r = get_hurst(sym_u)
            st['hurst']        = round(float(r.get('H_1H', r.get('H', 0.5)) or 0.5), 4)
            st['hurst_1d']     = round(float(r.get('H_1D', 0.5)), 4)
            st['hurst_4h']     = round(float(r.get('H_4H', 0.5)), 4)
            st['hurst_15m']    = round(float(r.get('H_15M', 0.5)), 4)
            st['hurst_regime'] = r.get('trend_strength', '')
            updated.append(f"hurst={st['hurst']:.3f}")
        except Exception as e:
            _log(f"  {sym_l} hurst失败: {e}")
        # 2. HAR-RV
        try:
            from har_rv_engine import get_har_rv
            r = get_har_rv(sym_u)
            px = float(st.get('price', 0) or 0)
            if px > 0:
                rv = r.get('rv_forecast', 0)
                st['har_rv_lo']     = round(px * (1 - rv * 1.645), 2)
                st['har_rv_hi']     = round(px * (1 + rv * 1.645), 2)
                st['har_rv_regime'] = r.get('regime_vol', '')
                updated.append(f"har_rv={r.get('regime_vol','')}")
        except Exception as e:
            _log(f"  {sym_l} har_rv失败: {e}")
        # 3. vol_beta（可选）
        try:
            from vol_beta_engine import run as vb_run
            vb_run(sym_l.upper()); updated.append("vol_beta=OK")
        except Exception: pass
        sp.write_text(json.dumps(st))
        _log(f"  ✅ {sym_l.upper()}: {'  '.join(updated)}")
    _log("=== 完成 ===")

if __name__ == '__main__':
    run()
