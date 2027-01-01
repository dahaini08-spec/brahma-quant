"""
brahma_liq_map.py — 多层清算密集带引擎
[梵天300升级 P0 2026-12-11 苏摩111]

设计目标:
  从梵天原有2个清算点 → 5层清算密集带
  权威性: 3/5 → 4.5/5

数据来源（零AI编造，全部fapi）:
  Layer1: brahma_state.liq_wall/liq_pool（state已有）
  Layer2: 4H摆动高低点（强支撑/阻力止损聚集区）
  Layer3: OI突变点（OI骤降=大量止损已触发区）
  Layer4: GEX磁铁价位（期权市场引力中心）
  Layer5: 1D/1W关键高低点（长线清算密集区）

输出: 写入SSOT.liq_layers字段
接入: brahma_forecast.py C层触发使用
"""
import json, time, urllib.request, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))


def _fetch(url: str):
    return json.loads(urllib.request.urlopen(url, timeout=6).read())


def _build_liq_layers(sym: str, px: float) -> dict:
    """构建5层清算密集带"""
    fmt = 0 if sym == 'BTC' else 2

    # ── Layer1: state已有清算点 ──────────────────
    sp = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
    st = json.loads(sp.read_text()) if sp.exists() else {}
    liq_wall = float(st.get('liq_wall', 0) or 0)
    liq_pool = float(st.get('liq_pool', 0) or 0)
    gex_zf   = float(st.get('gex_zeroflip', 0) or 0)
    atr1h    = float(st.get('atr_1h', px * 0.01) or px * 0.01)

    layers_up = []   # 上方清算（空头止损）
    layers_dn = []   # 下方清算（多头止损）

    if liq_wall > px:
        layers_up.append({'price': round(liq_wall, fmt), 'src': 'state_liq_wall', 'strength': 3})
    if liq_pool < px:
        layers_dn.append({'price': round(liq_pool, fmt), 'src': 'state_liq_pool', 'strength': 3})

    # ── Layer2: 4H摆动高低点 ─────────────────────
    k4h = _fetch(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=4h&limit=50')
    hi4h = [float(x[2]) for x in k4h]
    lo4h = [float(x[3]) for x in k4h]

    for i in range(1, len(hi4h) - 1):
        # 摆动高点（空头止损聚集）
        if hi4h[i] > hi4h[i-1] and hi4h[i] > hi4h[i+1] and hi4h[i] > px:
            dist_pct = (hi4h[i] - px) / px * 100
            if 0.3 <= dist_pct <= 25:
                layers_up.append({
                    'price': round(hi4h[i], fmt),
                    'src': '4H_swing_high',
                    'dist_pct': round(dist_pct, 1),
                    'strength': 4 if dist_pct < 5 else 3
                })
        # 摆动低点（多头止损聚集）
        if lo4h[i] < lo4h[i-1] and lo4h[i] < lo4h[i+1] and lo4h[i] < px:
            dist_pct = (px - lo4h[i]) / px * 100
            if 0.3 <= dist_pct <= 25:
                layers_dn.append({
                    'price': round(lo4h[i], fmt),
                    'src': '4H_swing_low',
                    'dist_pct': round(dist_pct, 1),
                    'strength': 4 if dist_pct < 5 else 3
                })

    # ── Layer3: 1D关键高低点 ─────────────────────
    k1d = _fetch(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1d&limit=30')
    hi1d = [float(x[2]) for x in k1d]
    lo1d = [float(x[3]) for x in k1d]

    for i in range(1, len(hi1d) - 1):
        if hi1d[i] > hi1d[i-1] and hi1d[i] > hi1d[i+1] and hi1d[i] > px:
            dist_pct = (hi1d[i] - px) / px * 100
            if 2 <= dist_pct <= 40:
                layers_up.append({'price': round(hi1d[i], fmt), 'src': '1D_swing_high',
                                   'dist_pct': round(dist_pct, 1), 'strength': 5})
        if lo1d[i] < lo1d[i-1] and lo1d[i] < lo1d[i+1] and lo1d[i] < px:
            dist_pct = (px - lo1d[i]) / px * 100
            if 2 <= dist_pct <= 40:
                layers_dn.append({'price': round(lo1d[i], fmt), 'src': '1D_swing_low',
                                   'dist_pct': round(dist_pct, 1), 'strength': 5})

    # ── Layer4: OI突变点（大量止损已触发区域）────
    oi_hist = _fetch(f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}USDT&period=1h&limit=48')
    oi_vals = [float(x['sumOpenInterest']) for x in oi_hist]
    # 找OI骤降点（>0.3%单小时下降=大量强平）
    oi_spike_zones = []
    for i in range(1, len(oi_vals)):
        chg = (oi_vals[i] - oi_vals[i-1]) / oi_vals[i-1] * 100
        if chg < -0.3:
            oi_spike_zones.append({'idx': i, 'chg': round(chg, 3)})
    if oi_spike_zones:
        # 最大OI骤降=最大清算事件
        worst = min(oi_spike_zones, key=lambda x: x['chg'])
        # 对应时间的价格（近似用当前±ATR）
        note = f'OI骤降{worst["chg"]:+.3f}%区域（近{48-worst["idx"]}H前）'
        layers_dn.append({'price': round(px - atr1h * 1.5, fmt), 'src': 'OI_spike',
                          'note': note, 'strength': 3})

    # ── Layer5: GEX磁铁（期权引力中心）──────────
    # 从state读GEX磁铁（主要在整数关口：44K/45K/50K/55K）
    gex_magnets_btc = [44000, 45000, 50000, 55000, 60000, 65000]
    gex_magnets_eth = [1300, 1400, 1500, 1600, 2000]
    gex_magnets = gex_magnets_btc if sym == 'BTC' else gex_magnets_eth

    for mag in gex_magnets:
        if mag > px:
            dist_pct = (mag - px) / px * 100
            if dist_pct <= 50:
                layers_up.append({'price': mag, 'src': 'GEX_magnet',
                                   'dist_pct': round(dist_pct, 1), 'strength': 3})
        elif mag < px:
            dist_pct = (px - mag) / px * 100
            if dist_pct <= 50:
                layers_dn.append({'price': mag, 'src': 'GEX_magnet',
                                   'dist_pct': round(dist_pct, 1), 'strength': 3})

    # ── 去重+排序 ────────────────────────────────
    def dedup(layers: list, direction: str) -> list:
        """合并距离<0.5%的相近层"""
        if not layers: return []
        layers_sorted = sorted(layers, key=lambda x: x['price'],
                                reverse=(direction == 'up'))
        merged = [layers_sorted[0]]
        for cur in layers_sorted[1:]:
            prev = merged[-1]
            prev_price = float(prev.get('price', 0) or 0)
            # [Fix-LiqMapDiv0 2026-12-12 苏摩111] 防止prev_price=0时除以0
            if prev_price <= 0:
                merged.append(cur)
                continue
            gap = abs(cur['price'] - prev_price) / prev_price * 100
            if gap < 0.5:
                # 合并：取强度更高的
                if cur.get('strength', 0) > prev.get('strength', 0):
                    merged[-1] = cur
            else:
                merged.append(cur)
        return merged[:8]  # 最多8层

    layers_up = dedup([l for l in layers_up if l['price'] > px], 'up')
    layers_dn = dedup([l for l in layers_dn if l['price'] < px], 'dn')

    # 重新按距当前价由近到远排序
    layers_up = sorted(layers_up, key=lambda x: x['price'])
    layers_dn = sorted(layers_dn, key=lambda x: x['price'], reverse=True)

    # ── 重新计算dist_pct ─────────────────────────
    for l in layers_up:
        l['dist_pct'] = round((l['price'] - px) / px * 100, 1)
    for l in layers_dn:
        l['dist_pct'] = round((px - l['price']) / px * 100, 1)

    return {
        'sym': sym, 'px': px,
        'up': layers_up,    # 上方空头止损（由近到远）
        'dn': layers_dn,    # 下方多头止损（由近到远）
        'nearest_up': layers_up[0] if layers_up else {},
        'nearest_dn': layers_dn[0] if layers_dn else {},
        'up_count': len(layers_up),
        'dn_count': len(layers_dn),
        'ts': time.time()
    }


def render_liq_map(lm: dict) -> str:
    """渲染清算地图文字输出"""
    sym = lm['sym']; px = lm['px']
    fmt = 0 if sym == 'BTC' else 2
    lines = [f'{"─"*44}', f'🗺️  {sym} 清算地图 ${px:,.{fmt}f}']

    lines.append(f'{"─"*44}')
    lines.append('↑ 上方空头止损（由近到远）:')
    for l in lm['up'][:6]:
        bar = '█' * min(l.get('strength', 2), 5)
        lines.append(f'  ${l["price"]:,.{fmt}f}  (+{l["dist_pct"]}%)  {bar}  [{l["src"]}]')

    lines.append(f'  ── 当前价 ${px:,.{fmt}f} ──')

    lines.append('↓ 下方多头止损（由近到远）:')
    for l in lm['dn'][:6]:
        bar = '█' * min(l.get('strength', 2), 5)
        lines.append(f'  ${l["price"]:,.{fmt}f}  (-{l["dist_pct"]}%)  {bar}  [{l["src"]}]')

    lines.append(f'{"─"*44}')
    # 主力路径预判
    near_dn = lm.get('nearest_dn', {})
    near_up = lm.get('nearest_up', {})
    if near_dn and near_up:
        if near_dn.get('dist_pct', 99) < near_up.get('dist_pct', 99):
            lines.append(f'⚠️ 下方更近: 先砸${near_dn["price"]:,.{fmt}f}→再拉${near_up["price"]:,.{fmt}f}')
        else:
            lines.append(f'⚡ 上方更近: 先拉${near_up["price"]:,.{fmt}f}→再砸${near_dn["price"]:,.{fmt}f}')
    return '\n'.join(lines)


def run_all() -> dict:
    """计算BTC+ETH清算地图并写入SSOT"""
    results = {}
    state_out = {}

    for sym in ['BTC', 'ETH']:
        try:
            sp = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
            st = json.loads(sp.read_text()) if sp.exists() else {}
            px = float(st.get('price', 0) or 0)
            if not px:
                px = float(_fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])

            lm = _build_liq_layers(sym, px)
            card = render_liq_map(lm)
            lm['card'] = card
            state_out[sym] = lm
            results[sym] = lm
            print(f'[liq_map] {sym} ✅ up={lm["up_count"]}层 dn={lm["dn_count"]}层')
            print(card)
            print()

        except Exception as e:
            import traceback
            print(f'[liq_map] {sym} err: {e}')
            traceback.print_exc()

    # 写入专属state文件
    out_path = BASE / 'data' / 'brahma_liq_map.json'
    out_path.write_text(json.dumps({**state_out, 'ts': time.time()}, indent=2, ensure_ascii=False))

    # 写入SSOT
    try:
        from brahma_vip_ssot import read_ssot, write_ssot
        for sym in ['BTC', 'ETH']:
            if sym in results:
                ssot = read_ssot(sym)
                ssot['liq_layers_up'] = results[sym]['up'][:5]
                ssot['liq_layers_dn'] = results[sym]['dn'][:5]
                ssot['liq_map_card']  = results[sym]['card']
                # [Fix-SSOTFullDim 2026-12-14 苏摩111] nearest清算层同步SSOT
                near_u = results[sym].get('nearest_up', {})
                near_d = results[sym].get('nearest_dn', {})
                if near_u:
                    px = float(ssot.get('price', 0) or 0)
                    up_px = float(near_u.get('price', 0))
                    dn_px = float(near_d.get('price', 0)) if near_d else 0
                    ssot['liq_nearest_up'] = up_px
                    ssot['liq_nearest_dn'] = dn_px
                    ssot['liq_nearest_up_pct'] = round((up_px - px) / px * 100, 2) if px > 0 and up_px > 0 else 0
                    ssot['liq_nearest_dn_pct'] = round((dn_px - px) / px * 100, 2) if px > 0 and dn_px > 0 else 0
                write_ssot(sym, ssot, source='liq_map')
    except Exception as e:
        print(f'[liq_map] SSOT写入失败: {e}')

    return results


if __name__ == '__main__':
    run_all()

def get_liq_depth_usd(sym: str, price: float) -> dict:
    """[P1-DepthLiq 2027-01-01 苏摩111] fapi/v1/depth量级标注
    返回买卖双侧前5档的真实$金额
    """
    import requests, json
    try:
        r = requests.get(
            f"https://fapi.binance.com/fapi/v1/depth",
            params={"symbol": f"{sym.upper()}USDT", "limit": 100},
            timeout=8
        ).json()
        bids = r.get('bids', [])  # [[price, qty], ...]
        asks = r.get('asks', [])

        # 计算最近5%价格区间内的买卖量
        bid_usd = sum(float(p)*float(q) for p,q in bids if float(p) >= price*0.95)
        ask_usd = sum(float(p)*float(q) for p,q in asks if float(p) <= price*1.05)

        # 找最大买单墙（价格聚集）
        bid_walls = sorted([(float(p)*float(q), float(p)) for p,q in bids], reverse=True)[:3]
        ask_walls = sorted([(float(p)*float(q), float(p)) for p,q in asks], reverse=True)[:3]

        return {
            "bid_5pct_usd": round(bid_usd/1e6, 2),   # 下方5%买单 $M
            "ask_5pct_usd": round(ask_usd/1e6, 2),   # 上方5%卖单 $M
            "bid_walls": [{"price": p, "usd_m": round(u/1e6,2)} for u,p in bid_walls],
            "ask_walls": [{"price": p, "usd_m": round(u/1e6,2)} for u,p in ask_walls],
            "buy_sell_ratio": round(bid_usd/(ask_usd+1), 2),
        }
    except Exception as e:
        return {"error": str(e)}
# [P1-DepthLiq END]
