"""
stock_data_fetcher.py
美股23小时在线 — 实时数据取数层
接入位置: stock_scheduler.py -> stock_post_generator.py -> 本模块
苏摩111 封印版 2026-12-14
"""
import urllib.request
import json
import time
from datetime import datetime, timezone

FAPI_BASE = "https://fapi.binance.com"

# 广场热度 Top10 白名单（按24H成交额动态刷新，每天00:00UTC重算）
WHITELIST_TICKERS = [
    "NVDA", "MU", "GOOGL", "MSTR", "AMD",
    "TSLA", "META", "INTC", "AVGO", "COIN"
]

def _fetch(url: str, timeout: int = 8) -> dict | list:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())

def get_ticker(symbol: str) -> dict:
    """单标的 24H ticker"""
    d = _fetch(f"{FAPI_BASE}/fapi/v1/ticker/24hr?symbol={symbol}USDT")
    return {
        "symbol":   symbol,
        "price":    float(d["lastPrice"]),
        "chg_pct":  float(d["priceChangePercent"]),
        "vol_usd":  float(d["quoteVolume"]),
        "fetched_at": int(time.time()),
    }

def get_all_whitelist() -> list[dict]:
    """批量拉取白名单全部标的"""
    results = []
    for ticker in WHITELIST_TICKERS:
        try:
            results.append(get_ticker(ticker))
        except Exception as e:
            print(f"[WARN] get_ticker {ticker}: {e}")
    return results

def get_funding_rate(symbol: str) -> float:
    """最新资金费率"""
    d = _fetch(f"{FAPI_BASE}/fapi/v1/fundingRate?symbol={symbol}USDT&limit=1")
    return float(d[0]["fundingRate"]) * 100  # 转百分比

def get_open_interest(symbol: str) -> dict:
    """持仓量"""
    d = _fetch(f"{FAPI_BASE}/fapi/v1/openInterest?symbol={symbol}USDT")
    return {
        "oi":         float(d["openInterest"]),
        "fetched_at": int(time.time()),
    }

def get_kline_last(symbol: str, interval: str = "1h", limit: int = 2) -> list:
    """最近N根K线 [[open,high,low,close,vol,...], ...]"""
    d = _fetch(f"{FAPI_BASE}/fapi/v1/klines?symbol={symbol}USDT&interval={interval}&limit={limit}")
    return [[float(x) for x in k[:6]] for k in d]

def refresh_whitelist_by_volume() -> list[str]:
    """
    动态刷新白名单：从全量fapi ticker按24H美元成交额取Top10美股
    每天00:00UTC调用一次，更新 WHITELIST_TICKERS
    """
    global WHITELIST_TICKERS
    known = {
        "TSLA","NVDA","AAPL","MSFT","AMZN","META","GOOGL","AMD","COIN","MSTR",
        "PLTR","HOOD","NFLX","MU","INTC","AVGO","QCOM","CRM","NOW","SHOP",
        "ARM","RKLB","IONQ","BABA","SNOW","SQ","UBER","PYPL","SMCI","RGTI"
    }
    all_tickers = _fetch(f"{FAPI_BASE}/fapi/v1/ticker/24hr")
    stocks = []
    for s in all_tickers:
        sym = s["symbol"]
        for k in known:
            if sym == k + "USDT":
                stocks.append((float(s.get("quoteVolume", 0)), k))
    stocks.sort(reverse=True)
    WHITELIST_TICKERS = [k for _, k in stocks[:10]]
    return WHITELIST_TICKERS

def is_data_fresh(fetched_at: int, max_age_minutes: int = 10) -> bool:
    """数据新鲜度校验"""
    return (int(time.time()) - fetched_at) <= max_age_minutes * 60

def is_us_market_open() -> bool:
    """
    美股交易时段判断（冬令时）
    UTC 14:30 - 21:00，周一到周五
    """
    now = datetime.now(timezone.utc)
    if now.weekday() >= 5:  # 周六/周日
        return False
    open_min  = 14 * 60 + 30   # 14:30 UTC
    close_min = 21 * 60         # 21:00 UTC
    cur_min   = now.hour * 60 + now.minute
    return open_min <= cur_min < close_min


if __name__ == "__main__":
    print("=== 白名单实时数据 ===")
    for t in get_all_whitelist():
        print(f"  {t['symbol']:<6} ${t['price']:>8.2f}  {t['chg_pct']:+.2f}%  Vol:${t['vol_usd']/1e6:.1f}M  fresh:{is_data_fresh(t['fetched_at'])}")
    print(f"\n美股开盘状态: {'✅ 开市' if is_us_market_open() else '🔴 收盘'}")
