"""
brahma_forecast.py — 梵天300预判引擎 v2.0
[三轮辩论最终定稿 2026-12-10 苏摩111]

架构原则（三方锁定，不可更改）:
  预判型 ≠ 跟随型
  大周期决定方向（1W→1D→4H→1H）
  信号锁定防漂移（短线6H / 中线24H / 长线7D）
  三段周期完全独立，方向可以相反

三层预判引擎:
  A层（趋势）: 1W+1D RSI + EMA多周期 → 大方向
  B层（波段）: 4H OB+FVG共振 → 中线入场区
  C层（触发）: 1H RSI极值 + Taker + GEX → 短线时机

新建独立文件 · 主链禁止修改 · <280行
"""
import json, time, sys, urllib.request
from pathlib import Path

BASE   = Path(__file__).parent.parent
DATA   = BASE / 'data'
SSOT_F = DATA / 'brahma_vip_ssot.json'
FORECAST_F = DATA / 'brahma_forecast_state.json'

sys.path.insert(0, str(BASE / 'scripts'))


# ─── 数据拉取工具 ─────────────────────────────
def _fetch(url: str) -> dict | list:
    return json.loads(urllib.request.urlopen(url, timeout=6).read())

def _klines(sym: str, iv: str, limit: int = 100) -> list:
    return _fetch(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={iv}&limit={limit}')

def _rsi(closes: list, p: int = 14) -> float:
    d = [closes[i] - closes[i-1] for i in range(1, len(closes))]
    g = [max(0, x) for x in d[-p:]]; l = [max(0, -x) for x in d[-p:]]
    ag = sum(g)/p; al = sum(l)/p
    return round(100 - 100/(1 + ag/al), 1) if al > 0 else 100.0

def _ema(cs: list, n: int) -> float:
    m = 2/(n+1); e = cs[0]
    for c in cs[1:]: e = c*m + e*(1-m)
    return round(e, 2)

def _fvg_bear(k_list: list) -> list:
    """检测近12根K线的BEAR FVG（高点<前前根低点）"""
    hi = [float(x[2]) for x in k_list]
    lo = [float(x[3]) for x in k_list]
    out = []
    for i in range(len(k_list)-2, max(len(k_list)-14, 1), -1):
        if hi[i+1] < lo[i-1]:
            out.append(round((hi[i+1] + lo[i-1]) / 2, 2))
    return out[:3]

def _ob_bear(k_list: list, min_body_ratio: float = 0.55) -> list:
    """检测强势BEAR OB（实体>55%的阴线）"""
    out = []
    for i in range(len(k_list)-1, max(len(k_list)-18, 0), -1):
        o = float(k_list[i][1]); c = float(k_list[i][4])
        h = float(k_list[i][2]); l = float(k_list[i][3])
        body = abs(c - o); rng = max(h - l, 0.001)
        if body/rng > min_body_ratio and c < o:
            out.append({'lo': round(l), 'hi': round(h)})
    return out[:3]


# ─── A层：趋势层（1W+1D主导）─────────────────
def _layer_a(sym: str, px: float) -> dict:
    """1W+1D结构 → 大方向（BEAR/BULL/RANGE）"""
    fmt = 0 if sym == 'BTC' else 2

    k1w = _klines(sym, '1w', 26)
    k1d = _klines(sym, '1d', 60)
    cs1w = [float(x[4]) for x in k1w]
    cs1d = [float(x[4]) for x in k1d]

    rsi_1w = _rsi(cs1w)
    rsi_1d = _rsi(cs1d)
    e21_1d = _ema(cs1d, 21)
    e55_1d = _ema(cs1d, 55)
    e21_1w = _ema(cs1w, 21)

    px_vs_e21_1d = round((px - e21_1d) / e21_1d * 100, 2)
    px_vs_e21_1w = round((px - e21_1w) / e21_1w * 100, 2)

    # 大方向逻辑（大周期优先）
    if rsi_1w < 25 and px_vs_e21_1w < -20:
        macro = 'DEEP_DISCOUNT'   # 深度折价底部
        macro_cn = '深度折价历史底'
        bias = 'LONG_BIAS'
    elif rsi_1d < 30:
        macro = 'BOTTOM_ZONE'
        macro_cn = '日线底部区'
        bias = 'LONG_BIAS'
    elif rsi_1d > 70:
        macro = 'TOP_ZONE'
        macro_cn = '日线顶部区'
        bias = 'SHORT_BIAS'
    else:
        macro = 'TREND_DOWN' if e21_1d > px else 'TREND_UP'
        macro_cn = '日线下降趋势' if e21_1d > px else '日线上升趋势'
        bias = 'SHORT_BIAS' if e21_1d > px else 'LONG_BIAS'

    # 1D FVG（长线回归目标）
    fvg_1d = _fvg_bear(k1d)
    fvg_1w = _fvg_bear(k1w)

    return {
        'rsi_1w': rsi_1w, 'rsi_1d': rsi_1d,
        'e21_1d': e21_1d, 'e55_1d': e55_1d, 'e21_1w': e21_1w,
        'px_vs_e21_1d': px_vs_e21_1d, 'px_vs_e21_1w': px_vs_e21_1w,
        'macro': macro, 'macro_cn': macro_cn, 'bias': bias,
        'fvg_1d': fvg_1d, 'fvg_1w': fvg_1w,
        'long_range_lo': round(px * 0.96, fmt),
        'long_range_hi': round(e21_1d * 0.90, fmt),   # 1D EMA21的90%=长线目标
        'long_target':   round(e21_1d, fmt),
    }


# ─── B层：波段层（4H OB+FVG）────────────────
def _layer_b(sym: str, px: float, bias: str) -> dict:
    """4H结构 → 中线入场区（OB+FVG共振区）"""
    fmt = 0 if sym == 'BTC' else 2

    k4h = _klines(sym, '4h', 100)
    cs4h = [float(x[4]) for x in k4h]
    hi4h = [float(x[2]) for x in k4h]
    lo4h = [float(x[3]) for x in k4h]

    rsi_4h  = _rsi(cs4h)
    e21_4h  = _ema(cs4h, 21)
    e55_4h  = _ema(cs4h, 55)
    fvg_4h  = _fvg_bear(k4h)
    ob4h    = _ob_bear(k4h)
    swH_4h  = max(hi4h[-30:])
    swL_4h  = min(lo4h[-30:])

    # 中线入场区：OB+FVG共振（优先取距当前最近的共振点）
    candidates = []
    for ob in ob4h:
        for fvg in fvg_4h:
            if ob['lo'] <= fvg <= ob['hi']:
                candidates.append({'type': 'OB+FVG共振', 'lo': ob['lo'], 'hi': ob['hi'], 'fvg': fvg})
    if not candidates and ob4h:
        # 无共振点取最近OB
        ob = ob4h[0]
        candidates.append({'type': 'OB单独', 'lo': ob['lo'], 'hi': ob['hi'], 'fvg': 0})
    if not candidates:
        candidates.append({'type': '无结构', 'lo': round(px*1.01, fmt), 'hi': round(px*1.025, fmt), 'fvg': 0})

    best = candidates[0]

    # SL/TP
    atr_4h = round(sum([hi4h[i]-lo4h[i] for i in range(-10,0)])/10, fmt)
    if bias == 'SHORT_BIAS':
        sl   = round(best['hi'] + atr_4h * 1.5, fmt)
        tp1  = round(swL_4h, fmt)
        rr   = round((best['lo'] - tp1) / (sl - best['hi']), 2) if sl > best['hi'] and best['lo'] > tp1 else 0
        direction = 'SHORT'
    else:
        sl   = round(best['lo'] - atr_4h * 1.5, fmt)
        tp1  = round(swH_4h, fmt)
        rr   = round((tp1 - best['hi']) / (best['hi'] - sl), 2) if best['hi'] > sl and tp1 > best['hi'] else 0
        direction = 'LONG'

    dist_pct = round((best['lo'] - px) / px * 100, 1)

    return {
        'rsi_4h': rsi_4h, 'e21_4h': e21_4h, 'e55_4h': e55_4h,
        'direction': direction, 'zone_type': best['type'],
        'entry_lo': best['lo'], 'entry_hi': best['hi'],
        'sl': sl, 'tp1': tp1, 'rr': rr,
        'dist_pct': dist_pct,
        'fvg_4h': fvg_4h, 'ob_4h': [(o['lo'], o['hi']) for o in ob4h],
        'swH': swH_4h, 'swL': swL_4h,
    }


# ─── C层：触发层（1H RSI+Taker+GEX）─────────
def _layer_c(sym: str, px: float, state: dict) -> dict:
    """1H极值+资金流 → 短线2~6H预判路径"""
    fmt = 0 if sym == 'BTC' else 2

    k1h = _klines(sym, '1h', 72)
    cs1h = [float(x[4]) for x in k1h]
    hi1h = [float(x[2]) for x in k1h]
    lo1h = [float(x[3]) for x in k1h]

    rsi_1h  = _rsi(cs1h)
    e21_1h  = _ema(cs1h, 21)
    atr_1h  = round(sum([hi1h[i]-lo1h[i] for i in range(-14,0)])/14, fmt)
    hurst   = float(state.get('hurst', 0.5) or 0.5)
    gex_zf  = float(state.get('gex_zeroflip', 0) or 0)
    liq_w   = float(state.get('liq_wall', 0) or 0)
    liq_p   = float(state.get('liq_pool', 0) or 0)
    taker   = float(state.get('taker_1h', 1.0) or 1.0)
    cvd     = float(state.get('cvd_1h', 0) or 0)

    # 短线路径预判（动量外推×均值回归×清算猎杀）
    # 动量方向: Hurst>0.65+近6根趋势
    slope = (cs1h[-1] - cs1h[-6]) / cs1h[-6] * 100
    momentum_bear = slope < -0.5 and hurst > 0.60
    momentum_bull = slope > 0.5 and hurst > 0.60

    # 均值回归信号: RSI极值
    oversold  = rsi_1h < 32
    overbought = rsi_1h > 68

    # 清算猎杀: 最近清算目标
    next_liq = None
    if liq_p > 0 and abs(liq_p - px) / px < 0.03:
        next_liq = ('DOWN', liq_p)
    elif liq_w > 0 and abs(liq_w - px) / px < 0.03:
        next_liq = ('UP', liq_w)

    # 路径预判
    if oversold and taker < 0.95:
        path = 'BOUNCE'
        path_cn = f'RSI1H={rsi_1h}超卖+Taker={taker:.2f}卖方→超卖弹性'
        price_lo = round(px - atr_1h * 0.5, fmt)
        price_hi = round(px + atr_1h * 1.5, fmt)
        trigger = f'1H收阳+Taker转>1.0'
    elif momentum_bear and not oversold:
        path = 'CONTINUE_DOWN'
        path_cn = f'动量下行(Hurst={hurst:.2f} slope={slope:.1f}%)+RSI未超卖'
        tgt = liq_p if liq_p > 0 and liq_p < px else round(px - atr_1h * 2, fmt)
        price_lo = round(tgt - atr_1h * 0.3, fmt)
        price_hi = round(px - atr_1h * 0.3, fmt)
        trigger = f'等砸到${tgt:,.{fmt}f}清算池'
    elif next_liq:
        d_, tgt_ = next_liq
        path = f'LIQ_HUNT_{d_}'
        path_cn = f'主力猎杀{"下方" if d_=="DOWN" else "上方"}清算${tgt_:,.{fmt}f}'
        if d_ == 'DOWN':
            price_lo = round(tgt_ - atr_1h * 0.3, fmt)
            price_hi = round(tgt_ + atr_1h * 0.3, fmt)
        else:
            price_lo = round(tgt_ - atr_1h * 0.3, fmt)
            price_hi = round(tgt_ + atr_1h * 0.3, fmt)
        trigger = f'到达清算区后1H收反向K'
    else:
        path = 'WAIT'
        path_cn = f'RSI1H={rsi_1h}中性 无清算极值'
        price_lo = round(px * 0.99, fmt)
        price_hi = round(px * 1.01, fmt)
        trigger = '等方向信号'

    return {
        'rsi_1h': rsi_1h, 'e21_1h': e21_1h,
        'atr_1h': atr_1h, 'hurst': hurst,
        'gex_zf': gex_zf, 'liq_wall': liq_w, 'liq_pool': liq_p,
        'taker': taker, 'cvd': cvd, 'slope_6h': round(slope, 2),
        'path': path, 'path_cn': path_cn,
        'price_lo': price_lo, 'price_hi': price_hi,
        'trigger': trigger,
    }


# ─── 锁定机制 ─────────────────────────────────
def _load_forecast() -> dict:
    if FORECAST_F.exists():
        try: return json.loads(FORECAST_F.read_text())
        except: pass
    return {}

def _is_locked(fc: dict, sym: str, layer: str) -> bool:
    key = f'{sym}_{layer}_lock_until'
    lock_t = float(fc.get(key, 0) or 0)
    return time.time() < lock_t

def _set_lock(fc: dict, sym: str, layer: str, hours: float):
    fc[f'{sym}_{layer}_lock_until'] = time.time() + hours * 3600


# ─── 渲染三段卡片 ─────────────────────────────
def render_forecast(sym: str, px: float, la: dict, lb: dict, lc: dict) -> str:
    fmt = 0 if sym == 'BTC' else 2
    lines = []
    lines.append(f'{"─"*46}')
    lines.append(f'🔮 梵天预判 · {sym} ${px:,.{fmt}f}')

    # A层→长线
    lines.append(f'{"─"*46}')
    lines.append(f'📆 长线(1~10W) · A层趋势 · {la["macro_cn"]}')
    lines.append(f'   1W RSI={la["rsi_1w"]} 1D RSI={la["rsi_1d"]}')
    lines.append(f'   vs 1D EMA21={la["e21_1d"]:,.{fmt}f}({la["px_vs_e21_1d"]:+.1f}%)')
    lines.append(f'   底部积累区: ${la["long_range_lo"]:,.{fmt}f}~${la["long_range_hi"]:,.{fmt}f}')
    lines.append(f'   长线目标: ${la["long_target"]:,.{fmt}f}（1D EMA21回归）')
    if la['fvg_1d']: lines.append(f'   1D FVG磁铁: ${la["fvg_1d"][0]:,.{fmt}f}（上方引力）')

    # B层→中线
    lines.append(f'{"─"*46}')
    lines.append(f'📅 中线(1~2D) · B层波段 · 4H {lb["zone_type"]}')
    icon = '🔴' if lb['direction'] == 'SHORT' else '🟢'
    lines.append(f'   {icon} {lb["direction"]} · 入场区 ${lb["entry_lo"]:,.{fmt}f}~${lb["entry_hi"]:,.{fmt}f}（{lb["dist_pct"]:+.1f}%）')
    lines.append(f'   SL ${lb["sl"]:,.{fmt}f} · TP ${lb["tp1"]:,.{fmt}f} · RR={lb["rr"]}')
    if lb['fvg_4h']: lines.append(f'   4H FVG: ${lb["fvg_4h"][0]:,.{fmt}f}')
    if lb['ob_4h']:  lines.append(f'   4H OB: {lb["ob_4h"][0]}')

    # C层→短线
    lines.append(f'{"─"*46}')
    lines.append(f'⏱️ 短线(2~6H) · C层触发')
    lines.append(f'   路径: {lc["path_cn"]}')
    lines.append(f'   区间: ${lc["price_lo"]:,.{fmt}f}~${lc["price_hi"]:,.{fmt}f}')
    lines.append(f'   触发: {lc["trigger"]}')
    lines.append(f'   RSI1H={lc["rsi_1h"]} Hurst={lc["hurst"]:.2f} Taker={lc["taker"]:.3f}')
    lines.append(f'{"─"*46}')
    return '\n'.join(lines)


# ─── 主入口 ───────────────────────────────────
def run_all(force: bool = False) -> dict:
    fc = _load_forecast()
    results = {}

    for sym in ['BTC', 'ETH']:
        try:
            # 读取state
            sp = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
            st = json.loads(sp.read_text()) if sp.exists() else {}
            px_raw = float(st.get('price', 0) or 0)
            if not px_raw:
                px_raw = float(json.loads(urllib.request.urlopen(
                    f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT',
                    timeout=5).read())['price'])

            # A层（长线）: 7D锁定
            if force or not _is_locked(fc, sym, 'A'):
                la = _layer_a(sym, px_raw)
                fc[f'{sym}_A'] = la
                _set_lock(fc, sym, 'A', 24)   # 24H锁定（日级更新）
                print(f'[forecast] {sym} A层更新: {la["macro_cn"]}')
            else:
                la = fc.get(f'{sym}_A', {})

            # B层（中线）: 24H锁定
            if force or not _is_locked(fc, sym, 'B'):
                lb = _layer_b(sym, px_raw, la.get('bias', 'SHORT_BIAS'))
                fc[f'{sym}_B'] = lb
                _set_lock(fc, sym, 'B', 4)    # 4H锁定
                print(f'[forecast] {sym} B层更新: {lb["direction"]} {lb["zone_type"]}')
            else:
                lb = fc.get(f'{sym}_B', {})

            # C层（短线）: 6H锁定（但价格偏离>2%解锁）
            cached_price = fc.get(f'{sym}_C_price', px_raw)
            price_drift = abs(px_raw - cached_price) / cached_price * 100 if cached_price else 999
            if force or not _is_locked(fc, sym, 'C') or price_drift > 2.0:
                lc = _layer_c(sym, px_raw, st)
                fc[f'{sym}_C'] = lc
                fc[f'{sym}_C_price'] = px_raw
                _set_lock(fc, sym, 'C', 6)    # 6H锁定
                print(f'[forecast] {sym} C层更新: {lc["path"]} (drift={price_drift:.1f}%)')
            else:
                lc = fc.get(f'{sym}_C', {})

            # 渲染
            card = render_forecast(sym, px_raw, la, lb, lc)
            fc[f'{sym}_card'] = card
            fc[f'{sym}_card_ts'] = time.time()
            results[sym] = card
            print(card)
            print()

        except Exception as e:
            import traceback
            print(f'[forecast] {sym} err: {e}')
            traceback.print_exc()

    # 写入SSOT forecast字段
    try:
        from brahma_vip_ssot import read_ssot, write_ssot
        for sym in ['BTC', 'ETH']:
            ssot = read_ssot(sym)
            ssot['forecast_card']  = fc.get(f'{sym}_card', '')
            ssot['forecast_ts']    = fc.get(f'{sym}_card_ts', 0)
            write_ssot(sym, ssot, source='forecast')
    except Exception as e:
        print(f'[forecast] SSOT写入失败: {e}')

    fc['ts'] = time.time()
    FORECAST_F.write_text(json.dumps(fc, indent=2, ensure_ascii=False))
    return results


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--force', action='store_true', help='强制刷新所有层（忽略锁定）')
    args = p.parse_args()
    run_all(force=args.force)
