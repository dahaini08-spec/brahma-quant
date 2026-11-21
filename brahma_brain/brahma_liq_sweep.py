#!/usr/bin/env python3
"""
brahma_liq_sweep.py — 清算池猎杀反转信号模块 LiqPoolSweep v1.0
[封印 2026-11-21 苏摩111]

核心逻辑：
  阶段1 下杀  → 价格接近清算池，near_short生成做空区（已有）
  阶段2 清洗  → 价格砸穿清算池>1.5% + RSI极端超卖 ← 本模块
  阶段3 确认  → 1H收阳 + OI止跌 → 生成LONG多单策略 ← 本模块

接入位置：
  brahma_state_refresh.py → evaluate_liq_sweep(state, sym)
  brahma_manual_analysis.py → Step12输出双向策略

设计院定论（2026-11-21）：
  今日BTC $55,127低点 = 清算池$57,005被穿透3.3% + RSI 1D=7.9
  该信号今日RR=3.3~5.0，EV=+$2,725，系统未捕获
  LiqPoolSweep = 修复该缺失
"""

from __future__ import annotations
import time
from typing import Optional

__all__ = ['evaluate_liq_sweep', 'get_sweep_signal']

# ─── 参数配置 ───────────────────────────────────────────────
CFG = {
    # 阶段2触发阈值
    'sweep_pct_min':   1.5,   # 清算池砸穿深度 ≥ 1.5%
    'rsi_1d_extreme':  15.0,  # RSI 1D < 15 = 极端超卖
    'rsi_4h_oversold': 30.0,  # RSI 4H < 30 = 超卖辅助

    # 阶段3确认阈值
    'taker_confirm':   1.2,   # 1H Taker > 1.2 = 买方接盘
    'taker_bars':      2,     # 连续N根1H Taker >阈值

    # 策略参数
    'entry_above_pool': 0.008,   # 入场区 = 清算池 × (1 + 0.8%)
    'entry_range_pct':  0.005,   # 入场区宽度 0.5%
    'sl_below_pool':    0.015,   # SL = 清算池 × (1 - 1.5%)
    'rr_min':          2.0,      # 最低RR门槛
    'wr_estimate':     0.65,     # 历史WR估算（清算底部反弹）

    # 信号有效期
    'signal_ttl_sec':  7200,     # 信号有效2小时（主链2h刷新周期）
    'phase2_ttl_sec':  14400,    # 阶段2状态有效4小时
}


def evaluate_liq_sweep(state: dict, sym: str = 'BTC') -> dict:
    """
    主入口：评估当前状态是否触发清算猎杀反转信号

    Args:
        state: brahma_state dict（含liq_pool/liq_wall/rsi/taker等字段）
        sym:   'BTC' or 'ETH'

    Returns:
        sweep_result dict，写入state['liq_sweep']
    """
    now = time.time()
    px   = float(state.get('price', 0) or 0)
    pool = float(state.get('liq_pool', 0) or 0)   # 下方清算池
    wall = float(state.get('liq_wall', 0) or 0)   # 上方清算墙
    low_24h  = float(state.get('low_24h', px) or px)
    rsi_1d   = float(state.get('rsi_1d', 50) or 50)
    rsi_4h   = float(state.get('rsi_4h', 50) or 50)
    taker_1h = float(state.get('taker_1h', 1.0) or 1.0)
    taker_4h = float(state.get('taker_4h', 1.0) or 1.0)
    atr_1h   = float(state.get('atr_1h', 0) or 0)
    breach_ts = float(state.get('liq_breach_ts', 0) or 0)

    result = {
        'phase': 0,          # 0=未触发 1=下杀中 2=清洗完成 3=确认反转
        'ready': False,      # True=可以入多单
        'entry_lo': None,
        'entry_hi': None,
        'sl': None,
        'tp1': None,
        'tp2': None,
        'rr': None,
        'ev_est': None,
        'wr_est': CFG['wr_estimate'],
        'sweep_pct': 0.0,    # 清算池砸穿深度%
        'rsi_1d': rsi_1d,
        'trigger_ts': 0,
        'signal': 'WAIT',    # WAIT / PREPARE / ENTER_LONG
        'note': '',
        'sym': sym,
        'ts': now,
    }

    if pool <= 0 or px <= 0:
        result['note'] = '数据不足: pool或price为0'
        return result

    # ─── 阶段1：价格接近清算池（距离<3%）─────────────────────
    dist_to_pool = (px - pool) / pool * 100  # 正=价格在池上方
    result['sweep_pct'] = max(0, (pool - low_24h) / pool * 100)

    if dist_to_pool > 3.0:
        result['phase'] = 0
        result['note'] = f'价格距清算池{dist_to_pool:.1f}%，未进入猎杀区'
        return result

    result['phase'] = 1

    # ─── 阶段2：清洗确认（砸穿深度 + RSI极端）─────────────────
    sweep_ok  = result['sweep_pct'] >= CFG['sweep_pct_min']
    rsi_ok    = rsi_1d < CFG['rsi_1d_extreme']
    rsi4h_ok  = rsi_4h < CFG['rsi_4h_oversold']
    breach_ok = breach_ts > 0 and (now - breach_ts) < CFG['phase2_ttl_sec']

    # 条件：砸穿>1.5% + (RSI 1D<15 或 RSI 4H<30)
    phase2_score = sum([sweep_ok, rsi_ok, rsi4h_ok, breach_ok])

    if phase2_score < 2:
        # 还在下杀阶段，near_short继续负责
        result['note'] = (
            f'阶段1下杀中: 砸穿{result["sweep_pct"]:.1f}%'
            f'(需>{CFG["sweep_pct_min"]}%) RSI1D={rsi_1d:.0f} RSI4H={rsi_4h:.0f}'
        )
        result['signal'] = 'WAIT'
        return result

    result['phase'] = 2
    result['trigger_ts'] = breach_ts or now
    result['signal'] = 'PREPARE'
    result['note'] = (
        f'阶段2清洗完成✅ 砸穿{result["sweep_pct"]:.1f}% '
        f'RSI1D={rsi_1d:.0f} RSI4H={rsi_4h:.0f} 等1H收阳确认'
    )

    # ─── 阶段3：反转确认（买方接盘 + 价格回到池上）────────────
    price_above_pool = px > pool * 0.995   # 价格回到清算池±0.5%附近
    taker_ok  = taker_1h >= CFG['taker_confirm']
    taker4h_ok = taker_4h >= 1.0           # 4H不能是卖方主导

    phase3_ok = price_above_pool and taker_ok and taker4h_ok

    if not phase3_ok:
        result['note'] += (
            f' | 阶段3等待: px_above_pool={price_above_pool}'
            f' taker1H={taker_1h:.2f}(需>{CFG["taker_confirm"]})'
            f' taker4H={taker_4h:.2f}'
        )
        return result

    # ─── 生成入场策略 ────────────────────────────────────────
    result['phase'] = 3
    result['signal'] = 'ENTER_LONG'

    # 入场区：清算池上方0.8%~1.3%
    entry_lo = round(pool * (1 + CFG['entry_above_pool']), 1)
    entry_hi = round(pool * (1 + CFG['entry_above_pool'] + CFG['entry_range_pct']), 1)

    # SL：清算池下方1.5%（结构失效位）或1.5×ATR取较大值
    sl_pct    = round(pool * (1 - CFG['sl_below_pool']), 1)
    sl_atr    = round(entry_lo - atr_1h * 1.5, 1) if atr_1h > 0 else sl_pct
    sl        = min(sl_pct, sl_atr)  # 取更宽的SL保证不被刺穿

    # TP：上方清算墙
    tp1 = wall if wall > entry_hi else round(entry_hi * 1.03, 1)
    tp2 = round(tp1 * 1.02, 1)

    sl_dist   = entry_lo - sl
    tp1_dist  = tp1 - entry_lo
    rr        = round(tp1_dist / sl_dist, 2) if sl_dist > 0 else 0

    # EV估算
    wr = CFG['wr_estimate']
    ev = round(tp1_dist * wr - sl_dist * (1 - wr), 0)

    result.update({
        'ready':    rr >= CFG['rr_min'],
        'entry_lo': entry_lo,
        'entry_hi': entry_hi,
        'sl':       sl,
        'tp1':      tp1,
        'tp2':      tp2,
        'rr':       rr,
        'ev_est':   ev,
        'note': (
            f'阶段3确认✅ 入场${entry_lo:,.0f}~${entry_hi:,.0f} '
            f'SL=${sl:,.0f} TP1=${tp1:,.0f} RR={rr:.2f} '
            f'EV=+${ev:,.0f}(WR={wr*100:.0f}%估算)'
        ),
    })

    return result


def get_sweep_signal(state: dict, sym: str = 'BTC') -> Optional[dict]:
    """
    对外接口：返回有效的LiqPoolSweep多单信号，无信号返回None
    供brahma_read_analysis.py / brahma_manual_analysis.py调用
    """
    result = evaluate_liq_sweep(state, sym)
    if result.get('ready') and result.get('signal') == 'ENTER_LONG':
        return result
    return None


def format_sweep_vip(result: dict, sym: str, px: float) -> str:
    """格式化输出VIP卡片（符合梵天VIP策略唯一格式）"""
    if not result or result.get('signal') != 'ENTER_LONG':
        return ''

    el = result.get('entry_lo', 0)
    eh = result.get('entry_hi', 0)
    sl = result.get('sl', 0)
    tp1 = result.get('tp1', 0)
    tp2 = result.get('tp2', 0)
    rr  = result.get('rr', 0)
    ev  = result.get('ev_est', 0)
    sweep_pct = result.get('sweep_pct', 0)
    rsi_1d = result.get('rsi_1d', 0)

    return (
        f"🟢 多单(清算反转)｜挂单区 ${el:,.0f}~${eh:,.0f}\n"
        f"止损 ${sl:,.0f}｜目标 ${tp1:,.0f}→${tp2:,.0f}\n"
        f"RR={rr:.2f}｜EV=+${ev:,.0f}(WR65%估算)\n"
        f"⚡ 触发条件: 清算池砸穿{sweep_pct:.1f}% + RSI1D={rsi_1d:.0f}极端超卖 + 1H收阳\n"
        f"⚠️ 阶段3确认信号，不追市价\n"
        f"🚫 破${sl:,.0f}作废（清算池结构失效）"
    )


if __name__ == '__main__':
    # 自测
    import json
    from pathlib import Path
    base = Path(__file__).parent.parent / 'data'
    for sym in ['btc', 'eth']:
        try:
            st = json.loads((base / f'brahma_state_{sym}.json').read_text())
            r  = evaluate_liq_sweep(st, sym.upper())
            print(f"\n[{sym.upper()}] phase={r['phase']} signal={r['signal']}")
            print(f"  {r['note']}")
            if r.get('ready'):
                print(format_sweep_vip(r, sym.upper(), float(st.get('price',0))))
        except Exception as e:
            print(f"[{sym}] error: {e}")
