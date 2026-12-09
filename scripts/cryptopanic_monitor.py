#!/usr/bin/env python3
"""
cryptopanic_monitor.py — 梵天宏观新闻监控
[封印 2026-12-03 苏摩111 P2-A]

功能：
  - 每次运行拉取 CryptoPanic 重要新闻（BTC/ETH）
  - 命中关键词 → 推送到 JARVIS 梵天线程
  - 去重：data/cryptopanic_seen.json 存已推送的新闻id
  - 冷却：同一新闻不重复推送（1H冷却）
  - 推送格式含：标题/来源/当前BTC ETH价格/影响方向判断

接入位置：独立新脚本，不改主链
cron：openclaw cron add --name cryptopanic-monitor --every 15m
"""
import sys, json, time, hashlib, urllib.request
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))

# ── 配置 ────────────────────────────────────────────────────────────────────
API_URL = "https://cryptopanic.com/api/free/v1/posts/?currencies=BTC,ETH&filter=important"
SEEN_FILE  = BASE / "data" / "cryptopanic_seen.json"
COOLDOWN_S = 3600  # 1H 冷却，同一新闻不重复推送

# 关键词分组 → 影响方向判断
KEYWORDS = {
    "宏观": {
        "words": ["fed", "fomc", "cpi", "inflation", "rate hike", "interest rate",
                  "recession", "gdp", "unemployment", "powell", "yellen", "macro"],
        "direction": "⚠️ 宏观风险",
    },
    "监管": {
        "words": ["sec", "etf", "approval", "reject", "ban", "regulation",
                  "lawsuit", "subpoena", "enforcement", "cftc", "doj"],
        "direction": "⚠️ 监管风险",
    },
    "市场": {
        "words": ["hack", "exploit", "vulnerability", "liquidation", "crash",
                  "flash crash", "cascade", "defi", "bridge", "rug"],
        "direction": "🔴 市场风险",
    },
    "交易所": {
        "words": ["binance", "exchange", "outflow", "whale", "transfer",
                  "withdrawal", "inflow", "ftx", "coinbase", "kraken"],
        "direction": "📊 交易所动态",
    },
}

# 影响方向快速判断（关键词 → 偏空/偏多）
BEARISH_WORDS = ["hack", "exploit", "ban", "crash", "liquidation", "reject",
                 "enforcement", "lawsuit", "rate hike", "recession", "outflow",
                 "vulnerability", "rug", "cascade", "flash crash", "subpoena"]
BULLISH_WORDS = ["etf", "approval", "inflow", "whale buy", "accumulation",
                 "institutional", "adoption", "partnership", "upgrade"]


def _fetch_json(url: str) -> dict:
    """拉取 JSON，超时10s"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BrahmaBot/1.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"[cryptopanic] fetch error: {e}", file=sys.stderr)
        return {}


def _get_price(symbol: str) -> str:
    """拉取 Binance 现货价格"""
    try:
        url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}USDT"
        with urllib.request.urlopen(url, timeout=5) as r:
            data = json.loads(r.read())
            price = float(data["price"])
            if price > 1000:
                return f"${price:,.0f}"
            else:
                return f"${price:,.2f}"
    except Exception:
        return "N/A"


def _load_seen() -> dict:
    """加载已推送新闻 {news_id: timestamp}"""
    if SEEN_FILE.exists():
        try:
            return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_seen(seen: dict):
    """保存已推送新闻，自动清理过期记录（>7天）"""
    now = time.time()
    cutoff = now - 7 * 86400
    cleaned = {k: v for k, v in seen.items() if v > cutoff}
    SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    SEEN_FILE.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")


def _news_key(news: dict) -> str:
    """生成新闻唯一key：id优先，否则标题hash"""
    if news.get("id"):
        return str(news["id"])
    title = news.get("title", "")
    return hashlib.md5(title.encode("utf-8")).hexdigest()[:16]


def _match_keyword(title: str, text: str = "") -> tuple[str, str]:
    """
    匹配关键词组。
    返回 (分类名, 影响方向) 或 ("", "") 表示无命中。
    """
    combined = (title + " " + text).lower()
    for cat_name, cat in KEYWORDS.items():
        for word in cat["words"]:
            if word in combined:
                return cat_name, cat["direction"]
    return "", ""


def _judge_impact(title: str) -> str:
    """判断影响方向：偏空/偏多/中性"""
    t = title.lower()
    bear = any(w in t for w in BEARISH_WORDS)
    bull = any(w in t for w in BULLISH_WORDS)
    if bear and not bull:
        return "偏空"
    if bull and not bear:
        return "偏多"
    return "中性，观望"


def _build_push_msg(news: dict, cat: str, direction: str,
                    btc_price: str, eth_price: str) -> str:
    """构建推送消息"""
    title  = news.get("title", "无标题")
    source = ""
    # CryptoPanic API: source 在 source.domain 或 source.title
    src_obj = news.get("source", {})
    if isinstance(src_obj, dict):
        source = src_obj.get("domain") or src_obj.get("title") or ""
    impact = _judge_impact(title)

    # 时间
    ts = news.get("published_at", "")
    if ts:
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            ts_str = dt.strftime("%m-%d %H:%M UTC")
        except Exception:
            ts_str = ts[:16]
    else:
        ts_str = datetime.now(timezone.utc).strftime("%m-%d %H:%M UTC")

    lines = [
        f"📰 宏观预警 [{cat}] | BTC {btc_price}  ETH {eth_price}",
        f"[CryptoPanic IMPORTANT · {ts_str}]",
        f"{title}",
    ]
    if source:
        lines.append(f"来源：{source}")
    lines.append(f"→ 影响判断：{direction} · {impact}")
    return "\n".join(lines)


def run():
    """主入口：拉取新闻 → 过滤 → 推送"""
    from push_hub import push_jarvis

    # 1. 拉取新闻
    data = _fetch_json(API_URL)
    results = data.get("results", [])
    if not results:
        print("[cryptopanic] 无新闻或API无响应，退出")
        return

    # 2. 加载已推送记录
    seen = _load_seen()
    now = time.time()

    # 3. 获取当前价格（只拉一次）
    btc_price = _get_price("BTC")
    eth_price  = _get_price("ETH")

    pushed_count = 0
    for news in results:
        key = _news_key(news)

        # 冷却检查
        last_push = seen.get(key, 0)
        if now - last_push < COOLDOWN_S:
            continue

        # 关键词匹配
        title = news.get("title", "")
        body  = news.get("body") or ""
        cat, direction = _match_keyword(title, body)
        if not cat:
            # 无命中关键词，跳过
            continue

        # 构建并推送
        msg = _build_push_msg(news, cat, direction, btc_price, eth_price)
        print(f"[cryptopanic] 推送: {title[:60]}...")
        push_jarvis(msg, priority="P1", dedup_key=f"cryptopanic_{key}", dedup_ttl=COOLDOWN_S)

        # 记录
        seen[key] = now
        pushed_count += 1

    _save_seen(seen)

    if pushed_count == 0:
        print(f"[cryptopanic] 扫描完成，{len(results)} 条新闻，无新命中关键词")
    else:
        print(f"[cryptopanic] 推送 {pushed_count} 条新闻")


if __name__ == "__main__":
    run()
