#!/usr/bin/env python3
"""
brahma_cycle_data.py — 全周期数据补全模块
[Fix-FullCycle 2026-12-14 苏摩111]

根因: 分析层缺乏15M/1H/4H/1D/1W五层独立Stoch/MACD/ATR/BB/Taker/OI数据
本模块: 统一拉取五周期完整数据 → 写入SSOT cycle_* 字段

接入位置: brahma_event_runner.sh STEP1末尾（regime+core_data之后）
输出: brahma_vip_ssot.json 新增 cycle_btc / cycle_eth 字段
"""
import json, time, urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE   = Path(__file__).parent.parent
FAPI   = 'https://fapi.binance.com'
SYMBOLS = ['BTC', 'ETH']

TIMEFRAMES = [
    ('5m',  '5M',  100),  # [Fix-5M 2026-12-14 苏摩111]
    ('15m', '15M', 100),
    ('1h',  '1H',  100),
    ('4h',  '4H',  100),
    ('1d',  '1D',   50),
    ('1w',  '1W',   30),
]


def _fetch(url: str, default=None):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except Exception:
        return default if default is not None else {}


def _calc_rsi(closes: list, n: int = 14) -> float:
    if len(closes) < n + 2:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for i in range(n, len(gains)):
        ag = ag * (n - 1) / n + gains[i] / n
        al = al * (n - 1) / n + losses[i] / n
    return round(100 - 100 / (1 + ag / al), 1) if al > 0 else 100.0


def _calc_stoch(klines: list, n: int = 14, sm: int = 3) -> float:
    if len(klines) < n:
        return 50.0
    highs  = [float(k[2]) for k in klines]
    lows   = [float(k[3]) for k in klines]
    closes = [float(k[4]) for k in klines]
    ks = []
    for i in range(n - 1, len(closes)):
        hh = max(highs[i - n + 1:i + 1])
        ll = min(lows[i - n + 1:i + 1])
        ks.append((closes[i] - ll) / (hh - ll) * 100 if hh != ll else 50.0)
    if not ks:
        return 50.0
    return round(sum(ks[-sm:]) / min(sm, len(ks)), 1)


def _calc_atr(klines: list, n: int = 14) -> float:
    if len(klines) < n + 1:
        return 0.0
    trs = []
    for i in range(1, len(klines)):
        h  = float(klines[i][2])
        l  = float(klines[i][3])
        pc = float(klines[i - 1][4])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[:n]) / n
    for t in trs[n:]:
        atr = atr * (n - 1) / n + t / n
    return round(atr, 4)


def _calc_macd(closes: list, fast: int = 12, slow: int = 26, sig: int = 9) -> dict:
    if len(closes) < slow + sig:
        return {'hist': 0.0, 'line': 0.0, 'signal': 0.0}

    def _ema(d, p):
        e = [d[0]]
        k = 2 / (p + 1)
        for x in d[1:]:
            e.append(x * k + e[-1] * (1 - k))
        return e

    ef   = _ema(closes, fast)
    es   = _ema(closes, slow)
    macd = [ef[i] - es[i] for i in range(len(es))]
    s    = _ema(macd[-sig * 3:], sig)
    return {
        'hist':   round(macd[-1] - s[-1], 4),
        'line':   round(macd[-1], 4),
        'signal': round(s[-1], 4),
    }


def _calc_bb(closes: list, n: int = 20, mult: float = 2.0) -> dict:
    if len(closes) < n:
        return {'lo': 0.0, 'mid': 0.0, 'hi': 0.0, 'width_pct': 0.0}
    sma = sum(closes[-n:]) / n
    std = (sum((x - sma) ** 2 for x in closes[-n:]) / n) ** 0.5
    lo  = round(sma - mult * std, 4)
    hi  = round(sma + mult * std, 4)
    mid = round(sma, 4)
    width_pct = round((hi - lo) / mid * 100, 2) if mid else 0
    return {'lo': lo, 'mid': mid, 'hi': hi, 'width_pct': width_pct}


def _fetch_tf(sym: str, tf: str, limit: int) -> dict:
    """拉取单周期K线并计算所有指标"""
    fsym   = f'{sym.upper()}USDT'
    klines = _fetch(f'{FAPI}/fapi/v1/klines?symbol={fsym}&interval={tf}&limit={limit}', [])
    if not klines:
        return {}

    closes  = [float(k[4]) for k in klines]
    highs   = [float(k[2]) for k in klines]
    lows    = [float(k[3]) for k in klines]
    volumes = [float(k[5]) for k in klines]

    rsi   = _calc_rsi(closes)
    stoch = _calc_stoch(klines)
    atr   = _calc_atr(klines)
    macd  = _calc_macd(closes)
    bb    = _calc_bb(closes)

    ema20 = round(sum(closes[-20:]) / 20, 4) if len(closes) >= 20 else closes[-1]
    ema50 = round(sum(closes[-50:]) / 50, 4) if len(closes) >= 50 else closes[-1]

    # 近20根 swing 高低
    swing_hi = round(max(highs[-20:]), 4)  if len(highs)  >= 20 else round(max(highs), 4)
    swing_lo = round(min(lows[-20:]), 4)   if len(lows)   >= 20 else round(min(lows), 4)

    # 成交量比（当前 vs 近5均）
    vol_avg   = sum(volumes[-6:-1]) / 5 if len(volumes) >= 6 else volumes[-1]
    vol_ratio = round(volumes[-1] / vol_avg, 2) if vol_avg > 0 else 1.0

    # VWAP (全周期通用) [Fix-VWAPMultiTF 2026-12-14 苏摩111]
    tp_vol_sum = sum((float(k[2])+float(k[3])+float(k[4]))/3 * float(k[5]) for k in klines)
    vol_sum    = sum(float(k[5]) for k in klines)
    vwap       = round(tp_vol_sum / vol_sum, 4) if vol_sum > 0 else closes[-1]

    # 最近3根蜡烛方向
    candles = []
    for k in klines[-3:]:
        candles.append('bull' if float(k[4]) > float(k[1]) else 'bear')

    return {
        'rsi':       rsi,
        'stoch':     stoch,
        'atr':       atr,
        'macd_hist': macd['hist'],
        'macd_line': macd['line'],
        'macd_sig':  macd['signal'],
        'bb_lo':     bb['lo'],
        'bb_mid':    bb['mid'],
        'bb_hi':     bb['hi'],
        'bb_width':  bb['width_pct'],
        'ema20':     ema20,
        'ema50':     ema50,
        'ema_trend': 'bull' if ema20 > ema50 else 'bear',
        'swing_hi':  swing_hi,
        'swing_lo':  swing_lo,
        'vol_ratio': vol_ratio,
        'vwap':      vwap,       # [Fix-VWAPMultiTF 2026-12-14]
        'candles':   candles,
    }


def _fetch_derivative_tf(sym: str) -> dict:
    """拉取多周期衍生品数据: Taker / OI / LSR / FR"""
    fsym = f'{sym.upper()}USDT'
    result = {}

    # Taker 多周期序列
    for period, label in [('15m', '15m'), ('1h', '1h'), ('4h', '4h')]:
        tk = _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={fsym}&period={period}&limit=6', [])
        result[f'taker_{label}_seq'] = [round(float(t['buySellRatio']), 3) for t in tk]
        result[f'taker_{label}_now'] = result[f'taker_{label}_seq'][0] if result[f'taker_{label}_seq'] else 1.0

    # OI 多周期变化
    for period, label in [('15m', '15m'), ('1h', '1h'), ('4h', '4h')]:
        oi = _fetch(f'{FAPI}/futures/data/openInterestHist?symbol={fsym}&period={period}&limit=6', [])
        if len(oi) >= 2:
            chg = (float(oi[0]['sumOpenInterest']) - float(oi[-1]['sumOpenInterest'])) / float(oi[-1]['sumOpenInterest']) * 100
            result[f'oi_{label}_chg'] = round(chg, 3)
        else:
            result[f'oi_{label}_chg'] = 0.0

    # LSR 散户多周期
    for period, label in [('15m', '15m'), ('1h', '1h')]:
        lsr = _fetch(f'{FAPI}/futures/data/globalLongShortAccountRatio?symbol={fsym}&period={period}&limit=4', [])
        result[f'lsr_retail_{label}_seq'] = [round(float(l['longAccount']) * 100, 1) for l in lsr]

    # FR 历史趋势
    fr = _fetch(f'{FAPI}/fapi/v1/fundingRate?symbol={fsym}&limit=6', [])
    result['fr_hist'] = [round(float(f['fundingRate']) * 100, 4) for f in fr]

    return result


def analyze_sym(sym: str) -> dict:
    """全周期完整分析"""
    from brahma_vip_ssot import read_ssot, write_ssot

    ssot = read_ssot(sym)
    cycle = {}

    # 并行拉取五周期K线
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(_fetch_tf, sym, tf, limit): label
                for tf, label, limit in TIMEFRAMES}
        for fut in as_completed(futs):
            label = futs[fut]
            try:
                cycle[label] = fut.result()
            except Exception as e:
                cycle[label] = {}
                print(f'[cycle_data] {sym} {label} err: {e}')

    # 衍生品多周期
    try:
        cycle['deriv'] = _fetch_derivative_tf(sym)
    except Exception as e:
        cycle['deriv'] = {}
        print(f'[cycle_data] {sym} deriv err: {e}')

    # 写入SSOT
    ssot['cycle_data']    = cycle
    ssot['cycle_data_ts'] = time.time()
    # [Fix-80D 2026-12-14 苏摩111] 补全其余缺失字段
    try:
        oi_data = _fetch(f'{FAPI}/fapi/v1/openInterest?symbol={sym.upper()}USDT')
        ssot['oi'] = float(oi_data.get('openInterest', 0))
    except Exception: pass
    try:
        fr_data = _fetch(f'{FAPI}/fapi/v1/fundingRate?symbol={sym.upper()}USDT&limit=1')
        if fr_data: ssot['fr_now'] = round(float(fr_data[0]['fundingRate']) * 100, 6)
    except Exception: pass
    write_ssot(sym, ssot, source='cycle_data')

    px = float(ssot.get('price', 0) or 0)
    fmt = 0 if sym == 'BTC' else 2
    d1h = cycle.get('1H', {})
    d4h = cycle.get('4H', {})
    d1w = cycle.get('1W', {})
    drv = cycle.get('deriv', {})

    print(f'[cycle_data] {sym} \${px:,.{fmt}f} ✅ 五周期数据写入SSOT')
    for lbl in ['15M', '1H', '4H', '1D', '1W']:
        d = cycle.get(lbl, {})
        if d:
            print(f'  {lbl}: RSI={d.get("rsi")} Stoch={d.get("stoch")} '
                  f'MACD={d.get("macd_hist")} ATR={d.get("atr")} '
                  f'ema_trend={d.get("ema_trend")}')
    # 衍生品摘要
    t15 = drv.get('taker_15m_seq', [])
    t1h = drv.get('taker_1h_seq', [])
    oi15 = drv.get('oi_15m_chg', 0)
    oi1h = drv.get('oi_1h_chg', 0)
    oi4h = drv.get('oi_4h_chg', 0)
    print(f'  Taker 15M={t15[:3]} 1H={t1h[:3]}')
    print(f'  OI 15M={oi15:+.3f}% 1H={oi1h:+.3f}% 4H={oi4h:+.3f}%')

    return cycle


def run_all():
    """分析BTC+ETH写入SSOT"""
    results = {}
    for sym in SYMBOLS:
        try:
            results[sym] = analyze_sym(sym)
        except Exception as e:
            print(f'[cycle_data] {sym} FAILED: {e}')
    return results


if __name__ == '__main__':
    run_all()
