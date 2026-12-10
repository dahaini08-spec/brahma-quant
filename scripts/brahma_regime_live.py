"""
brahma_regime_live.py — 5min实时体制判断
[梵天200-Phase1 2026-12-10 苏摩111]

职责: 每5min独立判断BTC/ETH体制，不依赖1H主链
接入: brahma-event-trigger cron 调用
输出: data/regime_state_live.json

设计原则:
  - 新建独立文件，主链禁止修改
  - <200行
  - 多周期EMA+RSI判断，与Fix-RegimeSync-v2逻辑一致
"""
import json, time, sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).parent.parent
LIVE_PATH = BASE / 'data' / 'regime_state_live.json'

SYMBOLS = ['BTC', 'ETH']


def _fetch(url: str) -> list:
    try:
        return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except Exception:
        return []


def _ema(cs: list, n: int) -> float:
    if not cs:
        return 0.0
    k = 2 / (n + 1)
    e = cs[0]
    for c in cs[1:]:
        e = c * k + e * (1 - k)
    return e


def _rsi(cs: list, p: int = 14) -> float:
    if len(cs) < p + 1:
        return 50.0
    d = [cs[i] - cs[i - 1] for i in range(1, len(cs))]
    g = [max(0, x) for x in d[-p:]]
    l = [max(0, -x) for x in d[-p:]]
    ag = sum(g) / p
    al = sum(l) / p
    return 100 - 100 / (1 + ag / al) if al > 0 else 100.0


def judge_regime(sym: str) -> dict:
    """实时判断体制，返回结果dict"""
    fsym = sym.upper() + 'USDT'
    base = 'https://fapi.binance.com/fapi/v1'

    # 拉K线
    k1h  = _fetch(f'{base}/klines?symbol={fsym}&interval=1h&limit=200')
    k4h  = _fetch(f'{base}/klines?symbol={fsym}&interval=4h&limit=60')
    k15m = _fetch(f'{base}/klines?symbol={fsym}&interval=15m&limit=100')

    if not k1h or not k4h:
        return {'sym': sym, 'regime': 'UNKNOWN', 'ts': time.time(), 'err': 'kline_fetch_fail'}

    px   = float(json.loads(urllib.request.urlopen(
        f'{base}/ticker/price?symbol={fsym}', timeout=5).read())['price'])

    c1h  = [float(k[4]) for k in k1h]
    c4h  = [float(k[4]) for k in k4h]
    c15m = [float(k[4]) for k in k15m] if k15m else c1h[-100:]

    # EMA计算
    e8_1h  = _ema(c1h,  8)
    e21_1h = _ema(c1h, 21)
    e50_1h = _ema(c1h, 50)
    e200_1h= _ema(c1h, min(200, len(c1h)))
    e8_4h  = _ema(c4h,  8)
    e21_4h = _ema(c4h, 21)
    e8_15m = _ema(c15m, 8)
    e21_15m= _ema(c15m, 21)

    # RSI
    r1h = _rsi(c1h)
    r4h = _rsi(c4h)

    # 体制判断逻辑（与Fix-RegimeSync-v2一致）
    px_vs_e8_1h = (px - e8_1h) / e8_1h * 100 if e8_1h else 0
    e8_1h_bull  = e8_1h > e21_1h
    e8_4h_bull  = e8_4h > e21_4h

    # 4H double-check（用1H EMA50/200代理4H EMA）
    e50_proxy_4h = e50_1h
    proxy_bull   = e8_1h > e50_proxy_4h and px > e21_4h

    if px > e8_1h and e8_1h_bull and r1h > 55 and r4h > 50:
        regime = 'BULL_TREND'
    elif px > e8_1h and e8_1h_bull and r1h >= 48:
        regime = 'BULL_EARLY'
    elif e8_1h_bull and px_vs_e8_1h >= -0.5 and r1h > 50:
        regime = 'BULL_EARLY'   # 1H回调<0.5%容差
    elif proxy_bull and r1h > 50 and r4h > 50:
        regime = 'BULL_EARLY'   # 4H结构确认
    elif px < e8_1h and not e8_1h_bull and r1h < 45:
        regime = 'BEAR_EARLY'
    elif px < e21_4h and not e8_4h_bull and r4h < 45:
        regime = 'BEAR_TREND'
    else:
        regime = 'CHOP_MID'

    return {
        'sym':          sym,
        'regime':       regime,
        'price':        px,
        'e8_1h':        round(e8_1h, 1),
        'e21_1h':       round(e21_1h, 1),
        'e8_4h':        round(e8_4h, 1),
        'e21_4h':       round(e21_4h, 1),
        'rsi_1h':       round(r1h, 1),
        'rsi_4h':       round(r4h, 1),
        'px_vs_e8_1h':  round(px_vs_e8_1h, 3),
        'e8_1h_bull':   e8_1h_bull,
        'e8_4h_bull':   e8_4h_bull,
        'ts':           time.time(),
        'updated_at':   time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
    }


def run_all() -> dict:
    """更新所有标的体制，写入live文件"""
    result = {}
    existing = {}
    if LIVE_PATH.exists():
        try:
            existing = json.loads(LIVE_PATH.read_text())
        except Exception:
            existing = {}

    for sym in SYMBOLS:
        try:
            d = judge_regime(sym)
            result[sym] = d
            existing[sym] = d
            print(f'[regime_live] {sym}: {d["regime"]} px={d["price"]:,.0f} '
                  f'e8_1h={d["e8_1h"]:,.0f} rsi1h={d["rsi_1h"]:.1f}')
        except Exception as e:
            print(f'[regime_live] {sym} err: {e}')

    existing['ts']        = time.time()
    existing['updated_at']= time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())

    tmp = LIVE_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2))
    tmp.replace(LIVE_PATH)
    return result


def read_regime_live(sym: str) -> str:
    """读取最新实时体制，超时返回空串"""
    try:
        if not LIVE_PATH.exists():
            return ''
        d = json.loads(LIVE_PATH.read_text())
        age = time.time() - float(d.get('ts', 0))
        if age > 600:   # 10min过期
            return ''
        return d.get(sym.upper(), {}).get('regime', '')
    except Exception:
        return ''


if __name__ == '__main__':
    res = run_all()
    for sym, d in res.items():
        print(f'  {sym}: regime={d["regime"]} rsi1h={d["rsi_1h"]:.1f} '
              f'e8>e21:{d["e8_1h_bull"]} px_vs_e8={d["px_vs_e8_1h"]:+.2f}%')
