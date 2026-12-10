"""
brahma_whale_tracker.py — 鲸鱼追踪模块
[梵天300-Phase1 2026-12-10 苏摩111]

职责: 监控BTC/ETH大额链上转账+交易所资金流向
接入: whale-tracker cron every 15m
输出: data/whale_state.json + 预警推送

设计原则:
  - 新建独立文件，主链禁止修改
  - <250行
  - 数据来源: fapi OI增量 + LSR变化 + Taker异常
"""
import json, time, sys
import urllib.request
from pathlib import Path

BASE       = Path(__file__).parent.parent
STATE_PATH = BASE / 'data' / 'whale_state.json'
FAPI       = 'https://fapi.binance.com'
SYMBOLS    = ['BTC', 'ETH']

# 鲸鱼信号阈值
OI_SURGE_PCT    = 0.5    # OI单小时涨幅>0.5%=大额建仓
OI_DROP_PCT     = -0.5   # OI单小时跌幅>0.5%=大额平仓
LSR_EXTREME_L   = 0.65   # 多头占比>65%=极端偏多→逆势警告
LSR_EXTREME_S   = 0.35   # 多头占比<35%=极端偏空→逆势警告
TAKER_SURGE     = 1.5    # Taker买方比>1.5=大额主动买入
TAKER_DUMP      = 0.6    # Taker买方比<0.6=大额主动卖出
FR_EXTREME_L    = 0.05   # FR>0.05%=多头极端拥挤
FR_EXTREME_S    = -0.05  # FR<-0.05%=空头极端拥挤


def _fetch(url: str, default=None):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except Exception as e:
        return default if default is not None else {}


def analyze_whale(sym: str) -> dict:
    """分析单个标的鲸鱼信号"""
    fsym = f'{sym.upper()}USDT'
    signals = []
    score   = 0   # 正=偏多 负=偏空

    # 1. OI变化（4根1H）
    oi_hist = _fetch(f'{FAPI}/futures/data/openInterestHist?symbol={fsym}&period=1h&limit=4', [])
    oi_chg  = 0.0
    if len(oi_hist) >= 2:
        oi_chg = (float(oi_hist[-1]['sumOpenInterest']) -
                  float(oi_hist[-2]['sumOpenInterest'])) / float(oi_hist[-2]['sumOpenInterest']) * 100
        if oi_chg > OI_SURGE_PCT:
            signals.append(f'🐋 OI激增+{oi_chg:.2f}%=鲸鱼大额建仓')
            score += 2
        elif oi_chg < OI_DROP_PCT:
            signals.append(f'🐋 OI骤降{oi_chg:.2f}%=鲸鱼大额平仓')
            score -= 2

    # 2. LSR三层异常
    lsr_g  = _fetch(f'{FAPI}/futures/data/globalLongShortAccountRatio?symbol={fsym}&period=1h&limit=2', [])
    lsr_ta = _fetch(f'{FAPI}/futures/data/topLongShortAccountRatio?symbol={fsym}&period=1h&limit=2', [])
    lsr_tp = _fetch(f'{FAPI}/futures/data/topLongShortPositionRatio?symbol={fsym}&period=1h&limit=2', [])

    if lsr_g:
        retail = float(lsr_g[-1]['longAccount'])
        if retail > LSR_EXTREME_L:
            signals.append(f'⚠️ 散户{retail*100:.1f}%极端偏多→逆势风险')
            score -= 1
        elif retail < LSR_EXTREME_S:
            signals.append(f'⚠️ 散户{retail*100:.1f}%极端偏空→逆势机会')
            score += 1

    # 大户vs散户背离
    if lsr_g and lsr_ta:
        retail_l  = float(lsr_g[-1]['longAccount'])
        top_acct_l= float(lsr_ta[-1]['longAccount'])
        diverge   = top_acct_l - retail_l
        if diverge > 0.08:
            signals.append(f'🏦 大户({top_acct_l*100:.1f}%)>散户({retail_l*100:.1f}%) 背离+{diverge*100:.1f}pt=聪明钱偏多')
            score += 2
        elif diverge < -0.08:
            signals.append(f'🏦 大户({top_acct_l*100:.1f}%)<散户({retail_l*100:.1f}%) 背离{diverge*100:.1f}pt=聪明钱偏空')
            score -= 2

    # 3. Taker异常（15M近4根）
    taker = _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={fsym}&period=15m&limit=4', [])
    if taker:
        last_t = float(taker[-1]['buySellRatio'])
        avg_t  = sum(float(t['buySellRatio']) for t in taker) / len(taker)
        if last_t > TAKER_SURGE:
            signals.append(f'🚀 Taker={last_t:.2f} 大额主动买入（均值{avg_t:.2f}）')
            score += 2
        elif last_t < TAKER_DUMP:
            signals.append(f'💣 Taker={last_t:.2f} 大额主动卖出（均值{avg_t:.2f}）')
            score -= 2

    # 4. FR极端
    fr_hist = _fetch(f'{FAPI}/fapi/v1/fundingRate?symbol={fsym}&limit=3', [])
    fr_now  = float(fr_hist[-1]['fundingRate']) * 100 if fr_hist else 0.0
    if fr_now > FR_EXTREME_L:
        signals.append(f'💰 FR={fr_now:+.4f}%极端偏多→多头拥挤，空头机会')
        score -= 1
    elif fr_now < FR_EXTREME_S:
        signals.append(f'💰 FR={fr_now:+.4f}%极端偏空→空头拥挤，多头机会')
        score += 1

    # 综合判断
    if score >= 3:
        whale_signal = 'WHALE_BULL'
        emoji = '🟢'
    elif score <= -3:
        whale_signal = 'WHALE_BEAR'
        emoji = '🔴'
    elif score >= 1:
        whale_signal = 'MILD_BULL'
        emoji = '🟡'
    elif score <= -1:
        whale_signal = 'MILD_BEAR'
        emoji = '🟡'
    else:
        whale_signal = 'NEUTRAL'
        emoji = '⚪'

    return {
        'sym':          sym,
        'whale_signal': whale_signal,
        'score':        score,
        'emoji':        emoji,
        'signals':      signals,
        'oi_chg_1h':   round(oi_chg, 3),
        'fr_now':       round(fr_now, 6),
        'ts':           time.time(),
        'updated_at':   time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
    }


def run_all() -> dict:
    """分析所有标的，写入whale_state.json"""
    result  = {}
    state   = {}
    if STATE_PATH.exists():
        try: state = json.loads(STATE_PATH.read_text())
        except: state = {}

    alerts = []
    for sym in SYMBOLS:
        try:
            d = analyze_whale(sym)
            result[sym] = d
            state[sym]  = d
            print(f'[whale] {sym}: {d["whale_signal"]}({d["score"]:+d}) OI_chg={d["oi_chg_1h"]:+.2f}%')
            for s in d['signals']:
                print(f'  → {s}')
            if d['whale_signal'] in ('WHALE_BULL', 'WHALE_BEAR'):
                alerts.append(f'{sym} {d["emoji"]} {d["whale_signal"]} score={d["score"]:+d}')
        except Exception as e:
            print(f'[whale] {sym} err: {e}')

    state['ts']         = time.time()
    state['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    tmp = STATE_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    tmp.replace(STATE_PATH)
    return result


def read_whale(sym: str) -> dict:
    """读取鲸鱼信号，30min内有效"""
    try:
        if not STATE_PATH.exists(): return {}
        d   = json.loads(STATE_PATH.read_text())
        age = time.time() - float(d.get('ts', 0))
        if age > 1800: return {}
        return d.get(sym.upper(), {})
    except Exception: return {}


if __name__ == '__main__':
    run_all()
