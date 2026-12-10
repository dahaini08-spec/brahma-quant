"""
brahma_orderbook.py — L2订单簿深度分析
[梵天300-Phase1 2026-12-10 苏摩111]

职责: 实时L2盘口分析 → 买卖墙/撤单速度/深度厚度
接入: brahma-event-trigger 每5min调用
输出: data/orderbook_state.json

设计原则:
  - 新建独立文件，主链禁止修改
  - <250行
"""
import json, time, sys
import urllib.request
from pathlib import Path

BASE      = Path(__file__).parent.parent
OB_PATH   = BASE / 'data' / 'orderbook_state.json'
FAPI      = 'https://fapi.binance.com'
SYMBOLS   = ['BTC', 'ETH']

WALL_RATIO     = 3.0   # 单价位挂单量>均值3倍=大单墙
DEPTH_LEVELS   = [0.5, 1.0, 2.0]  # 分析深度百分比


def _fetch(url, default=None):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except Exception as e:
        print(f'[ob] fetch_err: {e}')
        return default if default is not None else {}


def analyze_orderbook(sym: str) -> dict:
    fsym = f'{sym.upper()}USDT'

    # 拉L2深度（500档）
    ob = _fetch(f'{FAPI}/fapi/v1/depth?symbol={fsym}&limit=500', {})
    if not ob:
        return {'sym': sym, 'err': 'fetch_fail', 'ts': time.time()}

    px = float(_fetch(f'{FAPI}/fapi/v1/ticker/price?symbol={fsym}', {}).get('price', 0))
    if not px:
        return {'sym': sym, 'err': 'price_fail', 'ts': time.time()}

    bids = [(float(p), float(q)) for p, q in ob.get('bids', [])]
    asks = [(float(p), float(q)) for p, q in ob.get('asks', [])]

    if not bids or not asks:
        return {'sym': sym, 'err': 'empty_ob', 'ts': time.time()}

    # 深度厚度（各档位）
    depth = {}
    for pct in DEPTH_LEVELS:
        bid_lo = px * (1 - pct / 100)
        ask_hi = px * (1 + pct / 100)
        # 买单: 价格在[bid_lo, px]之间（当前价以下的支撑挡）
        # 卖单: 价格在[px, ask_hi]之间（当前价以上的压力簿）
        bid_vol = sum(q for p, q in bids if bid_lo <= p <= px)
        ask_vol = sum(q for p, q in asks if px <= p <= ask_hi)
        bid_usd = sum(p * q for p, q in bids if bid_lo <= p <= px)
        ask_usd = sum(p * q for p, q in asks if px <= p <= ask_hi)
        ratio   = round(bid_vol / ask_vol, 3) if ask_vol > 0 else 0
        depth[f'{pct}pct'] = {
            'bid_vol': round(bid_vol, 2),
            'ask_vol': round(ask_vol, 2),
            'bid_usd_m': round(bid_usd / 1e6, 2),
            'ask_usd_m': round(ask_usd / 1e6, 2),
            'ratio': ratio,   # >1=买方厚 <1=卖方厚
        }

    # 大单墙检测（买方）
    if bids:
        avg_bid_q = sum(q for _, q in bids[:100]) / 100
        buy_walls = [(p, q) for p, q in bids[:100] if q > avg_bid_q * WALL_RATIO]
        buy_walls.sort(key=lambda x: x[1], reverse=True)
        top_buy_wall  = buy_walls[0] if buy_walls else (0, 0)
    else:
        buy_walls = []; top_buy_wall = (0, 0)

    # 大单墙检测（卖方）
    if asks:
        avg_ask_q = sum(q for _, q in asks[:100]) / 100
        sell_walls = [(p, q) for p, q in asks[:100] if q > avg_ask_q * WALL_RATIO]
        sell_walls.sort(key=lambda x: x[1], reverse=True)
        top_sell_wall = sell_walls[0] if sell_walls else (0, 0)
    else:
        sell_walls = []; top_sell_wall = (0, 0)

    # 盘口偏向信号
    d1 = depth.get('1.0pct', {})
    ratio_1pct = d1.get('ratio', 1.0)
    if ratio_1pct > 1.5:
        ob_signal = 'BUY_WALL'
        ob_emoji  = '🟢'
        ob_desc   = f'1%深度买方{ratio_1pct:.2f}x=强支撑'
    elif ratio_1pct < 0.67:
        ob_signal = 'SELL_WALL'
        ob_emoji  = '🔴'
        ob_desc   = f'1%深度卖方{1/ratio_1pct:.2f}x=强压力'
    else:
        ob_signal = 'BALANCED'
        ob_emoji  = '⚪'
        ob_desc   = f'1%深度均衡({ratio_1pct:.2f})'

    result = {
        'sym':            sym,
        'price':          px,
        'ob_signal':      ob_signal,
        'ob_emoji':       ob_emoji,
        'ob_desc':        ob_desc,
        'depth':          depth,
        'top_buy_wall':   {'price': top_buy_wall[0], 'qty': round(top_buy_wall[1], 2)},
        'top_sell_wall':  {'price': top_sell_wall[0], 'qty': round(top_sell_wall[1], 2)},
        'n_buy_walls':    len(buy_walls),
        'n_sell_walls':   len(sell_walls),
        'ts':             time.time(),
        'updated_at':     time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
    }

    print(f'[ob] {sym}: {ob_emoji} {ob_signal} '
          f'1%ratio={ratio_1pct:.2f} '
          f'买墙${top_buy_wall[0]:,.0f}×{top_buy_wall[1]:.1f} '
          f'卖墙${top_sell_wall[0]:,.0f}×{top_sell_wall[1]:.1f}')
    return result


def run_all() -> dict:
    state = {}
    if OB_PATH.exists():
        try: state = json.loads(OB_PATH.read_text())
        except: state = {}

    results = {}
    for sym in SYMBOLS:
        try:
            d = analyze_orderbook(sym)
            results[sym] = d
            state[sym]   = d
        except Exception as e:
            print(f'[ob] {sym} err: {e}')

    state['ts'] = time.time()
    tmp = OB_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    tmp.replace(OB_PATH)
    return results


def read_orderbook(sym: str) -> dict:
    try:
        if not OB_PATH.exists(): return {}
        d   = json.loads(OB_PATH.read_text())
        age = time.time() - float(d.get('ts', 0))
        if age > 600: return {}
        return d.get(sym.upper(), {})
    except: return {}


if __name__ == '__main__':
    run_all()
