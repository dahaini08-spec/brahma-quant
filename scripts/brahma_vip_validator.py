#!/usr/bin/env python3
"""
brahma_vip_validator.py — VIP策略自主核查器
[封印 2026-12-08 苏摩111] 第四轮深度审查产物

功能：
  1. 读取当前VIP策略（brahma_state_btc/eth.json）
  2. 自主验证SL铁律/EV/RR/数据新鲜度/FVG/align_count
  3. 发现问题自动记录告警，不中断主链
  4. 每次主链运行后调用（质量门控）

运行方式：
  python3 scripts/brahma_vip_validator.py
"""
import sys, json, time
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'


def validate(sym: str) -> dict:
    """自主核查单标的VIP策略逻辑"""
    issues = []
    warnings = []

    st_path = DATA / f'brahma_state_{sym.lower()}.json'
    if not st_path.exists():
        return {'sym': sym, 'ok': False, 'issues': ['state文件不存在'], 'warnings': []}

    st = json.loads(st_path.read_text())
    sig       = st.get('signal_dir', '')
    entry_lo  = float(st.get('entry_lo') or 0)
    entry_hi  = float(st.get('entry_hi') or 0)
    sl        = float(st.get('sl') or 0)
    tp1       = float(st.get('tp1') or 0)
    atr_1h    = float(st.get('atr_1h') or 0)
    score     = float(st.get('score_final') or 0)
    align     = st.get('align_count')
    fvg_m     = float(st.get('fvg_magnet') or 0)
    regime    = st.get('regime', 'CHOP_MID')

    # ── 检查1: 数据新鲜度 ──
    st_age = (time.time() - st_path.stat().st_mtime) / 60
    if st_age > 90:
        issues.append(f'state数据过期{st_age:.0f}min(>90min，需主链刷新)')

    # ── 检查2: SL铁律 ──
    if sig and entry_hi and sl and atr_1h:
        min_sl_dist = max(1.5 * atr_1h, entry_hi * 0.02)
        if sig == 'SHORT':
            sl_dist = sl - entry_hi
            if sl_dist < min_sl_dist:
                issues.append(f'SL铁律违反 {sym} SHORT: sl_dist={sl_dist:.0f} < min={min_sl_dist:.0f}(1.5×ATR={atr_1h:.0f})')
        elif sig == 'LONG':
            sl_dist = entry_lo - sl if entry_lo > 0 else entry_hi - sl
            if sl_dist < min_sl_dist:
                issues.append(f'SL铁律违反 {sym} LONG: sl_dist={sl_dist:.0f} < min={min_sl_dist:.0f}')

    # ── 检查3: RR合理性 ──
    if entry_hi and sl and tp1 and sig:
        if sig == 'SHORT':
            tp_d = entry_hi - tp1
            sl_d = sl - entry_hi
        else:
            ref = entry_lo if entry_lo > 0 else entry_hi
            tp_d = tp1 - ref
            sl_d = ref - sl
        rr = tp_d / sl_d if sl_d > 0 else 0
        if rr < 0:
            issues.append(f'RR={rr:.2f}负值: TP/SL方向矛盾')
        elif rr < 0.3:
            warnings.append(f'RR={rr:.2f}极低(<0.3)，风险回报严重失衡')

    # ── 检查4: EV符号 ──
    try:
        wr_path = DATA / 'wr_matrix.json'
        if wr_path.exists() and sig:
            wr_key = f'{regime}:{sig}'
            matrix = json.loads(wr_path.read_text()).get('matrix', {})
            entry_m = matrix.get(wr_key, {})
            n_valid = int(entry_m.get('n_valid', 0) or 0)
            wr = float(entry_m.get('wr', 0.45) or 0.45) if n_valid >= 20 else 0.45
            if sl and tp1 and entry_hi and sl_d > 0:
                ev = wr * rr - (1 - wr)
                if ev < 0:
                    warnings.append(f'EV={ev:+.3f}负值 (WR={wr:.1%} n_valid={n_valid} RR={rr:.2f})')
                else:
                    pass  # EV正，无需告警
    except Exception as ex:
        warnings.append(f'EV计算异常: {ex}')

    # ── 检查5: FVG磁铁方向一致性 ──
    fvg_consensus = st.get('fvg_consensus', 'NONE')
    if fvg_m > 0 and sig:
        if fvg_consensus == 'BULL' and sig == 'SHORT':
            warnings.append(f'FVG共识BULL但信号SHORT，方向潜在矛盾（磁铁@{fvg_m:.0f}）')
        elif fvg_consensus == 'BEAR' and sig == 'LONG':
            warnings.append(f'FVG共识BEAR但信号LONG，方向潜在矛盾（磁铁@{fvg_m:.0f}）')

    # ── 检查6: align_count ──
    if align is None:
        warnings.append('align_count=None（D4共振数据未写入state，下次主链自愈）')
    elif int(align) > 7:
        issues.append(f'align_count={align}>7，溢出未修复')

    # ── 检查7: score门控 ──
    if score < 100:
        warnings.append(f'score={score}<100(MIN_SCORE)，Gate低分信号')

    return {
        'sym':      sym,
        'ok':       len(issues) == 0,
        'signal':   sig,
        'score':    score,
        'align':    align,
        'ev_ok':    'EV负' not in str(warnings),
        'issues':   issues,
        'warnings': warnings,
        'ts':       time.time(),
    }


def run():
    print('[vip_validator] === 自主VIP策略核查 启动 ===')
    results = {}
    p0_count = 0
    p1_count = 0

    for sym in ['BTC', 'ETH']:
        r = validate(sym)
        results[sym] = r
        status = '✅' if r['ok'] else '❌'
        print(f'  {status} {sym}: signal={r["signal"]} score={r["score"]} align={r["align"]}')
        for issue in r['issues']:
            print(f'    ❌ P0: {issue}')
            p0_count += 1
        for warn in r['warnings']:
            print(f'    ⚠️  P1: {warn}')
            p1_count += 1

    # 写验证结果到data/
    out = DATA / 'vip_validation_latest.json'
    out.write_text(json.dumps(
        {'ts': time.time(), 'p0': p0_count, 'p1': p1_count, 'results': results},
        ensure_ascii=False, indent=2
    ))

    print(f'[vip_validator] 完成: P0={p0_count} P1={p1_count}')
    if p0_count == 0:
        print('HEARTBEAT_OK')
    return p0_count == 0


if __name__ == '__main__':
    ok = run()
    sys.exit(0 if ok else 1)
