#!/usr/bin/env python3
"""
cvd_ws_collector.py — 实时CVD采集器（REST高频模式）
设计院三方封印 2026-09-04 苏摩111

注意：此服务器安全策略限制原始socket，无法使用WebSocket。
改为每10秒REST轮询aggTrades（比原来30秒轮询精度+3x）
+ 增量去重（按aggId跳过已处理数据），实现近实时CVD累积。

接入位置：
  1. supercronic @reboot 常驻启动
  2. brahma_brain/volume_unified.py _aggTrades_cvd() 优先读此快照
"""
import json, time, signal, sys, urllib.request, ssl, os, fcntl
from pathlib import Path
from datetime import datetime, timezone
import sys

BASE   = Path(__file__).parent.parent
DATA   = BASE / 'data'
LOGDIR = BASE / 'logs'
LOGDIR.mkdir(exist_ok=True)

# [9.23修复 苏摩111] 单实例锁：防双实例重复采集+last_id互踩
LOCK_FILE = Path('/tmp/brahma_cvd_ws.lock')
import atexit
try:
    _lock_fd = open(LOCK_FILE, 'w')
    import fcntl
    fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    _lock_fd.write(str(os.getpid()))
    _lock_fd.flush()
except OSError:
    _log_ts = datetime.now(timezone.utc).strftime('%H:%M:%S')
    print(f'[{_log_ts}] CVD单实例锁被占 → 退出', flush=True)
    sys.exit(0)
atexit.register(lambda: None)
DATA.mkdir(exist_ok=True)

SYMBOLS        = [
    # [9.15苏摩111 P1优化] 从39标的缩减到2主力+2次主流
    # [9.15苏摩111 P2修复] 扩展到tier1高信心标的（HYPE/XAU/CL/SKHY交叉验证≥3/4）
    'BTCUSDT', 'ETHUSDT',
    'SOLUSDT', 'XRPUSDT',
    # Tier1高信心标的
    'HYPEUSDT', 'XAUUSDT', 'CLUSDT', 'SKHYUSDT',
]  # 4→8标的，覆盖tier1交叉验证≥3/4的高信心标的
POLL_INTERVAL  = 300   # 秒（5分钟，分析系统不需要更高频率）
WINDOW_SECONDS = 14400  # [2026-09-21 P3 苏摩111] 保留4H（原3600=1H）
SNAPSHOT_EVERY = 1     # 每次轮询后写快照
FAPI           = 'https://fapi.binance.com'

_running = True
_ctx = ssl.create_default_context()
_ctx.check_hostname = True
_ctx.verify_mode = ssl.CERT_REQUIRED

# 每个symbol的状态
_state: dict = {
    sym: {
        'trades':   [],     # [(ts, qty, is_buy)]
        'last_id':  0,      # 最后处理的aggId（增量去重）
        'poll_cnt': 0,
    }
    for sym in SYMBOLS
}


def _log(msg: str):
    ts = datetime.now(timezone.utc).strftime('%H:%M:%S')
    line = f'[{ts}] {msg}'
    print(line, flush=True)
    try:
        with open(LOGDIR / 'cvd_ws.log', 'a') as f:
            f.write(line + '\n')
    except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
def _fetch(url, timeout=8):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=timeout, context=_ctx).read())
    except Exception:
        return None


def _poll_symbol(sym: str):
    st = _state[sym]
    # [2026-11-17 苏摩111 P0-1修复] fromId增量拉取——防止last_id追上后无新数据
    if st['last_id'] > 0:
        url = f'{FAPI}/fapi/v1/aggTrades?symbol={sym}&fromId={st["last_id"]+1}&limit=1000'
    else:
        url = f'{FAPI}/fapi/v1/aggTrades?symbol={sym}&limit=1000'
    trades = _fetch(url)
    if not trades:
        # 兜底：若fromId超前（无新成交），用recent拉取保证buf有数据
        url_fallback = f'{FAPI}/fapi/v1/aggTrades?symbol={sym}&limit=500'
        trades = _fetch(url_fallback) or []

    now = time.time()
    new_cnt = 0
    for t in trades:
        aid = int(t.get('a', 0))
        if aid <= st['last_id']:
            continue
        st['last_id'] = max(st['last_id'], aid)
        qty    = float(t['q'])
        is_buy = not t['m']  # maker=True → seller=maker → buyer=taker
        ts_sec = t['T'] / 1000.0
        st['trades'].append((ts_sec, qty, is_buy))
        new_cnt += 1

    # 时间窗口裁剪（保留4H数据）
    cutoff = now - WINDOW_SECONDS
    st['trades'] = [(ts, q, b) for ts, q, b in st['trades'] if ts >= cutoff]
    st['poll_cnt'] += 1

    return new_cnt


def _cvd_window(trades, seconds):
    cut = time.time() - seconds
    r = [(q, b) for ts, q, b in trades if ts >= cut]
    buy  = sum(q for q, b in r if b)
    sell = sum(q for q, b in r if not b)
    return buy - sell, buy, sell


def _dir(v, total):
    if total < 0.001:
        return 'NEUTRAL'
    pct = abs(v) / total
    if pct < 0.05:
        return 'NEUTRAL'
    return 'BUY_DOMINANT' if v > 0 else 'SELL_DOMINANT'


def _signal(c1m, c5m, c1h):
    bull = sum(1 for v in [c1m, c5m, c1h] if v > 0)
    bear = sum(1 for v in [c1m, c5m, c1h] if v < 0)
    if bull == 3: return 'STRONG_BUY'
    if bear == 3: return 'STRONG_SELL'
    if bull == 2: return 'MILD_BUY'
    if bear == 2: return 'MILD_SELL'
    return 'MIXED'


def _write_snapshot(sym: str):
    st = _state[sym]
    buf = st['trades']
    if not buf:
        return

    now = time.time()
    c4h, b4h, s4h = _cvd_window(buf, 14400)   # [2026-09-21 P3 苏摩111] 新增4h
    c15m, b15m, s15m = _cvd_window(buf, 900) # [2026-09-21 P3 苏摩111] 新增15m
    c1h, b1h, s1h = _cvd_window(buf, 3600)
    c5m, b5m, s5m = _cvd_window(buf, 300)
    c1m, b1m, s1m = _cvd_window(buf, 60)

    total1h = b1h + s1h
    snapshot = {
        'symbol':     sym,
        'ts':         now,
        'updated':    datetime.now(timezone.utc).isoformat(),
        'source':     'rest_hf',  # 高频REST模式
        'poll_interval': POLL_INTERVAL,
        'n_trades':   len(buf),
        'window_sec': WINDOW_SECONDS,
        'cvd_4h':     round(c4h, 4),       # [2026-09-21 P3]
        'buy_vol_4h': round(b4h, 4),
        'sell_vol_4h':round(s4h, 4),
        'dir_4h':     _dir(c4h, b4h + s4h),
        'cvd_15m':    round(c15m, 4),      # [2026-09-21 P3]
        'dir_15m':    _dir(c15m, b15m + s15m),
        'cvd_1h':     round(c1h, 4),
        'buy_vol_1h': round(b1h, 4),
        'sell_vol_1h':round(s1h, 4),
        'dir_1h':     _dir(c1h, total1h),
        'cvd_5m':     round(c5m, 4),
        'dir_5m':     _dir(c5m, b5m + s5m),
        'cvd_1m':     round(c1m, 4),
        'dir_1m':     _dir(c1m, b1m + s1m),
        'signal':     _signal(c1m, c5m, c1h),
    }

    out = DATA / f'cvd_realtime_{sym.lower()}.json'
    tmp = DATA / f'cvd_realtime_{sym.lower()}.tmp'
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False))
    tmp.rename(out)
    return snapshot


def main():
    global _running

    def _stop(sig, frame):
        global _running
        _log('收到SIGTERM，停止')
        _running = False
        sys.exit(0)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    _log(f'CVD高频采集器启动 symbols={SYMBOLS} interval={POLL_INTERVAL}s')

    # 初始化last_id（避免第一次全量重复计数）
    for sym in SYMBOLS:
        trades = _fetch(f'{FAPI}/fapi/v1/aggTrades?symbol={sym}&limit=1')
        if trades:
            _state[sym]['last_id'] = int(trades[-1].get('a', 0)) - 1

    loop = 0
    while _running:
        loop += 1
        for sym in SYMBOLS:
            new_cnt = _poll_symbol(sym)

        # 每SNAPSHOT_EVERY次轮询写一次快照
        if loop % SNAPSHOT_EVERY == 0:
            parts = []
            for sym in SYMBOLS:
                snap = _write_snapshot(sym)
                if snap:
                    parts.append(f'{sym[:3]}_cvd5m={snap["cvd_5m"]:+.1f}[{snap["signal"]}]')
            _log('快照: ' + ' | '.join(parts))

        time.sleep(POLL_INTERVAL)


if __name__ == '__main__':
    main()
