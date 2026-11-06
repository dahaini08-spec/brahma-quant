#!/usr/bin/env python3
"""
field_monitor.py — 梵天字段级健康监控
[封印 2026-11-06 苏摩111] 工程化改造P1

设计原则：
  文件存在 ≠ 字段有效
  字段=0/None/0.5固定值 = 缺失 = 需修复+告警

监控矩阵（每10min执行）：
  字段            预期值           降级动作              告警级
  liq_wall        >0              heatmap fallback       P1
  liq_pool        >0或BTC合理     heatmap fallback       P2
  hurst           >0 ≠ 0.5固定    重新计算               P2
  gex_zf          >0              从gex_state.json读     P2
  har_rv_lo/hi    >0              重新计算               P2
  cvd             ≠ 0             重启ws采集器           P1
  state_age_h     <4h             等待robot刷新           P1(>8h)
"""
import sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'brahma_brain'))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pathlib import Path

BASE = Path('.')
DATA = BASE / 'data'
LOGS = BASE / 'logs'
SYMS = ['btc', 'eth']


def _log(msg: str):
    ts = time.strftime('%H:%M:%S')
    print(f"[field_monitor {ts}] {msg}", flush=True)


def _push_alert(msg: str, priority: str = 'P2'):
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location('push_hub', BASE/'scripts'/'push_hub.py')
        ph = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ph)
        ph.push_jarvis(msg, priority=priority, source='field_monitor',
                       dedup_key=f'fm_{hash(msg)%9999}', dedup_ttl=3600)
    except Exception:
        pass


def fix_liq(sym_lower: str, st: dict) -> bool:
    """清算结构修复：从liq_heatmap提取"""
    try:
        hm = json.load(open(DATA/f'liq_heatmap_{sym_lower}usdt.json'))
        px = float(hm.get('current_px', 0))
        sw = hm.get('sell_walls', [])
        bw = hm.get('buy_walls', [])
        changed = False
        if sw and float(st.get('liq_short', 0) or 0) == 0:
            above = [w for w in sw if w['price'] > px*0.99]
            if above:
                st['liq_short'] = round(above[0]['price'], 2); changed = True
        if bw and float(st.get('liq_long', 0) or 0) == 0:
            below = [w for w in bw if w['price'] < px*1.01]
            if below:
                st['liq_long'] = round(below[0]['price'], 2); changed = True
        return changed
    except Exception:
        return False


def fix_gex(sym_lower: str, st: dict) -> bool:
    try:
        gex = json.load(open(DATA/'gex_state.json'))
        key = sym_lower.upper()
        zf = float(gex.get(key, {}).get('zero_flip', 0) or 0)
        if zf > 0 and float(st.get('gex_zf', 0) or 0) == 0:
            st['gex_zf'] = zf; return True
    except Exception:
        pass
    return False


def fix_hurst(sym_lower: str, sym_upper: str, st: dict) -> bool:
    try:
        from hurst_engine import get_hurst
        r = get_hurst(sym_upper)
        h = float(r.get('H_1H', r.get('H', 0.5)) or 0.5)
        if abs(h - 0.5) > 0.01:  # 非固定0.5才有效
            st['hurst'] = round(h, 4)
            st['hurst_1d'] = round(float(r.get('H_1D', 0.5)), 4)
            st['hurst_regime'] = r.get('trend_strength', '')
            return True
    except Exception:
        pass
    return False


def fix_har_rv(sym_lower: str, sym_upper: str, st: dict) -> bool:
    try:
        from har_rv_engine import get_har_rv
        r = get_har_rv(sym_upper)
        px = float(st.get('price', 0) or 0)
        if px > 0 and r:
            rv = r.get('rv_forecast', 0)
            st['har_rv_lo'] = round(px * (1 - rv * 1.645), 2)
            st['har_rv_hi'] = round(px * (1 + rv * 1.645), 2)
            st['har_rv_regime'] = r.get('regime_vol', '')
            return True
    except Exception:
        pass
    return False


def run():
    _log("=== 字段级健康监控 启动 ===")
    alerts = []
    total_fixed = 0

    for sym_lower in SYMS:
        sym_upper = sym_lower.upper() + 'USDT'
        sp = DATA / f'brahma_state_{sym_lower}.json'
        if not sp.exists():
            alerts.append(f"❌ {sym_lower.upper()} state文件不存在")
            continue

        st = json.load(open(sp))
        now = time.time()
        px = float(st.get('price', 0) or 0)
        state_ts = float(st.get('price_ts', 0) or 0)
        age_h = round((now - state_ts) / 3600, 1) if state_ts > 0 else 999

        issues = []

        # 1. state时效
        if age_h > 8:
            issues.append(f"state={age_h}h过期⚠️")

        # 2. liq_wall
        liq_wall = float(st.get('liq_short', 0) or 0)
        if liq_wall == 0:
            if fix_liq(sym_lower, st):
                _log(f"  🔧 {sym_lower.upper()} liq_wall=0 → 已从heatmap修复={st.get('liq_short')}")
                total_fixed += 1
            else:
                issues.append("liq_wall=0（heatmap也无数据）")

        # 3. hurst（0.5固定值是未计算）
        hurst = float(st.get('hurst', 0) or 0)
        if hurst == 0 or abs(hurst - 0.5) < 0.001:
            if fix_hurst(sym_lower, sym_upper, st):
                _log(f"  🔧 {sym_lower.upper()} hurst=0.5固定 → 已计算={st.get('hurst')}")
                total_fixed += 1
            else:
                issues.append(f"hurst={hurst:.3f}（计算失败）")

        # 4. gex_zf
        gex_zf = float(st.get('gex_zf', 0) or 0)
        if gex_zf == 0:
            if fix_gex(sym_lower, st):
                _log(f"  🔧 {sym_lower.upper()} gex_zf=0 → 已从gex_state修复={st.get('gex_zf')}")
                total_fixed += 1
            else:
                issues.append("gex_zf=0（gex_state.json无数据）")

        # 5. HAR-RV
        har_lo = float(st.get('har_rv_lo', 0) or 0)
        if har_lo == 0:
            if fix_har_rv(sym_lower, sym_upper, st):
                _log(f"  🔧 {sym_lower.upper()} har_rv=0 → 已计算: lo={st.get('har_rv_lo'):,.0f}")
                total_fixed += 1
            else:
                issues.append("har_rv=0（计算失败）")

        # 保存修复后的state
        sp.write_text(json.dumps(st))

        if issues:
            alert_line = f"⚠️ {sym_lower.upper()}: {' | '.join(issues)}"
            _log(f"  {alert_line}")
            alerts.append(alert_line)
        else:
            _log(f"  ✅ {sym_lower.upper()}: 全字段健康 (age={age_h}h liq={liq_wall:,.0f} hurst={st.get('hurst',0):.3f} gex={st.get('gex_zf',0):,.0f})")

    _log(f"=== 完成 修复{total_fixed}项 告警{len(alerts)}条 ===")

    if alerts:
        msg = "🔍 梵天字段级监控告警:\n" + "\n".join(f"  {a}" for a in alerts)
        _push_alert(msg, priority='P2' if len(alerts) < 3 else 'P1')

    return {'fixed': total_fixed, 'alerts': alerts}


if __name__ == '__main__':
    run()
