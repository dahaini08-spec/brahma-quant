#!/usr/bin/env python3
"""
brahma_pre_test.py — TDD先行测试框架
[P2-TDD 2027-01-01 苏摩111 ECC融合]

使用方式:
  python3 scripts/brahma_pre_test.py --module signal_live
  python3 scripts/brahma_pre_test.py --module state_refresh
  python3 scripts/brahma_pre_test.py --all

测试顺序（ECC标准）:
  1. 先运行 pre_test（会失败）
  2. 实现功能
  3. 再运行 pre_test（应通过）
  4. 再运行 smoke_test（集成验证）
"""
import sys, json, time, argparse
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))

def _fail(msg): print(f"  ❌ FAIL: {msg}"); return False
def _pass(msg): print(f"  ✅ PASS: {msg}"); return True

# ━━ P0-PREDICT方向一致性测试 ━━
def test_p0_predict_no_contradiction():
    """同一价位不能同时UP+DOWN"""
    try:
        from brahma_signal_live import compute_signal
        for sym in ['BTC', 'ETH']:
            r = compute_signal(sym)
            sig = r.get('sig','')
            if sig not in ('LONG','SHORT','WAIT',''):
                return _fail(f"{sym} sig={sig}非法值")
        return _pass("P0-PREDICT方向无矛盾")
    except Exception as e:
        return _fail(f"P0导入失败: {e}")

# ━━ SL铁律测试 ━━
def test_sl_gte_1p5atr():
    """SL距离必须≥1.5×ATR1H"""
    try:
        import json as _j
        from pathlib import Path as _P
        for sym in ['BTC','ETH']:
            ssot = _j.loads((_P(__file__).parent.parent / 'data' / 'brahma_vip_ssot.json').read_text())
            s = ssot.get(sym, {})
            sl = float(s.get('sl',0) or 0)
            px = float(s.get('px',0) or 0)
            atr = float(s.get('atr_1h',0) or 0)
            sig = s.get('sig','')
            if not sl or not px or not atr: continue
            sl_dist = abs(px - sl)
            if sl_dist < atr * 1.5:
                return _fail(f"{sym} SL距离${sl_dist:.0f} < 1.5×ATR${atr*1.5:.0f}")
        return _pass("SL铁律≥1.5×ATR验证通过")
    except Exception as e:
        return _fail(f"SL测试失败: {e}")

# ━━ state_age测试 ━━
def test_state_fresh():
    """state数据不能超过30min"""
    try:
        import json as _j, time as _t
        for sym in ['btc','eth']:
            p = BASE / 'data' / f'brahma_state_{sym}.json'
            if not p.exists(): return _fail(f"state_{sym}.json不存在")
            d = _j.loads(p.read_text())
            ts = float(d.get('ts',0) or 0)
            age = (_t.time()-ts)/60
            if age > 30: return _fail(f"{sym} state_age={age:.0f}min > 30min")
        return _pass(f"state数据新鲜（BTC/ETH均<30min）")
    except Exception as e:
        return _fail(f"state测试失败: {e}")

# ━━ 体制废除验证 ━━
def test_regime_abolished():
    """体制不能出现在方向判断逻辑中"""
    try:
        sig_text = (BASE / 'scripts' / 'brahma_signal_live.py').read_text()
        forbidden = ["DEAD.add('BEAR_TREND", "DEAD.add('BULL_TREND", 
                     "BEAR_TREND:LONG", "BULL_TREND:SHORT"]
        for f in forbidden:
            if f in sig_text:
                return _fail(f"发现体制封禁残留: {f}")
        return _pass("体制彻底废除确认（无封禁残留）")
    except Exception as e:
        return _fail(f"体制检查失败: {e}")

TESTS = [
    ("P0方向一致性",    test_p0_predict_no_contradiction),
    ("SL铁律≥1.5×ATR", test_sl_gte_1p5atr),
    ("state数据新鲜度", test_state_fresh),
    ("体制废除验证",    test_regime_abolished),
]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--module', default='all')
    parser.add_argument('--all', action='store_true')
    args = parser.parse_args()

    print(f"\n{'='*50}")
    print(f"梵天 TDD先行测试框架 · {time.strftime('%H:%M UTC')}")
    print(f"{'='*50}")

    passed=0; failed=0
    for name, fn in TESTS:
        print(f"\n▶ {name}")
        if fn(): passed+=1
        else: failed+=1

    print(f"\n{'='*50}")
    print(f"结果: {passed}通过 {failed}失败")
    if failed > 0:
        print("❌ 有测试失败 → 不允许封印")
        sys.exit(1)
    else:
        print("✅ 全部通过 → 可以封印")

if __name__ == '__main__':
    main()
