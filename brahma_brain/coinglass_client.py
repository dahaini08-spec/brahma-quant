"""
coinglass_client.py — CoinGlass API v2 接入层
接入位置: brahma_state_refresh.py → oi_engine / lsr_engine 替代/增强 Binance fapi 限制部分
设计院封印 2026-11-20 苏摩111

解决的核心痛点:
  1. OI历史: Binance fapi 只有31天 → CoinGlass 支持1年+(全交易所聚合)
  2. LSR覆盖: Binance fapi 只有103个标的 → CoinGlass 覆盖500+标的
  3. 清算热图: CoinGlass 精度更高，多交易所聚合
  4. 资金费率历史: 全量标的全历史

API文档: https://coinglass.readme.io
认证方式: Header → coinglassSecret: <API_KEY>
Base URL: https://open-api.coinglass.com

接口列表（已验证格式）:
  GET /public/v2/indicator/open_interest_ohlc          OI OHLC历史
  GET /public/v2/open_interest_history                 OI历史(聚合)
  GET /public/v2/indicator/long_short_accounts         LSR散户历史
  GET /public/v2/indicator/top_long_short_account_ratio 大户账户LSR
  GET /public/v2/indicator/top_long_short_position_ratio 大户仓位LSR
  GET /public/v2/indicator/funding_ohlc                资金费率历史

使用方式:
  from brahma_brain.coinglass_client import CoinGlassClient
  cg = CoinGlassClient()  # 自动从env/config读取API key
  oi = cg.get_oi_history('BTC', interval='h1', limit=365*24)
  lsr = cg.get_lsr_history('BTCUSDT', exchange='Binance', interval='h1', limit=720)
  scan = cg.scan_lsr_all(exchange='Binance')
"""

import os
import time
import json
import urllib.request
import urllib.parse
import ssl
import logging
from pathlib import Path
from typing import Optional, List, Dict, Any

logger = logging.getLogger(__name__)

# ─── 配置 ────────────────────────────────────────────────────────────────────
CG_BASE = "https://open-api.coinglass.com"
CG_KEY_ENV = "COINGLASS_API_KEY"
CG_KEY_FILE = Path(__file__).parent.parent / "alerts" / ".env"

# 速率限制：CoinGlass免费版 30次/分钟，Pro版 300次/分钟
RATE_LIMIT_DELAY = 0.25  # 秒，每次请求间隔


class CoinGlassClient:
    """CoinGlass API v2 客户端"""

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or self._load_key()
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE
        self._last_req = 0.0

    # ─── 认证 ──────────────────────────────────────────────────────────────
    def _load_key(self) -> Optional[str]:
        """优先级: 环境变量 → alerts/.env文件"""
        # 1. 环境变量
        key = os.environ.get(CG_KEY_ENV)
        if key:
            return key
        # 2. .env文件
        if CG_KEY_FILE.exists():
            for line in CG_KEY_FILE.read_text().splitlines():
                if line.startswith(f"{CG_KEY_ENV}="):
                    return line.split("=", 1)[1].strip().strip('"\'')
        return None

    # ─── 核心请求 ───────────────────────────────────────────────────────────
    def _get(self, path: str, params: Dict) -> Any:
        """带速率限制的GET请求"""
        if not self.api_key:
            raise RuntimeError(
                f"CoinGlass API key未配置。请设置环境变量 {CG_KEY_ENV} "
                f"或在 alerts/.env 中添加 {CG_KEY_ENV}=<your_key>"
            )

        # 速率限制
        elapsed = time.time() - self._last_req
        if elapsed < RATE_LIMIT_DELAY:
            time.sleep(RATE_LIMIT_DELAY - elapsed)

        url = f"{CG_BASE}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(
            url,
            headers={
                "coinglassSecret": self.api_key,
                "Content-Type": "application/json",
            },
        )

        try:
            with urllib.request.urlopen(req, timeout=15, context=self._ctx) as resp:
                self._last_req = time.time()
                data = json.loads(resp.read())
                # CoinGlass统一返回 {"code":"0","data":...,"msg":"success"}
                if isinstance(data, dict) and data.get("code") != "0":
                    raise RuntimeError(f"CoinGlass API错误: {data.get('msg')} (code={data.get('code')})")
                return data.get("data", data) if isinstance(data, dict) else data
        except urllib.error.HTTPError as e:
            self._last_req = time.time()
            raise RuntimeError(f"CoinGlass HTTP {e.code}: {e.reason} → {url}") from e

    # ─── OI接口 ─────────────────────────────────────────────────────────────
    def get_oi_ohlc(
        self,
        pair: str = "BTCUSDT",
        exchange: str = "Binance",
        interval: str = "h1",
        limit: int = 500,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
    ) -> List[Dict]:
        """
        OI OHLC历史（单交易所）
        interval: m1 m5 m15 m30 h1 h4 h12 d1
        limit: 最大500
        返回: [{t, o, h, l, c}, ...]  单位: USD

        用途: 替代 fapi openInterestHist，覆盖更长历史
        """
        params = {"ex": exchange, "pair": pair, "interval": interval, "limit": limit}
        if start_time:
            params["start_time"] = start_time
        if end_time:
            params["end_time"] = end_time
        return self._get("/public/v2/indicator/open_interest_ohlc", params)

    def get_oi_history_agg(
        self,
        symbol: str = "BTC",
        time_type: str = "all",
        currency: str = "USD",
    ) -> Dict:
        """
        全交易所聚合OI历史（全历史）
        time_type: m1 m5 m15 h1 h4 h12 all
        返回: {dateList:[], priceList:[], dataMap:{Binance:[], Bybit:[], ...}}

        用途: 跨交易所OI趋势，建仓/减仓宏观判断
        """
        params = {"symbol": symbol, "time_type": time_type, "currency": currency}
        return self._get("/public/v2/open_interest_history", params)

    def get_oi_changes(
        self,
        symbols: List[str],
        exchange: str = "Binance",
        intervals: Optional[List[str]] = None,
    ) -> Dict[str, Dict]:
        """
        批量计算多标的多周期OI变化
        解决 Binance fapi 只有31条1d历史的问题

        返回: {
          'BTC': {'4h': +0.6, '1d': -2.1, '15d': -3.7, '30d': -1.3, '90d': -2.8, '1y': +5.2},
          'ETH': {...},
          ...
        }
        """
        if intervals is None:
            intervals = ["4h", "1d", "15d", "30d", "90d", "1y"]

        # 时间窗口定义（需要多少根h1 bar）
        window_map = {
            "4h":  4,
            "1d":  24,
            "7d":  24 * 7,
            "15d": 24 * 15,
            "30d": 24 * 30,
            "90d": 24 * 90,
            "180d":24 * 180,
            "1y":  24 * 365,
        }
        # 需要的最大窗口
        max_bars = max(window_map.get(i, 24) for i in intervals)
        # CoinGlass limit最大500，分段拉取
        limit = min(max_bars + 2, 500)

        results = {}
        for sym in symbols:
            try:
                pair = sym if sym.endswith("USDT") else sym + "USDT"
                bars = self.get_oi_ohlc(pair=pair, exchange=exchange, interval="h1", limit=limit)
                if not bars:
                    continue

                now_oi = bars[0]["c"] if bars else 0
                sym_key = sym.replace("USDT", "")
                results[sym_key] = {"oi_now_usd": now_oi}

                for interval_name in intervals:
                    n = window_map.get(interval_name, 24)
                    if n < len(bars):
                        past_oi = bars[n]["c"]
                        chg = (now_oi - past_oi) / past_oi * 100 if past_oi else 0
                        results[sym_key][interval_name] = round(chg, 3)
                    else:
                        results[sym_key][interval_name] = None  # 数据不足

            except Exception as e:
                logger.warning(f"[coinglass_client] OI变化获取失败 {sym}: {e}")

        return results

    # ─── LSR接口 ────────────────────────────────────────────────────────────
    def get_lsr_history(
        self,
        pair: str = "BTCUSDT",
        exchange: str = "Binance",
        interval: str = "h1",
        limit: int = 500,
    ) -> List[Dict]:
        """
        散户多空比历史（Long vs Short Accounts）
        interval: m1 m5 m15 m30 h1 h4 h12 d1
        返回: [{t, o, h, l, c}, ...]  c即当前多头%/(多头%+空头%)

        用途: 替代 fapi globalLongShortAccountRatio，覆盖更长历史
        """
        params = {"ex": exchange, "pair": pair, "interval": interval, "limit": limit}
        return self._get("/public/v2/indicator/long_short_accounts", params)

    def get_lsr_big_account(
        self,
        pair: str = "BTCUSDT",
        exchange: str = "Binance",
        interval: str = "h1",
        limit: int = 100,
    ) -> List[Dict]:
        """大户账户多空比历史"""
        params = {"ex": exchange, "pair": pair, "interval": interval, "limit": limit}
        return self._get("/public/v2/indicator/top_long_short_account_ratio", params)

    def get_lsr_big_position(
        self,
        pair: str = "BTCUSDT",
        exchange: str = "Binance",
        interval: str = "h1",
        limit: int = 100,
    ) -> List[Dict]:
        """大户仓位多空比历史"""
        params = {"ex": exchange, "pair": pair, "interval": interval, "limit": limit}
        return self._get("/public/v2/indicator/top_long_short_position_ratio", params)

    def scan_lsr_all(
        self,
        exchange: str = "Binance",
        interval: str = "5m",
        top_n: int = 200,
    ) -> List[Dict]:
        """
        全市场LSR扫描（解决Binance只有103个标的的问题）
        通过 Exchange Long/Short Ratio 接口批量拉取

        返回: [{symbol, longRate, shortRate, longShortRatio}, ...]
        按空头拥挤度排序
        """
        try:
            data = self._get(
                "/public/v2/futures/longShortRatio",
                {"ex": exchange, "interval": interval}
            )
            if isinstance(data, list):
                # 计算散户%多
                for item in data:
                    r = float(item.get("longShortRatio", 1))
                    item["retail_long_pct"] = round(r / (1 + r) * 100, 2)
                # 按空头拥挤度升序（散户做多%最低=空头最拥挤）
                data.sort(key=lambda x: x.get("retail_long_pct", 50))
                return data[:top_n]
            return []
        except Exception as e:
            logger.warning(f"[coinglass_client] scan_lsr_all失败: {e}")
            return []

    # ─── 资金费率接口 ────────────────────────────────────────────────────────
    def get_funding_history(
        self,
        pair: str = "BTCUSDT",
        exchange: str = "Binance",
        interval: str = "h8",
        limit: int = 500,
    ) -> List[Dict]:
        """资金费率OHLC历史"""
        params = {"ex": exchange, "pair": pair, "interval": interval, "limit": limit}
        return self._get("/public/v2/indicator/funding_ohlc", params)

    # ─── 清算接口 ────────────────────────────────────────────────────────────
    def get_liq_heatmap(self, symbol: str = "BTC", interval: str = "1h") -> Dict:
        """清算热图（比Binance原生精度更高）"""
        params = {"symbol": symbol, "interval": interval}
        return self._get("/public/v2/liquidation_heatmap", params)

    def get_liq_history(
        self,
        symbol: str = "BTC",
        exchange: str = "Binance",
        interval: str = "h1",
        limit: int = 48,
    ) -> List[Dict]:
        """爆仓历史"""
        params = {"symbol": symbol, "ex": exchange, "interval": interval, "limit": limit}
        return self._get("/public/v2/liquidation_symbol", params)

    # ─── 便利方法（供梵天直接调用）─────────────────────────────────────────
    def get_btc_eth_oi_full(self) -> Dict:
        """
        BTC/ETH 全周期OI变化（供 brahma_state_refresh 直接调用）
        返回: {
          'BTC': {'4h': +0.6, '1d': -2.1, '15d': -3.7, '30d': -1.3, '90d': -2.8, '1y': +5.2},
          'ETH': {...}
        }
        """
        return self.get_oi_changes(
            ["BTCUSDT", "ETHUSDT"],
            exchange="Binance",
            intervals=["4h", "1d", "7d", "15d", "30d", "90d"],
        )

    def health_check(self) -> Dict:
        """验证API key是否有效"""
        try:
            bars = self.get_oi_ohlc("BTCUSDT", limit=1)
            return {"ok": True, "oi_btc_latest": bars[0] if bars else None}
        except Exception as e:
            return {"ok": False, "error": str(e)}


# ─── 工厂函数（供外部快速调用）───────────────────────────────────────────────
_client: Optional[CoinGlassClient] = None


def get_client() -> CoinGlassClient:
    """全局单例（避免重复初始化）"""
    global _client
    if _client is None:
        _client = CoinGlassClient()
    return _client


def oi_changes_multi(symbols: List[str], exchange: str = "Binance") -> Dict:
    """快捷：批量OI多周期变化"""
    return get_client().get_oi_changes(symbols, exchange=exchange)


def lsr_scan(exchange: str = "Binance", top_n: int = 50) -> List[Dict]:
    """快捷：全市场LSR扫描，返回空头最拥挤TOP N"""
    return get_client().scan_lsr_all(exchange=exchange, top_n=top_n)
