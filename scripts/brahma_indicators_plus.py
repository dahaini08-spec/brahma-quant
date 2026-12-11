"""
brahma_indicators_plus.py — P1扩展指标模块
[梵天300-P1 2026-12-11 苏摩111]

新增三个上轮遗漏的权威指标：
  1. StochRSI多周期（1H/4H）
  2. OI多周期趋势（15M/1H/4H）
  3. 清算地图摘要接入（liq_map最近3层）

接入位置: brahma_signal_live.py 调用并写入SSOT
独立文件 · 主链不动 · <120行
"""
import json, time, urllib.request, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))


def _fetch(url: str):
    return json.loads(urllib.request.urlopen(url, timeout=6).read())


def _rsi_series(closes: list, p: int = 14) -> list:
    out = []
    for i in range(p, len(closes)):
        d = [closes[j] - closes[j-1] for j in range(i-p+1, i+1)]
        g = [max(0, x) for x in d]; l = [max(0, -x) for x in d]
        ag = sum(g)/p; al = sum(l)/p
        out.append(round(100 - 100/(1+ag/al), 1) if al > 0 else 100.0)
    return out


def calc_stoch_rsi(sym: str, interval: str, k_period: int = 14, stoch_period: int = 14) -> dict:
    """计算StochRSI"""
    lim = k_period + stoch_period + 10
    k = _fetch(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={interval}&limit={lim}')
    closes = [float(x[4]) for x in k]
    rsi_vals = _rsi_series(closes, k_period)
    if len(rsi_vals) < stoch_period:
        return {'stoch_rsi': 50.0, 'rsi': 50.0, 'signal': 'NEUTRAL'}
    rsi_now = rsi_vals[-1]
    rsi_min = min(rsi_vals[-stoch_period:])
    rsi_max = max(rsi_vals[-stoch_period:])
    stoch = round((rsi_now - rsi_min) / (rsi_max - rsi_min) * 100, 1) if rsi_max > rsi_min else 50.0
    signal = 'OVERSOLD' if stoch < 20 else ('OVERBOUGHT' if stoch > 80 else 'NEUTRAL')
    return {'stoch_rsi': stoch, 'rsi': rsi_now, 'signal': signal, 'interval': interval}


def calc_oi_trend(sym: str) -> dict:
    """OI多周期趋势（15M/1H/4H）"""
    result = {}
    for period, lim in [('15m', 8), ('1h', 6), ('4h', 6)]:
        oi = _fetch(f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}USDT&period={period}&limit={lim}')
        vals = [float(x['sumOpenInterest']) for x in oi]
        total_chg = round((vals[-1] - vals[0]) / vals[0] * 100, 3)
        last_chg  = round((vals[-1] - vals[-2]) / vals[-2] * 100, 3) if len(vals) > 1 else 0
        trend = 'ADD_LONG' if total_chg > 0.3 else ('UNWIND' if total_chg < -0.3 else 'NEUTRAL')
        result[period] = {'chg': total_chg, 'last': last_chg, 'trend': trend}
    # 多周期共识
    trends = [result[p]['trend'] for p in ['15m','1h','4h']]
    consensus = 'ADD_LONG' if trends.count('ADD_LONG') >= 2 else ('UNWIND' if trends.count('UNWIND') >= 2 else 'MIXED')
    result['consensus'] = consensus
    return result


def get_liq_summary(sym: str) -> dict:
    """从liq_map.json读取清算摘要"""
    liq_path = BASE / 'data' / 'brahma_liq_map.json'
    if not liq_path.exists():
        return {}
    try:
        data = json.loads(liq_path.read_text())
        d = data.get(sym, {})
        return {
            'nearest_up': d.get('nearest_up', {}),
            'nearest_dn': d.get('nearest_dn', {}),
            'up_layers': d.get('up', [])[:3],
            'dn_layers': d.get('dn', [])[:3],
        }
    except:
        return {}


def calc_toxic_score(sym: str) -> dict:
    """[梵天300-P2 2026-12-11 苏摩111]
    Toxic Flow近似算法: OI骤降+Taker极值+CVD单向突破
    对标KingFisher TOXSCORE 0~100
    >60=清算释放完毕=反弹信号
    """
    try:
        # OI骤降量（近8根15M）
        oi15 = _fetch(f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}USDT&period=15m&limit=8')
        oi_v = [float(x['sumOpenInterest']) for x in oi15]
        # 找最大骤降幅度
        drops = [(oi_v[i]-oi_v[i-1])/oi_v[i-1]*100 for i in range(1, len(oi_v))]
        worst_drop = min(drops)  # 最大跌幅（负数）
        oi_score = min(40, max(0, abs(worst_drop) * 40)) if worst_drop < -0.1 else 0

        # Taker极值（10根15M）
        tk15 = _fetch(f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={sym}USDT&period=15m&limit=10')
        takers = [float(x['buySellRatio']) for x in tk15]
        max_taker = max(takers); min_taker = min(takers)
        # Taker单向极端度
        if max_taker > 1.5:   taker_score = min(30, (max_taker - 1.0) * 30)
        elif min_taker < 0.6: taker_score = min(30, (1.0 - min_taker) * 30)
        else:                 taker_score = 0

        # CVD单向突破（从 state）
        sp = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
        st = json.loads(sp.read_text()) if sp.exists() else {}
        cvd1h = abs(float(st.get('cvd_1h', 0) or 0))
        atr1h = float(st.get('atr_1h', 1) or 1)
        # CVD超过2個ATR属于单向突破
        cvd_score = min(30, (cvd1h / (atr1h * 2)) * 30) if cvd1h > 0 else 0

        total = round(oi_score + taker_score + cvd_score, 1)
        level = '🔴高毒性清算' if total > 60 else ('🟡中等' if total > 30 else '🟢正常')

        return {
            'toxic_score':  total,
            'oi_score':     round(oi_score, 1),
            'taker_score':  round(taker_score, 1),
            'cvd_score':    round(cvd_score, 1),
            'worst_drop':   round(worst_drop, 3),
            'max_taker':    round(max_taker, 3),
            'level':        level,
            'signal':       'RELEASE' if total > 60 else ('WARN' if total > 30 else 'NORMAL'),
        }
    except Exception as e:
        return {'toxic_score': 0, 'level': '⚠️计算失败', 'err': str(e)}


def run_all(sym: str) -> dict:
    """返回P1全量扩展指标（含Toxic Flow）"""
    result = {}
    result['stoch_1h'] = calc_stoch_rsi(sym, '1h')
    result['stoch_4h'] = calc_stoch_rsi(sym, '4h')
    result['oi_trend'] = calc_oi_trend(sym)
    result['liq_summary'] = get_liq_summary(sym)
    result['toxic_flow'] = calc_toxic_score(sym)  # [P2新增]
    result['ts'] = time.time()
    return result


def render_p1_block(sym: str, p1: dict) -> str:
    """渲染P1指标文字块"""
    lines = [f'{"─"*44}', f'📊 {sym} P1扩展指标']

    # StochRSI
    s1h = p1.get('stoch_1h', {}); s4h = p1.get('stoch_4h', {})
    s1h_lbl = '🔴超卖' if s1h.get('stoch_rsi', 50) < 20 else ('🟢超买' if s1h.get('stoch_rsi', 50) > 80 else '⚪')
    s4h_lbl = '🔴超卖' if s4h.get('stoch_rsi', 50) < 20 else ('🟢超买' if s4h.get('stoch_rsi', 50) > 80 else '⚪')
    lines.append(f'StochRSI: 1H={s1h.get("stoch_rsi",50)}{s1h_lbl}  4H={s4h.get("stoch_rsi",50)}{s4h_lbl}')

    # OI趋势
    oi = p1.get('oi_trend', {})
    cons = oi.get('consensus', 'MIXED')
    cons_icon = '🟢加仓' if cons == 'ADD_LONG' else ('🔴减仓' if cons == 'UNWIND' else '⚪混合')
    lines.append(f'OI趋势: 15M={oi.get("15m",{}).get("chg",0):+.3f}% 1H={oi.get("1h",{}).get("chg",0):+.3f}% 4H={oi.get("4h",{}).get("chg",0):+.3f}% → {cons_icon}')

    # 清算
    liq = p1.get('liq_summary', {})
    nu = liq.get('nearest_up', {}); nd = liq.get('nearest_dn', {})
    if nu and nd:
        fmt = 0 if sym == 'BTC' else 2
        lines.append(f'清算: ↑${nu.get("price",0):,.{fmt}f}(+{nu.get("dist_pct",0)}%) ↓${nd.get("price",0):,.{fmt}f}(-{nd.get("dist_pct",0)}%)')

    lines.append(f'{"─"*44}')
    return '\n'.join(lines)


if __name__ == '__main__':
    for sym in ['BTC', 'ETH']:
        p1 = run_all(sym)
        print(render_p1_block(sym, p1))
        print()
