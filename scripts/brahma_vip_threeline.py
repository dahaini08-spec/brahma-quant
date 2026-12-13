"""
brahma_vip_threeline.py — 三段VIP策略（短线/中线/长线）
[梵天300 顶层全局系统化 2026-12-10 苏摩111]

设计目标:
  消除「五问❸偏多 vs VIP偏空」表面矛盾
  本质: 两者时间维度不同，系统没有标注
  修复: 明确分三段输出，各有方向+SL+TP+RR

模型分工:
  短线(1~8H) = 跟Bai模型B: RSI超卖/清算猎杀/Taker
  中线(1~5D) = 主力模型A:  Hurst/EV/Step11/WR矩阵
  长线(1~4W) = 价值战略:   RSI1D/1W底部/Fib78.6%

接入: brahma_renderer.render_vip() 调用此模块
输出: 三段卡片字符串 + 写入SSOT

<300行 · 新建独立文件 · 主链禁止修改
"""
import json, time, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))


# ─── 短线策略（跟Bai模型B）─────────────────────
def _short_line(sym: str, state: dict, px: float) -> dict:
    """
    1~8H短线：RSI_1H超卖/超买 + 清算猎杀路径
    五问❸逻辑：主力最省力=先扫清算墙再反转
    """
    rsi1h   = float(state.get('rsi_1h', 50) or 50)
    atr1h   = float(state.get('atr_1h', 0) or px * 0.006)
    liq_w   = float(state.get('liq_wall', 0) or 0)
    liq_p   = float(state.get('liq_pool', 0) or 0)
    cvd1h   = float(state.get('cvd_1h', 0) or 0)
    taker   = float(state.get('taker_1h', 1.0) or 1.0)
    fmt     = 0 if sym == 'BTC' else 2

    # 信号判断
    if rsi1h < 30 and cvd1h > 0 and taker > 1.0:
        # 超卖反弹信号
        direction = 'LONG'
        entry_lo  = round(px - atr1h * 0.3, fmt)
        entry_hi  = round(px + atr1h * 0.3, fmt)
        sl        = round(liq_p - atr1h if liq_p > 0 else px - atr1h * 2, fmt)
        tp1       = round(liq_w, fmt) if liq_w > px * 1.01 else round(px + atr1h * 2, fmt)
        tp2       = round(tp1 * 1.01, fmt)
        rr        = round((tp1 - px) / (px - sl), 2) if px > sl else 0
        trigger   = f'RSI1H={rsi1h:.0f}超卖+Taker={taker:.2f}买方+CVD正'
        note      = f'目标清算墙${liq_w:,.{fmt}f}扫止损'
    elif rsi1h > 70 and cvd1h < 0:
        # 超买回落信号
        direction = 'SHORT'
        entry_lo  = round(px - atr1h * 0.3, fmt)
        entry_hi  = round(px + atr1h * 0.3, fmt)
        sl        = round(liq_w + atr1h if liq_w > 0 else px + atr1h * 2, fmt)
        tp1       = round(liq_p, fmt) if liq_p > 0 and liq_p < px * 0.99 else round(px - atr1h * 2, fmt)
        tp2       = round(tp1 * 0.99, fmt)
        rr        = round((px - tp1) / (sl - px), 2) if sl > px else 0
        trigger   = f'RSI1H={rsi1h:.0f}超买+CVD卖方'
        note      = f'目标清算池${liq_p:,.{fmt}f}'
    else:
        return {'active': False, 'reason': f'RSI1H={rsi1h:.0f}中性区间，短线等待'}

    return {
        'active':    True,
        'direction': direction,
        'entry_lo':  entry_lo,
        'entry_hi':  entry_hi,
        'sl':        sl,
        'tp1':       tp1,
        'tp2':       tp2,
        'rr':        rr,
        'trigger':   trigger,
        'note':      note,
        'rsi1h':     rsi1h,
    }


# ─── 中线策略（主力模型A）─────────────────────
def _mid_line(sym: str, state: dict, px: float) -> dict:
    """
    1~5D中线：Hurst/WR/EV/Step11驱动
    等位置成熟挂单，不追当前价
    """
    hurst    = float(state.get('hurst', 0.5) or 0.5)
    ev_pct   = float(state.get('ev_pct', 0) or 0)
    signal   = state.get('signal_dir', 'WAIT') or 'WAIT'
    e_lo     = float(state.get('entry_lo', 0) or 0)
    e_hi     = float(state.get('entry_hi', 0) or 0)
    sl       = float(state.get('sl', 0) or 0)
    tp1      = float(state.get('tp1', 0) or 0)
    rr       = float(state.get('rr', 0) or 0)
    regime   = state.get('regime', 'CHOP_MID')
    atr1h    = float(state.get('atr_1h', 0) or px * 0.006)
    fmt      = 0 if sym == 'BTC' else 2

    # EV守卫（中线核心）
    if ev_pct <= 0 or signal == 'WAIT' or e_lo == 0:
        return {'active': False, 'reason': f'EV={ev_pct:+.3f}%≤0或无信号，中线等待'}

    # 距挂单区距离
    if signal == 'LONG':
        dist_pct = (e_lo - px) / px * 100
    else:
        dist_pct = (e_hi - px) / px * 100

    return {
        'active':    True,
        'direction': signal,
        'entry_lo':  e_lo,
        'entry_hi':  e_hi,
        'sl':        sl,
        'tp1':       tp1,
        'rr':        rr,
        'ev_pct':    ev_pct,
        'hurst':     hurst,
        'regime':    regime,
        'dist_pct':  round(dist_pct, 1),
        'note':      f'Hurst={hurst:.3f} EV={ev_pct:+.3f}% 等触发不追',
    }


# ─── 长线策略（价值战略）─────────────────────
def _long_line(sym: str, state: dict, px: float) -> dict:
    """
    1~4W长线：RSI1D/1W超卖 + Fib底部区
    历史底部战略布多，分批建仓
    """
    rsi1d  = float(state.get('rsi_1d', 50) or 50)
    swing_l= float(state.get('swing_low', px * 0.9) or px * 0.9)
    atr4h  = float(state.get('atr_4h', 0) or px * 0.012)
    fmt    = 0 if sym == 'BTC' else 2

    # 长线基准价位（Fib78.6%近似）
    # 用swing_low作为参考底部区域
    fib786 = round(px * 0.86, fmt)   # 近似Fib78.6%回撤（vs近期高点）
    fib618 = round(px * 0.90, fmt)   # 近似Fib61.8%

    if rsi1d < 35:
        # 超卖区 → 长线价值区
        entry_zone_lo = round(swing_l * 0.99, fmt)
        entry_zone_hi = round(swing_l * 1.02, fmt)
        sl            = round(swing_l * 0.93, fmt)   # 低点-7%
        # TP目标：1D EMA近似（state若有则读）
        ema20_1d = float(state.get('ema20_1d', px * 1.12) or px * 1.12)
        tp1       = round(ema20_1d, fmt)
        rr        = round((tp1 - entry_zone_lo) / (entry_zone_lo - sl), 2) if entry_zone_lo > sl else 0

        return {
            'active':     True,
            'direction':  'LONG',
            'entry_lo':   entry_zone_lo,
            'entry_hi':   entry_zone_hi,
            'sl':         sl,
            'tp1':        tp1,
            'rr':         rr,
            'rsi1d':      rsi1d,
            'note':       f'RSI1D={rsi1d:.0f}超卖区，分批建仓，SL底部-7%',
        }
    else:
        return {'active': False, 'reason': f'RSI1D={rsi1d:.0f}>35，长线等超卖信号'}


# ─── 主入口：生成三段卡片 ─────────────────────
def render_threeline(sym: str, state: dict, px: float) -> str:
    """生成三段VIP卡片字符串"""
    fmt   = 0 if sym == 'BTC' else 2
    lines = []

    s = _short_line(sym, state, px)
    m = _mid_line(sym, state, px)
    l = _long_line(sym, state, px)

    lines.append(f'{"─"*44}')
    lines.append(f'🕐 短线(1~8H) · 跟Bai模型B')
    if s.get('active'):
        d  = s['direction']
        em = '🟢' if d == 'LONG' else '🔴'
        lines.append(f'{em} {d}｜入场 ${s["entry_lo"]:,.{fmt}f}~${s["entry_hi"]:,.{fmt}f}')
        lines.append(f'   触发: {s["trigger"]}')
        lines.append(f'   SL ${s["sl"]:,.{fmt}f}｜TP ${s["tp1"]:,.{fmt}f}｜RR={s["rr"]}')
        lines.append(f'   {s["note"]}')
    else:
        lines.append(f'⚪ 暂无信号 · {s.get("reason","")}')

    lines.append(f'{"─"*44}')
    lines.append(f'📅 中线(1~5D) · 主力模型A')
    if m.get('active'):
        d  = m['direction']
        em = '🟢' if d == 'LONG' else '🔴'
        dist = m.get('dist_pct', 0)
        dist_str = f'+{dist:.1f}%' if dist > 0 else f'{dist:.1f}%'
        lines.append(f'{em} {d}｜挂单区 ${m["entry_lo"]:,.{fmt}f}~${m["entry_hi"]:,.{fmt}f}（距当前{dist_str}）')
        lines.append(f'   SL ${m["sl"]:,.{fmt}f}｜TP ${m["tp1"]:,.{fmt}f}｜RR={m["rr"]}')
        lines.append(f'   {m["note"]}')
    else:
        lines.append(f'⚪ 暂无信号 · {m.get("reason","")}')

    lines.append(f'{"─"*44}')
    lines.append(f'📆 长线(1~4W) · 价值战略')
    if l.get('active'):
        lines.append(f'🟢 LONG｜底部区 ${l["entry_lo"]:,.{fmt}f}~${l["entry_hi"]:,.{fmt}f}')
        lines.append(f'   SL ${l["sl"]:,.{fmt}f}｜TP ${l["tp1"]:,.{fmt}f}｜RR={l["rr"]}')
        lines.append(f'   {l["note"]}')
    else:
        lines.append(f'⚪ 暂无信号 · {l.get("reason","")}')

    lines.append(f'{"─"*44}')
    return '\n'.join(lines)


def run_all() -> dict:
    """计算BTC+ETH三段策略并写入SSOT"""
    from brahma_vip_ssot import read_ssot, write_ssot
    results = {}
    for sym in ['BTC', 'ETH']:
        try:
            sp  = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
            st  = json.loads(sp.read_text()) if sp.exists() else {}
            px  = float(st.get('price', 0) or 0)
            if not px:
                import urllib.request
                px = float(json.loads(urllib.request.urlopen(
                    f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT',
                    timeout=5).read())['price'])
            # [Fix-ThreelineSSAOT 2026-12-13 苏摩111]
            # state.ev_pct = A层宽区间EV 可能为负
            # SSOT.ev_pct  = B层锁定精确入场区间EV = 正确值
            # 优先用SSOT的B层锁定值覆盖state
            ssot = read_ssot(sym)
            if ssot and ssot.get('lock_src'):  # B层锁定激活时
                for override_key in ['ev_pct','ev_val','entry_lo','entry_hi',
                                     'sl','tp1','tp2','tp3','rr','signal_dir']:
                    if ssot.get(override_key) not in [None,'',0]:
                        st[override_key] = ssot[override_key]
            card = render_threeline(sym, st, px)
            # 写回SSOT的vip_threeline字段
            ssot = read_ssot(sym)
            ssot['vip_threeline'] = card
            ssot['threeline_ts']  = time.time()
            write_ssot(sym, ssot, source='threeline')
            results[sym] = card
            print(f'[threeline] {sym} ✅')
            print(card)
            print()
        except Exception as e:
            print(f'[threeline] {sym} err: {e}')
    return results


if __name__ == '__main__':
    run_all()
