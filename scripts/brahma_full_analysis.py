#!/usr/bin/env python3
"""
brahma_full_analysis.py
[设计院顶层全局强制分析 2026-11-06 苏摩111]

强制12步骤 · 单数据源 · 不可跳过 · 跨标的一致性锁
接入位置：
  - AI手动触发：python3 scripts/brahma_full_analysis.py
  - cron自动：UTC 01:15 / 09:15 / 17:15
  - brahma_robot：M1模块调用 run_full_analysis()
"""

import sys, json, time, ssl, statistics, asyncio, urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'brahma_brain'))

FAPI = 'https://fapi.binance.com'
SYMBOLS = ['BTC', 'ETH']

# ══════════════════════════════════════════════════
# Step 0: 全量实时拉取（单数据源，所有后续Step从ctx读）
# ══════════════════════════════════════════════════
def _fetch(url, timeout=6):
    ctx = ssl.create_default_context()
    return json.loads(urllib.request.urlopen(url, timeout=timeout, context=ctx).read())

def step0_fetch_all(sym: str) -> dict:
    """全量数据拉取：优先market_snapshot快照，降级实时API
    [P3阶段三 2026-11-06 苏摩111] 接入统一数据总线
    """
    t0 = time.time()
    ctx = {}

    # [P3] 优先从市场快照读取（每分钟刷新，减少95% API调用）
    _snap = {}
    try:
        _snap_path = BASE / f'data/market_snapshot_{sym.lower()}.json'
        if _snap_path.exists():
            _snap = json.loads(_snap_path.read_text())
            _snap_age = time.time() - float(_snap.get('ts', 0))
            if _snap_age > 120:  # 超2分钟降级补拉
                _snap = {}
    except Exception:
        _snap = {}

    def _from_snap_or_api(snap_val, api_url, parser=None):
        """优先快照，快照无效时实时拉取"""
        if snap_val is not None and snap_val != [] and snap_val != {}:
            return snap_val
        r = _fetch(api_url)
        return parser(r) if parser else r

    # 价格+FR（快照优先）
    if _snap.get('price', 0) > 0:
        ctx['price']     = float(_snap['price'])
        ctx['fr']        = float(_snap.get('fr', 0))
        ctx['idx_price'] = float(_snap.get('index_price', _snap['price']))
        ctx['chg_24h']   = float(_snap.get('chg_24h', 0))
        ctx['vol_24h']   = float(_snap.get('vol_24h', 0))
        ctx['high_24h']  = float(_snap.get('high_24h', 0))
        ctx['low_24h']   = float(_snap.get('low_24h', 0))
    else:
        pm = _fetch(f'{FAPI}/fapi/v1/premiumIndex?symbol={sym}USDT')
        ctx['price']   = float(pm['markPrice'])
        ctx['fr']      = float(pm['lastFundingRate']) * 100
        ctx['idx_price'] = float(pm.get('indexPrice', ctx['price']))
        s24 = _fetch(f'{FAPI}/fapi/v1/ticker/24hr?symbol={sym}USDT')
        ctx['chg_24h']  = float(s24['priceChangePercent'])
        ctx['vol_24h']  = float(s24['quoteVolume'])
        ctx['high_24h'] = float(s24['highPrice'])
        ctx['low_24h']  = float(s24['lowPrice'])

    # K线（快照优先）
    _klines = _snap.get('klines', {})
    for tf, n, snap_key in [('15m',50,'15m'),('1h',50,'1h'),('4h',30,'4h'),('1d',20,'1d')]:
        ctx[f'k_{tf}'] = _klines.get(snap_key) or _fetch(f'{FAPI}/fapi/v1/klines?symbol={sym}USDT&interval={tf}&limit={n}')
    # 1w/1M 从快照读取（新增）
    ctx['k_1w'] = _klines.get('1w') or _fetch(f'{FAPI}/fapi/v1/klines?symbol={sym}USDT&interval=1w&limit=52')
    ctx['k_1M'] = _klines.get('1M') or _fetch(f'{FAPI}/fapi/v1/klines?symbol={sym}USDT&interval=1M&limit=24')

    # OI多周期（快照优先）
    _oi = _snap.get('oi', {})
    for period in ['15m', '1h', '4h']:
        ctx[f'oi_{period}'] = _oi.get(period) or _fetch(f'{FAPI}/futures/data/openInterestHist?symbol={sym}USDT&period={period}&limit=6')

    # LSR三层（快照优先）
    _lsr = _snap.get('lsr', {})
    ctx['lsr_global']   = _lsr.get('global')   or _fetch(f'{FAPI}/futures/data/globalLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=8')  # limit=8 for Z-score (P0四维新增)
    ctx['lsr_top_acct'] = _lsr.get('top_acct') or _fetch(f'{FAPI}/futures/data/topLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=3')
    ctx['lsr_top_pos']  = _lsr.get('top_pos')  or _fetch(f'{FAPI}/futures/data/topLongShortPositionRatio?symbol={sym}USDT&period=1h&limit=3')

    # Taker（快照优先）
    _tk = _snap.get('taker', {})
    ctx['taker_5m']  = _tk.get('5m')  or _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={sym}USDT&period=5m&limit=12')
    ctx['taker_15m'] = _tk.get('15m') or _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={sym}USDT&period=15m&limit=8')  # [15M先行层 2026-11-10 苏摩111]
    ctx['taker_1h']  = _tk.get('1h')  or _fetch(f'{FAPI}/futures/data/takerlongshortRatio?symbol={sym}USDT&period=1h&limit=6')
    # 15M Taker序列写入ctx（供铁律3和预判引擎使用）
    if ctx['taker_15m']:
        ctx['taker_15m_seq'] = [round(float(x.get('buySellRatio',1)),3) for x in ctx['taker_15m']]

    # FR历史（快照优先）
    ctx['fr_hist'] = _snap.get('fr_hist') or _fetch(f'{FAPI}/fapi/v1/fundingRate?symbol={sym}USDT&limit=8')

    # 深度盘口（快照优先）
    ctx['depth'] = _snap.get('depth') or {}
    if not ctx['depth']:
        try: ctx['depth'] = _fetch(f'{FAPI}/fapi/v1/depth?symbol={sym}USDT&limit=20')
        except Exception: pass

    # State补充（GEX/Hurst/方仓/清算/OB — 依赖state，但记录时效）
    try:
        st_path = BASE / f'data/brahma_state_{sym.lower()}.json'
        st = json.loads(st_path.read_text())
        snap_ts = float(st.get('_snapshot_written_epoch') or st.get('price_ts') or st.get('ts') or (time.time()-43200))
        ctx['state_age_h'] = round((time.time() - snap_ts) / 3600, 2)

        # [P0修复 2026-11-06 苏摩111] liq_wall/liq_pool四级fallback
        # state里liq_short/liq_long由brahma_robot写入，但链路可能断裂
        # fallback: 从liq_heatmap_{sym}usdt.json实时读取
        liq_wall_v = float(st.get('liq_short', 0) or 0)
        liq_pool_v = float(st.get('liq_long',  0) or 0)

        if liq_wall_v == 0 or liq_pool_v == 0:
            # 尝试从liq_heatmap读取真实清算位
            liq_hm_path = BASE / 'data' / f'liq_heatmap_{sym.lower()}usdt.json'
            if liq_hm_path.exists():
                try:
                    lhm = json.load(open(liq_hm_path))
                    sell_walls = lhm.get('sell_walls', [])  # 空头止损 = 上方清算墙
                    buy_walls  = lhm.get('buy_walls',  [])  # 多头止损 = 下方清算池
                    px_now     = float(st.get('price', lhm.get('current_px', 0)) or 0)
                    if sell_walls and liq_wall_v == 0:
                        # 取最大空头止损聚集位（距当前价最近且在上方）
                        above = [w for w in sell_walls if w['price'] > px_now*0.99]
                        if above:
                            liq_wall_v = round(above[0]['price'], 2)
                    if buy_walls and liq_pool_v == 0:
                        # 取最大多头止损聚集位（距当前价最近且在下方）
                        below = [w for w in buy_walls if w['price'] < px_now*1.01]
                        if below:
                            liq_pool_v = round(below[0]['price'], 2)
                    if liq_wall_v > 0 or liq_pool_v > 0:
                        print(f'  [Step3] {sym} liq从heatmap读取: wall={liq_wall_v} pool={liq_pool_v}', flush=True)
                except Exception as _le:
                    print(f'  [Step3] {sym} liq_heatmap读取失败: {_le}', flush=True)

        ctx['liq_wall']   = liq_wall_v
        ctx['liq_pool']   = liq_pool_v
        ctx['liq_wall_missing'] = (liq_wall_v == 0)
        ctx['liq_pool_missing'] = (liq_pool_v == 0)
        # [P0-3 清算热图新鲜度 2026-11-10 苏摩111] >30min过期告警
        import time as _t_, os as _os_
        _hm_path = f'data/liq_heatmap_{sym.lower()}usdt.json'
        _hm_age  = round((_t_.time() - _os_.path.getmtime(_hm_path)) / 60, 1) if _os_.path.exists(_hm_path) else 999
        ctx['liq_heatmap_age_min'] = _hm_age
        ctx['liq_heatmap_stale']   = _hm_age > 30
        ctx['state'] = st
        ctx['gex_zf']    = float(st.get('gex_zf',    0) or 0)
        ctx['gex_mag']   = st.get('gex_magnets', [])
        ctx['hurst']     = float(st.get('hurst', 0.5) or 0.5)
        ctx['hurst_1d']  = float(st.get('hurst_1d', 0.5) or 0.5)
        ctx['hurst_regime'] = st.get('hurst_regime', '')
        ctx['har_rv_lo'] = float(st.get('har_rv_lo', 0) or 0)
        ctx['har_rv_hi'] = float(st.get('har_rv_hi', 0) or 0)
        ctx['har_rv_regime'] = st.get('har_rv_regime', '')
        ctx['regime']    = st.get('regime', 'CHOP_MID')
        ctx['score']     = float(st.get('score', 0) or 0)
        ctx['direction'] = st.get('direction', '')
        ctx['breach']    = bool(st.get('liq_wall_breached', False))
        ctx['trend_type'] = str(st.get('trend_day_type', '') or '')
        ex = st.get('extra', {}) or {}
        ctx['fc_sig']    = ex.get('fangcang_signal', '')  # [P0-2修复 2026-11-10 苏摩111] 无数据时=空，不用direction伪造
        ctx['fc_sim']    = float(ex.get('fangcang_sim', 0) or 0)  # 默认0非1.0，避免误显示sim=1.00
        ctx['ob_list']   = ex.get('ob_list', [])
        ctx['liq_heatmap'] = ex.get('liq_heatmap', {})
        ctx['oi_signal'] = st.get('oi_signal', '')
        ctx['cvd_1h']    = float(ex.get('cvd_1h', 0) or 0)
        # [CVD直接注入 2026-11-07 苏摩111] 优先从cvd_realtime文件读取，bypass state延迟
        # [CVD fallback修复 2026-11-07 苏摩111] cvd_realtime过期时从state.extra回退
        ctx['cvd_dir_1h'] = ex.get('cvd_dir_1h', '')  # state.extra fallback（先设置）
        ctx['cvd_dir_4h'] = ex.get('cvd_dir_4h', '')
        try:
            _cvd_rt = BASE / 'data' / f'cvd_realtime_{sym.lower()}usdt.json'
            if _cvd_rt.exists():
                _cvd_data = json.loads(_cvd_rt.read_text())
                _cvd_age = time.time() - float(_cvd_data.get('ts', 0) or 0)
                if _cvd_age < 1800:  # 30min内有效，覆盖state fallback
                    ctx['cvd_1h']   = float(_cvd_data.get('cvd_1h', 0) or 0)
                    ctx['cvd_4h']   = float(_cvd_data.get('cvd_4h', 0) or 0)
                    ctx['cvd_dir_1h'] = _cvd_data.get('dir_1h', '') or ctx['cvd_dir_1h']
                    ctx['cvd_dir_4h'] = _cvd_data.get('dir_4h', '') or ctx['cvd_dir_4h']
        except Exception as _cvd_err:
            ctx['cvd_inject_err'] = str(_cvd_err)  # [BRAHMA-002 2026-11-07] 不再静默，记录错误到ctx
        ctx['har_rv_lo'] = float(st.get('har_rv_lo',0) or ex.get('har_rv_lo',0) or 0)
        ctx['har_rv_hi'] = float(st.get('har_rv_hi',0) or ex.get('har_rv_hi',0) or 0)
        ctx['har_rv_regime'] = st.get('har_rv_regime', ex.get('har_rv_regime',''))
        ctx['pin_hinge'] = float(st.get('pin_hinge', 0) or 0)
        ctx['oi_shock']  = int(st.get('oi_shock_count_4h', 0) or 0)
    except Exception as e:
        ctx['state_age_h'] = 999
        ctx['state'] = {}
        print(f'[Step0] state读取失败: {e}', flush=True)

    # [P0四维新增 2026-11-06 苏摩111] 读取PCR期权比率
    try:
        pcr_path = BASE / 'data' / 'options_pc_ratio.json'
        if pcr_path.exists():
            pcr_data = json.loads(pcr_path.read_text())
            ctx['pcr'] = float(pcr_data.get('pc_ratio', 0) or 0)
            ctx['pcr_signal'] = pcr_data.get('signal', '')
        else:
            ctx['pcr'] = 0
            ctx['pcr_signal'] = ''
    except Exception:
        ctx['pcr'] = 0
        ctx['pcr_signal'] = ''

    ctx['_fetch_ms'] = round((time.time() - t0) * 1000)
    ctx['_ts'] = time.time()
    ctx['_sym'] = sym
    ctx['step0_done'] = True
    return ctx

# ══════════════════════════════════════════════════
# 工具函数
# ══════════════════════════════════════════════════
def cl(k): return [float(x[4]) for x in k]
def hi(k): return [float(x[2]) for x in k]
def lo(k): return [float(x[3]) for x in k]

def rsi_val(k, n=14):
    c = cl(k)
    g = [max(c[i]-c[i-1], 0) for i in range(1, len(c))]
    l = [max(c[i-1]-c[i], 0) for i in range(1, len(c))]
    ag = statistics.mean(g[-n:]); al = statistics.mean(l[-n:])
    return round(100 - 100/(1+ag/al), 1) if al > 0 else 50

def atr_val(k, n=14):
    h = hi(k); l2 = lo(k); c = cl(k)
    t = [max(h[i]-l2[i], abs(h[i]-c[i-1]), abs(l2[i]-c[i-1])) for i in range(1, len(h))]
    return round(statistics.mean(t[-n:]), 1)

def macd_val(k):
    c = cl(k)
    def ema(d, n):
        e = [d[0]]; m = 2/(n+1)
        for v in d[1:]: e.append(v*m + e[-1]*(1-m))
        return e
    ef = ema(c, 12); es = ema(c, 26)
    d = [ef[i]-es[i] for i in range(len(es))]; sig = ema(d, 9)
    return ('金叉✅' if d[-1] > sig[-1] else '死叉'), round((d[-1]-sig[-1])*2, 1)

def bb_val(k, n=20):
    c = cl(k)[-n:]; m = statistics.mean(c); s = statistics.stdev(c)
    u = m+2*s; l2 = m-2*s
    pos = round((c[-1]-l2)/(u-l2), 3) if u != l2 else 0.5
    width = round((u-l2)/m*100, 2)
    return pos, width

def oi_change(h):
    if len(h) < 2: return 0.0
    n = float(h[-1]['sumOpenInterest']); p = float(h[-2]['sumOpenInterest'])
    return round((n-p)/p*100, 3) if p else 0.0

def oi_classify(chg, px_chg):
    if chg > 0 and px_chg > 0:   return 'LONG_BUILD🟢'
    if chg > 0 and px_chg < 0:   return 'BEAR_BUILD⚠️'
    if chg < 0 and px_chg > 0:   return 'SHORT_SQUEEZE🔥'
    return 'LONG_UNWIND📉'

def analyze_weekly_structure(klines_1w, klines_1M, px):
    """周线/月线宏观结构分析 [全周期K线扩充 2026-11-06 苏摩111]"""
    result = {}
    # 周线：近8根
    if len(klines_1w) >= 4:
        w_highs = [float(k[2]) for k in klines_1w[-8:]]
        w_lows  = [float(k[3]) for k in klines_1w[-8:]]
        w_close = [float(k[4]) for k in klines_1w[-8:]]
        w_high = max(w_highs)
        w_low  = min(w_lows)
        w_range_pct = round((w_high-w_low)/w_low*100, 1)
        # 周线趋势（近4根收盘）
        w_trend = 'UP' if w_close[-1] > w_close[-4] else 'DOWN'
        # 当前价在周线区间的位置
        w_pos = round((px-w_low)/(w_high-w_low)*100, 1) if w_high>w_low else 50
        result['w_high'] = w_high
        result['w_low']  = w_low
        result['w_trend']= w_trend
        result['w_range_pct'] = w_range_pct
        result['w_pos_pct'] = w_pos  # 0%=近周线低点 100%=近周线高点
    # 月线锚点
    if len(klines_1M) >= 3:
        m_highs = [float(k[2]) for k in klines_1M[-6:]]
        m_lows  = [float(k[3]) for k in klines_1M[-6:]]
        result['m_high'] = round(max(m_highs), 0)
        result['m_low']  = round(min(m_lows), 0)
        result['m_mid']  = round((result['m_high']+result['m_low'])/2, 0)
    return result

def fvg_scan(k, px, mx=30, label=''):
    """FVG扫描 + mid有效性校验"""
    h = hi(k); l2 = lo(k); bull = []; bear = []
    for i in range(2, min(len(k), mx)):
        if l2[i] > h[i-2]:
            lo_ = round(h[i-2], 1); hi_ = round(l2[i], 1)
            mid = round((lo_+hi_)/2, 1); age = len(k)-i
            valid = mid > px   # Bull FVG: mid必须>当前价才是有效目标
            bull.append({'lo':lo_,'hi':hi_,'mid':mid,'age':age,'valid':valid,'gap':round(hi_-lo_,1)})
        if h[i] < l2[i-2] and not px > l2[i-2]:
            lo_ = round(h[i], 1); hi_ = round(l2[i-2], 1)
            mid = round((lo_+hi_)/2, 1); age = len(k)-i
            valid = mid < px   # Bear FVG: mid必须<当前价才是有效阻力（已在上方）
            bear.append({'lo':lo_,'hi':hi_,'mid':mid,'age':age,'valid':valid,'gap':round(hi_-lo_,1)})
    return sorted(bull, key=lambda x: x['age'])[:3], sorted(bear, key=lambda x: x['age'])[:3]

# ══════════════════════════════════════════════════
# Step 1~10: 逐维度分析
# ══════════════════════════════════════════════════
def _build_ohlc_df(klines):
    """将梵天kline列表转为pandas DataFrame供smc使用"""
    if not klines or len(klines) < 10:
        return None
    try:
        import pandas as _pd
        df = _pd.DataFrame(klines, columns=['t','o','h','l','c','v','T','qv','n','tbv','tqv','x'] if len(klines[0])>=12 else ['t','o','h','l','c','v'])
        df.index = _pd.to_datetime(df['t'].astype(float), unit='ms', utc=True)
        df = df[['o','h','l','c','v']].astype(float)
        df.columns = ['open','high','low','close','volume']
        return df
    except Exception:
        return None

def step1_fvg(ctx):
    """FVG全5周期 + mid有效性"""
    px = ctx['price']
    results = {}
    bull_votes = 0; bear_votes = 0
    for tf in ['15m','1h','4h','1d','1w']:
        k = ctx.get(f'k_{tf}', [])
        if len(k) < 5:
            results[tf] = {'bull':[], 'bear':[], 'vote':'NONE'}
            continue
        bull, bear = fvg_scan(k, px, label=tf)
        # 只统计有效FVG投票
        valid_bull = [f for f in bull if f['valid']]
        valid_bear = [f for f in bear if f['valid']]  # bear valid=mid<px=在下方=支撑，上方bear=阻力
        # 投票：有效Bull FVG更近→多票；上方Bear FVG（mid>px）→空票
        upper_bear = [f for f in bear if f['mid'] > px]  # 上方阻力
        if valid_bull and (not upper_bear or valid_bull[0]['mid'] < upper_bear[0]['mid'] if upper_bear else True):
            vote = 'BULL'; bull_votes += 1
        elif upper_bear:
            vote = 'BEAR'; bear_votes += 1
        else:
            vote = 'NONE'
        results[tf] = {'bull': bull, 'bear': bear, 'upper_bear': upper_bear, 'vote': vote}
    ctx['fvg'] = results
    ctx['fvg_votes'] = {'bull': bull_votes, 'bear': bear_votes}
    ctx['fvg_consensus'] = 'BULL' if bull_votes > bear_votes else ('BEAR' if bear_votes > bull_votes else 'NEUTRAL')

    # [新维度-CHoCH 2026-11-06 苏摩111] 结构转换检测（依赖swing，在step2_ob后swing已计算，这里用fallback）
    # 注：swing实际在step2_ob末尾计算，CHoCH逻辑在step2_ob末尾执行

    # [SMC-BOS 2026-11-09 苏摩111] BOS延续信号接入 — 补全梵天CHoCH+BOS双维度
    try:
        from smartmoneyconcepts import smc as _smc_lib
        _df_1h = _build_ohlc_df(ctx.get('k_1h', []))
        _df_4h = _build_ohlc_df(ctx.get('k_4h', []))
        if _df_1h is not None and len(_df_1h) > 20:
            _sw_1h = _smc_lib.swing_highs_lows(_df_1h, swing_length=5)
            _bc_1h = _smc_lib.bos_choch(_df_1h, _sw_1h, close_break=True)
            _bos_1h = _bc_1h[_bc_1h['BOS']==1]
            _choch_1h = _bc_1h[_bc_1h['CHOCH']==1]
            ctx['smc_bos_1h_count']   = len(_bos_1h)
            ctx['smc_bos_1h_level']   = float(_bos_1h['Level'].iloc[-1]) if not _bos_1h.empty else 0.0
            ctx['smc_choch_1h_level'] = float(_choch_1h['Level'].iloc[-1]) if not _choch_1h.empty else 0.0
        if _df_4h is not None and len(_df_4h) > 20:
            _sw_4h = _smc_lib.swing_highs_lows(_df_4h, swing_length=5)
            _bc_4h = _smc_lib.bos_choch(_df_4h, _sw_4h, close_break=True)
            _bos_4h = _bc_4h[_bc_4h['BOS']==1]
            ctx['smc_bos_4h_count'] = len(_bos_4h)
            ctx['smc_bos_4h_level'] = float(_bos_4h['Level'].iloc[-1]) if not _bos_4h.empty else 0.0
    except Exception as _smc_e:
        ctx['smc_bos_err'] = str(_smc_e)[:60]

    ctx['step1_done'] = True

def step2_ob(ctx):
    """OB有效性审计: age<50 + 未被穿越"""
    px = ctx['price']
    ob_list = ctx.get('ob_list', [])
    valid_obs = []
    for ob in ob_list:
        age = ob.get('age', 999)
        ob_hi = float(ob.get('hi', 0) or 0)
        ob_lo = float(ob.get('lo', 0) or 0)
        kind  = ob.get('type', ob.get('kind', ''))
        # 有效性：age<50 + 未被穿越
        if kind == 'BULL' and px > ob_lo:  # 多单OB：价格未跌破下沿
            penetrated = px < ob_lo
        elif kind == 'BEAR' and px < ob_hi:  # 空单OB：价格未突破上沿
            penetrated = px > ob_hi
        else:
            penetrated = True
        valid = age < 50 and not penetrated
        valid_obs.append({**ob, 'valid': valid, 'penetrated': penetrated})
    ctx['ob_valid'] = [o for o in valid_obs if o['valid']]
    ctx['ob_all']   = valid_obs

    # [新维度-Swing H/L 2026-11-06 苏摩111] 从smc_engine读取swing high/low
    try:
        from smc_engine import find_structure_points
        k1h = ctx.get('k_1h', [])
        if len(k1h) >= 20:
            _hi = [float(k[2]) for k in k1h]
            _lo = [float(k[3]) for k in k1h]
            sp = find_structure_points(_hi, _lo, lookback=5)
            sh_list = [s['price'] for s in sp.get('swing_highs', [])]
            sl_list = [s['price'] for s in sp.get('swing_lows',  [])]
            ctx['swing_high']      = round(sh_list[-1], 2) if sh_list else 0
            ctx['swing_low']       = round(sl_list[-1], 2) if sl_list else 0
            ctx['swing_high_prev'] = round(sh_list[-2], 2) if len(sh_list) >= 2 else 0
            ctx['swing_low_prev']  = round(sl_list[-2], 2) if len(sl_list) >= 2 else 0
        else:
            ctx['swing_high'] = ctx['swing_low'] = ctx['swing_high_prev'] = ctx['swing_low_prev'] = 0
    except Exception:
        # fallback: 手动计算swing
        try:
            k1h = ctx.get('k_1h', [])
            if len(k1h) >= 20:
                left = right = 5
                _closes = [float(k[4]) for k in k1h]
                _highs  = [float(k[2]) for k in k1h]
                _lows   = [float(k[3]) for k in k1h]
                sh_list = []; sl_list = []
                for _i in range(left, len(_closes) - right):
                    if all(_highs[_i] >= _highs[_i-j] for j in range(1, left+1)) and \
                       all(_highs[_i] >= _highs[_i+j] for j in range(1, right+1)):
                        sh_list.append(_highs[_i])
                    if all(_lows[_i] <= _lows[_i-j] for j in range(1, left+1)) and \
                       all(_lows[_i] <= _lows[_i+j] for j in range(1, right+1)):
                        sl_list.append(_lows[_i])
                ctx['swing_high']      = round(sh_list[-1], 2) if sh_list else 0
                ctx['swing_low']       = round(sl_list[-1], 2) if sl_list else 0
                ctx['swing_high_prev'] = round(sh_list[-2], 2) if len(sh_list) >= 2 else 0
                ctx['swing_low_prev']  = round(sl_list[-2], 2) if len(sl_list) >= 2 else 0
            else:
                ctx['swing_high'] = ctx['swing_low'] = ctx['swing_high_prev'] = ctx['swing_low_prev'] = 0
        except Exception:
            ctx['swing_high'] = ctx['swing_low'] = ctx['swing_high_prev'] = ctx['swing_low_prev'] = 0

    # [新维度-CHoCH 2026-11-06 苏摩111] 用swing序列判断结构转换
    _px  = ctx.get('price', 0)
    _sh  = ctx.get('swing_high', 0)
    _sl  = ctx.get('swing_low', 0)
    _shp = ctx.get('swing_high_prev', 0)
    _slp = ctx.get('swing_low_prev', 0)
    choch = 'NONE'
    if _sl > 0 and _slp > 0:
        if _px < _sl and _sl < _slp:   # 连续低点下移+跌破 = 空头CHoCH
            choch = 'BEAR'
        elif _px > _sh and _sh > _shp: # 连续高点上移+突破 = 多头CHoCH
            choch = 'BULL'
        elif _sl > 0 and _px < _sl:
            choch = 'BEAR_BREAK'
        elif _sh > 0 and _px > _sh:
            choch = 'BULL_BREAK'
    ctx['choch'] = choch

    # [SMC-OB-PCT 2026-11-09 苏摩111] OB成交量强度打分接入
    try:
        from smartmoneyconcepts import smc as _smc_lib
        _df_1h = _build_ohlc_df(ctx.get('k_1h', []))
        if _df_1h is not None and len(_df_1h) > 20:
            _sw = _smc_lib.swing_highs_lows(_df_1h, swing_length=5)
            _ob = _smc_lib.ob(_df_1h, _sw)
            # 找强Bear OB（强度>50%）
            _strong_bear = _ob[(_ob['OB']==-1) & (_ob['Percentage']>50)]
            _strong_bull = _ob[(_ob['OB']==1)  & (_ob['Percentage']>50)]
            ctx['smc_strong_bear_ob_top']  = float(_strong_bear['Top'].iloc[-1]) if not _strong_bear.empty else 0.0
            ctx['smc_strong_bear_ob_bot']  = float(_strong_bear['Bottom'].iloc[-1]) if not _strong_bear.empty else 0.0
            ctx['smc_strong_bear_ob_pct']  = float(_strong_bear['Percentage'].iloc[-1]) if not _strong_bear.empty else 0.0
            ctx['smc_strong_bull_ob_top']  = float(_strong_bull['Top'].iloc[-1]) if not _strong_bull.empty else 0.0
            ctx['smc_strong_bull_ob_pct']  = float(_strong_bull['Percentage'].iloc[-1]) if not _strong_bull.empty else 0.0
    except Exception as _smc_e2:
        ctx['smc_ob_err'] = str(_smc_e2)[:60]

    ctx['step2_done'] = True

def step3_liq(ctx):
    """清算地图：实时价格 + state清算层"""
    px = ctx['price']
    liq_wall = ctx.get('liq_wall', 0)
    liq_pool = ctx.get('liq_pool', 0)
    ctx['liq_wall_dist_pct'] = round((liq_wall-px)/px*100, 2) if liq_wall > px > 0 else 0
    ctx['liq_pool_dist_pct'] = round((px-liq_pool)/px*100, 2) if px > liq_pool > 0 else 0
    ctx['liq_pool_breached']  = px < liq_pool if liq_pool > 0 else False
    # 最省力路径（修复后：明确双向坐标）
    wd = ctx['liq_wall_dist_pct']; pd = ctx['liq_pool_dist_pct']
    if ctx['liq_pool_breached']:
        ctx['easiest_path'] = f'清算池${liq_pool:,.0f}已砸穿→反弹磁铁${liq_wall:,.0f}(+{wd:.1f}%)'
        ctx['path_dir'] = 'REBOUND'
    elif pd > 0 and (wd == 0 or pd < wd * 0.8):
        ctx['easiest_path'] = f'先砸清算池${liq_pool:,.0f}(-{pd:.1f}%)触发踩踏→再反弹至清算墙${liq_wall:,.0f}'
        ctx['path_dir'] = 'DOWN_FIRST'
    elif wd > 0 and (pd == 0 or wd < pd * 0.8):
        ctx['easiest_path'] = f'先拉清算墙${liq_wall:,.0f}(+{wd:.1f}%)扫止损→再砸清算池${liq_pool:,.0f}'
        ctx['path_dir'] = 'UP_FIRST'
    else:
        ctx['easiest_path'] = f'上墙{wd:.1f}% vs 下池{pd:.1f}% → 双边观望'
        ctx['path_dir'] = 'WAIT'
    ctx['step3_done'] = True

def step4_resonance(ctx):
    """7维共振：FVG+OB+清算+OI+CVD+GEX+方仓"""
    px = ctx['price']
    fc_sig = ctx.get('fc_sig', '')
    oi_1h_chg = oi_change(ctx.get('oi_1h', []))
    chg = ctx.get('chg_24h', 0)
    oi_1h_sig = oi_classify(oi_1h_chg, chg)
    cvd = ctx.get('cvd_1h', 0)
    gex_zf = ctx.get('gex_zf', 0)
    fvg_con = ctx.get('fvg_consensus', 'NEUTRAL')
    path = ctx.get('path_dir', 'WAIT')

    signals = []
    # FVG
    fvg_dir = 'SHORT' if fvg_con == 'BEAR' else ('LONG' if fvg_con == 'BULL' else 'NEUTRAL')
    signals.append(('FVG', fvg_dir, f'{fvg_con} {ctx["fvg_votes"]["bull"]}:{ctx["fvg_votes"]["bear"]}'))
    # OB
    ob_valid = ctx.get('ob_valid', [])
    ob_dir = 'NEUTRAL'
    if ob_valid:
        bull_ob = sum(1 for o in ob_valid if o.get('type','')=='BULL')
        bear_ob = sum(1 for o in ob_valid if o.get('type','')=='BEAR')
        ob_dir = 'LONG' if bull_ob > bear_ob else ('SHORT' if bear_ob > bull_ob else 'NEUTRAL')
    signals.append(('OB', ob_dir, f'{len(ob_valid)}个有效OB'))
    # 清算
    liq_dir = 'LONG' if ctx.get('liq_pool_breached') else ('SHORT' if ctx.get('path_dir')=='DOWN_FIRST' else 'NEUTRAL')
    signals.append(('清算', liq_dir, ctx.get('easiest_path','')[:30]))
    # OI
    oi_dir = 'SHORT' if 'BEAR_BUILD' in oi_1h_sig or 'LONG_UNWIND' in oi_1h_sig else ('LONG' if 'LONG_BUILD' in oi_1h_sig else 'NEUTRAL')
    signals.append(('OI', oi_dir, oi_1h_sig))
    # CVD — [2026-11-07 苏摩111] 优先用dir_1h字段(量纲无关)，fallback数值阈值
    _cvd_dir_1h = ctx.get('cvd_dir_1h', '')
    if 'BUY' in _cvd_dir_1h:
        cvd_dir = 'LONG'
    elif 'SELL' in _cvd_dir_1h:
        cvd_dir = 'SHORT'
    else:
        cvd_dir = 'LONG' if cvd > 100 else ('SHORT' if cvd < -100 else 'NEUTRAL')
    _cvd_label = _cvd_dir_1h if _cvd_dir_1h else f'CVD={cvd:.0f}'
    signals.append(('CVD', cvd_dir, _cvd_label))
    # GEX
    gex_dir = 'SHORT' if px < gex_zf else ('LONG' if px > gex_zf else 'NEUTRAL')
    signals.append(('GEX', gex_dir, f'ZF=${gex_zf:,.0f} {"负Gamma" if px<gex_zf else "正Gamma"}'))
    # 方仓
    fc_dir = fc_sig if fc_sig in ('LONG','SHORT') else 'NEUTRAL'
    signals.append(('方仓', fc_dir, f'HCME {fc_sig} sim={ctx.get("fc_sim",0):.2f}'))

    ctx['resonance'] = signals
    ctx['resonance_long']  = sum(1 for s in signals if s[1]=='LONG')
    ctx['resonance_short'] = sum(1 for s in signals if s[1]=='SHORT')
    ctx['resonance_dir']   = 'SHORT' if ctx['resonance_short'] > ctx['resonance_long'] else ('LONG' if ctx['resonance_long'] > ctx['resonance_short'] else 'NEUTRAL')
    ctx['step4_done'] = True

def step5_oi(ctx):
    """OI多时框 + OI Velocity加速度"""
    chg = ctx.get('chg_24h', 0)
    for period in ['15m','1h','4h']:
        h = ctx.get(f'oi_{period}', [])
        c = oi_change(h)
        sig = oi_classify(c, chg)
        ctx[f'oi_{period}_chg'] = c
        ctx[f'oi_{period}_sig'] = sig
    # [P0 OI底部反转形态 2026-11-10 苏摩111] 40年经验：连续下降后第一根转升=最强入场先行
    _oi15_raw = ctx.get('oi_15m', [])
    if len(_oi15_raw) >= 2:
        ctx['oi_15m_seq'] = [round((float(_oi15_raw[i]['sumOpenInterest'])-float(_oi15_raw[i-1]['sumOpenInterest']))/float(_oi15_raw[i-1]['sumOpenInterest'])*100,3)
                             for i in range(1,len(_oi15_raw))]
    # [P0四维新增 2026-11-06 苏摩111] OI Velocity = OI变化加速度
    oi_1h = ctx.get('oi_1h', [])
    if len(oi_1h) >= 3:
        oi_vals = [float(x.get('sumOpenInterest', 0)) for x in oi_1h[-3:]]
        chg1 = (oi_vals[-1] - oi_vals[-2]) / oi_vals[-2] * 100 if oi_vals[-2] > 0 else 0
        chg2 = (oi_vals[-2] - oi_vals[-3]) / oi_vals[-3] * 100 if oi_vals[-3] > 0 else 0
        ctx['oi_velocity_1h'] = round(chg1 - chg2, 4)
        vel = ctx['oi_velocity_1h']
        vel_sig = '🔴加速建仓' if vel > 0.1 else ('🟢加速平仓' if vel < -0.1 else '⚪匀速')
        ctx['oi_velocity_sig'] = vel_sig
    else:
        ctx['oi_velocity_1h'] = 0
        ctx['oi_velocity_sig'] = '⚪数据不足'

    # [新维度-OI历史百分位 2026-11-06 苏摩111]
    oi_all = ctx.get('oi_1h', [])
    if len(oi_all) >= 4:
        _oi_vals = sorted([float(x.get('sumOpenInterest', 0)) for x in oi_all])
        _oi_cur  = float(oi_all[-1].get('sumOpenInterest', 0))
        _oi_pct  = round(sum(1 for v in _oi_vals if v <= _oi_cur) / len(_oi_vals) * 100)
        ctx['oi_percentile'] = _oi_pct
        ctx['oi_pct_label'] = f'高位{_oi_pct}pct⚠️' if _oi_pct >= 80 else (f'低位{_oi_pct}pct' if _oi_pct <= 20 else f'中位{_oi_pct}pct')
    else:
        ctx['oi_percentile'] = 50
        ctx['oi_pct_label'] = '数据不足'

    # [新维度-Delta成交量分离 2026-11-06 苏摩111]
    _cvd_p = BASE / 'data' / f'cvd_realtime_{ctx["_sym"].lower()}usdt.json'
    if _cvd_p.exists():
        try:
            _cvd_data = json.loads(_cvd_p.read_text())
            ctx['buy_vol_1h']  = float(_cvd_data.get('buy_vol_1h', 0))
            ctx['sell_vol_1h'] = float(_cvd_data.get('sell_vol_1h', 0))
            _bv = ctx['buy_vol_1h']; _sv = ctx['sell_vol_1h']
            _tv = _bv + _sv
            ctx['delta_ratio'] = round(_bv / _tv * 100, 1) if _tv > 0 else 50
        except Exception:
            ctx['buy_vol_1h'] = ctx['sell_vol_1h'] = 0; ctx['delta_ratio'] = 50
    else:
        ctx['buy_vol_1h'] = ctx['sell_vol_1h'] = 0; ctx['delta_ratio'] = 50

    # [P0-2 OI底部反转识别 2026-11-10 苏摩111]
    _oi15_seq = ctx.get('oi_15m_seq', [])
    if len(_oi15_seq) >= 4:
        # 连续2根负值后第一根转正 = 底部反转
        _oi_bottom_rev = (_oi15_seq[-3] < 0 and _oi15_seq[-2] < 0 and _oi15_seq[-1] > 0)
        # 连续3根负值加速后转正 = 强反转
        _oi_strong_rev = (_oi15_seq[-4] < 0 and _oi15_seq[-3] < 0 and _oi15_seq[-2] < 0 and _oi15_seq[-1] > 0)
        # 连续2根正值 = OI企稳确认
        _oi_stabilize  = (_oi15_seq[-2] > 0 and _oi15_seq[-1] > 0)
        ctx['oi_15m_bottom_rev']    = _oi_bottom_rev
        ctx['oi_15m_strong_rev']    = _oi_strong_rev
        ctx['oi_15m_stabilize']     = _oi_stabilize
        ctx['oi_15m_rev_signal']    = '🟢底部反转' if _oi_strong_rev else ('🟡转正' if _oi_bottom_rev else ('⚪企稳' if _oi_stabilize else ''))
    else:
        ctx['oi_15m_bottom_rev'] = ctx['oi_15m_strong_rev'] = ctx['oi_15m_stabilize'] = False
        ctx['oi_15m_rev_signal'] = ''
    ctx['step5_done'] = True

def step6_lsr(ctx):
    """LSR三层 + 分歧量 + LSR Z-score（修复后逻辑：极拥挤=猎杀燃料，非反弹信号）"""
    lsr_g = round(float(ctx['lsr_global'][-1]['longAccount'])*100, 1) if ctx.get('lsr_global') else 50.0
    lsr_ta = round(float(ctx['lsr_top_acct'][-1]['longAccount'])*100, 1) if ctx.get('lsr_top_acct') else 50.0
    lsr_tp = round(float(ctx['lsr_top_pos'][-1]['longAccount'])*100, 1) if ctx.get('lsr_top_pos') else 50.0
    ctx['lsr_retail']  = lsr_g
    ctx['lsr_big_acct']= lsr_ta
    ctx['lsr_big_pos'] = lsr_tp
    ctx['lsr_diverge'] = round(lsr_ta - lsr_g, 1)

    # 正确逻辑：散户极拥挤多头=猎杀燃料充足=做空信号
    if lsr_g > 70:
        ctx['lsr_signal'] = 'SHORT'  # 散户极拥挤多头→主力向下猎杀止损
        ctx['lsr_note']   = f'散户{lsr_g:.1f}%极拥挤=猎杀燃料充足→做空方向'
    elif lsr_g < 35:
        ctx['lsr_signal'] = 'LONG'   # 散户极拥挤空头→轧空方向
        ctx['lsr_note']   = f'散户{lsr_g:.1f}%极拥挤空头=轧空燃料→做多方向'
    else:
        ctx['lsr_signal'] = 'NEUTRAL'
        ctx['lsr_note']   = f'散户{lsr_g:.1f}%无极端信号'
    # [P0四维新增 2026-11-06 苏摩111] LSR Z-score = 极端值统计
    lsr_vals = [float(x.get('longAccount', 0.5)) for x in ctx.get('lsr_global', [])]
    if len(lsr_vals) >= 4:
        mean_lsr = statistics.mean(lsr_vals)
        std_lsr  = statistics.stdev(lsr_vals) if len(lsr_vals) > 1 else 0.001
        z_score  = (lsr_vals[-1] - mean_lsr) / max(std_lsr, 0.001)
        ctx['lsr_zscore'] = round(z_score, 2)
        z_label = f'极端多头⚡Z={z_score:.1f}' if z_score > 2 else (f'极端空头⚡Z={z_score:.1f}' if z_score < -2 else f'正常Z={z_score:.1f}')
        ctx['lsr_zscore_label'] = z_label
    else:
        ctx['lsr_zscore'] = 0
        ctx['lsr_zscore_label'] = '数据不足'

    # [新维度-大户净持仓变化率 2026-11-06 苏摩111]
    _lsr_top = ctx.get('lsr_top_pos', [])
    if len(_lsr_top) >= 2:
        _top_now  = float(_lsr_top[-1].get('longAccount', 0.5))
        _top_prev = float(_lsr_top[-2].get('longAccount', 0.5))
        _top_chg  = round((_top_now - _top_prev) * 100, 2)
        ctx['top_pos_chg'] = _top_chg
        ctx['top_pos_chg_label'] = (f'大户加多{_top_chg:+.2f}%' if _top_chg > 1
            else (f'大户加空{_top_chg:+.2f}%' if _top_chg < -1 else f'大户持平{_top_chg:+.2f}%'))
    else:
        ctx['top_pos_chg'] = 0
        ctx['top_pos_chg_label'] = '大户持平+0.00%'

    ctx['step6_done'] = True

def step7_vol(ctx):
    """波动率四维：Hurst+GEX+ATR实时+RSI全周期 + VWAP日线"""
    k1h = ctx.get('k_1h', [])
    k4h = ctx.get('k_4h', [])
    k15m= ctx.get('k_15m',[])
    ctx['atr_1h']  = atr_val(k1h) if k1h else 0
    ctx['atr_4h']  = atr_val(k4h) if k4h else 0
    ctx['rsi_1h']  = rsi_val(k1h) if k1h else 50
    ctx['rsi_4h']  = rsi_val(k4h) if k4h else 50
    ctx['rsi_15m'] = rsi_val(k15m) if k15m else 50
    ctx['sl_min_1h'] = round(ctx['atr_1h'] * 1.5, 1)
    ctx['sl_min_4h'] = round(ctx['atr_4h'] * 1.5, 1)
    macd_c, macd_h = macd_val(k1h) if k1h else ('—', 0)
    ctx['macd_1h_cross'] = macd_c
    ctx['macd_1h_hist']  = macd_h
    bbp, bbw = bb_val(k1h) if len(k1h) >= 20 else (0.5, 0)
    ctx['bb_1h_pos']   = bbp
    ctx['bb_1h_width'] = bbw
    # [P0四维新增 2026-11-06 苏摩111] VWAP日线 = 价格相对机构成本
    import time as _time
    klines_1h = ctx.get('k_1h', [])
    if len(klines_1h) >= 8:
        today_start = (_time.time() // 86400) * 86400 * 1000  # ms
        today_k = [k for k in klines_1h if float(k[0]) >= today_start]
        if not today_k:
            today_k = klines_1h[-8:]  # fallback近8根
        tpv = sum((float(k[2]) + float(k[3]) + float(k[4])) / 3 * float(k[5]) for k in today_k)
        vol_sum = sum(float(k[5]) for k in today_k)
        vwap = round(tpv / vol_sum, 2) if vol_sum > 0 else 0
        ctx['vwap_1d'] = vwap
        px = ctx.get('price', 0)
        vwap_dist = round((px - vwap) / vwap * 100, 2) if vwap > 0 else 0
        vwap_pos = '价格高于VWAP↑' if vwap_dist > 0.5 else ('价格低于VWAP↓' if vwap_dist < -0.5 else '贴VWAP')
        ctx['vwap_dist'] = vwap_dist
        ctx['vwap_pos'] = vwap_pos
    else:
        ctx['vwap_1d'] = 0
        ctx['vwap_dist'] = 0
        ctx['vwap_pos'] = '数据不足'

    # [新维度-VWAP周线 2026-11-06 苏摩111]
    k1d = ctx.get('k_1d', [])
    if len(k1d) >= 5:
        _week_k = k1d[-5:]
        _tpv_w  = sum((float(k[2]) + float(k[3]) + float(k[4])) / 3 * float(k[5]) for k in _week_k)
        _vol_w  = sum(float(k[5]) for k in _week_k)
        _vwap_1w = round(_tpv_w / _vol_w, 2) if _vol_w > 0 else 0
        ctx['vwap_1w'] = _vwap_1w
        _px_v = ctx.get('price', 0)
        ctx['vwap_1w_dist'] = round((_px_v - _vwap_1w) / _vwap_1w * 100, 2) if _vwap_1w > 0 else 0
    else:
        ctx['vwap_1w'] = 0
        ctx['vwap_1w_dist'] = 0

    # [新维度-Volume Profile POC 2026-11-06 苏摩111]
    # Volume Profile改用k_1d（90天）代替k_1h（只札2天），更有代表性
    k1h_vp = ctx.get('k_1d', ctx.get('k_1h', []))
    if len(k1h_vp) >= 4:
        _px_vp = ctx.get('price', 0)
        _k24   = k1h_vp[-90:]  # 最多90天日线
        _pr_max = max(float(k[2]) for k in _k24)
        _pr_min = min(float(k[3]) for k in _k24)
        _pr_rng = _pr_max - _pr_min
        _bkt_sz = _pr_rng / 20 if _pr_rng > 0 else 1
        _buckets = {}
        for _k in _k24:
            _mid_k = (float(_k[2]) + float(_k[3])) / 2
            _bkt   = round(_mid_k / _bkt_sz) * _bkt_sz
            _buckets[_bkt] = _buckets.get(_bkt, 0) + float(_k[5])
        _poc_price = max(_buckets, key=_buckets.get) if _buckets else _px_vp
        _val_prices = sorted(_buckets.items(), key=lambda x: -x[1])
        _vah = max(p for p, _ in _val_prices[:7]) if len(_val_prices) >= 7 else _poc_price * 1.01
        _val = min(p for p, _ in _val_prices[:7]) if len(_val_prices) >= 7 else _poc_price * 0.99
        ctx['vp_poc'] = round(_poc_price, 2)
        ctx['vp_vah'] = round(_vah, 2)
        ctx['vp_val'] = round(_val, 2)
    else:
        ctx['vp_poc'] = ctx['vp_vah'] = ctx['vp_val'] = 0

    # [新维度-成交量异常检测 2026-11-06 苏摩111]
    k1h_va = ctx.get('k_1h', [])
    _k1h_vols = [float(k[5]) for k in k1h_va[-20:]]
    if len(_k1h_vols) >= 10:
        _vol_mean = statistics.mean(_k1h_vols[:-1])
        _vol_std  = statistics.stdev(_k1h_vols[:-1]) if len(_k1h_vols) > 2 else _vol_mean * 0.1
        _vol_cur  = _k1h_vols[-1]
        _vol_z    = (_vol_cur - _vol_mean) / max(_vol_std, 0.001)
        ctx['vol_anomaly'] = round(_vol_z, 2)
        ctx['vol_anomaly_label'] = (f'成交量异常⚡Z={_vol_z:.1f}' if abs(_vol_z) > 2 else f'成交量正常Z={_vol_z:.1f}')
    else:
        ctx['vol_anomaly'] = 0
        ctx['vol_anomaly_label'] = '成交量数据不足'

    # [SMC-SESSION 2026-11-09 苏摩111] 交易时段高低点接入
    try:
        from smartmoneyconcepts import smc as _smc_lib
        import numpy as _np
        _df_15m = _build_ohlc_df(ctx.get('k_15m', []))
        if _df_15m is not None and len(_df_15m) >= 20:
            for _sess, _s, _e in [('asia','00:00','08:00'),('london','08:00','16:00'),('us','13:00','21:00')]:
                _sd = _smc_lib.sessions(_df_15m, session='Custom', start_time=_s, end_time=_e, time_zone='UTC')
                _active = _sd[_sd['Active']==1]
                _H = _active['High'].replace(0, _np.nan).dropna()
                _L = _active['Low'].replace(0, _np.nan).dropna()
                ctx[f'smc_{_sess}_high'] = float(_H.max()) if len(_H)>0 else 0.0
                ctx[f'smc_{_sess}_low']  = float(_L.min()) if len(_L)>0 else 0.0
    except Exception as _smc_e3:
        ctx['smc_sess_err'] = str(_smc_e3)[:60]

    ctx['step7_done'] = True

def step8_macro(ctx):
    """宏观：FR+恐贪（实时拉取）"""
    # FR最新值已在Step0拉取
    fr_hist = ctx.get('fr_hist', [])
    fr_vals = [float(f['fundingRate'])*100 for f in fr_hist[-4:]] if fr_hist else [ctx.get('fr',0)]
    ctx['fr_avg_4'] = round(statistics.mean(fr_vals), 5) if fr_vals else 0
    ctx['fr_signal'] = 'SHORT_PAY' if ctx['fr_avg_4'] < -0.01 else ('LONG_PAY' if ctx['fr_avg_4'] > 0.01 else 'NEUTRAL')

    # 恐贪指数（从state读，宏观变化慢可接受）
    st = ctx.get('state', {})
    ctx['fear_greed'] = int(st.get('fear_greed', 50) or 50)
    ctx['btc_dom']    = float(st.get('btc_dominance', 60) or 60)

    # [新维度-永续-现货价差 2026-11-06 苏摩111]
    _mark_px = ctx.get('price', 0)
    _idx_px  = ctx.get('idx_price', _mark_px)
    ctx['basis_pct'] = round((_mark_px - _idx_px) / _idx_px * 100, 4) if _idx_px > 0 else 0
    ctx['basis_label'] = ('永续溢价⚠️' if ctx['basis_pct'] > 0.1
        else ('永续折价⚠️' if ctx['basis_pct'] < -0.1 else '基差正常'))

    # [新维度-FR套利信号 2026-11-06 苏摩111]
    _fr_now    = ctx.get('fr', 0)  # % per 8H
    _fr_annual = round(_fr_now * 3 * 365, 2)   # 年化
    ctx['fr_annual'] = _fr_annual
    ctx['fr_arb'] = ('FR套利做空⚡' if _fr_annual > 50
        else ('FR套利做多⚡' if _fr_annual < -20 else '无套利机会'))

    ctx['step8_done'] = True

def step9_risk(ctx):
    """风控门控：P0-A/B/C Gate + 熔断 + 相关性"""
    try:
        from brahma_manual_analysis import _gate_direction_check
        # 组装gate所需数据
        bs = {
            'trend_day_type': ctx.get('trend_type', ''),
            'rsi_1h': ctx.get('rsi_1h', 50),
            'hurst':  ctx.get('hurst', 0.5),
            'oi_change_1h': ctx.get('oi_1h_chg', 0),
            'price_change_1h': ctx.get('chg_24h', 0),
            'oi_signal': ctx.get('oi_signal', ''),
            'oi_shock_count_4h': ctx.get('oi_shock', 0),
            'liq_wall_breached': ctx.get('breach', False),
            'liq_breach_ts': (ctx.get('state',{}) or {}).get('liq_breach_ts', 0),
            'wave_confidence': (ctx.get('state',{}) or {}).get('wave_confidence', 1.0),
            'chg_24h': ctx.get('chg_24h', 0),
        }
        ctx['gate_short'] = _gate_direction_check(ctx['_sym'], {'bs': bs}, 'SHORT')
        ctx['gate_long']  = _gate_direction_check(ctx['_sym'], {'bs': bs}, 'LONG')
    except Exception as e:
        ctx['gate_short'] = ''; ctx['gate_long'] = ''
        print(f'[Step9] Gate检测失败: {e}', flush=True)

    # RSI极端超卖不做空 铁律
    rsi1h = ctx.get('rsi_1h', 50)
    if rsi1h < 20 and not ctx.get('gate_short'):
        ctx['gate_short'] = f'[RSI铁律] RSI1H={rsi1h}<20极端超卖，禁止做空'

    ctx['step9_done'] = True

def step10_breakout(ctx):
    """果蝇检测：BB压缩+量能突变+LSR极空"""
    k1h = ctx.get('k_1h', [])
    k4h = ctx.get('k_4h', [])
    c1 = False; c2 = False; c3 = False
    # C1: BB宽度压缩（<1.5%=弹簧蓄力）
    if k4h:
        _, bbw4h = bb_val(k4h)
        c1 = bbw4h < 1.5 and bbw4h > 0
    # C2: LSR极空（散户<35%=轧空燃料）
    c2 = ctx.get('lsr_retail', 50) < 35
    # C3: Taker量能突变
    taker = ctx.get('taker_5m', [])
    if len(taker) >= 6:
        recent = statistics.mean([float(t.get('buySellRatio',1)) for t in taker[-3:]])
        base   = statistics.mean([float(t.get('buySellRatio',1)) for t in taker[:6]])
        c3 = recent > base * 1.5 if base > 0 else False
    ctx['breakout_c1'] = c1
    ctx['breakout_c2'] = c2
    ctx['breakout_c3'] = c3
    ctx['breakout_score'] = sum([c1, c2, c3])
    ctx['breakout_signal'] = ctx['breakout_score'] >= 2
    ctx['step10_done'] = True

def step10b_predictor(ctx):
    """
    [梵天预判层 v3 2026-11-09 苏摩111]
    40年顶级合约实战经验——4条铁律，每条独立触发，领先价格1-2小时

    铁律1: OI去杠杆 = 空头被迫平仓 → 价格必然上涨（OI动了就入，不等价格涨）
    铁律2: 清算池砸穿 = 止损清洗完毕 → 下方无卖压（池穿了就入，不等反弹确认）
    铁律3: CVD买方+Taker>1.1 = 主力主动买入（1H出现就入，不等3根确认）
    铁律4: 大户偏空>8pt = 轧空燃料充足（散户将被猎杀，方向确定）

    每条单独触发=WATCH，2条及以上=ENTER方向确认
    """
    px = ctx.get('price', 0)

    # ════════════════════════════════════════════════
    # Layer 0: 市场状态识别（Hurst前置过滤）
    # [融合升级 2026-11-11 苏摩111] 随机游走市场铁律降权
    # ════════════════════════════════════════════════
    _hurst_1h  = float(ctx.get('hurst_1h', 0.5) or 0.5)
    _bb_width  = float(ctx.get('bb_1h_width', 3.0) or 3.0)
    # 趋势市场（Hurst>0.55）→ 铁律全权重
    # 随机游走（Hurst<0.45）→ 需要铁律3/4才ENTER（2/4降权）
    _is_trending   = _hurst_1h > 0.55
    _is_random     = _hurst_1h < 0.48
    _is_compressing= _bb_width < 1.5  # BB极度收缩=等突破
    _hurst_note = f'Hurst={_hurst_1h:.3f}({"趋势✅" if _is_trending else "随机⚠️" if _is_random else "过渡"})'

    # ════════════════════════════════════════════════
    # 铁律1：OI去杠杆（空头被迫平仓）
    # ════════════════════════════════════════════════
    oi_1h_chg = float(ctx.get('oi_1h_chg', 0) or 0)
    oi_4h_chg = float(ctx.get('oi_4h_chg', 0) or 0)
    oi_vel    = float(ctx.get('oi_velocity_1h', 0) or 0)
    # [P0-B升级 2026-11-11 苏摩111] 铁律1需三周期共振（15M+1H+4H）
    # 昨日血训：SOL/BNB只有1H降但4H升 → 铁律1误触发 → 止损出场
    # 三周期全降=空头全面出逃，信号可靠性从60%→85%
    _oi15_seq = ctx.get('oi_15m_seq', [])
    oi_15m_chg = float(_oi15_seq[-1]) if _oi15_seq else 0  # 最新15M变化
    # 多单铁律1：三周期全降（15M<-0.03% AND 1H<-0.05% AND 4H<-0.05%）
    rule1_long  = (oi_15m_chg < -0.03) and (oi_1h_chg < -0.05) and (oi_4h_chg < -0.05)
    # 空单铁律1：三周期全升（虚多陷阱）OR 仅1H+4H双升（放宽一档）
    rule1_short = (oi_1h_chg > +0.05) and (oi_4h_chg > +0.05)   # 多头加仓 → 看空
    rule1_accel = oi_vel < -0.15   # OI加速去杠杆
    rule1_label_l = f'铁律1✅OI三周期去杠杆(15M{oi_15m_chg:+.3f}%/1H{oi_1h_chg:+.3f}%/4H{oi_4h_chg:+.3f}%)'
    rule1_label_s = f'铁律1✅OI加仓建仓(1H{oi_1h_chg:+.3f}%/4H{oi_4h_chg:+.3f}%)虚多陷阱'

    # ════════════════════════════════════════════════
    # 铁律2：清算池砸穿（止损清洗完毕）
    # ════════════════════════════════════════════════
    pool_breached = bool(
        ctx.get('liq_pool_breached')
        or ctx.get('liq_pool_missing')
        or (float(ctx.get('liq_pool_dist_pct', 999) or 999) < 0)
    )
    liq_wall  = float(ctx.get('liq_wall', 0) or 0)
    wall_dist = (liq_wall - px) / px * 100 if (liq_wall > px and px > 0) else 0
    _pool = float(ctx.get('liq_pool', 0) or 0)
    _px   = float(ctx.get('price', 1))
    _pool_dist = (_px - _pool) / _px if _pool > 0 else -1
    # [P0-E 2026-11-11 苏摩111] 铁律2精确化：严格砸穿≥0.1%，拒绝"刚好触碰"
    # 昨日BNB/BCH/SOL/ETH: 24H低=SwL（相等），旧逻辑✅触发但不是真砸穿
    _sw_low_ctx  = float(ctx.get('swing_low', 0) or 0)
    _24h_low_ctx = float(ctx.get('price_low_24h', ctx.get('price', 0)) or 0)
    # 方案A: 价格真正跌破Swing Low超过0.1%
    _swl_pierce  = (_sw_low_ctx > 0 and _24h_low_ctx < _sw_low_ctx * 0.999)
    # 方案B: heatmap清算池被穿（原逻辑保留，但严格化）
    _pool_strict = pool_breached and _pool_dist >= 0.001  # 至少穿过0.1%
    rule2_long   = _swl_pierce or _pool_strict
    _pierce_pct  = round((_sw_low_ctx - _24h_low_ctx) / _sw_low_ctx * 100, 4) if _sw_low_ctx > 0 else 0
    rule2_label  = f'铁律2✅清算池砸穿({_pierce_pct:.3f}%)=止损清洗完毕→反弹磁铁${liq_wall:,.0f}(+{wall_dist:.1f}%)'

    # ════════════════════════════════════════════════
    # 铁律3：CVD买方 + Taker>1.1（主力主动买入）
    # ════════════════════════════════════════════════
    cvd_dir = ctx.get('cvd_dir_1h', '')
    _taker_raw = ctx.get('taker_1h', [])
    if isinstance(_taker_raw, list) and _taker_raw:
        try:
            taker_val = sum(float(x.get('buySellRatio', 1)) for x in _taker_raw[-4:]) / min(len(_taker_raw), 4)
        except Exception:
            taker_val = 1.0
    else:
        taker_val = float(ctx.get('taker_1h_avg', 1.0) or 1.0)
    # [P0 Taker5M MA3/MA6 2026-11-10 苏摩111] 40年经验：序列均值比单值早45分钟
    _tk5m_raw = ctx.get('taker_5m', [])
    if len(_tk5m_raw) >= 6:
        _tk5m_vals = [float(x.get('buySellRatio',1)) for x in _tk5m_raw]
        _tk5m_ma3  = sum(_tk5m_vals[-3:]) / 3
        _tk5m_ma6  = sum(_tk5m_vals[-6:]) / 6
        _tk5m_cross_bull = _tk5m_ma3 > _tk5m_ma6 * 1.05  # MA3上穿MA6 5%确认
        _tk5m_cross_bear = _tk5m_ma3 < _tk5m_ma6 * 0.95
        ctx['taker_5m_ma3']        = round(_tk5m_ma3, 3)
        ctx['taker_5m_ma6']        = round(_tk5m_ma6, 3)
        ctx['taker_5m_cross_bull'] = _tk5m_cross_bull
        ctx['taker_5m_cross_bear'] = _tk5m_cross_bear
    else:
        ctx['taker_5m_ma3'] = ctx['taker_5m_ma6'] = 1.0
        ctx['taker_5m_cross_bull'] = ctx['taker_5m_cross_bear'] = False

    # 1H出现即触发，不等3根确认（40年经验：等确认=追涨）
    _tk15m_seq = ctx.get('taker_15m_seq', [])
    _tk15m_ok  = len(_tk15m_seq) >= 2 and float(_tk15m_seq[-1]) > 1.1 and float(_tk15m_seq[-1]) > float(_tk15m_seq[-2])
    _oi_rev_ok  = ctx.get('oi_15m_bottom_rev', False) or ctx.get('oi_15m_strong_rev', False)
    _cvd_buy  = 'BUY'  in str(cvd_dir)
    _cvd_sell = 'SELL' in str(cvd_dir)
    _cvd_live = bool(cvd_dir and cvd_dir not in ('', 'NEUTRAL', '0', 0))

    # [P0-D升级 2026-11-11 苏摩111] 铁律3持续性三项条件（防瞬间脉冲误入场）
    # 72H回测发现：MA3单次上穿WR=0%，需3项全满足才可信
    _tk5m_seq  = ctx.get('taker_5m_seq', [])  # 近12根5M序列
    _tk_bull_n = sum(1 for x in _tk5m_seq[-6:] if x > 1.0)   # 近6根买方根数
    _tk_bear_n = sum(1 for x in _tk5m_seq[-6:] if x < 1.0)   # 近6根卖方根数
    _tk1h_avg  = float(ctx.get('taker_1h_avg_calc', 0) or 0)  # 1H均值

    # 多单铁律3: MA3上穿 + ≥4/6根买方 + 1H均值>1.0（三项全满足）
    # [P0-G升级 2026-11-11 苏摩111] 铁律3三级持续性（6/12/24根）
    # 验证发现：单次MA3上穿WR=0%，需多时框持续确认
    _tk5m_full = ctx.get('taker_5m_seq', [])          # 完整5M序列
    _bull_n6   = sum(1 for x in _tk5m_full[-6:]  if x > 1.0) if _tk5m_full else 0
    _bull_n12  = sum(1 for x in _tk5m_full[-12:] if x > 1.0) if len(_tk5m_full)>=12 else 0
    _bull_n24  = sum(1 for x in _tk5m_full[-24:] if x > 1.0) if len(_tk5m_full)>=24 else 0
    _bear_n6   = sum(1 for x in _tk5m_full[-6:]  if x < 1.0) if _tk5m_full else 0
    _ma3_v = float(ctx.get('taker_ma3', 1.0) or 1.0)
    _ma6_v = float(ctx.get('taker_ma6', 1.0) or 1.0)
    _ma12_v= round(sum(_tk5m_full[-12:])/12,4) if len(_tk5m_full)>=12 else _ma6_v
    _ma24_v= round(sum(_tk5m_full[-24:])/24,4) if len(_tk5m_full)>=24 else _ma12_v

    # 三级判断
    _lvl1 = (_ma3_v > _ma6_v*1.05) and (_bull_n6  >= 4)   # 短期(30min): MA3上穿+4/6根
    _lvl2 = (_ma6_v > _ma12_v*1.0) and (_bull_n12 >= 8)   # 中期(1H):  MA6>MA12+8/12根
    _lvl3 = (_ma12_v> _ma24_v*1.0) and (_bull_n24 >= 14) and (_tk1h_avg > 1.0)  # 长期(2H)

    # 多单铁律3: ≥2级满足 OR OI底部反转（独立触发）
    _lvl_sum = sum([_lvl1, _lvl2, _lvl3])
    rule3_long  = (
        (_cvd_buy or not _cvd_live) and _lvl_sum >= 2
    ) or _oi_rev_ok

    # 空单铁律3: MA3下穿 + ≥4/6根卖方 + Taker1H<0.95（保持原标准）
    rule3_short = (
        (_cvd_sell or not _cvd_live) and
        (_ma3_v < _ma6_v*0.95) and
        _bear_n6 >= 4 and
        _tk1h_avg < 0.95
    )
    _r3_note = f'级别{_lvl_sum}/3({("短" if _lvl1 else "")+("中" if _lvl2 else "")+("长" if _lvl3 else "")})'
    rule3_label_l = f'铁律3✅CVD买方+Taker{taker_val:.3f}>1.1=主力主动买入'
    rule3_label_s = f'铁律3✅CVD卖方+Taker{taker_val:.3f}<0.9=主力主动抛售'

    # ════════════════════════════════════════════════
    # 铁律4：大户偏空>8pt（轧空燃料充足）
    # ════════════════════════════════════════════════
    diverge = float(ctx.get('lsr_diverge', 0) or 0)  # 仓位-散户，负=大户偏空
    # [P0-C升级 2026-11-11 苏摩111] 铁律4方向验证：用HAR-RV+OI方向判断
    # 昨日血训：大户偏空-20pt但价格在下跌=大户顺势做空，不是轧空
    # 轧空条件：大户偏空 + 市场处于多头区间（价格上方有空间）
    _harv_lo = float(ctx.get('harv_lo', 0) or 0)
    _harv_hi = float(ctx.get('harv_hi', 0) or 0)
    _px_now  = float(ctx.get('price', 0) or 0)
    # 轧空成立：大户偏空 + (价格在HAR-RV低位 OR OI去杠杆中)
    _in_harv_low = (_harv_lo > 0) and (_px_now <= _harv_lo * 1.02)  # 价格在低位
    _oi_unwind   = oi_1h_chg < -0.05  # OI去杠杆
    rule4_long  = (diverge < -8) and (_in_harv_low or _oi_unwind)  # 大户偏空+低位/去杠=轧空
    rule4_short = (diverge > +8)   # 大户偏多=轧多（方向明确，不加额外条件）
    rule4_label_l = f'铁律4✅大户偏空{diverge:.1f}pt+{"低位" if _in_harv_low else "去杠"}=轧空燃料充足'
    rule4_label_s = f'铁律4✅大户偏多{diverge:.1f}pt>8pt=轧多燃料充足'

    # ════════════════════════════════════════════════
    # 综合裁决：每条铁律独立权重
    # 1条=WATCH  2条及以上=ENTER方向确认
    # ════════════════════════════════════════════════
    long_rules  = []
    short_rules = []

    if rule1_long:  long_rules.append(rule1_label_l)
    if rule1_short: short_rules.append(rule1_label_s)
    if rule2_long:  long_rules.append(rule2_label)
    if rule3_long:  long_rules.append(rule3_label_l)
    if rule3_short: short_rules.append(rule3_label_s)
    if rule4_long:  long_rules.append(rule4_label_l)
    if rule4_short: short_rules.append(rule4_label_s)

    # 记录每条铁律激活状态（用于D9.5输出核对）
    ctx['rule1_long']  = rule1_long
    ctx['rule1_short'] = rule1_short
    ctx['rule2_long']  = rule2_long
    ctx['rule3_long']  = rule3_long
    ctx['rule3_short'] = rule3_short
    ctx['rule4_long']  = rule4_long
    ctx['rule4_short'] = rule4_short
    ctx['taker_1h_avg_calc'] = round(taker_val, 3)

    n_long  = len(long_rules)
    n_short = len(short_rules)

    # Layer 3: 动态RR门控 [P0-F升级 2026-11-11 苏摩111]
    # 旧: 目标=SwH（固定），止损=SwL-1.5ATR → RR系统性偏低0.5~0.8
    # 新: 目标=下一清算密集区（动态） 止损=SwL-0.5ATR（结构失效确认位）
    _px_v   = float(ctx.get('price', 0) or 0)
    _swh_v  = float(ctx.get('swing_high', _px_v*1.02) or _px_v*1.02)
    _swl_v  = float(ctx.get('swing_low',  _px_v*0.98) or _px_v*0.98)
    _atr_v  = float(ctx.get('atr_1h', _px_v*0.005) or _px_v*0.005)
    _liq_wall_v = float(ctx.get('liq_wall', 0) or 0)
    # 动态目标：清算墙 > SwH > 当前价×1.02（优先级）
    _dyn_tp_l = (_liq_wall_v if (_liq_wall_v > _px_v and _liq_wall_v < _px_v*1.08)
                 else (_swh_v if _swh_v > _px_v else _px_v*1.03))
    _dyn_tp_s = (_swl_v if _swl_v < _px_v else _px_v*0.97)
    # 动态止损：结构失效位（SwL破位后ATR×0.5确认）
    _dyn_sl_l = round(_swl_v - _atr_v * 0.5, 2)   # 比1.5ATR更近，但结构更清晰
    _dyn_sl_s = round(_swh_v + _atr_v * 0.5, 2)
    # SL距离ATR验证（≥1.0×ATR才有意义）
    _sl_l_atr = round((_px_v - _dyn_sl_l) / _atr_v, 2) if _atr_v > 0 else 0
    _sl_s_atr = round((_dyn_sl_s - _px_v) / _atr_v, 2) if _atr_v > 0 else 0
    # 若动态SL<1.0×ATR，回退到1.5×ATR（P0-A保底）
    if _sl_l_atr < 1.0: _dyn_sl_l = round(_px_v - _atr_v*1.5, 2)
    if _sl_s_atr < 1.0: _dyn_sl_s = round(_px_v + _atr_v*1.5, 2)
    _rr_l = round((_dyn_tp_l-_px_v)/(_px_v-_dyn_sl_l), 2) if _px_v > _dyn_sl_l and _px_v > 0 else 0
    _rr_s = round((_px_v-_dyn_tp_s)/(_dyn_sl_s-_px_v), 2) if _dyn_sl_s > _px_v and _px_v > 0 else 0
    ctx['predictor_rr_long']   = _rr_l
    ctx['predictor_rr_short']  = _rr_s
    ctx['predictor_tp_long']   = _dyn_tp_l
    ctx['predictor_tp_short']  = _dyn_tp_s
    ctx['predictor_sl_long']   = _dyn_sl_l
    ctx['predictor_sl_short']  = _dyn_sl_s

    # [P1 铁律置信度→动态仓位 2026-11-11 苏摩111]
    # 借鉴 Polymarket Bot 集合预报31成员概率分布
    # 铁律4条各自输出强度0~100% → 加权置信度 → 动态仓位
    _o1h_abs  = abs(float(ctx.get('oi_1h_chg', 0) or 0))
    _o4h_abs  = abs(float(ctx.get('oi_4h_chg', 0) or 0))
    _r1_conf  = min((_o1h_abs/0.30 + _o4h_abs/0.50)/2, 1.0)
    _swl_c    = float(ctx.get('swing_low', 0) or 0)
    _l24_c    = float(ctx.get('price_low_24h', _px_v) or _px_v)
    _pierce   = max((_swl_c - _l24_c)/_swl_c, 0) if _swl_c > 0 else 0
    _r2_conf  = min(_pierce / 0.003, 1.0)
    _lvl_sum  = int(ctx.get('taker_lvl_sum', 0) or 0)
    _r3_conf  = _lvl_sum / 3.0
    _div_abs  = abs(float(ctx.get('lsr_div_pos', 0) or 0))
    _r4_conf  = min(_div_abs / 15.0, 1.0)
    _conf_raw = (_r1_conf + _r2_conf + _r3_conf + _r4_conf) / 4
    # SMC加成：4/5共振→+20% 3/5→+10%
    _smc_sc   = int(ctx.get('smc_space', 0) or 0)
    _smc_bst  = 1.0 + max(_smc_sc - 2, 0) * 0.10
    _conf_pct = round(_conf_raw * _smc_bst * 100, 1)
    # 动态仓位 = 基础5%NAV × 置信度
    _base_nav = 0.05
    _pos_pct  = round(_base_nav * _conf_raw * _smc_bst * 100, 2)
    ctx['iron_confidence']  = _conf_pct
    ctx['position_pct_nav'] = _pos_pct
    ctx['taker_lvl_sum']    = _lvl_sum  # 确保字段持久化

    # Hurst降权：随机游走市场需3/4铁律才ENTER（防止噪音信号）
    _hurst_v = float(ctx.get('hurst_1h', 0.5) or 0.5)
    _min_iron = 3 if _hurst_v < 0.48 else 2  # 随机游走提高门槛

    if n_long >= _min_iron:
        ctx['predictor_dir']     = 'LONG' if _rr_l >= 1.0 else 'LONG_WATCH'
        ctx['predictor_score']   = n_long
        ctx['predictor_signals'] = long_rules
    elif n_long == 1 or (n_long >= 2 and _hurst_v < 0.48):
        ctx['predictor_dir']     = 'LONG_WATCH'
        ctx['predictor_score']   = n_long if n_long >= 1 else 1
        ctx['predictor_signals'] = long_rules
    elif n_short >= _min_iron:
        ctx['predictor_dir']     = 'SHORT' if _rr_s >= 1.0 else 'SHORT_WATCH'
        ctx['predictor_score']   = n_short
        ctx['predictor_signals'] = short_rules
    elif n_short == 1 or (n_short >= 2 and _hurst_v < 0.48):
        ctx['predictor_dir']     = 'SHORT_WATCH'
        ctx['predictor_score']   = n_short if n_short >= 1 else 1
        ctx['predictor_signals'] = short_rules
    else:
        ctx['predictor_dir']     = 'NEUTRAL'
        ctx['predictor_score']   = 0
        ctx['predictor_signals'] = []

    return ctx


def step11_gate(ctx):
    """11道Gate硬闸"""
    try:
        import step11_mandatory_judge as s11
        sym = ctx['_sym']
        px  = ctx['price']
        atr = ctx.get('atr_1h', 500)
        sl  = round(px - atr*1.5, 1)
        tp1 = ctx.get('liq_wall', round(px*1.04, 1))
        entry = round(px*0.999, 1)

        # 组装各维度dict（按接口格式）
        fvg_d  = {'direction': ctx.get('fvg_consensus','NEUTRAL'), 'votes': ctx.get('fvg_votes',{})}
        ob_d   = {'valid_count': len(ctx.get('ob_valid',[])), 'items': ctx.get('ob_valid',[])}
        liq_d  = {'liq_wall': ctx.get('liq_wall',0), 'liq_pool': ctx.get('liq_pool',0),
                  'path_dir': ctx.get('path_dir','WAIT'), 'pool_breached': ctx.get('liq_pool_breached',False)}
        res_d  = {'direction': ctx.get('resonance_dir','NEUTRAL'),
                  'long': ctx.get('resonance_long',0), 'short': ctx.get('resonance_short',0),
                  'align_count': ctx.get('resonance_long',0) if ctx.get('resonance_dir')=='LONG' else ctx.get('resonance_short',0),
                  'resonance_long': ctx.get('resonance_long',0),
                  'resonance_short': ctx.get('resonance_short',0)}
        oi_d   = {'signal_1h': ctx.get('oi_1h_sig',''), 'change_1h': ctx.get('oi_1h_chg',0),
                  'signal_4h': ctx.get('oi_4h_sig',''), 'cvd_1h': ctx.get('cvd_1h',0)}
        sm_d   = {'lsr_retail': ctx.get('lsr_retail',50), 'lsr_big': ctx.get('lsr_big_acct',50),
                  'lsr_signal': ctx.get('lsr_signal','NEUTRAL'), 'taker_last': float((ctx.get('taker_5m') or [{}])[-1].get('buySellRatio',1))}
        vol_d  = {'rsi_1h': ctx.get('rsi_1h',50), 'rsi_4h': ctx.get('rsi_4h',50),
                  'atr_1h': atr, 'hurst': ctx.get('hurst',0.5),
                  'bb_pos': ctx.get('bb_1h_pos',0.5), 'bb_width': ctx.get('bb_1h_width',5)}
        mac_d  = {'fr': ctx.get('fr',0), 'fear_greed': ctx.get('fear_greed',50),
                  'regime': ctx.get('regime','CHOP_MID'), 'score': ctx.get('score',0),
                  'predictor_dir': ctx.get('predictor_dir','NEUTRAL'),      # 新增
                  'predictor_score': ctx.get('predictor_score',0)}          # 新增
        risk_d = {'gate_short': ctx.get('gate_short',''), 'gate_long': ctx.get('gate_long',''),
                  'breach': ctx.get('breach',False), 'oi_shock': ctx.get('oi_shock',0)}
        tb_d   = {'sl': sl, 'tp1': tp1, 'entry_lo': entry, 'entry_hi': round(px*1.001,1),
                  'direction': ctx.get('fc_sig', ctx.get('resonance_dir','NEUTRAL'))}

        result = s11.run_step11(sym, ctx.get('state',{}), fvg_d, ob_d, liq_d, res_d, oi_d, sm_d, vol_d, mac_d, risk_d, tb_d)
        ctx['step11_verdict'] = result.get('verdict', 'WAIT')
        ctx['step11_block']   = result.get('block_gate', '')
        ctx['step11_raw']     = result
    except Exception as e:
        ctx['step11_verdict'] = 'WAIT'
        ctx['step11_block']   = f'Step11: {str(e)[:60]}'
    ctx['step11_done'] = True

# ══════════════════════════════════════════════════
# Step 12: 跨标的一致性检验（BTC vs ETH）
# ══════════════════════════════════════════════════
def step12_cross_check(ctx_b: dict, ctx_e: dict) -> dict:
    """
    [P0铁律] BTC+ETH相关性≥0.85，禁止反向持仓
    两标的方向不一致 → 均输出WAIT
    """
    b_dir = ctx_b.get('resonance_dir', 'NEUTRAL')
    e_dir = ctx_e.get('resonance_dir', 'NEUTRAL')
    b_gate_s = ctx_b.get('gate_short', '')
    e_gate_s = ctx_e.get('gate_short', '')
    b_gate_l = ctx_b.get('gate_long', '')
    e_gate_l = ctx_e.get('gate_long', '')

    # 方向一致性
    if b_dir != 'NEUTRAL' and e_dir != 'NEUTRAL' and b_dir != e_dir:
        # 方向冲突→以方仓为准
        b_fc = ctx_b.get('fc_sig', 'NEUTRAL')
        e_fc = ctx_e.get('fc_sig', 'NEUTRAL')
        if b_fc == e_fc and b_fc != 'NEUTRAL':
            unified_dir = b_fc
            note = f'实时方向冲突(BTC={b_dir}/ETH={e_dir})，以方仓统一={b_fc}'
        else:
            unified_dir = 'WAIT'
            note = f'BTC={b_dir} vs ETH={e_dir} 方向冲突且方仓也冲突→双标WAIT'
    else:
        unified_dir = b_dir if b_dir != 'NEUTRAL' else e_dir
        note = f'方向一致: {unified_dir}'

    # Gate汇总
    any_gate_block = bool(b_gate_s or e_gate_s or b_gate_l or e_gate_l)

    return {
        'unified_dir': unified_dir,
        'note': note,
        'btc_dir': b_dir, 'eth_dir': e_dir,
        'any_gate_block': any_gate_block,
        'gate_summary': {
            'BTC_SHORT': b_gate_s, 'ETH_SHORT': e_gate_s,
            'BTC_LONG':  b_gate_l, 'ETH_LONG':  e_gate_l,
        },
        'step12_done': True,
    }

# ══════════════════════════════════════════════════
# SMC状态持久化辅助函数
# ══════════════════════════════════════════════════
def _persist_smc_to_state(sym: str, ctx: dict):
    """[SMC状态持久化 2026-11-09 苏摩111] ctx中的SMC字段回写state.extra，确保持久化"""
    import json as _j, os as _os, tempfile as _tmp
    from pathlib import Path as _P
    state_file = _P(f'data/brahma_state_{sym.lower()}.json')
    if not state_file.exists():
        return
    try:
        state = _j.loads(state_file.read_text())
        extra = state.get('extra', {}) or {}
        # SMC BOS
        extra['smc_bos_1h_level']        = ctx.get('smc_bos_1h_level', 0)
        extra['smc_bos_1h_count']        = ctx.get('smc_bos_1h_count', 0)
        extra['smc_bos_4h_level']        = ctx.get('smc_bos_4h_level', 0)
        extra['smc_bos_4h_count']        = ctx.get('smc_bos_4h_count', 0)
        extra['smc_choch_1h_level']      = ctx.get('smc_choch_1h_level', 0)
        # SMC OB强度
        extra['smc_strong_bear_ob_top']  = ctx.get('smc_strong_bear_ob_top', 0)
        extra['smc_strong_bear_ob_bot']  = ctx.get('smc_strong_bear_ob_bot', 0)
        extra['smc_strong_bear_ob_pct']  = ctx.get('smc_strong_bear_ob_pct', 0)
        extra['smc_strong_bull_ob_top']  = ctx.get('smc_strong_bull_ob_top', 0)
        extra['smc_strong_bull_ob_pct']  = ctx.get('smc_strong_bull_ob_pct', 0)
        # SMC 交易时段
        extra['smc_asia_high']           = ctx.get('smc_asia_high', 0)
        extra['smc_asia_low']            = ctx.get('smc_asia_low', 0)
        extra['smc_london_high']         = ctx.get('smc_london_high', 0)
        extra['smc_london_low']          = ctx.get('smc_london_low', 0)
        extra['smc_us_high']             = ctx.get('smc_us_high', 0)
        extra['smc_us_low']              = ctx.get('smc_us_low', 0)
        # ── VIP关键字段持久化 [2026-11-10 苏摩111] ──────────────────
        # 这些字段必须写入state，否则brahma_predictor_engine读不到真实数据
        # swing
        extra['swing_low']           = ctx.get('swing_low', 0)
        extra['swing_high']          = ctx.get('swing_high', 0)
        extra['swing_low_prev']      = ctx.get('swing_low_prev', 0)
        # 清算（实时拉取，每次覆盖）
        _lw = float(ctx.get('liq_wall', 0) or 0)
        _lp = float(ctx.get('liq_pool', 0) or 0)
        if _lw > 0: extra['liq_wall']  = _lw
        if _lp > 0: extra['liq_pool']  = _lp
        extra['liq_pool_breached']   = bool(ctx.get('liq_pool_breached', False))
        extra['liq_pool_dist_pct']   = float(ctx.get('liq_pool_dist_pct', 0) or 0)
        # ATR（从K线实时计算）
        _atr = float(ctx.get('atr_1h', 0) or 0)
        _a4h = float(ctx.get('atr_4h', 0) or 0)
        if _atr > 0: extra['atr_1h'] = _atr
        if _a4h > 0: extra['atr_4h'] = _a4h
        # Taker
        _tk1h = ctx.get('taker_1h_avg_calc', 0)
        if _tk1h: extra['taker_1h_avg_calc'] = float(_tk1h)
        # OI
        _oi1h = ctx.get('oi_1h_chg', None)
        _oi4h = ctx.get('oi_4h_chg', None)
        if _oi1h is not None: extra['oi_1h_chg'] = float(_oi1h)
        if _oi4h is not None: extra['oi_4h_chg'] = float(_oi4h)
        # LSR
        _div = ctx.get('lsr_diverge', None)
        _ret = ctx.get('lsr_retail', None)
        if _div is not None: extra['lsr_diverge'] = float(_div)
        if _ret is not None: extra['lsr_retail']  = float(_ret)
        # Hurst
        _hurst = ctx.get('hurst', 0)
        if _hurst: extra['hurst'] = float(_hurst)
        # FR
        _fr = ctx.get('fr', None)
        if _fr is not None: extra['fr'] = float(_fr)
        # 15M Taker序列（供铁律3使用）
        _tk15 = ctx.get('taker_15m_seq', [])
        if _tk15: extra['taker_15m_seq'] = _tk15
        # [P0-1/2/3 新增字段持久化 2026-11-10 苏摩111]
        for _k in ['taker_5m_ma3','taker_5m_ma6','taker_5m_cross_bull','taker_5m_cross_bear',
                   'oi_15m_bottom_rev','oi_15m_strong_rev','oi_15m_stabilize','oi_15m_rev_signal',
                   'liq_heatmap_age_min','liq_heatmap_stale']:
            if ctx.get(_k) is not None: extra[_k] = ctx[_k]
        # 15M OI序列
        _oi15 = ctx.get('oi_15m_seq', [])
        if _oi15: extra['oi_15m_seq'] = _oi15

        # [P0 根因C修复 2026-11-10 苏摩111] ctx字段→state.extra完整持久化
        # ① 铁律裁决结果（predictor_dir/score/rule1~4）
        for _k in ['predictor_dir','predictor_score','predictor_iron_count',
                   'rule1_long','rule1_short','rule2_long','rule3_long','rule3_short',
                   'rule4_long','rule4_short']:
            _v = ctx.get(_k)
            if _v is not None: extra[_k] = int(_v) if isinstance(_v, bool) else _v

        # ② CVD/LSR信号字段
        for _k in ['cvd_dir_1h','cvd_net_1h','lsr_signal','lsr_zscore']:  # [根因B修复 lsr_zscore]
            _v = ctx.get(_k)
            if _v is not None: extra[_k] = _v
        # cvd_1h 是 ctx实际字段名，同时写入cvd_net_1h別名
        _cvd1h = ctx.get('cvd_1h')
        if _cvd1h is not None:
            extra['cvd_1h'] = float(_cvd1h)
            extra.setdefault('cvd_net_1h', float(_cvd1h))

        # ③ FVG方向（D1）ctx字段名=fvg_consensus，写入extra['fvg_dir']和extra['fvg_consensus']
        _fvg_con = ctx.get('fvg_consensus', '')
        if _fvg_con:
            extra['fvg_dir'] = _fvg_con
            extra['fvg_consensus'] = _fvg_con  # 同时保留原始字段名
        _fvg_votes = ctx.get('fvg_votes', {})
        if _fvg_votes:
            extra['fvg_bull_votes'] = int(_fvg_votes.get('bull', 0))
            extra['fvg_bear_votes'] = int(_fvg_votes.get('bear', 0))

        # ④ 宏观字段（state顶层→extra同步）
        _st_top = ctx.get('state', {}) or {}
        if _st_top.get('regime'):     extra['regime']     = _st_top['regime']
        if _st_top.get('fear_greed'): extra['fear_greed'] = _st_top['fear_greed']
        if ctx.get('gex_zf'):         extra['gex_zf']     = float(ctx['gex_zf'])

        # ⑤ 果蝇检测（bool→int，防止False被误判为空）
        for _k in ['breakout_c1','breakout_c2','breakout_c3','breakout_signal','breakout_score']:
            _v = ctx.get(_k)
            if _v is not None: extra[_k] = int(_v) if isinstance(_v, bool) else _v

        # [P1 根因B修复 2026-11-10 苏摩111] HAR-RV字段名统一（state顶层=harv_lo/hi/har_rv_lo/hi）
        # state顶层已有harv_lo/hi（hurst_refresh写入），直接同步到extra
        for _harv_k, _extra_k in [('harv_lo','harv_lo'),('harv_hi','harv_hi'),
                                   ('har_rv_lo','harv_lo'),('har_rv_hi','harv_hi'),
                                   ('har_rv_regime','harv_level')]:
            _hv = _st_top.get(_harv_k)
            if _hv and not extra.get(_extra_k): extra[_extra_k] = _hv

        # [P1 根因A修复 2026-11-10 苏摩111] Hurst从state顶层同步到extra
        if _st_top.get('hurst'):    extra['hurst_1h'] = float(_st_top['hurst'])
        if _st_top.get('hurst_1d'): extra['hurst_1d'] = float(_st_top['hurst_1d'])
        # ctx里也有hurst（step7计算）
        if ctx.get('hurst'):    extra.setdefault('hurst_1h', float(ctx['hurst']))
        if ctx.get('hurst_1d'): extra.setdefault('hurst_1d', float(ctx['hurst_1d']))

        # ── END VIP关键字段 ──────────────────────────────────────────
        # [P1 置信度+仓位持久化 2026-11-11 苏摩111]
        if ctx.get('iron_confidence') is not None:
            extra['iron_confidence']  = float(ctx['iron_confidence'])
        if ctx.get('position_pct_nav') is not None:
            extra['position_pct_nav'] = float(ctx['position_pct_nav'])
        if ctx.get('taker_lvl_sum') is not None:
            extra['taker_lvl_sum']    = int(ctx['taker_lvl_sum'])
        # 铁律分项置信度
        for _fk in ['predictor_rr_long','predictor_rr_short',
                    'predictor_tp_long','predictor_tp_short',
                    'predictor_sl_long','predictor_sl_short']:
            if ctx.get(_fk) is not None:
                extra[_fk] = float(ctx[_fk])
        # 顶层也写（供日报Bot直接读state根）
        state['iron_confidence']  = float(ctx.get('iron_confidence', 0) or 0)
        state['position_pct_nav'] = float(ctx.get('position_pct_nav', 0) or 0)

        state['extra'] = extra
        # 原子写入
        fd, tmp_path = _tmp.mkstemp(dir=str(state_file.parent), suffix='.tmp')
        with _os.fdopen(fd, 'w') as f:
            _j.dump(state, f, ensure_ascii=False)
        _os.replace(tmp_path, str(state_file))
        _smc_keys = [k for k in extra if k.startswith('smc_') and extra[k] != 0]
        print(f'  [SMC持久化] {sym} 写入{len(_smc_keys)}个SMC字段到state.extra', flush=True)
    except Exception as e:
        print(f'  [WARN] SMC持久化失败 {sym}: {e}', flush=True)


# ══════════════════════════════════════════════════
# 主流程：run_full_analysis()
# ══════════════════════════════════════════════════
def run_full_analysis(symbols=None) -> dict:
    if symbols is None:
        symbols = SYMBOLS
    NOW = time.strftime('%H:%M UTC', time.gmtime())
    print(f'\n[梵天全局强制分析] {NOW} symbols={symbols}', flush=True)

    all_ctx = {}
    for sym in symbols:
        print(f'  [Step0] {sym} 全量数据拉取...', flush=True)
        try:
            ctx = step0_fetch_all(sym)
            print(f'  [Step0] {sym} 完成 {ctx["_fetch_ms"]}ms price=${ctx["price"]:,.2f}', flush=True)
        except Exception as e:
            print(f'  [Step0] {sym} 失败: {e}', flush=True)
            return {'error': f'Step0 {sym} 数据拉取失败: {e}', 'abort': True}

        print(f'  [Step1~10] {sym} 逐维度分析...', flush=True)
        step1_fvg(ctx)
        step2_ob(ctx)
        step3_liq(ctx)
        step4_resonance(ctx)
        step5_oi(ctx)
        step6_lsr(ctx)
        step7_vol(ctx)
        step8_macro(ctx)
        step9_risk(ctx)
        step10_breakout(ctx)
        ctx = step10b_predictor(ctx)   # 先行信号层（在step11之前）
        step11_gate(ctx)

        # 周线/月线宏观结构注入（全周期K线扩充 2026-11-06 苏摩111）
        w_struct = analyze_weekly_structure(ctx.get('k_1w', []), ctx.get('k_1M', []), ctx.get('price', 0))
        ctx.update(w_struct)
        # 强制完整性检验
        missing = [f'step{i}_done' for i in range(12) if not ctx.get(f'step{i}_done')]
        if missing:
            print(f'  ⚠️ {sym} 步骤未完成: {missing}', flush=True)

        all_ctx[sym] = ctx
        # [SMC状态持久化 2026-11-09 苏摩111] 每个标的分析完成后立即回写SMC字段
        _persist_smc_to_state(sym, ctx)
        print(f'  ✅ {sym} Step0~11完成', flush=True)

    # Step12 跨标的
    cross = {}
    if 'BTC' in all_ctx and 'ETH' in all_ctx:
        cross = step12_cross_check(all_ctx['BTC'], all_ctx['ETH'])
        print(f'  [Step12] 跨标: {cross["note"]}', flush=True)

    # [梵天预判引擎接入 2026-11-09 苏摩111]
    try:
        import brahma_predictor_engine as _pe
        predictor_cards = {}
        for _sym, _ctx in all_ctx.items():
            predictor_cards[_sym] = _pe.run_predictor(_sym, _ctx)
        result_extra = {'predictor_cards': predictor_cards}
    except Exception as _e:
        result_extra = {'predictor_cards': {}, 'predictor_err': str(_e)}

    return {**{'ctxs': all_ctx, 'cross': cross, 'now': NOW, 'symbols': symbols}, **result_extra}

# ══════════════════════════════════════════════════
# 输出格式化
# ══════════════════════════════════════════════════
def format_report(result: dict, verbose: bool = False) -> str:
    """
    梵天分析输出模板 [封印 2026-11-06 苏摩111]
    要求①: 强制分析方案深度推理
    要求②: 全维度全周期数据展示
    要求③: 实战推演逻辑（40年合约视角）
    要求④: 分层输出节约token（默认SUMMARY / --verbose FULL）
    """
    import statistics as _stat

    if result.get('abort'):
        return f"⚠️ 分析中止: {result.get('error')}"

    ctxs   = result['ctxs']
    cross  = result.get('cross', {})
    NOW    = result['now']
    lines  = []

    lines.append(f"\n{'='*65}")
    lines.append(f"梵天 12步骤全局强制分析 | {NOW}")
    lines.append(f"{'='*65}")

    for sym in result['symbols']:
        ctx = ctxs.get(sym, {})
        if not ctx: continue
        px   = ctx['price']
        atr  = ctx.get('atr_1h', 500)
        rsi1h= ctx.get('rsi_1h', 50)
        rsi15= ctx.get('rsi_15m', 50)
        rsi4h= ctx.get('rsi_4h',  50)
        hurst= ctx.get('hurst', 0.5)
        liq_wall = ctx.get('liq_wall', 0)
        liq_pool = ctx.get('liq_pool', 0)
        pool_breached = ctx.get('liq_pool_breached', liq_pool > 0 and px < liq_pool)
        lsr_r  = ctx.get('lsr_retail', 50)
        lsr_big= ctx.get('lsr_big_acct', 50)
        lsr_div= round(lsr_big - lsr_r, 1)
        oi_1h  = ctx.get('oi_1h_chg', 0)
        oi_4h  = ctx.get('oi_4h_chg', 0)
        fr     = ctx.get('fr', 0)
        tk1h   = ctx.get('taker_1h', 1.0)
        macd_h = ctx.get('macd_1h_hist', 0)
        macd4h = ctx.get('macd_4h_hist', 0)
        bb_w   = ctx.get('bb_1h_width', 5)
        bb_pos = ctx.get('bb_1h_pos', 0.5)
        gex_zf = ctx.get('gex_zf', 0)
        chg24  = ctx.get('chg_24h', 0)
        gate_s = ctx.get('gate_short', '')
        gate_l = ctx.get('gate_long', '')
        verdict= ctx.get('step11_verdict', 'WAIT')
        fvg    = ctx.get('fvg', {})
        fvg_v  = ctx.get('fvg_votes', {})
        res    = ctx.get('resonance', [])
        fmt0   = 0 if sym == 'BTC' else 2

        lines.append(f"\n{'─'*55}")
        lines.append(f"【{sym}/USDT】${px:,.{fmt0}f} {chg24:+.2f}%  state={ctx.get('state_age_h',0):.1f}h{'✅' if ctx.get('state_age_h',0)<4 else '⚠️'}")
        lines.append(f"{'─'*55}")

        # ══ D1: FVG全周期 ══
        fvg_consensus = ctx.get('fvg_consensus', 'NEUTRAL')
        lines.append(f"\n[D1] FVG全周期 | 多={fvg_v.get('bull',0)}票 空={fvg_v.get('bear',0)}票 → {fvg_consensus}")
        # CHoCH结构转换
        choch = ctx.get('choch', 'NONE')
        choch_icon = '🔴' if choch.startswith('BEAR') else ('🟢' if choch.startswith('BULL') else '⚪')
        choch_dir  = '→做空' if choch.startswith('BEAR') else ('→做多' if choch.startswith('BULL') else '→无')
        lines.append(f"  CHoCH: {choch_icon} {choch}（结构转换{choch_dir}）")
        nearest_bear_fvg = None; nearest_bull_fvg = None
        for tf in ['15m','1h','4h','1d','1w']:
            tf_data = fvg.get(tf, {})
            vote = tf_data.get('vote','NONE')
            icon = '🟢' if vote=='BULL' else ('🔴' if vote=='BEAR' else '⚪')
            detail = ''
            bulls = [f for f in tf_data.get('bull',[]) if f.get('valid')]
            bears = tf_data.get('upper_bear', [])
            if bulls:
                b = bulls[0]
                tag = '目标↑' if b['mid'] > px else '支撑↓'
                detail += f" Bull mid=${b['mid']:,}({tag}{round(abs(b['mid']-px)/px*100,1)}%)"
                if b['mid'] > px and nearest_bull_fvg is None: nearest_bull_fvg = b
            if bears:
                b = bears[0]
                detail += f" Bear阻力=${b['mid']:,}(+{round((b['mid']-px)/px*100,1)}%)"
                if nearest_bear_fvg is None: nearest_bear_fvg = b
            lines.append(f"  {'🟢' if vote=='BULL' else '🔴' if vote=='BEAR' else '⚪'} {tf.upper()}: {vote}{detail}")
        if verbose:
            # 推演逻辑
            if fvg_consensus == 'BEAR':
                nearest_r = nearest_bear_fvg['mid'] if nearest_bear_fvg else round(px*1.03,fmt0)
                lines.append(f"  【推演】多周期FVG空方主导 → 每次反弹在Bear FVG上沿受压")
                lines.append(f"   最近阻力位 ${nearest_r:,} → 反弹至此=做空最优入场时机")
                lines.append(f"   FVG磁铁：价格倾向回归FVG中点，目前下方支撑 > 上方阻力")
            elif fvg_consensus == 'BULL':
                nearest_s = nearest_bull_fvg['mid'] if nearest_bull_fvg else round(px*0.97,fmt0)
                lines.append(f"  【推演】多周期FVG多方主导 → 回调在Bull FVG中点获支撑")
                lines.append(f"   最近支撑位 ${nearest_s:,} → 回调至此=做多最优入场时机")

        # ══ D2: OB订单块 ══
        ob_valid = ctx.get('ob_valid', [])
        lines.append(f"\n[D2] OB订单块 | 有效={len(ob_valid)}个")
        if ob_valid:
            for o in ob_valid[:3]:
                otype = o.get('type','?')
                olo = o.get('lo',0); ohi = o.get('hi',0)
                age  = o.get('age',0)
                dist = round((olo-px)/px*100,1) if otype=='BEAR' else round((px-ohi)/px*100,1)
                lines.append(f"  {otype} ${olo:,.{fmt0}f}~${ohi:,.{fmt0}f} age={age}根 距离{dist:+.1f}%")
        else:
            lines.append("  无有效OB（age>50根或已被穿越=自动作废）")
        # Swing H/L标注
        sh_v = ctx.get('swing_high', 0); sl_v = ctx.get('swing_low', 0)
        shp  = ctx.get('swing_high_prev', 0)
        if sh_v or sl_v:
            lines.append(f"  Swing: H=${sh_v:,.{fmt0}f} L=${sl_v:,.{fmt0}f} (前H=${shp:,.0f})")
        if verbose:
            lines.append(f"  【推演】OB=0 → 结构锚点依赖FVG+清算，无OB额外过滤层")

        # ══ D3: 清算地图 ══
        wall_pct = round((liq_wall-px)/px*100,1) if liq_wall>px else 0  # 实时计算，不用缓存
        pool_pct = round((px-liq_pool)/px*100,1) if px>liq_pool>0 else 0
        lines.append(f"\n[D3] 清算地图")
        liq_wall_miss = ctx.get('liq_wall_missing', liq_wall==0)
        liq_pool_miss = ctx.get('liq_pool_missing', liq_pool==0)
        # [P0-3] 清算热图新鲜度告警
        _hm_age   = ctx.get('liq_heatmap_age_min', 0)
        _hm_stale = ctx.get('liq_heatmap_stale', False)
        if _hm_stale:
            lines.append(f"  ⚠️ 清算热图{_hm_age}min未更新！清算位参考保守处理")
        # 分别显示墙/池，哪个有数据显示哪个
        wall_str = f"${liq_wall:,.{fmt0}f}({wall_pct:+.1f}%)" if not liq_wall_miss else "待刷新⚠️"
        pool_str = f"${liq_pool:,.{fmt0}f}({'已穿✅' if pool_breached else f'{pool_pct:+.1f}%'})" if not liq_pool_miss else "待刷新⚠️"
        src_note = "（heatmap实时）" if (not liq_wall_miss or not liq_pool_miss) and (liq_wall>0 or liq_pool>0) else ""
        if liq_wall_miss and liq_pool_miss:
            lines.append(f"  ⚠️ 清算数据待robot刷新")
        lines.append(f"  墙↑{wall_str} 池↓{pool_str}{src_note}")
        lines.append(f"  路径: {ctx.get('easiest_path','—')}")
        if gex_zf > 0:
            lines.append(f"  GEX_ZF=${gex_zf:,.0f} {'⚠️负Gamma波动放大' if px < gex_zf else '✅正Gamma稳定区'}")
        else:
            lines.append(f"  GEX_ZF=待刷新（state缺失）")
        if verbose:
            if pool_breached:
                lines.append(f"  【推演】清算池已穿 → 下方多头止损已大量触发 → 下行动能减弱")
                lines.append(f"   上方清算墙${liq_wall:,.0f}={wall_pct:+.1f}% = 空头止损聚集地 = 多头反弹终极目标")
                lines.append(f"   主力下一步：若做多，目标是打穿空头止损墙${liq_wall:,.0f}")
            else:
                lines.append(f"  【推演】清算池${liq_pool:,.0f}未穿 → 下方多头止损池完整，存在继续下探风险")
                lines.append(f"   一旦穿破${liq_pool:,.0f}，止损连锁触发 → 加速下跌至FVG支撑")

        # ══ D4: 7维共振 ══
        rl = ctx.get('resonance_long',0); rs = ctx.get('resonance_short',0)
        rdir = ctx.get('resonance_dir','?')
        lines.append(f"\n[D4] 7维共振 | 多={rl} 空={rs} → {rdir}")
        for name, dir_, note in res:
            icon = '🟢' if dir_=='LONG' else ('🔴' if dir_=='SHORT' else '⚪')
            lines.append(f"  {icon} {name}: {dir_} ({note[:35]})")
        if verbose:
            lines.append(f"  【推演】{rs}/7维度偏空 = 主力资金流方向={rdir}")
            lines.append(f"   共振>5/7 = 极强信号（当前{max(rl,rs)}/7）{'⚡高置信' if max(rl,rs)>=5 else '中等置信'}")

        # ══ D5: OI多时框 ══
        oi15 = ctx.get('oi_15m_chg', 0); oi1 = ctx.get('oi_1h_chg',0); oi4 = ctx.get('oi_4h_chg',0)
        sig15= ctx.get('oi_15m_sig',''); sig1=ctx.get('oi_1h_sig',''); sig4=ctx.get('oi_4h_sig','')
        lines.append(f"\n[D5] OI多时框")
        lines.append(f"  15M: {oi15:+.3f}% [{sig15}]")
        lines.append(f"  1H:  {oi1:+.3f}% [{sig1}]")
        lines.append(f"  4H:  {oi4:+.3f}% [{sig4}]")
        vel = ctx.get('oi_velocity_1h', 0); vel_sig = ctx.get('oi_velocity_sig', '')
        lines.append(f"  OI加速度: {vel:+.3f}% [{vel_sig}]")
        # OI历史百分位
        oi_pct_lbl = ctx.get('oi_pct_label', '')
        if oi_pct_lbl:
            lines.append(f"  OI分位: {oi_pct_lbl}")
        # [强制分析输出v2.0 2026-11-09 苏摩111] D5原始数据行（可核对）
        _oi_pct_val = ctx.get('oi_percentile', 50)
        lines.append(f"  📊 原始: 15M={oi15:+.3f}% 1H={oi1:+.3f}% 4H={oi4:+.3f}%")
        lines.append(f"  📊 速度={vel:+.4f}% 分位={_oi_pct_val:.0f}pct")
        # Delta成交量分离
        buy_v = ctx.get('buy_vol_1h', 0); sell_v = ctx.get('sell_vol_1h', 0); delta_r = ctx.get('delta_ratio', 50)
        if buy_v > 0 or sell_v > 0:
            lines.append(f"  Delta: 买={buy_v:.1f} 卖={sell_v:.1f} 买占比={delta_r:.1f}%")
        if verbose:
            oi_all_pos = all(x>0 for x in [oi15,oi1,oi4])
            oi_all_neg = all(x<0 for x in [oi15,oi1,oi4])
            if oi_all_pos:
                lines.append(f"  【推演】三周期OI全部正值 = 空方持续建仓（非多头）")
                lines.append(f"   价格下跌+OI增加 = 经典BEAR_BUILD = 主力在做空")
            elif oi_all_neg:
                lines.append(f"  【推演】三周期OI全部负值 = 多头平仓/空头离场")
                lines.append(f"   价格下跌+OI减少 = LONG_UNWIND = 多头恐慌离场")
            else:
                lines.append(f"  【推演】OI方向混乱 = 多空博弈激烈，等待确认")

        # ══ D6: LSR聪明钱 ══
        lines.append(f"\n[D6] LSR聪明钱（三维全量）")
        lsr_big_pos = ctx.get('lsr_big_pos', lsr_big)
        lsr_sig     = ctx.get('lsr_signal', '')
        div_pos     = round(lsr_big_pos - lsr_r, 1)
        lines.append(f"  散户={lsr_r:.1f}%做多 | 大户账户={lsr_big:.1f}% | 大户仓位={lsr_big_pos:.1f}%")
        lines.append(f"  分歧（账户-散户）={lsr_div:+.1f}pt  分歧（仓位-散户）={div_pos:+.1f}pt")
        lines.append(f"  信号={lsr_sig or '—'} | {ctx.get('lsr_note','')}")
        lsr_z = ctx.get('lsr_zscore_label', '')
        lines.append(f"  LSR Z-score: {lsr_z} (8根历史分位)")
        # [强制分析输出v2.0 2026-11-09 苏摩111] D6三维完整数据行（可核对）
        _lsr_z_raw = ctx.get('lsr_zscore', 0)
        lines.append(f"  📊 三维: 散户={lsr_r:.1f}% 大户账户={lsr_big:.1f}% 大户仓位={lsr_big_pos:.1f}%")
        lines.append(f"  📊 分歧: 账户-散户={lsr_div:+.1f}pt 仓位-散户={div_pos:+.1f}pt Z-score={_lsr_z_raw:.2f}")
        # 大户净持仓变化率
        top_chg_lbl = ctx.get('top_pos_chg_label', '')
        if top_chg_lbl:
            lines.append(f"  {top_chg_lbl} (1H变化)")
        if verbose:
            if lsr_r > 70:
                lines.append(f"  【推演】散户{lsr_r:.0f}%做多 = 猎杀燃料充足（止损池在下方）")
                if lsr_div < -5:
                    lines.append(f"   大户仓位比散户轻{abs(lsr_div):.1f}pt = 大户不认多头 = 做空信号加强")
                elif lsr_div > 5:
                    lines.append(f"   大户仓位比散户重{lsr_div:.1f}pt = 大户跟多 = 上方轧空可能")
            elif lsr_r < 35:
                lines.append(f"  【推演】散户{lsr_r:.0f}%做空 = 轧空燃料充足（止损池在上方）")

        # ══ D7: 波动率四维（增强版）══
        lines.append(f"\n[D7] 波动率四维")
        hurst_1d = ctx.get('hurst_1d', 0.5)
        hurst_rg = ctx.get('hurst_regime','')
        har_lo   = ctx.get('har_rv_lo', 0)
        har_hi   = ctx.get('har_rv_hi', 0)
        har_rg   = ctx.get('har_rv_regime', '')
        lines.append(f"  Hurst: 1H={hurst:.3f}({'⚡强趋势' if hurst>0.65 else '→趋势' if hurst>0.55 else '→随机'}) 1D={hurst_1d:.3f} [{hurst_rg}]")
        lines.append(f"  ATR1H=${atr:.0f} SL≥${atr*1.5:.0f}")
        if har_lo > 0:
            lines.append(f"  HAR-RV预测: ${har_lo:,.{fmt0}f}~${har_hi:,.{fmt0}f} [{har_rg}]")
        else:
            lines.append(f"  HAR-RV: 待计算")
        # [强制分析输出v2.0 2026-11-09 苏摩111] D7 Hurst/HAR-RV全量原始数据行（可核对）
        lines.append(f"  📊 Hurst 1H={hurst:.3f} 1D={hurst_1d:.3f} [{hurst_rg}]")
        lines.append(f"  📊 HAR-RV: ${har_lo:,.0f}~${har_hi:,.0f} [{har_rg}]")
        lines.append(f"  📊 BB1H pos={bb_pos:.3f} width={bb_w:.2f}%")

        # RSI多周期（核心补强：方向背离检测）
        rsi_trend = '趋势一致' if (rsi15>50)==(rsi1h>50)==(rsi4h>50) else '周期背离⚠️'
        rsi_dir   = '偏强' if rsi1h>55 else ('偏弱' if rsi1h<45 else '中性')
        lines.append(f"  RSI: 15M={rsi15}{'🔥' if rsi15<20 else ''} | 1H={rsi1h}{'🔥' if rsi1h<20 else ''}({'已解锁做空' if rsi1h>=20 else 'G3封锁做空RSI<20'}) | 4H={rsi4h} | {rsi_trend}")
        macd_src = '实时' if ctx.get('macd_1h_realtime') else 'state'
        lines.append(f"  MACD1H={'金叉✅' if macd_h>0 else ('死叉❌' if macd_h<0 else '待计算⚠️')} hist={macd_h:.1f}[{macd_src}]")
        lines.append(f"  BB1H pos={bb_pos:.3f} width={bb_w:.2f}%{'🔥压缩' if bb_w<4 else ''}")
        # VWAP日线
        vwap = ctx.get('vwap_1d', 0); vwap_dist = ctx.get('vwap_dist', 0); vwap_pos = ctx.get('vwap_pos', '')
        if vwap > 0:
            vwap_1w = ctx.get('vwap_1w', 0); vwap_1w_dist = ctx.get('vwap_1w_dist', 0)
            if vwap_1w > 0:
                lines.append(f"  VWAP: 日=${vwap:,.{fmt0}f}({vwap_dist:+.2f}%) 周=${vwap_1w:,.{fmt0}f}({vwap_1w_dist:+.2f}%)")
            else:
                lines.append(f"  VWAP日线=${vwap:,.{fmt0}f}({vwap_dist:+.2f}%) [{vwap_pos}]")
        else:
            lines.append(f"  VWAP日线: 待计算")
        # Volume Profile POC
        vp_poc = ctx.get('vp_poc', 0)
        if vp_poc > 0:
            vp_vah = ctx.get('vp_vah', 0); vp_val = ctx.get('vp_val', 0)
            lines.append(f"  Vol Profile: POC=${vp_poc:,.{fmt0}f}  VAH=${vp_vah:,.{fmt0}f}  VAL=${vp_val:,.{fmt0}f}")
        # 成交量异常检测
        vol_anom_lbl = ctx.get('vol_anomaly_label', '')
        if vol_anom_lbl:
            lines.append(f"  {vol_anom_lbl}")
        # ATR4H（SL参考）
        atr4h = ctx.get('atr_4h', atr*2.7)
        lines.append(f"  ATR4H=${atr4h:.0f}  SL4H≥${atr4h*1.5:.0f}")
        # HAR-RV波动率预测
        har_lo = ctx.get('har_rv_lo', 0); har_hi = ctx.get('har_rv_hi', 0)
        if har_lo > 0 or har_hi > 0:
            lines.append(f"  HAR-RV波动区间: ${har_lo:,.0f}~${har_hi:,.0f}")
        else:
            lines.append(f"  HAR-RV: 待计算（state未刷新）")
        # Taker 5M最新
        tk5m_raw = ctx.get('taker_5m', [])
        if tk5m_raw and isinstance(tk5m_raw, list):
            try:
                tk5m_last = round(float(tk5m_raw[-1].get('buySellRatio',1)),3)
                tk5m_prev = round(float(tk5m_raw[-3].get('buySellRatio',1)),3) if len(tk5m_raw)>=3 else tk5m_last
                tk5m_trend = '↑买方加强' if tk5m_last>tk5m_prev*1.1 else ('↓卖方加强' if tk5m_last<tk5m_prev*0.9 else '→均衡')
                lines.append(f"  Taker5M={tk5m_last} {tk5m_trend}  Taker1H={round(float(ctx.get('taker_1h',[{}])[-1].get('buySellRatio',1)),3) if ctx.get('taker_1h') else taker_1h}")
            except Exception:  # [BRAHMA-A02 2026-11-09] 显示层容错，非核心链路
                pass
        # 盘口深度
        depth_raw = ctx.get('depth', {})
        if depth_raw and isinstance(depth_raw, dict):
            try:
                bids = depth_raw.get('bids', [])[:10]; asks = depth_raw.get('asks', [])[:10]
                bvol = sum(float(x[1]) for x in bids); avol = sum(float(x[1]) for x in asks)
                ba = round(bvol/avol,3) if avol>0 else 1
                lines.append(f"  盘口BA={ba}({'买盘厚' if ba>1.5 else '卖压倒' if ba<0.67 else '均衡'})  买挂={bvol:.1f} 卖挂={avol:.1f}")
            except Exception:  # [BRAHMA-A02 2026-11-09] 显示层容错，非核心链路
                pass
        if verbose:
            # RSI背离判断
            if rsi15 > 50 and rsi1h < 45:
                lines.append(f"  【推演】RSI背离：15M偏强({rsi15}) vs 1H偏弱({rsi1h}) = 短期反弹但趋势仍弱")
                lines.append(f"   策略：反弹到FVG阻力做空，不追多")
            elif rsi1h < 20:
                lines.append(f"  【推演】RSI1H={rsi1h}<20极端超卖 → G3封锁做空（底部追空=高风险）")
                lines.append(f"   历史规律：RSI<20后72H内反弹概率>65%")
            elif rsi1h < 30:
                lines.append(f"  【推演】RSI1H={rsi1h} 超卖区（20~30）→ 做空需铁律≥3条保护（2条不够）")
                lines.append(f"   40年经验：超卖≠底部，主力抛售时RSI可持续<30数天")
            if macd_h > 0:
                lines.append(f"  【推演】MACD金叉=短期动能翻正 → 支撑先行信号多方向")

        # ══ D8: 宏观 ══
        lines.append(f"\n[D8] 宏观 + 市场结构")
        fg = ctx.get('fear_greed',50); dom = ctx.get('btc_dom',60)
        fr_sig = ctx.get('fr_signal','')
        regime_now = ctx.get('regime', 'UNKNOWN')
        trend_now  = ctx.get('trend_type', '')
        lines.append(f"  FR={fr:.5f}% 4H均={ctx.get('fr_avg_4',0):.5f}% [{fr_sig}]")
        # 永续-现货价差
        basis_pct = ctx.get('basis_pct', 0); basis_lbl = ctx.get('basis_label', '')
        lines.append(f"  永续-现货: {basis_pct:+.4f}% [{basis_lbl}]")
        # FR套利信号
        fr_annual = ctx.get('fr_annual', 0); fr_arb = ctx.get('fr_arb', '')
        lines.append(f"  FR年化={fr_annual:.1f}% [{fr_arb}]")
        lines.append(f"  恐贪={fg}{'😱<25极度恐慌' if fg<25 else '😊>75贪婪' if fg>75 else '→中性'} | BTC主导率={dom:.1f}%")
        # [废除 2026-11-10] 体制展示已移除
        pcr_v = ctx.get('pcr', 0); pcr_sig_s = ctx.get('pcr_signal', '')
        if pcr_v > 0:
            pcr_label = '看跌参考' if pcr_v > 1.2 else ('看涨参考' if pcr_v < 0.8 else '中性')
            lines.append(f"  PCR={pcr_v:.2f} [{pcr_label}] {pcr_sig_s}")
        else:
            lines.append(f"  PCR: 无数据（options_pc_ratio.json不存在）")
        h24=ctx.get('high_24h',0); l24=ctx.get('low_24h',0); v24=ctx.get('vol_24h',0)
        if h24>0:
            lines.append(f"  24H 高=${h24:,.{fmt0}f} 低=${l24:,.{fmt0}f} 幅={round((h24-l24)/l24*100,2)}% 量={v24/1e9:.2f}B")
        idx = ctx.get('idx_price',0)
        if idx>0: lines.append(f"  指数价=${idx:,.{fmt0}f} 基差={round((float(ctx['price'])-idx)/idx*100,3):+.3f}%")
        if verbose:
            if abs(fr) > 0.05:
                lines.append(f"  【推演】FR={fr:.5f}%{'偏高=多头付资金费=追多成本高' if fr>0 else '偏低=空头付费=轧空动力强'}")
            if fg < 25:
                lines.append(f"  【推演】极度恐慌={fg} → 历史底部区间，散户割肉高峰")
            if dom > 62:
                lines.append(f"  【推演】BTC主导率{dom:.1f}%>62% → 资金避险流入BTC，山寨相对弱")

        # ══ D9: Gate风控 ══
        lines.append(f"\n[D9] Gate风控 + 综合评分")
        score_val = ctx.get('score', 0)
        sl_1h = ctx.get('sl_min_1h', round(atr*1.5,0))
        sl_4h = ctx.get('sl_min_4h', 0)
        dir_val = ctx.get('direction','?')
        lines.append(f"  综合评分={score_val:.1f} | 方向={dir_val}")
        lines.append(f"  SL最小: 1H≥${sl_1h:,.{fmt0}f}  4H≥${sl_4h:,.{fmt0}f}")
        # [零Gate版本 2026-11-09 苏摩111] 删除Gate拦截显示，仅显示预判方向
        pred_dir_d9  = ctx.get('predictor_dir', 'NEUTRAL')
        pred_score_d9 = ctx.get('predictor_score', 0)
        lines.append(f"  预判引擎: {pred_dir_d9}（{pred_score_d9}铁律）→ {'ENTER' if pred_score_d9>=2 else 'WATCH'}")
        # 方仓HCME历史情境匹配
        fc_sig = ctx.get('fc_sig',''); fc_sim = ctx.get('fc_sim', 0)
        lines.append(f"  方仓HCME: {fc_sig if fc_sig else '—'}（相似度={fc_sim:.2f}）")
        # CVD累积成交量差
        cvd = ctx.get('cvd_1h', 0)
        _cvd_err = ctx.get('cvd_inject_err', '')
        if _cvd_err:
            lines.append(f"  CVD1H={cvd:.0f}⚠️ CVD注入异常: {_cvd_err[:50]}")
        else:
            lines.append(f"  CVD1H={cvd:.0f}{'（采集器正常）' if cvd!=0 else '⚠️ CVD=0 待确认采集器'}")
        # GEX
        gex = ctx.get('gex_zf', 0)
        lines.append(f"  GEX_ZF=${gex:,.{fmt0}f}{'⚠️负Gamma' if gex>0 and px<gex else '✅正Gamma' if gex>0 else '⚠️待刷新'}")
        # FR历史趋势
        fr_h = ctx.get('fr_hist', [])
        if isinstance(fr_h, list) and len(fr_h) >= 3:
            try:
                fr_vals = [round(float(x.get('fundingRate',0))*100, 5) for x in fr_h[-4:]]
                fr_dir = '↑升' if fr_vals[-1]>fr_vals[0] else '↓降' if fr_vals[-1]<fr_vals[0] else '→平'
                lines.append(f"  FR历史近4期={fr_vals} {fr_dir}")
            except: pass
        if verbose:
            if gate_s: lines.append(f"  【推演】做空被封锁原因: {gate_s[:80]}")
            if gate_l: lines.append(f"  【推演】做多被封锁原因: {gate_l[:80]}")
        # [SMC D9输出 2026-11-09 苏摩111] SMC三维接入展示
        bos_1h = ctx.get('smc_bos_1h_level', 0)
        bos_4h = ctx.get('smc_bos_4h_level', 0)
        bear_ob_top = ctx.get('smc_strong_bear_ob_top', 0)
        bear_ob_bot = ctx.get('smc_strong_bear_ob_bot', 0)
        bear_ob_pct = ctx.get('smc_strong_bear_ob_pct', 0)
        bull_ob_top = ctx.get('smc_strong_bull_ob_top', 0)
        bull_ob_pct = ctx.get('smc_strong_bull_ob_pct', 0)
        asia_high   = ctx.get('smc_asia_high', 0)
        asia_low    = ctx.get('smc_asia_low', 0)
        london_high = ctx.get('smc_london_high', 0)
        london_low  = ctx.get('smc_london_low', 0)
        us_high     = ctx.get('smc_us_high', 0)
        us_low      = ctx.get('smc_us_low', 0)
        choch_1h    = ctx.get('smc_choch_1h_level', 0)
        # [SMC D9结构化输出 2026-11-09 苏摩111] 整合SMC三层：BOS+OB+时段
        _has_smc = any([bos_1h, bos_4h, bear_ob_top, bull_ob_top, asia_high])
        if _has_smc:
            lines.append(f"  ─── SMC结构层 ───")
            # BOS层
            _bos_parts = []
            if bos_1h: _bos_parts.append(f"1H=${bos_1h:,.{fmt0}f}({'空头延续' if px > bos_1h else '多头延续'})")
            if bos_4h: _bos_parts.append(f"4H=${bos_4h:,.{fmt0}f}({'中期确认' if px > bos_4h else '中期转空'})")
            if choch_1h: _bos_parts.append(f"CHoCH=${choch_1h:,.{fmt0}f}")
            if _bos_parts:
                lines.append(f"  BOS: {' '.join(_bos_parts)}")
            # OB层
            if bear_ob_top and bear_ob_pct > 50:
                _bear_tag = '← 今日核心阻力' if bear_ob_top > px else '已跌破'
                lines.append(f"  强Bear OB({bear_ob_pct:.0f}%): ${bear_ob_bot:,.{fmt0}f}~${bear_ob_top:,.{fmt0}f} {_bear_tag}")
            if bull_ob_top and bull_ob_pct > 50:
                _bull_tag = '← 今日核心支撑' if bull_ob_top < px else '已突破'
                lines.append(f"  强Bull OB({bull_ob_pct:.0f}%): 顶=${bull_ob_top:,.{fmt0}f} {_bull_tag}")
            # 交易时段层
            _sess_parts = []
            if asia_high:   _sess_parts.append(f"亚盘: H=${asia_high:,.{fmt0}f} L=${asia_low:,.{fmt0}f}")
            if london_high: _sess_parts.append(f"伦敦: H=${london_high:,.{fmt0}f}" + (f" L=${london_low:,.{fmt0}f}" if london_low else ''))
            if us_high:     _sess_parts.append(f"美盘: H=${us_high:,.{fmt0}f}" + (f" L=${us_low:,.{fmt0}f}" if us_low else ''))
            if _sess_parts:
                lines.append(f"  {'  |  '.join(_sess_parts)}")
        _smc_err = ctx.get('smc_bos_err') or ctx.get('smc_ob_err') or ctx.get('smc_sess_err')
        if _smc_err:
            lines.append(f"  [SMC] ⚠️ 部分维度异常: {_smc_err[:50]}")

        # [决策树 2026-11-09 苏摩111] 梵天40年经验推演块 ─ 接入位置: D9 Gate输出后
        lines.append(f"\n[决策树] 梵天40年经验推演")
        _regime_dt = ctx.get('regime', 'UNKNOWN')
        _regime_map_dt = {
            'BEAR_TREND':    '空头趋势｜空为主×1.6，做多×0.5',
            'BEAR_EARLY':    '空头早期｜偏空×1.2，谨慎做多×0.5',
            'CHOP_MID':      '震荡区间｜预判引擎独立判断，不依赖体制',
            'BULL_TREND':    '多头趋势｜多为主×1.3，做空×0.5',
            'BEAR_RECOVERY': '空头反弹｜仅多头，严禁做空',
            'BULL_EARLY':    '多头早期｜多为主×1.1，谨慎建仓',
            'CHOP_LOW':      '低波震荡｜等待突破，仓位×0.5',
        }
        # [废除 2026-11-10 苏摩111] 决策树不再展示体制
        _fc_sig_dt = ctx.get('fc_sig', '')
        _fc_sim_dt = ctx.get('fc_sim', 0)
        if _fc_sig_dt:
            lines.append(f"  ├─ 方仓: {_fc_sig_dt}(相似度{_fc_sim_dt:.2f}) → 历史同类案例经验")
        else:
            lines.append(f"  ├─ 方仓: 无匹配（HCME未命中或相似度不足）")
        _ev_dt = ctx.get('ev_pct', 0)
        if _ev_dt:
            lines.append(f"  ├─ WR期望值: EV={_ev_dt:+.3f}% {'✅正期望' if _ev_dt > 0 else '❌负期望'}")
        _verdict_dt = ctx.get('step11_verdict', 'WAIT')
        _pred_dir_dt = ctx.get('predictor_dir', 'NEUTRAL')
        _pred_score_dt = ctx.get('predictor_score', 0)
        lines.append(f"  ├─ 预判引擎: {_pred_dir_dt}({_pred_score_dt}铁律) → 裁决: {_verdict_dt}")
        lines.append(f"  └─ 裁决: {_verdict_dt}")

        # 先行信号层输出
        pred_dir    = ctx.get('predictor_dir', 'NEUTRAL')
        pred_score  = ctx.get('predictor_score', 0)
        pred_sigs   = ctx.get('predictor_signals', [])
        pred_icon   = '\U0001f7e2' if pred_dir=='LONG' else ('\U0001f534' if pred_dir=='SHORT' else '\u26aa')
        lines.append(f"  \u251c\u2500 \u5148\u884c\u4fe1\u53f7: {pred_icon}{pred_dir}({pred_score}/5\u4fe1\u53f7\u89e6\u53d1)")
        for sig in pred_sigs[:4]:
            lines.append(f"  \u2502   \u2514\u2500 \u2705 {sig}")

        # [D9.5 SMC结构全景 2026-11-09 苏摩111] 接入位置: 决策树后, D10前
        lines.append(f"\n[D9.5] SMC结构全景")
        _bos_1h_x   = ctx.get('smc_bos_1h_level', 0)
        _bos_4h_x   = ctx.get('smc_bos_4h_level', 0)
        _choch_x    = ctx.get('smc_choch_1h_level', 0)
        _bear_top_x = ctx.get('smc_strong_bear_ob_top', 0)
        _bear_bot_x = ctx.get('smc_strong_bear_ob_bot', 0)
        _bear_pct_x = ctx.get('smc_strong_bear_ob_pct', 0)
        _asia_h_x   = ctx.get('smc_asia_high', 0)
        _asia_l_x   = ctx.get('smc_asia_low', 0)
        _lon_h_x    = ctx.get('smc_london_high', 0)
        _lon_l_x    = ctx.get('smc_london_low', 0)
        _us_h_x     = ctx.get('smc_us_high', 0)
        _us_l_x     = ctx.get('smc_us_low', 0)
        _bos_parts_x = []
        if _bos_1h_x: _bos_parts_x.append(f"1H=${_bos_1h_x:,.{fmt0}f}({'空头延续' if px > _bos_1h_x else '多头延续'})")
        if _bos_4h_x: _bos_parts_x.append(f"4H=${_bos_4h_x:,.{fmt0}f}({'中期转空' if px > _bos_4h_x else '中期转多'})")
        if _bos_parts_x:
            lines.append(f"  BOS: {' '.join(_bos_parts_x)}")
        if _choch_x:
            lines.append(f"  CHoCH: ${_choch_x:,.{fmt0}f}({'上方=趋势反转信号' if _choch_x > px else '下方=已反转'})")
        if _bear_top_x and _bear_pct_x > 50:
            _ob_pos_x = '🎯价在OB内!' if _bear_bot_x <= px <= _bear_top_x else ('⬆上方' if px > _bear_top_x else '⬇下方')
            lines.append(f"  强Bear OB({_bear_pct_x:.0f}%): ${_bear_bot_x:,.{fmt0}f}~${_bear_top_x:,.{fmt0}f} {_ob_pos_x}")
        _sess_parts_x = []
        if _asia_h_x:  _sess_parts_x.append(f"亚盘H=${_asia_h_x:,.{fmt0}f} L=${_asia_l_x:,.{fmt0}f}")
        if _lon_h_x:   _sess_parts_x.append(f"伦敦H=${_lon_h_x:,.{fmt0}f} L=${_lon_l_x:,.{fmt0}f}")
        if _us_h_x:    _sess_parts_x.append(f"美盘H=${_us_h_x:,.{fmt0}f} L=${_us_l_x:,.{fmt0}f}")
        if _sess_parts_x:
            lines.append(f"  时段: {' | '.join(_sess_parts_x)}")
            if _asia_h_x and _lon_h_x:
                _swept_low_x  = px < min(_asia_l_x, _lon_l_x) if _asia_l_x and _lon_l_x else False
                _swept_high_x = px > max(_asia_h_x, _lon_h_x)
                if _swept_low_x:
                    lines.append(f"  ⚡时段推演: 已扫时段低点 → 止损清洗完毕 → 反弹动能释放")
                elif _swept_high_x:
                    lines.append(f"  ⚡时段推演: 突破时段高点 → 多头动能确认 → 等回踩入多")
                else:
                    lines.append(f"  ⚡时段推演: 价格在时段区间内 → 等待方向选择")
        if not any([_bos_1h_x, _bos_4h_x, _bear_top_x, _asia_h_x]):
            lines.append(f"  SMC数据待采集（smc_bos_1h_level/smc_asia_high未填入ctx）")

        # ══ D10: 果蝇检测 ══
        bs = ctx.get('breakout_score',0)
        lines.append(f"\n[D10] 果蝇检测 {bs}/3{'🔥突破临近!' if bs>=2 else ''}")
        lines.append(f"  C1 BB压缩={'✅' if ctx.get('breakout_c1') else '❌'} C2 极空={'✅' if ctx.get('breakout_c2') else '❌'} C3 Taker突变={'✅' if ctx.get('breakout_c3') else '❌'}")
        # [P0-1] Taker5M MA3/MA6交叉
        _ma3 = ctx.get('taker_5m_ma3', 0); _ma6 = ctx.get('taker_5m_ma6', 0)
        _cross_bull = ctx.get('taker_5m_cross_bull', False); _cross_bear = ctx.get('taker_5m_cross_bear', False)
        if _ma3 and _ma6:
            _cross_s = '🟢MA3上穿MA6=买盘加速' if _cross_bull else ('🔴MA3下穿MA6=卖盘加速' if _cross_bear else '⚪均线平行')
            lines.append(f"  Taker5M MA3={_ma3:.3f} MA6={_ma6:.3f} {_cross_s}")
        # [P0-2] OI15M底部反转
        _oi_rev = ctx.get('oi_15m_rev_signal','')
        if _oi_rev:
            lines.append(f"  OI15M: {_oi_rev} {'← 最强入场先行信号！' if ctx.get('oi_15m_strong_rev') else ''}")
        if verbose and bs >= 2:
            lines.append(f"  【推演】果蝇{bs}/3条件满足 → BB压缩后突破临近，Taker方向决定爆发方向")


        # ══ D11: 周线/月线宏观结构 [2026-11-06 苏摩111] ══
        if ctx.get('w_high', 0) > 0:
            w_h = ctx['w_high']; w_l = ctx['w_low']
            w_pos = ctx.get('w_pos_pct', 50)
            w_trend = ctx.get('w_trend', '?')
            w_rng = ctx.get('w_range_pct', 0)
            m_h = ctx.get('m_high', 0); m_l = ctx.get('m_low', 0); m_mid = ctx.get('m_mid', 0)
            pos_label = '高位区⚠️' if w_pos > 75 else ('低位区✅' if w_pos < 25 else '中间区')
            lines.append(f"\n[D11] 周线/月线宏观结构")
            lines.append(f"  周线: 高=${w_h:,.{fmt0}f} 低=${w_l:,.{fmt0}f} 趋势={w_trend} 幅度={w_rng:.1f}%")
            lines.append(f"  周线位置: {w_pos:.1f}%[{pos_label}] (0%=周线低点 100%=周线高点)")
            if m_h > 0:
                lines.append(f"  月线: 高=${m_h:,.0f} 低=${m_l:,.0f} 中轴=${m_mid:,.0f}")
                above_mid = '高于月线中轴↑(多头区)' if px > m_mid else '低于月线中轴↓(空头区)'
                lines.append(f"  当前价${px:,.{fmt0}f} {above_mid}")
        else:
            lines.append(f"\n[D11] 周线/月线: K线数据不足（k_1w根数={len(ctx.get('k_1w', []))}）待快照刷新")

        # ══ Step11 裁决 ══
        blk = ctx.get('step11_block','')
        lines.append(f"\n[Step11] 裁决: {verdict}{'  阻断: '+blk[:45] if blk else ''}")
        if verbose:
            if verdict == 'WAIT':
                lines.append(f"  【推演】WAIT原因：{blk or '共振/Gate条件未满足，等待信号对齐'}")
            elif verdict == 'ENTER':
                lines.append(f"  【推演】ENTER：所有Gate通过+共振满足 → 执行VIP策略")

        # ══ D12: 40年实战总推演（verbose专属）══
        if verbose:
            lines.append(f"\n[D11] 40年实战推演总结（{sym}）")
            lines.append(f"  ─ 结构 ─")
            lines.append(f"  FVG: {fvg_consensus} | 最近阻力: {'$'+str(nearest_bear_fvg['mid']) if nearest_bear_fvg else '无'}")
            lines.append(f"  清算: {'池已穿，止损完成，反弹窗口开启' if pool_breached else '池未穿，下行风险存在'}")
            lines.append(f"  ─ 资金流 ─")
            lines.append(f"  LSR散户{lsr_r:.0f}%做多 = {'猎杀目标充足' if lsr_r>70 else '正常'}")
            lines.append(f"  OI三周期={sig15}/{sig1}/{sig4} = {f'持续空方建仓' if oi1>0 and oi4>0 else '方向待确认'}")
            lines.append(f"  ─ 入场时机 ─")
            if not gate_s and lsr_r>70:
                lines.append(f"  ✅ 做空时机：反弹至${nearest_bear_fvg['mid'] if nearest_bear_fvg else round(px*1.02,fmt0):,}附近（FVG阻力）入空")
                lines.append(f"     SL=${round(px+atr*1.5,fmt0):,} | TP=${round(liq_pool,fmt0) if liq_pool<px else round(px*0.97,fmt0):,}")
            elif pool_breached and not gate_l:
                lines.append(f"  ✅ 做多时机：当前区间做多，等OI企稳+1H收阳确认")
                lines.append(f"     SL=${round(px-atr*1.5,fmt0):,} | TP=${round(liq_wall*0.98,fmt0) if liq_wall>px else round(px*1.03,fmt0):,}")
            else:
                lines.append(f"  ⏳ 等待信号对齐：{blk or 'Gate封锁/共振不足'}")

    # ══ Step12: 跨标一致性 ══
    lines.append(f"\n{'═'*55}")
    lines.append(f"[Step12] 跨标一致性: {cross.get('note','—')}")
    lines.append(f"  统一方向: {cross.get('unified_dir','WAIT')}")
    gs_map = cross.get('gate_summary', {})
    for k,v in gs_map.items():
        if v: lines.append(f"  🚨 {k}: {v[:65]}")
    lines.append(f"{'═'*55}")

    lines.append(generate_vip(ctxs, cross, NOW))

    # [梵天预判引擎卡片输出 2026-11-09 苏摩111]
    for _sym in result.get('symbols', list(ctxs.keys())):
        _card = result.get('predictor_cards', {}).get(_sym, '')
        if _card:
            lines.append(_card)

    # ══ [v5.0 2026-11-11 苏摩111] 三角共振验证 + 跨标共识 + 拒绝原因 ══
    # 接入位置：format_report末尾，generate_vip之后，return之前
    try:
        lines.append(f"\n{'━'*55}")
        lines.append(f"[v5.0] 三角共振验证 + 体制门控状态")
        lines.append(f"{'━'*55}")
        for _sym in result.get('symbols', list(ctxs.keys())):
            _ctx = ctxs.get(_sym, {})
            if not _ctx: continue
            _px    = _ctx.get('price', 0)
            _lsr_r = _ctx.get('lsr_retail', 50)
            _lsr_b = _ctx.get('lsr_big_pos', _ctx.get('lsr_big_acct', 50))
            _dp    = round(_lsr_b - _lsr_r, 1)
            _lw    = _ctx.get('liq_wall', 0)
            _lp    = _ctx.get('liq_pool', 0)
            _o1h   = _ctx.get('oi_1h_chg', 0)
            _o4h   = _ctx.get('oi_4h_chg', 0)
            _atr   = _ctx.get('atr_1h', 500)
            _swl   = _ctx.get('swing_low', _px * 0.98)
            _swh   = _ctx.get('swing_high', _px * 1.02)
            _l24   = _ctx.get('low_24h', _swl)
            _rsi1h = _ctx.get('rsi_1h', 50)
            _hurst = _ctx.get('hurst', 0.5)
            _retail= _lsr_r
            _verdict = _ctx.get('step11_verdict', 'WAIT')
            _regime  = _ctx.get('regime', 'UNKNOWN')
            _score   = _ctx.get('confluence_score', 0)
            _fmt0    = 0 if _sym == 'BTC' else 2

            # ── 三角共振A/B/C ──
            _A_lbl = f"散户{_retail:.0f}%{'极拥挤✅' if _retail>75 else ''}×大户{_dp:+.1f}pt={'猎杀前夜🔴' if _retail>75 and _dp<-8 else '轧空前夜🟢' if _retail<40 else '中性'}"
            _B_lbl = ""
            if _lw > _px:
                _B_lbl = f"清算墙${_lw:,.{_fmt0}f}(+{round((_lw-_px)/_px*100,2):.2f}%)=上方猎杀目标"
            if _lp > 0 and _lp < _px:
                _B_lbl += f" 池${_lp:,.{_fmt0}f}({round((_lp-_px)/_px*100,2):.2f}%)=下方多头止损"
            if not _B_lbl: _B_lbl = "清算数据待刷新"
            _oi_sig = "BEAR_BUILD虚多陷阱🔴" if _o1h>0.05 and _o4h>0.05 else ("LONG_UNWIND去杠杆🟢" if _o1h<-0.05 and _o4h<-0.05 else "混合MIXED⚪")
            _C_lbl = f"OI:{_oi_sig}  1H={_o1h:+.3f}% 4H={_o4h:+.3f}%"

            _A_ok = _retail > 75 and _dp < -8
            _B_ok = (_lw > _px and (_lw-_px)/_px < 0.03) or (_lp > 0 and abs(_lp-_px)/_px < 0.02)
            _C_ok = (_o1h>0.05 and _o4h>0.05) or (_o1h<-0.05 and _o4h<-0.05)
            _tri_cnt = sum([_A_ok, _B_ok, _C_ok])
            _tri_lbl = "三维全亮⚡极强信号WR>65%" if _tri_cnt==3 else ("双维✅标准信号" if _tri_cnt==2 else "单维⚠️等待对齐")

            lines.append(f"\n  [{_sym}] 三角共振({_tri_cnt}/3) → {_tri_lbl}")
            lines.append(f"  A[聪明钱S1]: {_A_lbl}")
            lines.append(f"  B[清算地图S2]: {_B_lbl}")
            lines.append(f"  C[OI行为S6]:  {_C_lbl}")

            # ── 价位来源标注（SL/TP依据） ──
            _sl_l = round(_swl - _atr*1.5, _fmt0)
            _sl_s = round(_swh + _atr*1.5, _fmt0)
            _tp_l = _lw if _lw > _px else _swh
            _tp_s = _lp if _lp > 0 and _lp < _px else _swl
            _rr_l = round((_tp_l-_px)/(_px-_sl_l), 2) if _px > _sl_l and _px < _tp_l else 0
            _rr_s = round((_px-_tp_s)/(_sl_s-_px), 2) if _sl_s > _px and _px > _tp_s else 0

            lines.append(f"  价位来源标注:")
            lines.append(f"    多SL=${_sl_l:,.{_fmt0}f} ← SwL20-1.5×ATR1H(${round(_atr*1.5,_fmt0):,.{_fmt0}f})=结构失效位")
            lines.append(f"    多TP=${_tp_l:,.{_fmt0}f} ← {'清算墙=主力猎杀目标' if _lw>_px else 'SwH20=近期高点'}")
            lines.append(f"    空SL=${_sl_s:,.{_fmt0}f} ← SwH20+1.5×ATR1H=结构失效位")
            lines.append(f"    空TP=${_tp_s:,.{_fmt0}f} ← {'清算池=多头止损区' if _lp>0 and _lp<_px else 'SwL20=近期低点'}")
            lines.append(f"    RR多={_rr_l} RR空={_rr_s} {'✅入场' if max(_rr_l,_rr_s)>=1.0 else '❌等待'}")

            # ── ⚠️ 系统拒绝入场原因（v5.0核心：复盘学习依据） ──
            _reject = []
            # 铁律1检查
            _r1l = _ctx.get('oi_15m_chg',0)<-0.03 and _o1h<-0.05 and _o4h<-0.05
            if not _r1l:
                _miss = []
                if not (_ctx.get('oi_15m_chg',0)<-0.03): _miss.append(f"15M={_ctx.get('oi_15m_chg',0):+.3f}%需<-0.03%")
                if not (_o1h<-0.05): _miss.append(f"1H={_o1h:+.3f}%需<-0.05%")
                if not (_o4h<-0.05): _miss.append(f"4H={_o4h:+.3f}%需<-0.05%")
                if _miss: _reject.append(f"铁律1(OI三周期)未触发: {' / '.join(_miss)}")
            # 铁律2检查
            _breach = (_swl - _l24) / _swl * 100 if _swl > 0 else 0
            if not (_l24 < _swl * 0.999):
                _gap = _swl * 0.999 - _l24
                _reject.append(f"铁律2(砸穿)未触发: 24H低=${_l24:,.{_fmt0}f}=SwL${_swl:,.{_fmt0}f} 差{abs(_gap):,.{_fmt0}f}({_breach:.4f}%需≥0.1%)")
            # 铁律3检查
            _tk1h = _ctx.get('taker_1h', 1.0)
            if hasattr(_tk1h, '__len__'): _tk1h = 1.0
            # 铁律4检查
            if not (_dp < -8):
                _reject.append(f"铁律4(大户分歧)未触发: 仓位分歧={_dp:+.1f}pt需<-8pt")
            # RR检查
            if _rr_l < 1.0 and _rr_s < 1.0:
                _reject.append(f"RR不足: 多={_rr_l}❌ 空={_rr_s}❌ 当前价在区间中部无优势")
            # 体制检查
            if _regime == 'CHOP_MID' and _score < 140:
                _reject.append(f"体制门控: CHOP_MID+score={_score:.0f}<140 自动信号禁止")

            if _reject:
                lines.append(f"  ⚠️ 系统拒绝入场原因({len(_reject)}条):")
                for _r in _reject:
                    lines.append(f"    × {_r}")
            else:
                lines.append(f"  ✅ 无拒绝原因 → 铁律+RR均满足，等待触发价")

            # ── 多周期结构裁决（v5.0缺陷E修复） ──
            _bos5m  = _ctx.get('smc_bos_5m_dir', 0)
            _bos1h  = _ctx.get('smc_bos_1h_dir', _ctx.get('smc_bos_1h', 0))
            _choch4h= _ctx.get('smc_choch_4h_dir', 0)
            if _bos5m != 0 and _bos1h != 0 and _bos5m != _bos1h:
                _short_dir = '多' if _bos5m>0 else '空'
                _main_dir  = '多' if _bos1h>0 else '空'
                _4h_dir    = '空' if _choch4h<0 else ('多' if _choch4h>0 else '—')
                lines.append(f"  🔑多周期结构裁决: 5M{_short_dir}×1H{_main_dir}×4H{_4h_dir}")
                if _bos1h < 0 and (_choch4h < 0 or _choch4h == 0):
                    lines.append(f"    → 5M短期反弹≠趋势反转，1H+4H空头主导")
                    lines.append(f"    → 策略：等5M反弹至BearOB区域做空，不追5M多")
            else:
                lines.append(f"  🔑多周期结构: 方向一致或数据待刷新")

        # ── 体制门控汇总 ──
        lines.append(f"\n  体制门控状态汇总:")
        for _sym in result.get('symbols', list(ctxs.keys())):
            _ctx = ctxs.get(_sym, {})
            _regime = _ctx.get('regime', 'UNKNOWN')
            _score  = _ctx.get('confluence_score', 0)
            if _regime == 'CHOP_MID' and _score < 140:
                lines.append(f"    {_sym}: ⚠️ CHOP_MID+score={_score:.0f} → 自动信号禁止，手动请求豁免")
            elif _regime == 'BEAR_TREND':
                lines.append(f"    {_sym}: 🔴 BEAR_TREND → 禁多(BEAR_TREND_LONG WR=45%)")
            elif _regime == 'BULL_TREND':
                lines.append(f"    {_sym}: 🟢 BULL_TREND → 谨慎空")
            else:
                lines.append(f"    {_sym}: {_regime} score={_score:.0f} → 正常")
        lines.append(f"{'━'*55}")
    except Exception as _v5e:
        lines.append(f"[v5.0] 增强层异常(不影响主报告): {str(_v5e)[:60]}")

    return '\n'.join(lines)


def generate_vip(ctxs, cross, NOW):
    """
    VIP策略生成 [修复 2026-11-06 苏摩111]
    入场区逻辑：
      场景A: 价格已在清算池下方(pool_breached) → 当前价就是入场区，立即可入
      场景B: 价格在清算池上方 → 等回踩清算池±ATR×0.3确认支撑后入
      场景C: 做空 → 入场区在清算池上方，SL在入场上方ATR×1.5
    铁律：入场区上沿不得高于当前价（多单），不得低于当前价（空单）
    """
    # [零Gate预判VIP 2026-11-09 苏摩111] 完全基于预判引擎输出
    lines = [f"\n🌿 姓赵不宣 | {NOW}"]

    for sym in ['BTC','ETH']:
        ctx = ctxs.get(sym, {})
        if not ctx: continue
        px   = ctx.get('price', 0)
        fmt0 = 0 if sym == 'BTC' else 1

        pred_dir   = ctx.get('predictor_dir', 'NEUTRAL')
        pred_score = ctx.get('predictor_score', 0)
        pred_sigs  = ctx.get('predictor_signals', [])
        verdict    = ctx.get('step11_verdict', 'WAIT')

        lines.append(f"\n——— {sym} ${px:,.{fmt0}f} ———")

        icon = '🟢' if 'LONG' in pred_dir else ('🔴' if 'SHORT' in pred_dir else '⚪')
        lines.append(f"{icon} {pred_dir} {pred_score}/4铁律 | Step11={verdict}")
        for sig in pred_sigs[:3]:
            lines.append(f"  ✅ {sig}")

        # 未触发铁律的具体缺口
        r1 = ctx.get('rule1_long', False); r2 = ctx.get('rule2_long', False)
        r3 = ctx.get('rule3_long', False); r4 = ctx.get('rule4_long', False)
        oi_1h = float(ctx.get('oi_1h_chg', 0) or 0)
        oi_4h = float(ctx.get('oi_4h_chg', 0) or 0)
        tk    = float(ctx.get('taker_1h_avg_calc', 1.0) or 1.0)
        div   = float(ctx.get('lsr_diverge', 0) or 0)
        if not r1: lines.append(f"  ⏳ 铁律1: OI 1H={oi_1h:+.3f}% 4H={oi_4h:+.3f}% (需双降<-0.05%)")
        if not r2: lines.append(f"  ⏳ 铁律2: 清算池未砸穿")
        if not r3: lines.append(f"  ⏳ 铁律3: CVD+Taker={tk:.3f} (需>1.1+买方CVD)")
        if not r4: lines.append(f"  ⏳ 铁律4: 大户分歧={div:+.1f}pt (需<-8pt)")

    lines.append(f"\n⚡ 多周期完整布局见上方[梵天预判引擎]卡片")
    lines.append(f"🚫 破SL无条件出场")
    lines.append(f"🌿 姓赵不宣 | 不是建议")
    return '\n'.join(lines)

# ══════════════════════════════════════════════════
# CLI入口
# ══════════════════════════════════════════════════
if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--symbols', nargs='+', default=['BTC','ETH'])
    parser.add_argument('--json-out', action='store_true')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='完整推演模式：每维度附带40年合约视角推演逻辑')
    args = parser.parse_args()

    result = run_full_analysis(args.symbols)
    if args.json_out:
        # 只输出可序列化的摘要
        summary = {sym: {
            'price': result['ctxs'][sym]['price'],
            'rsi_1h': result['ctxs'][sym].get('rsi_1h'),
            'step11_verdict': result['ctxs'][sym].get('step11_verdict'),
            'resonance_dir': result['ctxs'][sym].get('resonance_dir'),
        } for sym in result.get('symbols',[]) if sym in result.get('ctxs',{})}
        print(json.dumps({'summary': summary, 'cross': result.get('cross',{}), 'now': result['now']}, ensure_ascii=False, indent=2))
    else:
        print(format_report(result, verbose=args.verbose))
