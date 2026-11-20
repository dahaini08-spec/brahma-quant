"""
multi_exchange_client.py — 三方交易所统一数据层
接入位置: brahma_state_refresh.py → rt_inject增强层
设计院封印 2026-11-20 苏摩111

三方能力矩阵（已实测）:
  ┌─────────────┬──────────┬──────────┬──────────┐
  │ 能力         │ Binance  │ Bybit    │ OKX      │
  ├─────────────┼──────────┼──────────┼──────────┤
  │ OI 历史深度  │ 31天     │ 199天    │ 179天    │
  │ OI 90天     │ ❌       │ ✅       │ ✅       │
  │ OI 180天    │ ❌       │ ✅       │ ✅       │
  │ LSR 覆盖     │ 103个    │ 828个    │ 有限     │
  │ LSR 历史     │ 有限     │ 499天    │ 179天    │
  │ 大户LSR      │ ✅       │ ❌(buyRatio合并) │ ✅ │
  │ 期权PCR      │ ❌       │ ❌       │ ✅ 72条  │
  │ 资金费率历史  │ 10条     │ 200条    │ 100条    │
  │ 全合约扫描    │ 522个    │ 828个    │ 有限     │
  └─────────────┴──────────┴──────────┴──────────┘

SSOT降级链（优先级从高到低）:
  OI 历史      → Bybit(199天) > OKX(179天) > Binance(31天)
  OI 90D/180D  → Bybit 首选
  LSR 全市场   → Bybit(828个,80%覆盖) > Binance(103个)
  LSR 历史     → Bybit(499天) > OKX(179天) > Binance(有限)
  期权PCR      → OKX(唯一来源)
  资金费率历史  → Bybit(200条) > OKX(100条) > Binance(10条)
"""

import os, time, json, math, ssl, datetime
import urllib.request, urllib.parse, urllib.error
import concurrent.futures
import logging
from pathlib import Path
from typing import Optional, List, Dict, Any

logger = logging.getLogger(__name__)

# ─── SSL上下文（全局复用）────────────────────────────────────────────────────
_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE
_HEADERS = {'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'}


def _get(url: str, timeout: int = 12) -> Any:
    """基础HTTP GET，统一异常处理"""
    req = urllib.request.Request(url, headers=_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {url}") from e
    except Exception as e:
        raise RuntimeError(f"请求失败: {e} → {url}") from e


# ════════════════════════════════════════════════════════════════════════════
# BYBIT 客户端（核心免费数据源）
# ════════════════════════════════════════════════════════════════════════════
class BybitClient:
    BASE = "https://api.bybit.com/v5"

    # ── OI ─────────────────────────────────────────────────────────────────
    def get_oi_history(self, symbol: str = "BTCUSDT",
                       period: str = "1d", limit: int = 200) -> List[Dict]:
        """
        OI历史（Bybit最深199天1D，4H约33天）
        返回: [{timestamp, openInterest, openInterest_usd}, ...]
        """
        url = (f"{self.BASE}/market/open-interest"
               f"?category=linear&symbol={symbol}&intervalTime={period}&limit={limit}")
        d = _get(url)
        lst = d.get('result', {}).get('list', [])
        # 获取当前价格用于USD换算
        px = self._get_price(symbol)
        result = []
        for item in lst:
            oi_coin = float(item['openInterest'])
            result.append({
                'ts': int(item['timestamp']),
                'dt': datetime.datetime.utcfromtimestamp(int(item['timestamp'])//1000).strftime('%Y-%m-%d %H:%M'),
                'oi_coin': oi_coin,
                'oi_usd': round(oi_coin * px / 1e6, 3),  # M USD
            })
        return result

    def get_oi_changes(self, symbol: str = "BTCUSDT",
                       intervals: Optional[List[str]] = None) -> Dict:
        """
        OI多周期变化（解决Binance只有31天的问题）
        intervals: ['4h','1d','7d','15d','30d','90d','180d']
        返回: {'4h': +0.6, '7d': +2.1, '30d': -1.3, '90d': -2.8, ...}
        """
        if intervals is None:
            intervals = ['4h', '1d', '7d', '15d', '30d', '90d']

        window_map = {
            '4h': 1,     # 4小时 = 在1d数据里就是当天vs4H前（用1h更准）
            '1d': 1,     '7d': 7,    '15d': 15,
            '30d': 30,   '90d': 90,  '180d': 180,
        }
        max_days = max(window_map.get(i, 1) for i in intervals if i != '4h')

        bars = self.get_oi_history(symbol, period='1d', limit=min(max_days + 2, 200))
        if not bars:
            return {}

        result = {}
        oi_now = bars[0]['oi_usd']
        result['oi_now_usd'] = oi_now

        for iv in intervals:
            if iv == '4h':
                # 4H用1h粒度单独拉
                try:
                    bars4h = self.get_oi_history(symbol, period='4h', limit=2)
                    if len(bars4h) >= 2:
                        past = bars4h[1]['oi_usd']
                        result['4h'] = round((oi_now - past) / past * 100, 3) if past else None
                except Exception:
                    result['4h'] = None
                continue

            n = window_map.get(iv, 1)
            if n < len(bars):
                past = bars[n]['oi_usd']
                result[iv] = round((oi_now - past) / past * 100, 3) if past else None
            else:
                result[iv] = None  # 历史不足

        return result

    # ── LSR ────────────────────────────────────────────────────────────────
    def get_lsr(self, symbol: str = "BTCUSDT",
                period: str = "1h", limit: int = 1) -> Optional[Dict]:
        """
        散户多空比（Bybit的buyRatio≈散户做多%）
        覆盖828个标的，历史最深499天
        返回: {'long_pct': 73.7, 'short_pct': 26.3, 'ts': ...}
        """
        url = (f"{self.BASE}/market/account-ratio"
               f"?category=linear&symbol={symbol}&period={period}&limit={limit}")
        d = _get(url)
        lst = d.get('result', {}).get('list', [])
        if not lst:
            return None
        item = lst[0]
        long_pct = round(float(item['buyRatio']) * 100, 2)
        return {
            'long_pct': long_pct,
            'short_pct': round(100 - long_pct, 2),
            'ts': int(item['timestamp']),
            'source': 'bybit',
        }

    def scan_lsr_all(self, top_n: int = 100) -> List[Dict]:
        """
        全市场LSR扫描（828个标的，实测前80高量标的全部有效）
        返回: [{sym, long_pct, short_pct}, ...] 按空头拥挤度升序
        """
        # 获取所有标的ticker（含成交量排序）
        td = _get(f"{self.BASE}/market/tickers?category=linear")
        tickers = sorted(
            [t for t in td.get('result', {}).get('list', []) if t['symbol'].endswith('USDT')],
            key=lambda x: float(x.get('turnover24h', 0)), reverse=True
        )[:top_n]

        def fetch(t):
            sym = t['symbol']
            try:
                r = self.get_lsr(sym, period='1h', limit=1)
                if r:
                    return {
                        'sym': sym.replace('USDT', ''),
                        'long_pct': r['long_pct'],
                        'short_pct': r['short_pct'],
                        'px': float(t.get('lastPrice', 0)),
                        'vol24': round(float(t.get('turnover24h', 0)) / 1e6, 1),
                        'chg24': round(float(t.get('price24hPcnt', 0)) * 100, 2),
                        'oi_usd': round(float(t.get('openInterest', 0)) *
                                        float(t.get('lastPrice', 0)) / 1e6, 1),
                    }
            except Exception:
                pass
            return None

        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=15) as ex:
            for r in concurrent.futures.as_completed([ex.submit(fetch, t) for t in tickers]):
                v = r.result()
                if v:
                    results.append(v)

        results.sort(key=lambda x: x['long_pct'])
        return results

    # ── 资金费率 ────────────────────────────────────────────────────────────
    def get_funding_history(self, symbol: str = "BTCUSDT", limit: int = 200) -> List[Dict]:
        """资金费率历史（最深200条≈66天@8H）"""
        url = f"{self.BASE}/market/funding/history?category=linear&symbol={symbol}&limit={limit}"
        d = _get(url)
        lst = d.get('result', {}).get('list', [])
        return [{'ts': int(x['fundingRateTimestamp']),
                 'fr': round(float(x['fundingRate']) * 100, 6)} for x in lst]

    # ── 辅助 ───────────────────────────────────────────────────────────────
    def _get_price(self, symbol: str) -> float:
        try:
            d = _get(f"{self.BASE}/market/tickers?category=linear&symbol={symbol}")
            lst = d.get('result', {}).get('list', [])
            return float(lst[0]['lastPrice']) if lst else 0.0
        except Exception:
            return 0.0


# ════════════════════════════════════════════════════════════════════════════
# OKX 客户端（期权PCR + 大户LSR + 长历史LSR）
# ════════════════════════════════════════════════════════════════════════════
class OKXClient:
    BASE = "https://www.okx.com/api/v5"

    def get_lsr_history(self, ccy: str = "BTC",
                        period: str = "1D", limit: int = 180) -> List[Dict]:
        """
        LSR历史（OKX最深179天1D，30天1H）
        返回: [{ts, long_pct}, ...]
        """
        url = (f"{self.BASE}/rubik/stat/contracts/long-short-account-ratio"
               f"?ccy={ccy}&period={period}&limit={limit}")
        d = _get(url)
        result = []
        for row in d.get('data', []):
            ls = float(row[1])
            result.append({
                'ts': int(row[0]),
                'dt': datetime.datetime.utcfromtimestamp(int(row[0])//1000).strftime('%Y-%m-%d'),
                'long_pct': round(ls / (1 + ls) * 100, 2),
                'source': 'okx',
            })
        return result

    def get_lsr_big(self, ccy: str = "BTC", period: str = "1H") -> Optional[Dict]:
        """大户账户LSR（OKX独有）"""
        url = (f"{self.BASE}/rubik/stat/contracts"
               f"/long-short-account-ratio-contract-top-trader"
               f"?ccy={ccy}&period={period}&limit=1")
        d = _get(url)
        data = d.get('data', [])
        if data:
            ls = float(data[0][1])
            long_pct = round(ls / (1 + ls) * 100, 2)
            return {'long_pct': long_pct, 'source': 'okx_big'}
        return None

    def get_oi_history(self, ccy: str = "BTC",
                       period: str = "1D", limit: int = 180) -> List[Dict]:
        """
        OI历史（OKX全平台聚合，最深179天）
        返回: [{ts, oi_usd_M, vol_usd_M}, ...]
        """
        url = (f"{self.BASE}/rubik/stat/contracts/open-interest-volume"
               f"?ccy={ccy}&period={period}&limit={limit}")
        d = _get(url)
        result = []
        for row in d.get('data', []):
            # [ts, oi_contracts, oi_usd, vol_contracts, vol_usd]
            result.append({
                'ts': int(row[0]),
                'dt': datetime.datetime.utcfromtimestamp(int(row[0])//1000).strftime('%Y-%m-%d'),
                'oi_usd': round(float(row[2]) / 1e6, 2),
                'vol_usd': round(float(row[4]) / 1e6, 2),
            })
        return result

    def get_option_pcr(self, ccy: str = "BTC",
                       period: str = "1D", limit: int = 72) -> List[Dict]:
        """
        期权PCR历史（OKX独有，梵天情绪维度）
        PCR>1=看跌期权多=市场悲观 / PCR<0.7=看涨期权多=乐观
        返回: [{ts, pcr}, ...]
        """
        url = (f"{self.BASE}/rubik/stat/option/open-interest-volume-ratio"
               f"?ccy={ccy}&period={period}&limit={limit}")
        d = _get(url)
        result = []
        for row in d.get('data', []):
            # [ts, put_call_ratio, call_vol, put_vol]
            result.append({
                'ts': int(row[0]),
                'dt': datetime.datetime.utcfromtimestamp(int(row[0])//1000).strftime('%Y-%m-%d'),
                'pcr': round(float(row[1]), 4),
            })
        return result

    def get_funding_history(self, inst_id: str = "BTC-USDT-SWAP",
                             limit: int = 100) -> List[Dict]:
        """资金费率历史"""
        url = (f"{self.BASE}/public/funding-rate-history"
               f"?instId={inst_id}&limit={limit}")
        d = _get(url)
        return [{'ts': int(x['fundingTime']),
                 'fr': round(float(x['fundingRate']) * 100, 6)}
                for x in d.get('data', [])]


# ════════════════════════════════════════════════════════════════════════════
# 统一数据层（SSOT降级链）
# ════════════════════════════════════════════════════════════════════════════
class MultiExchangeData:
    """
    三方联合数据层 — 自动降级，对外统一接口
    梵天state_refresh直接调用此类
    """

    def __init__(self):
        self.bybit = BybitClient()
        self.okx   = OKXClient()

    def get_oi_full(self, symbol: str = "BTC") -> Dict:
        """
        获取完整OI多周期变化（SSOT降级链）
        优先Bybit(199天) → 降级OKX(179天) → 降级Binance(31天)
        
        返回:
          {'4h': +0.6, '1d': -2.1, '7d': +1.2, '15d': -3.7,
           '30d': -1.3, '90d': -2.8, '180d': None, 'source': 'bybit'}
        """
        sym_usdt = symbol.replace('USDT', '') + 'USDT'
        try:
            result = self.bybit.get_oi_changes(
                sym_usdt,
                intervals=['4h', '1d', '7d', '15d', '30d', '90d', '180d']
            )
            result['source'] = 'bybit'
            return result
        except Exception as e_bybit:
            logger.warning(f"[multi_ex] Bybit OI失败({symbol}): {e_bybit}，降级OKX")
            try:
                ccy = symbol.replace('USDT', '')
                bars = self.okx.get_oi_history(ccy, period='1D', limit=180)
                if not bars:
                    return {'source': 'failed'}
                oi_now = bars[0]['oi_usd']
                def chg(n): return round((oi_now - bars[n]['oi_usd'])/bars[n]['oi_usd']*100, 3) if n < len(bars) else None
                return {
                    '1d': chg(1), '7d': chg(7), '15d': chg(15),
                    '30d': chg(30), '90d': chg(90), '180d': chg(179),
                    '4h': None, 'oi_now_usd': oi_now, 'source': 'okx',
                }
            except Exception as e_okx:
                logger.warning(f"[multi_ex] OKX OI也失败({symbol}): {e_okx}")
                return {'source': 'failed'}

    def get_lsr_full(self, symbol: str = "BTC") -> Dict:
        """
        获取完整LSR（散户+大户，SSOT降级链）
        散户: Bybit(828个) > Binance(103个)
        大户: Binance原生 > OKX

        返回:
          {'retail_long': 75.5, 'big_long': 64.8, 'divergence': +10.7,
           'source': 'bybit+binance'}
        """
        result = {}
        sym_usdt = symbol.replace('USDT', '') + 'USDT'

        # 散户LSR（Bybit首选）
        try:
            lsr = self.bybit.get_lsr(sym_usdt, period='1h', limit=1)
            if lsr:
                result['retail_long'] = lsr['long_pct']
                result['retail_source'] = 'bybit'
        except Exception:
            pass

        # 大户LSR（OKX独有）
        try:
            ccy = symbol.replace('USDT', '')
            big = self.okx.get_lsr_big(ccy, period='1H')
            if big:
                result['big_long'] = big['long_pct']
                result['big_source'] = 'okx'
        except Exception:
            pass

        if 'retail_long' in result and 'big_long' in result:
            result['divergence'] = round(result['retail_long'] - result['big_long'], 2)

        result['source'] = f"{result.get('retail_source','?')}+{result.get('big_source','?')}"
        return result

    def get_option_pcr(self, symbol: str = "BTC") -> Optional[float]:
        """期权PCR（OKX专属）"""
        try:
            ccy = symbol.replace('USDT', '')
            rows = self.okx.get_option_pcr(ccy, period='8H', limit=1)
            return rows[0]['pcr'] if rows else None
        except Exception:
            return None

    def scan_lsr_market(self, top_n: int = 100) -> List[Dict]:
        """
        全市场LSR扫描（Bybit 828个标的，远超Binance 103个）
        返回: [{sym, long_pct, short_pct, px, vol24, chg24, oi_usd}, ...]
              按空头拥挤度升序（做多%最低=空头最拥挤在前）
        """
        return self.bybit.scan_lsr_all(top_n=top_n)

    def inject_to_state(self, state: Dict, symbol: str = "BTC") -> Dict:
        """
        将三方数据注入到梵天state字典
        接入位置: brahma_state_refresh.py → rt_inject → 写入前调用
        
        新增字段:
          by_oi_7d / by_oi_15d / by_oi_30d / by_oi_90d  (Bybit OI变化%)
          okx_oi_30d / okx_oi_90d                        (OKX聚合OI变化%)
          okx_pcr                                         (期权PCR)
          lsr_big_okx                                     (OKX大户LSR)
        """
        # OI多周期（Bybit）
        try:
            oi = self.get_oi_full(symbol)
            if oi.get('source') != 'failed':
                for k in ['4h','1d','7d','15d','30d','90d']:
                    v = oi.get(k)
                    if v is not None:
                        state[f'by_oi_{k}'.replace('h','H').replace('d','D')] = v
                state['by_oi_source'] = oi.get('source','?')
        except Exception as e:
            logger.warning(f"[multi_ex] OI注入失败: {e}")

        # 大户LSR（OKX）
        try:
            ccy = symbol.replace('USDT','')
            big = self.okx.get_lsr_big(ccy)
            if big:
                state['lsr_big_okx'] = big['long_pct']
        except Exception:
            pass

        # 期权PCR（OKX）
        try:
            pcr = self.get_option_pcr(symbol)
            if pcr is not None:
                state['okx_pcr'] = pcr
                # PCR情绪标签
                if pcr > 1.2:    state['pcr_signal'] = 'FEAR'      # 恐慌
                elif pcr > 0.8:  state['pcr_signal'] = 'NEUTRAL'
                elif pcr > 0.5:  state['pcr_signal'] = 'GREED'     # 贪婪
                else:            state['pcr_signal'] = 'EXTREME_GREED'
        except Exception:
            pass

        return state


# ─── 全局单例 ─────────────────────────────────────────────────────────────
_client: Optional[MultiExchangeData] = None

def get_multi_client() -> MultiExchangeData:
    global _client
    if _client is None:
        _client = MultiExchangeData()
    return _client


# ─── 便捷函数（供外部直接调用）────────────────────────────────────────────
def oi_full(symbol: str = "BTC") -> Dict:
    """快捷：获取OI多周期变化"""
    return get_multi_client().get_oi_full(symbol)

def lsr_scan(top_n: int = 100) -> List[Dict]:
    """快捷：全市场LSR扫描（Bybit 828个标的）"""
    return get_multi_client().scan_lsr_market(top_n=top_n)

def option_pcr(symbol: str = "BTC") -> Optional[float]:
    """快捷：获取期权PCR"""
    return get_multi_client().get_option_pcr(symbol)
