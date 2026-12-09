"""
brahma_renderer.py — 唯一VIP卡片渲染出口
梵天100 阶段1 · 2026-12-09

render_vip(d: dict) -> str
EV守卫在第1行，单一出口，无分支绕过。
"""

import sys


def render_vip(d: dict) -> str:
    """
    唯一VIP卡片渲染出口。EV守卫在第1行，负EV直接返回🟡等待。

    Args:
        d: 来自 load_databus() 的38字段标准dict
    Returns:
        宪法格式VIP卡片字符串
    """
    sym = d['sym']
    p = d['price']
    ev = float(d.get('ev_pct', 0) or 0)
    entry_hi = float(d.get('entry_hi', 0) or 0)
    ev_val = float(d.get('ev_val', 0) or 0)
    signal_dir = d.get('signal_dir', 'WAIT') or 'WAIT'

    # EV=0时反算（state中ev_pct为0但ev_val有值）
    if ev == 0.0 and ev_val != 0 and entry_hi > 0:
        ev = ev_val / entry_hi * 100

    # ══════════════════════════════════════════════
    # ══ 唯一EV守卫，第1行，无分支无绕过 ══════════
    # ══════════════════════════════════════════════
    if ev < 0 or signal_dir in ('WAIT', 'NONE', 'NEUTRAL', ''):
        return (
            f'🌿 姓赵不宣 | {sym} 今日布局\n'
            f'——— {sym} ${p:,.1f} ———\n'
            f'🟡 暂无布局｜EV={ev:.3f}%，等EV转正\n\n'
            f'🌿 姓赵不宣 | 不是建议'
        )

    # 有效信号渲染
    e_lo = float(d.get('entry_lo', 0) or 0)
    e_hi = entry_hi
    sl = float(d.get('sl', 0) or 0)
    tp1 = float(d.get('tp1', 0) or 0)
    tp2 = float(d.get('tp2', 0) or 0)
    tp3 = float(d.get('tp3', 0) or 0)
    rr = float(d.get('rr', 0) or 0)
    atr_1h = float(d.get('atr_1h', 0) or 0)

    is_short = signal_dir == 'SHORT'
    icon = '🔴' if is_short else '🟢'
    dir_cn = '空单' if is_short else '多单'
    trigger = '价格进入区间 + 1H收阴确认' if is_short else '价格进入区间 + 1H收阳确认'

    # 目标价格行
    # [Fix-ShortTP 2026-12-09 苏摩111] 空单TP必须在entry下方，多单TP必须在entry上方
    # 根因：state.tp1由多单逻辑计算，signal切SHORT时tp1可能仍为上方目标
    if is_short:
        # 空单：tp必须 < entry_lo（入场区下沿）
        if tp1 > 0 and tp1 >= e_lo:  # tp1在入场价上方或相等=错误
            # 用swing_low / liq_pool作为空单目标
            liq_pool = float(d.get('liq_pool', 0) or 0)
            swing_low = float(d.get('swing_low', 0) or 0)
            atr4h = float(d.get('atr_4h', atr_1h * 2) or atr_1h * 2)
            if liq_pool > 0 and liq_pool < e_lo:
                tp1 = liq_pool
            elif swing_low > 0 and swing_low < e_lo:
                tp1 = swing_low
            else:
                tp1 = round(e_lo - atr4h * 2, 1)  # 兜底：entry-2×ATR4H
            tp2 = round(tp1 * 0.992, 1)
            tp3 = round(tp1 * 0.985, 1)
    else:
        # 多单：tp必须 > entry_hi（入场区上沿）
        if tp1 > 0 and tp1 <= e_hi:
            atr4h = float(d.get('atr_4h', atr_1h * 2) or atr_1h * 2)
            liq_wall = float(d.get('liq_wall', 0) or 0)
            if liq_wall > e_hi:
                tp1 = liq_wall
            else:
                tp1 = round(e_hi + atr4h * 2, 1)
            tp2 = round(tp1 * 1.008, 1)
            tp3 = round(tp1 * 1.015, 1)

    tp_parts = [f'${tp1:,.1f}']
    if tp2 > 0:
        tp_parts.append(f'${tp2:,.1f}')
    if tp3 > 0:
        tp_parts.append(f'${tp3:,.1f}')
    tp_str = '→'.join(tp_parts)

    # ATR验证行（可选）
    atr_note = ''
    if atr_1h > 0 and sl > 0 and e_hi > 0:
        sl_dist = abs(e_hi - sl)
        sl_atr_ratio = sl_dist / atr_1h if atr_1h > 0 else 0
        if sl_atr_ratio < 1.5:
            atr_note = f'\n⚠️ SL距离 {sl_dist:.1f} < 1.5×ATR({atr_1h:.1f}={atr_1h*1.5:.1f})，注意结构有效性'

    return (
        f'🌿 姓赵不宣 | {sym} 今日布局\n'
        f'——— {sym} ${p:,.1f} ———\n'
        f'{icon} {dir_cn}｜挂单区 ${e_lo:,.1f}~${e_hi:,.1f}\n'
        f'触发条件: {trigger}\n'
        f'止损 ${sl:,.1f}｜目标 {tp_str}\n'
        f'⚠️ RR={rr:.1f}｜EV={ev:+.3f}%{atr_note}\n\n'
        f'🌿 姓赵不宣 | 不是建议'
    )


def _sim(sym: str) -> dict:
    """
    --sim 模式：从实际state文件读取数据用于测试。
    若文件不存在则用模拟数据。
    """
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent))
        from brahma_data_bus import load_databus
        return load_databus(sym)
    except Exception as e:
        print(f'[sim] load_databus失败({e})，使用模拟数据')

    # 兜底模拟数据
    if sym == 'BTC':
        return {
            'sym': 'BTC', 'price': 97000.0,
            'signal_dir': 'WAIT', 'ev_pct': -0.5, 'ev_val': -485.0,
            'entry_lo': 96500.0, 'entry_hi': 97000.0,
            'sl': 95000.0, 'tp1': 99500.0, 'tp2': 101000.0, 'tp3': 0.0,
            'rr': 1.67, 'atr_1h': 800.0, 'regime': 'TREND_UP',
            'score_final': 42.0,
        }
    else:  # ETH
        return {
            'sym': 'ETH', 'price': 3600.0,
            'signal_dir': 'SHORT', 'ev_pct': 1.2, 'ev_val': 43.2,
            'entry_lo': 3580.0, 'entry_hi': 3600.0,
            'sl': 3680.0, 'tp1': 3450.0, 'tp2': 3380.0, 'tp3': 0.0,
            'rr': 1.88, 'atr_1h': 50.0, 'regime': 'TREND_DOWN',
            'score_final': 51.0,
        }


if __name__ == '__main__':
    """
    命令行测试模式：
      python3 brahma_renderer.py --sim BTC
      python3 brahma_renderer.py --sim ETH
      python3 brahma_renderer.py --sim BTC ETH
    """
    args = sys.argv[1:]

    # 解析 --sim 参数
    syms = []
    if '--sim' in args:
        idx = args.index('--sim')
        # 收集 --sim 后的所有非标志参数
        for a in args[idx + 1:]:
            if not a.startswith('--'):
                syms.append(a.upper())

    if not syms:
        syms = ['BTC', 'ETH']

    for sym in syms:
        print(f'\n=== {sym} 渲染测试 ===')
        d = _sim(sym)
        result = render_vip(d)
        print(result)

        # 验证
        ev = float(d.get('ev_pct', 0) or 0)
        sig = d.get('signal_dir', 'WAIT')
        if ev < 0 or sig in ('WAIT', 'NONE', 'NEUTRAL', ''):
            assert '🟡' in result, f'{sym} EV负/WAIT但未显示🟡'
            print(f'✅ {sym} EV守卫正确（EV={ev:.3f}%，dir={sig}）')
        elif sig == 'SHORT':
            assert '🔴' in result, f'{sym} SHORT但未显示🔴'
            print(f'✅ {sym} 空单渲染正确（EV={ev:.3f}%）')
        elif sig == 'LONG':
            assert '🟢' in result, f'{sym} LONG但未显示🟢'
            print(f'✅ {sym} 多单渲染正确（EV={ev:.3f}%）')
