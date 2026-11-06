#!/usr/bin/env python3
"""
market_snapshot.py — 统一数据快照（数据总线核心）
[封印 2026-11-06 苏摩111] P3阶段二 统一数据总线

设计原则：
  单一数据源 — 所有下游从快照读，不直接拉API
  单次拉取   — 每分钟一次，覆盖所有标的所有维度
  原子写入   — 写临时文件再rename，下游永远读到完整快照

快照格式：data/market_snapshot_{sym}.json
  {
    "ts": 1234567890.0,      # 快照时间戳
    "sym": "BTC",
    "price": 75600.0,        # 标记价格
    "index_price": 75590.0,  # 指数价格
    "fr": 0.00538,           # 当前资金费率 (%)
    "chg_24h": -6.1,
    "high_24h": 80629.0,
    "low_24h": 75158.0,
    "vol_24h": 21.7e9,
    "klines": {
        "1m":  [...],  # OHLCV, 200根(3.3H)
        "5m":  [...],  # 200根(16.7H)
        "15m": [...],  # 150根(37.5H)
        "1h":  [...],  # 200根(8.3D)
        "4h":  [...],  # 150根(25D)
        "1d":  [...],  # 90根(90D)
        "1w":  [...],  # 52根(1年) 新增
        "1M":  [...],  # 24根(2年) 新增
    },
    "oi": {
        "15m": [...],  # sumOpenInterest近16根
        "1h":  [...],  # 近12根
        "4h":  [...],  # 近8根
    },
    "lsr": {
        "global":   [...],  # globalLongShortAccountRatio近8根
        "top_pos":  [...],  # topLongShortPositionRatio近8根
        "top_acct": [...],  # topLongShortAccountRatio近8根
    },
    "taker": {
        "5m": [...],   # 近16根
        "1h": [...],   # 近12根
    },
    "depth": {         # 盘口深度（top20）
        "bids": [...],
        "asks": [...],
    },
    "fr_hist": [...],  # 近8期资金费历史
  }
"""
import sys, os, json, time, ssl, urllib.request
import concurrent.futures as cf
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
sys.path.insert(0, str(BASE / 'brahma_brain'))
sys.path.insert(0, str(BASE / 'scripts'))
os.chdir(str(BASE))

SYMS   = ['BTC', 'ETH']
TTL    = 55    # 快照有效期（秒），55s确保每分钟cron覆盖


def _fetch(url: str, timeout: int = 6):
    ctx = ssl.create_default_context()
    try:
        return json.loads(urllib.request.urlopen(url, timeout=timeout, context=ctx).read())
    except Exception as e:
        return {'_error': str(e), '_url': url}


def _is_fresh(sym: str) -> bool:
    p = DATA / f'market_snapshot_{sym.lower()}.json'
    if not p.exists(): return False
    try:
        d = json.loads(p.read_text())
        return time.time() - float(d.get('ts', 0)) < TTL
    except: return False


def build_snapshot(sym: str) -> dict:
    """并行拉取单个标的所有维度数据，组装快照"""
    S = f'{sym}USDT'
    t0 = time.time()

    endpoints = {
        'pm':       f'https://fapi.binance.com/fapi/v1/premiumIndex?symbol={S}',
        'ticker':   f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={S}',
        # 扩充K线（Binance单次最大1500根）
        'k1m':      f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=1m&limit=200',   # 3.3H
        'k5m':      f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=5m&limit=200',   # 16.7H
        'k15m':     f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=15m&limit=150',  # 37.5H
        'k1h':      f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=1h&limit=200',   # 8.3D
        'k4h':      f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=4h&limit=150',   # 25D
        'k1d':      f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=1d&limit=90',    # 90D
        'k1w':      f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=1w&limit=52',    # 1年（新增）
        'k1M':      f'https://fapi.binance.com/fapi/v1/klines?symbol={S}&interval=1M&limit=24',    # 2年（新增）
        # OI扩充历史深度
        'oi15m':    f'https://fapi.binance.com/futures/data/openInterestHist?symbol={S}&period=15m&limit=16',
        'oi1h':     f'https://fapi.binance.com/futures/data/openInterestHist?symbol={S}&period=1h&limit=24',   # 从12扩到24
        'oi4h':     f'https://fapi.binance.com/futures/data/openInterestHist?symbol={S}&period=4h&limit=16',   # 从8扩到16
        # LSR扩充历史
        'lsr_g':    f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={S}&period=1h&limit=24',  # 从8扩到24
        'lsr_tp':   f'https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol={S}&period=1h&limit=24',
        'lsr_ta':   f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={S}&period=1h&limit=24',
        # Taker扩充
        'tk5m':     f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={S}&period=5m&limit=48',  # 从16扩到48
        'tk1h':     f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={S}&period=1h&limit=24',  # 从12扩到24
        'depth':    f'https://fapi.binance.com/fapi/v1/depth?symbol={S}&limit=20',
        'fr_hist':  f'https://fapi.binance.com/fapi/v1/fundingRate?symbol={S}&limit=8',
    }

    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        futs = {k: ex.submit(_fetch, v) for k, v in endpoints.items()}
        raw  = {k: f.result() for k, f in futs.items()}

    # 解析
    pm = raw['pm'] if isinstance(raw.get('pm'), dict) else {}
    tk = raw['ticker'] if isinstance(raw.get('ticker'), dict) else {}

    snap = {
        'ts':         time.time(),
        'sym':        sym,
        'price':      float(pm.get('markPrice', 0)),
        'index_price':float(pm.get('indexPrice', 0)),
        'fr':         round(float(pm.get('lastFundingRate', 0)) * 100, 6),
        'chg_24h':    round(float(tk.get('priceChangePercent', 0)), 3),
        'high_24h':   float(tk.get('highPrice', 0)),
        'low_24h':    float(tk.get('lowPrice', 0)),
        'vol_24h':    float(tk.get('quoteVolume', 0)),
        'klines': {
            '1m':  raw.get('k1m',  []) if isinstance(raw.get('k1m'), list)  else [],
            '5m':  raw.get('k5m',  []) if isinstance(raw.get('k5m'), list)  else [],
            '15m': raw.get('k15m', []) if isinstance(raw.get('k15m'), list) else [],
            '1h':  raw.get('k1h',  []) if isinstance(raw.get('k1h'), list)  else [],
            '4h':  raw.get('k4h',  []) if isinstance(raw.get('k4h'), list)  else [],
            '1d':  raw.get('k1d',  []) if isinstance(raw.get('k1d'), list)  else [],
            '1w':  raw.get('k1w',  []) if isinstance(raw.get('k1w'), list)  else [],   # 新增
            '1M':  raw.get('k1M',  []) if isinstance(raw.get('k1M'), list)  else [],   # 新增
        },
        'oi': {
            '15m': raw.get('oi15m', []) if isinstance(raw.get('oi15m'), list) else [],
            '1h':  raw.get('oi1h',  []) if isinstance(raw.get('oi1h'), list)  else [],
            '4h':  raw.get('oi4h',  []) if isinstance(raw.get('oi4h'), list)  else [],
        },
        'lsr': {
            'global':   raw.get('lsr_g',  []) if isinstance(raw.get('lsr_g'), list)  else [],
            'top_pos':  raw.get('lsr_tp', []) if isinstance(raw.get('lsr_tp'), list) else [],
            'top_acct': raw.get('lsr_ta', []) if isinstance(raw.get('lsr_ta'), list) else [],
        },
        'taker': {
            '5m': raw.get('tk5m', []) if isinstance(raw.get('tk5m'), list) else [],
            '1h': raw.get('tk1h', []) if isinstance(raw.get('tk1h'), list) else [],
        },
        'depth':   raw.get('depth', {})   if isinstance(raw.get('depth'), dict)    else {},
        'fr_hist': raw.get('fr_hist', []) if isinstance(raw.get('fr_hist'), list)  else [],
        '_elapsed_ms': round((time.time() - t0) * 1000),
        '_errors':     {k: v for k, v in raw.items() if isinstance(v, dict) and '_error' in v},
    }

    return snap


def write_snapshot(sym: str, snap: dict):
    """原子写入：先写 .tmp 再 rename"""
    out  = DATA / f'market_snapshot_{sym.lower()}.json'
    tmp  = DATA / f'market_snapshot_{sym.lower()}.tmp'
    tmp.write_text(json.dumps(snap, separators=(',', ':')))
    tmp.rename(out)


def read_snapshot(sym: str) -> dict:
    """下游统一读取入口"""
    p = DATA / f'market_snapshot_{sym.lower()}.json'
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def run(syms=None, force=False):
    syms = syms or SYMS
    results = {}
    for sym in syms:
        if not force and _is_fresh(sym):
            print(f'[market_snapshot] {sym} 快照新鲜，跳过', flush=True)
            results[sym] = 'fresh'
            continue
        t0 = time.time()
        snap = build_snapshot(sym)
        write_snapshot(sym, snap)
        elapsed = round(time.time() - t0, 2)
        errs = len(snap.get('_errors', {}))
        print(f'[market_snapshot] {sym} ✅ price=${snap["price"]:,.2f} elapsed={elapsed}s errors={errs}', flush=True)
        results[sym] = snap
    return results


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--symbols', nargs='+', default=SYMS)
    p.add_argument('--force', action='store_true', help='强制刷新（忽略TTL）')
    args = p.parse_args()
    run(args.symbols, force=args.force)
