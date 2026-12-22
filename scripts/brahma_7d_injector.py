#!/usr/bin/env python3
"""
brahma_7d_injector.py — 7日数据注入SSOT
[封印 2026-12-22 苏摩111]

职责:
  · 7日OI趋势(日级别)
  · 7日FR累计/均值
  · 7日LSR三层趋势(散户/大户账户/大户持仓)
  · 清算地图三级展开(liq_wall_1/2/3 / liq_pool_1/2/3)
  · 大单流量24H(large_buy_24h/large_sell_24h)
  · 多周期VWAP(vwap_4h)

cron: 每4H运行一次 (与Hurst同步)
写入SSOT: source='7d_injector'
"""
import json, urllib.request, time, sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
from brahma_vip_ssot import write_ssot

def _fapi(path, **p):
    url = 'https://fapi.binance.com' + path
    if p: url += '?' + '&'.join(f'{k}={v}' for k,v in p.items())
    return json.loads(urllib.request.urlopen(url, timeout=10).read())

def inject_7d(sym: str):
    s = sym.upper()
    out = {}

    # ━━━ 1. 7日OI变化 ━━━
    try:
        oi_7d = _fapi('/futures/data/openInterestHist', symbol=f'{s}USDT', period='1d', limit=7)
        if len(oi_7d) >= 2:
            oi_start = float(oi_7d[0]['sumOpenInterestValue']) / 1e9
            oi_end   = float(oi_7d[-1]['sumOpenInterestValue']) / 1e9
            oi_hi    = max(float(x['sumOpenInterestValue']) for x in oi_7d) / 1e9
            oi_lo    = min(float(x['sumOpenInterestValue']) for x in oi_7d) / 1e9
            out['oi_7d_start']  = round(oi_start, 3)
            out['oi_7d_end']    = round(oi_end, 3)
            out['oi_7d_chg_pct']= round((oi_end - oi_start) / oi_start * 100, 2)
            out['oi_7d_hi']     = round(oi_hi, 3)
            out['oi_7d_lo']     = round(oi_lo, 3)
            out['oi_7d_trend']  = 'BUILDING' if oi_end > oi_start * 1.03 else 'UNWIND' if oi_end < oi_start * 0.97 else 'FLAT'
    except Exception as e:
        print(f'[7d] OI error: {e}')

    # ━━━ 2. 7日FR累计 ━━━
    try:
        fr_hist = _fapi('/fapi/v1/fundingRate', symbol=f'{s}USDT', limit=21)  # 7天×3次
        fr_vals = [float(x['fundingRate']) * 100 for x in fr_hist]
        out['fr_7d_cum']    = round(sum(fr_vals), 4)
        out['fr_7d_avg']    = round(sum(fr_vals) / len(fr_vals), 5) if fr_vals else 0
        out['fr_7d_trend']  = 'LONG_PAYS' if sum(fr_vals) > 0.05 else 'SHORT_PAYS' if sum(fr_vals) < -0.05 else 'NEUTRAL'
    except Exception as e:
        print(f'[7d] FR error: {e}')

    # ━━━ 3. 7日LSR三层 ━━━
    try:
        # 散户
        lsr_ret = _fapi('/futures/data/globalLongShortAccountRatio', symbol=f'{s}USDT', period='1d', limit=7)
        ret_vals = [float(x['longAccount']) * 100 for x in lsr_ret]
        out['lsr_retail_7d_start'] = round(ret_vals[0], 1)
        out['lsr_retail_7d_end']   = round(ret_vals[-1], 1)
        out['lsr_retail_7d_trend'] = 'RISING' if ret_vals[-1] > ret_vals[0] + 2 else 'FALLING' if ret_vals[-1] < ret_vals[0] - 2 else 'FLAT'
    except Exception as e:
        print(f'[7d] LSR retail error: {e}')

    try:
        # 大户账户
        lsr_top = _fapi('/futures/data/topLongShortAccountRatio', symbol=f'{s}USDT', period='1d', limit=7)
        top_vals = [float(x['longAccount']) * 100 for x in lsr_top]
        out['lsr_top_acct_7d_start'] = round(top_vals[0], 1)
        out['lsr_top_acct_7d_end']   = round(top_vals[-1], 1)
        out['lsr_top_acct_7d_trend'] = 'RISING' if top_vals[-1] > top_vals[0] + 2 else 'FALLING' if top_vals[-1] < top_vals[0] - 2 else 'FLAT'
    except Exception as e:
        print(f'[7d] LSR top acct error: {e}')

    try:
        # 大户持仓
        lsr_pos = _fapi('/futures/data/topLongShortPositionRatio', symbol=f'{s}USDT', period='1d', limit=7)
        pos_vals = [float(x['longAccount']) * 100 for x in lsr_pos]
        out['lsr_top_pos_7d_start'] = round(pos_vals[0], 1)
        out['lsr_top_pos_7d_end']   = round(pos_vals[-1], 1)
        out['lsr_top_pos_7d_trend'] = 'RISING' if pos_vals[-1] > pos_vals[0] + 1 else 'FALLING' if pos_vals[-1] < pos_vals[0] - 1 else 'FLAT'
    except Exception as e:
        print(f'[7d] LSR top pos error: {e}')

    # ━━━ 4. 实时L2订单簿 OBI + 大单墙 ━━━
    try:
        ob = _fapi('/fapi/v1/depth', symbol=f'{s}USDT', limit=20)
        bids = [(float(b[0]), float(b[1])) for b in ob['bids']]
        asks = [(float(a[0]), float(a[1])) for a in ob['asks']]
        total_bid = sum(q for _,q in bids)
        total_ask = sum(q for _,q in asks)
        obi = (total_bid - total_ask) / (total_bid + total_ask) * 100 if (total_bid + total_ask) > 0 else 0
        max_bid = max(bids, key=lambda x: x[1])
        max_ask = max(asks, key=lambda x: x[1])
        out['l2_obi_live']        = round(obi, 2)
        out['l2_bid_wall_px']     = max_bid[0]
        out['l2_bid_wall_qty']    = round(max_bid[1], 2)
        out['l2_ask_wall_px']     = max_ask[0]
        out['l2_ask_wall_qty']    = round(max_ask[1], 2)
        out['l2_bid_total']       = round(total_bid, 2)
        out['l2_ask_total']       = round(total_ask, 2)
        # 1%区间内
        px_now = float(_fapi('/fapi/v1/ticker/price', symbol=f'{s}USDT')['price'])
        near_bids = sum(q for p,q in bids if p >= px_now * 0.99)
        near_asks = sum(q for p,q in asks if p <= px_now * 1.01)
        out['l2_near_bid_1pct']   = round(near_bids, 2)
        out['l2_near_ask_1pct']   = round(near_asks, 2)
        out['l2_near_bias']       = 'BUY_DOM' if near_bids > near_asks * 1.2 else 'SELL_DOM' if near_asks > near_bids * 1.2 else 'BALANCED'
    except Exception as e:
        print(f'[7d] L2 error: {e}')

    # ━━━ 5. 近期大单Taker流量 ━━━
    try:
        agg = _fapi('/fapi/v1/aggTrades', symbol=f'{s}USDT', limit=200)
        buy_vol  = sum(float(t['q']) for t in agg if not t['m'])
        sell_vol = sum(float(t['q']) for t in agg if t['m'])
        big_buy  = sum(float(t['q']) for t in agg if not t['m'] and float(t['q']) > 1)
        big_sell = sum(float(t['q']) for t in agg if t['m']  and float(t['q']) > 1)
        out['taker_live_buy']    = round(buy_vol, 3)
        out['taker_live_sell']   = round(sell_vol, 3)
        out['taker_live_ratio']  = round(buy_vol / sell_vol, 3) if sell_vol > 0 else 1.0
        out['large_trade_buy']   = round(big_buy, 2)
        out['large_trade_sell']  = round(big_sell, 2)
        out['large_trade_bias']  = 'BUY_DOM' if big_buy > big_sell * 1.3 else 'SELL_DOM' if big_sell > big_buy * 1.3 else 'NEUTRAL'
    except Exception as e:
        print(f'[7d] Taker error: {e}')

    out['ts_7d'] = time.time()
    return out

if __name__ == '__main__':
    for sym in ['BTC', 'ETH']:
        print(f'[7d_injector] {sym}...')
        try:
            data = inject_7d(sym)
            write_ssot(sym, data, source='7d_injector')
            print(f'  写入 {len(data)} 字段: {list(data.keys())[:6]}...')
        except Exception as e:
            import traceback; traceback.print_exc()
