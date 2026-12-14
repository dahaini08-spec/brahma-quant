"""
brahma_core_data.py — 核心38字段实时注入
[梵天200-Phase1 2026-12-10 苏摩111]

职责: 实时拉取GEX/CVD/OI/LSR/Taker/FR写入core_data文件
接入: brahma-event-trigger cron 调用
输出: data/brahma_core_btc.json / data/brahma_core_eth.json

设计原则:
  - 新建独立文件，主链禁止修改
  - <300行
  - 严格使用fapi.binance.com（合约专属）
"""
import json, time, sys
import urllib.request
from pathlib import Path

BASE    = Path(__file__).parent.parent
FAPI    = 'https://fapi.binance.com'
SYMBOLS = ['BTC', 'ETH']


def _fetch(url: str, default=None):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except Exception as e:
        print(f'[core_data] fetch_err {url[-60:]}: {e}')
        return default if default is not None else {}


def fetch_core(sym: str) -> dict:
    """拉取单个标的所有核心字段"""
    fsym = f'{sym.upper()}USDT'

    # 1. 实时价格
    ticker = _fetch(f'{FAPI}/fapi/v1/ticker/24hr?symbol={fsym}', {})
    px     = float(ticker.get('lastPrice', 0))
    h24    = float(ticker.get('highPrice', 0))
    l24    = float(ticker.get('lowPrice', 0))
    vol24  = float(ticker.get('volume', 0))

    # 2. OI
    oi_now  = _fetch(f'{FAPI}/fapi/v1/openInterest?symbol={fsym}', {})
    oi_hist = _fetch(f'{FAPI}/futures/data/openInterestHist?symbol={fsym}&period=1h&limit=4', [])
    oi_val  = float(oi_now.get('openInterest', 0))
    oi_chg  = 0.0
    if len(oi_hist) >= 2:
        oi_chg = (float(oi_hist[-1]['sumOpenInterest']) -
                  float(oi_hist[-2]['sumOpenInterest'])) / float(oi_hist[-2]['sumOpenInterest']) * 100

    # 3. LSR三层
    lsr_g  = _fetch(f'{FAPI}/futures/data/globalLongShortAccountRatio?symbol={fsym}&period=1h&limit=2', [])
    lsr_ta = _fetch(f'{FAPI}/futures/data/topLongShortAccountRatio?symbol={fsym}&period=1h&limit=2', [])
    lsr_tp = _fetch(f'{FAPI}/futures/data/topLongShortPositionRatio?symbol={fsym}&period=1h&limit=2', [])
    lsr_retail   = float(lsr_g[-1]['longAccount'])  if lsr_g  else 0.5
    lsr_top_acct = float(lsr_ta[-1]['longAccount']) if lsr_ta else 0.5
    lsr_top_pos  = float(lsr_tp[-1]['longAccount']) if lsr_tp else 0.5

    # 4. Taker（15M序列）
    taker_15m = _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={fsym}&period=15m&limit=4', [])
    taker_now  = float(taker_15m[-1]['buySellRatio']) if taker_15m else 1.0
    taker_1h_avg = sum(float(t['buySellRatio']) for t in taker_15m) / len(taker_15m) if taker_15m else 1.0

    # 5. FR
    fr_hist = _fetch(f'{FAPI}/fapi/v1/fundingRate?symbol={fsym}&limit=3', [])
    fr_now  = float(fr_hist[-1]['fundingRate']) * 100 if fr_hist else 0.0

    # 6. CVD估算（Taker序列积分）
    taker_1h_full = _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={fsym}&period=5m&limit=12', [])
    cvd_1h = sum((float(t['buySellRatio']) - 1) * 100 for t in taker_1h_full) if taker_1h_full else 0.0
    taker_4h_full = _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={fsym}&period=15m&limit=16', [])
    cvd_4h = sum((float(t['buySellRatio']) - 1) * 100 for t in taker_4h_full) if taker_4h_full else 0.0

    # 7. ATR(1H) + VWAP(1H 20根) [Fix-VWAP 2026-12-14 苏摩111]
    k1h = _fetch(f'{FAPI}/fapi/v1/klines?symbol={fsym}&interval=1h&limit=20', [])
    atr1h = 0.0; vwap_1h = 0.0
    if len(k1h) >= 15:
        trs = []; tp_vol = 0.0; vol_sum = 0.0
        for i in range(1, len(k1h)):
            h, l, c, pc = float(k1h[i][2]), float(k1h[i][3]), float(k1h[i][4]), float(k1h[i-1][4])
            v = float(k1h[i][5])
            trs.append(max(h-l, abs(h-pc), abs(l-pc)))
            tp_vol += (h+l+c)/3 * v; vol_sum += v
        atr1h = round(sum(trs[-14:]) / 14, 1)
        vwap_1h = round(tp_vol / vol_sum, 2) if vol_sum > 0 else 0.0

    result = {
        'sym':          sym,
        'price':        px,
        'h24':          h24,
        'l24':          l24,
        'vol24':        vol24,
        'oi':           oi_val,
        'oi_chg_1h':    round(oi_chg, 3),
        'lsr_retail':   round(lsr_retail, 4),
        'lsr_top_acct': round(lsr_top_acct, 4),
        'lsr_top_pos':  round(lsr_top_pos, 4),
        'taker_now':    round(taker_now, 4),
        'taker_1h_avg': round(taker_1h_avg, 4),
        # [Fix-TakerFullDim 2026-12-14 苏摩111]
        # 根因: taker_15m原始列表采集了但只写taker_now进入state
        # 修复: 补写taker_ratio_15m/1h/4h，供下SSO T映射
        'taker_ratio_15m': round(float(taker_15m[-1]['buySellRatio']), 4) if taker_15m else None,
        'taker_ratio_1h':  round(taker_1h_avg, 4),
        'taker_ratio_4h':  round(sum(float(t['buySellRatio']) for t in taker_4h_full) / len(taker_4h_full), 4) if taker_4h_full else None,
        'taker_seq_15m':   [round(float(t['buySellRatio']),3) for t in taker_15m[-4:]] if taker_15m else [],
        'fr_now':       round(fr_now, 6),
        'cvd_1h':       round(cvd_1h, 1),
        'cvd_4h':       round(cvd_4h, 1),
        'atr_1h':       atr1h,
        'vwap_1h':      vwap_1h,  # [Fix-VWAP 2026-12-14 苏摩111]
        'ts':           time.time(),
        'updated_at':   time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
    }
    return result


def run_all() -> dict:
    """拉取所有标的core data并写入文件"""
    results = {}
    for sym in SYMBOLS:
        try:
            d = fetch_core(sym)
            out_path = BASE / 'data' / f'brahma_core_{sym.lower()}.json'
            tmp = out_path.with_suffix('.tmp')
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2))
            tmp.replace(out_path)
            results[sym] = d
            taker_flag = '买方' if d['taker_now'] > 1 else '卖方'
            # [Fix-OIAnomaly 2026-12-13 苏摩111] Citadel模式: OI突变检测
            oi_spike = abs(d['oi_chg_1h']) > 3.0
            oi_flag = '🚨OI突变!' if oi_spike else ''
            print(f'[core_data] {sym}: px={d["price"]:,.0f} '
                  f'OI={d["oi"]:,.0f}({d["oi_chg_1h"]:+.2f}%) '
                  f'taker={d["taker_now"]:.3f}({taker_flag}) '
                  f'fr={d["fr_now"]:+.4f}% '
                  f'cvd1h={d["cvd_1h"]:+.0f} {oi_flag}')
        except Exception as e:
            print(f'[core_data] {sym} err: {e}')
    return results


def read_core(sym: str) -> dict:
    """读取core_data文件，10min内有效"""
    try:
        p = BASE / 'data' / f'brahma_core_{sym.lower()}.json'
        if not p.exists():
            return {}
        d = json.loads(p.read_text())
        if time.time() - float(d.get('ts', 0)) > 600:
            return {}
        return d
    except Exception:
        return {}


if __name__ == '__main__':
    run_all()
