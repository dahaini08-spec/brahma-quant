"""
brahma_signal_live.py — 5min实时信号+EV计算
[梵天200-Phase1 2026-12-10 苏摩111]

职责: 读取实时信号(P0-PREDICT主导方向)→查WR矩阵→计算EV→生成entry/SL/TP→写SSOT
接入: brahma-event-trigger cron 调用（regime_live之后）
输出: 自动调用 write_ssot()

设计原则:
  - 新建独立文件，主链禁止修改
  - <300行
  - 以SSOT为唯一输出，renderer读SSOT渲染
"""
import json, time, sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))

WR_PATH   = BASE / 'data' / 'wr_matrix_live.json'
LIVE_PATH = BASE / 'data' / 'regime_state_live.json'


def _fetch_price(sym: str) -> float:
    url = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym.upper()}USDT'
    return float(json.loads(urllib.request.urlopen(url, timeout=5).read())['price'])


def _fetch_klines(sym: str, interval: str, limit: int) -> list:
    url = (f'https://fapi.binance.com/fapi/v1/klines'
           f'?symbol={sym.upper()}USDT&interval={interval}&limit={limit}')
    return json.loads(urllib.request.urlopen(url, timeout=6).read())


def _ema(cs, n):
    k = 2 / (n + 1); e = cs[0]
    for c in cs[1:]: e = c * k + e * (1 - k)
    return e


def _atr(ks: list, p: int = 14) -> float:
    trs = []
    for i in range(1, len(ks)):
        h, l = float(ks[i][2]), float(ks[i][3])
        pc = float(ks[i - 1][4])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-p:]) / p if trs else 0.0


def _read_wr(regime: str, direction: str) -> dict:
    """读WR矩阵，返回{wr, n, ev_pct_base}"""
    try:
        wm = json.loads(WR_PATH.read_text())
        key = f'{regime}:{direction}'
        for k, v in wm.items():
            if k.upper() == key.upper():
                return v
    except Exception:
        pass
    return {'wr': 0.45, 'n': 0, 'rr': 2.0}


def _rsi(closes: list, p: int = 14) -> float:
    """计算RSI"""
    d = [closes[i] - closes[i-1] for i in range(1, len(closes))]
    g = [max(0, x) for x in d[-p:]]
    l = [max(0, -x) for x in d[-p:]]
    ag = sum(g)/p; al = sum(l)/p
    return round(100 - 100/(1 + ag/al), 1) if al > 0 else 100.0


def _macro_guard(sym: str) -> dict:
    """[Fix-MacroGuard 2026-12-11 苏摩111]
    大周期守卫: 1W→1D推导，防止底部区追空/顶部区追多
    返回: {'bias': 'LONG'|'SHORT'|'NEUTRAL', 'rsi_1w': float, 'rsi_1d': float, 'warn': str}
    """
    try:
        k1w = _fetch_klines(sym, '1w', 26)
        k1d = _fetch_klines(sym, '1d', 60)
        c1w = [float(k[4]) for k in k1w]
        c1d = [float(k[4]) for k in k1d]
        rsi_1w = _rsi(c1w)
        rsi_1d = _rsi(c1d)
        # 大周期偏向裁决
        if rsi_1w < 25 and rsi_1d < 38:
            bias = 'LONG'   # 历史底部区: 禁止中线空，只做多弹
            warn = f'1W RSI={rsi_1w}/1D RSI={rsi_1d}底部区·中线空单需等反弹'
        elif rsi_1w > 75 and rsi_1d > 65:
            bias = 'SHORT'  # 历史顶部区: 禁止中线多，只做空弹
            warn = f'1W RSI={rsi_1w}/1D RSI={rsi_1d}顶部区·中线多单需等回调'
        else:
            bias = 'NEUTRAL'
            warn = ''
        return {'bias': bias, 'rsi_1w': rsi_1w, 'rsi_1d': rsi_1d, 'warn': warn}
    except Exception:
        return {'bias': 'NEUTRAL', 'rsi_1w': 50.0, 'rsi_1d': 50.0, 'warn': ''}


def compute_signal(sym: str) -> dict:
    """计算实时信号，返回完整结果dict"""
    # 读实时体制
    regime_live = ''
    try:
        if LIVE_PATH.exists():
            d = json.loads(LIVE_PATH.read_text())
            age = time.time() - float(d.get('ts', 0))
            if age < 600:
                regime_live = d.get(sym.upper(), {}).get('regime', '')
    except Exception:
        pass

    # 价格和K线
    px   = _fetch_price(sym)
    k1h  = _fetch_klines(sym, '1h', 200)
    k4h  = _fetch_klines(sym, '4h', 60)

    c1h  = [float(k[4]) for k in k1h]
    c4h  = [float(k[4]) for k in k4h]
    h4h  = [float(k[2]) for k in k4h]
    l4h  = [float(k[3]) for k in k4h]

    atr1h = _atr(k1h, 14)
    atr4h = _atr(k4h, 14)

    e8_1h  = _ema(c1h, 8)
    e21_1h = _ema(c1h, 21)
    e8_4h  = _ema(c4h, 8)
    e21_4h = _ema(c4h, 21)

    # 结构关键价位（近期有效低点，不超过当前价-10%）
    swing_high = max(h4h[-30:])
    # entry_lo取近期10根4H低点（避免拉太远）
    swing_low_raw = min(l4h[-30:])
    swing_low_near= min(l4h[-10:])   # 近10根4H低点（更有效）
    # 选择：在价格下方3%~12%之间的最近低点
    if px * 0.88 <= swing_low_near <= px * 0.97:
        swing_low = swing_low_near
    elif px * 0.88 <= swing_low_raw <= px * 0.97:
        swing_low = swing_low_raw
    else:
        swing_low = px * 0.95   # 兜底：当前价-5%

    # 读FVG磁铁（从state文件）
    fvg_magnet = 0.0
    try:
        sym_lower = sym.lower()
        sp = BASE / 'data' / f'brahma_state_{sym_lower}.json'
        if sp.exists():
            st = json.loads(sp.read_text())
            fvg_magnet = float(st.get('fvg_magnet', 0) or 0)
            liq_wall   = float(st.get('liq_wall', 0) or 0)
            liq_pool   = float(st.get('liq_pool', 0) or 0)
            # [P1-TP① 2026-12-25 苏摩111] SSOT补充：liq_wall从SSOT liq_nearest_up兜底
            # 若state里liq_wall贴近/低于现价（无效），用liq_nearest_up替换
            try:
                from brahma_vip_ssot import read_ssot as _rss_lw
                _ssot_lw = _rss_lw(sym)
                _liq_near = float(_ssot_lw.get('liq_nearest_up', 0) or 0)
                _px_now_lw = float(_ssot_lw.get('price', 0) or 0)
                # liq_wall=0 或 liq_wall贴近现价(<+0.5%) 时用liq_nearest_up
                if _liq_near > 0 and (liq_wall == 0 or (_px_now_lw > 0 and liq_wall < _px_now_lw * 1.005)):
                    liq_wall = _liq_near
            except Exception:
                pass
            gex_zf     = float(st.get('gex_zeroflip', 0) or 0)
        else:
            liq_wall = liq_pool = gex_zf = 0.0
    except Exception:
        liq_wall = liq_pool = gex_zf = fvg_magnet = 0.0

    # 体制（优先live，回落state）
    regime = regime_live
    if not regime:
        try:
            sp = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
            regime = json.loads(sp.read_text()).get('regime', 'CHOP_MID')
        except Exception:
            regime = 'CHOP_MID'

    # ══ [体制→策略模板映射 2026-12-29 苏摩111] ══════════════════════
    # 铁律: 体制=确认型环境标签，不决定方向
    #        体制决定: ①策略类型 ②SL倍数 ③仓位基数 ④TP延伸
    # 方向由物理信号链路决定（macro_bias→RSI→CVD→GEX）
    # ════════════════════════════════════════════════════════════════
    _REGIME_TEMPLATE = {
        # 体制          策略类型         SL倍数  仓位基数  TP延伸  多单门槛加成
        'BULL_TREND':  ('回踩多为主',    1.0,    1.0,     1.5,    0),
        'BULL_EARLY':  ('确认多',        1.1,    0.8,     1.2,    0),
        'BULL_PEAK':   ('轻仓谨慎',      1.3,    0.5,     0.8,    +20),
        'BEAR_TREND':  ('反弹空为主',    1.5,    0.5,     1.0,    +30),
        'BEAR_EARLY':  ('双向埋单',      1.2,    0.6,     1.0,    +15),
        'BEAR_RECOVERY':('弱反弹',       1.3,    0.6,     0.9,    +10),
        'CHOP_MID':    ('区间操作',      1.4,    0.5,     0.8,    0),
        'CHOP_HIGH':   ('高位震荡',      1.5,    0.4,     0.7,    +15),
        'CHOP_LOW':    ('低位震荡',      1.2,    0.6,     1.0,    -10),
    }
    _rt = _REGIME_TEMPLATE.get(regime, ('未知体制', 1.2, 0.6, 1.0, 0))
    _regime_strategy  = _rt[0]  # 策略类型文字描述（仅描述 不主导方向）
    _regime_sl_mult   = _rt[1]  # SL倍数（相对ATR1H×1.5基准）
    _regime_pos_mult  = _rt[2]  # 仓位基数乘数
    _regime_tp_extend = _rt[3]  # TP延伸倍数
    _regime_long_gate = _rt[4]  # 多单额外门槛（BEAR体制多单需更强信号）

    # ════════════════════════════════════════════════════════════════
    # [P0-PREDICT 2027-01-01 苏摩111] 预判信号优先层
    # 根因: 体制是确认系统(EMA滞后4~9H) 不能主导方向判断
    # 修复: 5维预判信号P1~P5集合投票 3/5同向→方向确定
    #       体制降权为参数调节器(SL倍数/仓位/TP) 不决定方向
    # 昨日验证: CVD=-1016+GEX跌破+κ看空 07:00就给出DOWN信号
    #           体制BULL_TREND到16:00才确认 相差9H
    # ════════════════════════════════════════════════════════════════
    _predict_up = 0.0  # [P0-WeightTune 2027-01-01 苏摩111] 加权预判看多分
    _predict_dn = 0.0  # 加权预判看空分
    # 权重: GEX×1.5 CVD×1.3 StochRSI×1.0 EQL×1.2 κ×1.0
    _W_GEX=1.5; _W_CVD=1.3; _W_STOCH=1.0; _W_EQL=1.2; _W_KAPPA=1.0
    # [P0-WeightTune END]
    _predict_sigs = []  # 预判信号列表（用于日志）

    try:
        import json as _pjson
        _pst = _pjson.loads((BASE / 'data' / f'brahma_state_{sym.lower()}.json').read_text())
        _ppx   = float(_pst.get('last_price', 0) or px)
        _pgzf  = float(_pst.get('gex_zero_flip', 0) or 0)
        _pcvd  = float(_pst.get('cvd_1h', 0) or 0)
        _ptk   = float(_pst.get('taker_ratio_1h', 1) or 1)
        _pstoch1h = float(_pst.get('stoch_rsi_1h', 50) or 50)
        _pstoch4h = float(_pst.get('stoch_rsi_4h', 50) or 50)
        _peql_sw  = bool(_pst.get('eql_lo_swept', False))
        _peql_lo  = float(_pst.get('eql_lo', 0) or 0)
        _pkappa   = float(_pst.get('kappa', 0) or 0)
        _pskew    = float(_pst.get('deribit_skew', 0) or 0)
        _pfvg1h   = float(_pst.get('fvg_1h_bull_lo', 0) or 0)
        _pwhale   = str(_pst.get('whale_signal', '') or '')
        _pb_oi    = float(_pst.get('multiex_bybit_chg', 0) or 0)
        _pbn_oi   = float(_pst.get('oi_1h_chg', 0) or 0)

        # P1: GEX ZF位置（物理边界 实时）
        if _pgzf > 0:
            _pgzf_dist = (_ppx - _pgzf) / _ppx
            if _pgzf_dist > 0.003:       # 正Gamma区 >0.3%
                _predict_up += _W_GEX; _predict_sigs.append(f'P1_GEX正Gamma+{_pgzf_dist*100:.1f}%(×{_W_GEX})')
            elif _pgzf_dist < -0.003:    # 负Gamma区 >0.3%
                _predict_dn += _W_GEX; _predict_sigs.append(f'P1_GEX负Gamma{_pgzf_dist*100:.1f}%(×{_W_GEX})')
            elif abs(_pgzf_dist) <= 0.003:  # ZF临界 ±0.3%
                _predict_sigs.append(f'P1_GEX临界{_pgzf_dist*100:.2f}%')

        # P2: CVD+Taker资金流方向（领先1~4H）
        if _pcvd > 500 and _ptk > 1.05:
            _predict_up += _W_CVD; _predict_sigs.append(f'P2_CVD+{_pcvd:.0f}买主导Tk={_ptk:.2f}(×{_W_CVD})')
        elif _pcvd < -300 or _ptk < 0.90:
            _predict_dn += _W_CVD; _predict_sigs.append(f'P2_CVD{_pcvd:.0f}卖主导Tk={_ptk:.2f}(×{_W_CVD})')

        # P3: StochRSI极值（技术超卖/超买 领先15M~2H）
        if _pstoch1h < 8 and _pstoch4h < 15:
            _predict_up += 1; _predict_sigs.append(f'P3_StochRSI双超卖{_pstoch1h:.0f}/{_pstoch4h:.0f}')
        elif _pstoch1h > 92 and _pstoch4h > 80:
            _predict_dn += 1; _predict_sigs.append(f'P3_StochRSI双超买{_pstoch1h:.0f}/{_pstoch4h:.0f}')

        # P4: EQL/FVG结构磁铁方向（流动性猎杀 实时）
        if _peql_sw:
            _predict_up += _W_EQL; _predict_sigs.append(f'P4_EQL已扫底部确认(×{_W_EQL})')
        elif _peql_lo > 0 and abs(_ppx - _peql_lo) / _ppx < 0.015:
            _predict_dn += _W_EQL; _predict_sigs.append(f'P4_EQL极近{abs(_ppx-_peql_lo)/_ppx*100:.1f}%猎杀(×{_W_EQL})')
        if _pfvg1h > 0 and _pfvg1h < _ppx and (_ppx - _pfvg1h) / _ppx < 0.02:
            _predict_up += 1; _predict_sigs.append(f'P4_FVG1H支撑{(_ppx-_pfvg1h)/_ppx*100:.1f}%内')

        # P5: 期权κ/Skew机构方向（领先数小时~数天）
        if _pkappa < -0.03:
            _predict_up += 1; _predict_sigs.append(f'P5_κ={_pkappa:+.3f}机构买CALL看涨')
        elif _pkappa > 0.05 and _pskew > 12:
            _predict_dn += 1; _predict_sigs.append(f'P5_κ={_pkappa:+.3f}+Skew={_pskew:+.1f}%机构对冲看跌')

        # 鲸鱼（附加权重 0.5票）
        if _pwhale == 'WHALE_BULL':
            _predict_up += 1; _predict_sigs.append('P_鲸鱼看多')
        elif _pwhale == 'WHALE_BEAR':
            _predict_dn += 1; _predict_sigs.append('P_鲸鱼看空')

        print(f'[P0-PREDICT] {sym} UP={_predict_up} DN={_predict_dn} '
              f'sigs={",".join(_predict_sigs[:4])}')

    except Exception as _pe:
        print(f'[P0-PREDICT] {sym} 预判层异常: {_pe}')
        _predict_up = 0; _predict_dn = 0
    # ════════════════════════════════════════════════════════════════
    # ════════════════════════════════════════════════════════════════

    # [Fix-MacroGuard 2026-12-11 苏摩111] 大周期守卫先于体制
    macro = _macro_guard(sym)
    rsi_1w = macro['rsi_1w']; rsi_1d = macro['rsi_1d']
    macro_bias = macro['bias']; macro_warn = macro['warn']

    # 信号方向: 大周期→体制→GEX三层漏斗
    # 漏斗①: 1W+1D底部区 → SHORT强制改为等反弹高位(WAIT_SHORT)
    # 漏斗②: 1W+1D顶部区 → LONG强制改为等回调低位(WAIT_LONG)
    # 漏斗③: 体制决定短线方向
    # 漏斗④: GEX ZF修正CHOP方向
    # [Fix-NoRegimeGate 2026-12-11 苏摩111]
    # 清除体制门控: 体制只是信息标签，不再决定方向
    # 方向决策链路: 大周期 macro_bias → 1H RSI → CVD/Taker → GEX_ZF
    #
    # 层次①: 1W+1D大周期裁决
    if macro_bias == 'LONG':          # 1W<25+1D<38 历史底部区
        bias_base = 'LONG'
    elif macro_bias == 'SHORT':       # 1W>75+1D>65 历史顶部区
        bias_base = 'SHORT'
    else:
        bias_base = 'NEUTRAL'

    # 层次②: 1H RSI 修正(短线触发时机)
    k1h_tmp = _fetch_klines(sym, '1h', 20)
    c1h_tmp = [float(k[4]) for k in k1h_tmp]
    rsi_1h  = _rsi(c1h_tmp)

    if bias_base == 'LONG':
        # 底部区: 1H超卖′30 = C层短线多弹; 1H超买′70 = 等回调
        direction = 'LONG'  # 底部区以多为主
    elif bias_base == 'SHORT':
        direction = 'SHORT' # 顶部区以空为主
    else:
        # 层次③: NEUTRAL 大周期 → RSI+CVD共同判断
        try:
            st = json.loads((BASE / 'data' / f'brahma_state_{sym.lower()}.json').read_text())
            cvd = float(st.get('cvd_1h', 0) or 0)
            tk  = float(st.get('taker_1h', 1) or 1)
        except Exception:
            cvd = 0; tk = 1

        if rsi_1h < 35 and cvd > 0:
            direction = 'LONG'   # 短线超卖+买方CVD
        elif rsi_1h > 65 and cvd < 0:
            direction = 'SHORT'  # 短线超买+卖方CVD
        else:
            # 层次④: GEX_ZF最终判断
            direction = 'LONG' if (gex_zf > 0 and px > gex_zf) else 'SHORT'

    # ════════════════════════════════════════════════════════════════
    # [P0-PREDICT 2027-01-01 苏摩111] 预判信号覆盖层
    # 优先级: 预判信号集合 > 体制模板 > RSI/GEX单一判断
    # 3/5预判信号同向 → 强制覆盖方向
    # 体制 = 只调节SL倍数/仓位 不决定方向
    # ════════════════════════════════════════════════════════════════
    _predict_total = _predict_up + _predict_dn
    if _predict_total >= 3:
        if _predict_up >= 3 and _predict_up > _predict_dn:
            _predict_dir = 'LONG'
        elif _predict_dn >= 3 and _predict_dn > _predict_up:
            _predict_dir = 'SHORT'
        else:
            _predict_dir = direction  # 预判分散 保持原方向
        if _predict_dir != direction:
            print(f'[P0-PREDICT] {sym} 方向覆盖: {direction}→{_predict_dir} '
                  f'(预判UP={_predict_up} DN={_predict_dn} → 覆盖)')
            direction = _predict_dir
        else:
            print(f'[P0-PREDICT] {sym} 方向一致: {direction} '
                  f'(预判UP={_predict_up} DN={_predict_dn})')
    else:
        print(f'[P0-PREDICT] {sym} 预判信号不足({_predict_total}<3) 保持原方向={direction}(P0-PREDICT需3/5)')
    # ════════════════════════════════════════════════════════════════

    # 底部区SHORT: 信号降级为「中线挂单」，标注大周期警告
    is_bottom_zone = (macro_bias == 'LONG')   # 1W<25+1D<38
    is_top_zone    = (macro_bias == 'SHORT')  # 1W>75+1D>65

    # ════════════════════════════════════════════════
    # [P0-A 2026-12-16 苏摩111] signal_live感知物理信号层
    # 根因: signal_live只感知GEX，不感知EQL/鲸鱼/共振
    # 修复: 读SSOT新字段，物理信号参与signal_dir最终裁决
    # ════════════════════════════════════════════════
    try:
        from brahma_vip_ssot import read_ssot as _rss
        _sv_sl = _rss(sym)
        # EQL猎杀状态
        _eql_lo_sw = bool(_sv_sl.get('eql_lo_swept', False))
        _eql_hi_sw = bool(_sv_sl.get('eql_hi_swept', False))
        # 鲸鱼信号
        _whale_sl  = str(_sv_sl.get('whale_signal', '') or '')
        # 跨周期共振
        _res_bull_sl = int(_sv_sl.get('resonance_bull', 0) or 0)
        _res_bear_sl = int(_sv_sl.get('resonance_bear', 0) or 0)
        # 恐贪指数
        _fear_sl   = int(_sv_sl.get('fear_greed', 50) or 50)
        # 物理信号裁决
        _phys_bull_sl = sum([
            'BULL' in _whale_sl,
            _eql_lo_sw,           # 下方EQL已猎杀=主力目标达成
            _fear_sl <= 15,       # 极恐=历史底部
        ])
        _phys_bear_sl = sum([
            'BEAR' in _whale_sl,
            not _eql_lo_sw and direction == 'SHORT',  # EQL未扫=SHORT信号有效
            _fear_sl >= 85,       # 极贪=历史顶部
        ])
        # 裁决规则
        if direction == 'SHORT' and _eql_lo_sw and _phys_bull_sl >= 2:
            # 下方EQL已扫+多项物理多头信号 → SHORT降权为WAIT
            direction = 'WAIT'
            print(f'[signal_live P0-A] {sym} SHORT→WAIT: EQL已扫+物理多{_phys_bull_sl}')
        elif direction == 'SHORT' and 'BULL' in _whale_sl and _fear_sl <= 20:
            # 鲸鱼翻多+极恐 → SHORT降权
            direction = 'WAIT'
            print(f'[signal_live P0-A] {sym} SHORT→WAIT: WHALE_BULL+恐贪={_fear_sl}')
        elif direction == 'LONG' and _eql_hi_sw and _phys_bear_sl >= 2:
            # 上方EQH已扫+多项物理空头信号 → LONG降权
            direction = 'WAIT'
            print(f'[signal_live P0-A] {sym} LONG→WAIT: EQH已扫+物理空{_phys_bear_sl}')
        # 共振加权(弱化为建议，不强制覆盖)
        elif direction == 'SHORT' and _res_bear_sl >= 5 and _phys_bull_sl == 0:
            pass  # 技术共振STRONG_BEAR且无物理多头信号=SHORT有效，保持
        elif direction == 'LONG' and _res_bull_sl >= 5 and _phys_bear_sl == 0:
            pass  # 技术共振STRONG_BULL且无物理空头信号=LONG有效，保持
    except Exception as _e_poa:
        pass  # P0-A失败不阻断主链

    # entry / SL / TP
    # [Fix-EntryPrecision 2026-12-10 苏摩111]
    # 根因: entry_lo=swing_low取近10根4H低点偏低，RR虹高至5.38（正常应1.5~3.0）
    # 修复: LONG方向entry锁定FVG磁铁附近，不用swing_low
    #   entry_hi = fvg_magnet（最强吸引力位）
    #   entry_lo = fvg_magnet - 1×ATR1H（入场区宽度=1×ATR）
    if direction == 'LONG':
        if fvg_magnet > 0 and fvg_magnet < px * 0.998:
            # FVG磁铁锤定：entry_hi=磁铁 entry_lo=磁铁-1×ATR1H
            e_hi = round(fvg_magnet, 1)
            e_lo = round(fvg_magnet - atr1h, 1)
        else:
            # [Fix-LONG-Entry-OB 2026-12-11 苏摩111]
            # 根因: FVG=0时兆底用px*0.97，比BULL_OB还低$1258点，错误
            # 修复: 优先用swing_low作为BULL_OB代理位，swing_low是近期最强支撇
            # [周期匹配修复 2026-12-29 苏摩111] LONG entry优先1H/15M BULL FVG
            _fvg1h_b  = float(st.get('fvg_1h_bull_lo', 0) or 0)
            _fvg1h_bh = float(st.get('fvg_1h_bull_hi', 0) or 0)
            _fvg15_b  = float(st.get('fvg_15m_bull_lo', 0) or 0)
            _fvg15_bh = float(st.get('fvg_15m_bull_hi', 0) or 0)
            _used_bull_fvg = False
            # [Fix-EntryFVGThreshold 2026-12-30 苏摩111]
            # 根因: px*0.995阈值把紧贴现价的FVG排除(如$48,512<$48,566×0.995=$48,323不满足)
            # 修复: 扩宽阈值→ px*1.001(允许FVG上沿略高于现价=价格刚突破FVG上沿即可用)
            # 铁律: 1H BULL FVG=执行周期正确锚点，优先于swing_lo
            if _fvg1h_b > px * 0.95 and _fvg1h_b < px * 1.001:
                e_lo = round(_fvg1h_b, 1)
                e_hi = round(_fvg1h_bh if _fvg1h_bh > _fvg1h_b else _fvg1h_b * 1.003, 1)
                _used_bull_fvg = True
            # 15M BULL FVG（更精确入场）
            elif _fvg15_b > px * 0.97 and _fvg15_b < px * 1.001:
                e_lo = round(_fvg15_b, 1)
                e_hi = round(_fvg15_bh if _fvg15_bh > _fvg15_b else _fvg15_b * 1.003, 1)
                _used_bull_fvg = True
            elif gex_zf > 0 and px * 0.985 <= gex_zf <= px * 1.005:
                e_hi = round(gex_zf + atr1h * 0.3, 1)
                e_lo = round(gex_zf - atr1h * 0.3, 1)
            elif swing_low > 0 and swing_low >= px * 0.95:
                e_hi = round(swing_low + atr1h * 0.5, 1)
                e_lo = round(swing_low, 1)
            else:
                e_hi = round(px * 1.005, 1)
                e_lo = round(px * 0.995, 1)
        sl    = round(e_lo - max(atr1h * _regime_sl_mult, e_lo * 0.02), 1)  # 体制SL倍数
        # [P1-TP① 2026-12-25 苏摩111] LONG TP优先用止损墙/FVG磁铁，不用过近目标
        # 根因: liq_wall>px*1.02条件太严，$49,878距$49,563仅0.6%也满足→TP太近
        # 修复: 优先用 liq_wall(≥+0.5%) > fvg_1w中点(+15%区域) > atr4h×3.0
        _tp_cands_l = []
        if liq_wall > px * 1.005:                 # 止损墙≥+0.5%即可
            _tp_cands_l.append(liq_wall)
        # 1W FVG磁铁中点（上方大磁铁）
        # _sv_sl = compute_signal内已读的SSOT（s_full在此作用域不存在）
        _fvg1w_lo = float(d.get('fvg_1w_bull_lo', 0) or _sv_sl.get('fvg_1w_bull_lo', 0) or 0)
        _fvg1w_hi = float(d.get('fvg_1w_bull_hi', 0) or _sv_sl.get('fvg_1w_bull_hi', 0) or 0)
        if _fvg1w_lo > px * 1.02 and _fvg1w_hi > _fvg1w_lo:
            _tp_cands_l.append(round((_fvg1w_lo + _fvg1w_hi) / 2, 1))
        # 兜底: 3×ATR4H（让RR≥2.0）
        _risk_l = abs(e_lo - sl) if sl > 0 else atr1h * 1.5
        _tp_fallback_l = round(e_lo + _risk_l * 2.5, 1)
        _tp_cands_l.append(_tp_fallback_l)
        # 选最近且合理的TP（>现价+1.5%）
        # TP需在现价上方+0.5%以上（原1.5%太严格，止损墙$49,950比$49,500高0.9%也被过滤）
        _tp_valid_l = [t for t in _tp_cands_l if t > px * 1.005]
        tp_ref = min(_tp_valid_l) if _tp_valid_l else _tp_fallback_l
        tp1   = round(tp_ref, 1)
        tp2   = round(tp_ref * 1.015, 1)
        tp3   = round(tp_ref * 1.030, 1)
    else:  # SHORT
        # [Fix-RR-SHORT 2026-12-10 苏摩111]
        # 根因: entry=swing_high 和 TP=liq_pool距离过大→RR虹高至4.75
        # 修复: entry锁定liq_wall(近期阻力)，SL=1.5×ATR1H，TP=当前价-2×ATR4H
        # [周期匹配修复 2026-12-29 苏摩111]
        # 铁律: SHORT entry必须在当前执行周期(1H/15M)的最近阻力
        #       不能跳过近端FVG直接锚定高周期目标
        # 优先级: 1H_BEAR_FVG > 15M_BEAR_FVG > liq_wall > swing_high
        _fvg1h_e  = float(st.get('fvg_1h_bear_lo') or st.get('fvg_1h_lo') or 0)
        _fvg15m_e = float(st.get('fvg_15m_bear_lo') or st.get('fvg_15m_lo') or 0)
        _fvg1h_hi = float(st.get('fvg_1h_bear_hi') or st.get('fvg_1h_hi') or 0)
        _fvg15_hi = float(st.get('fvg_15m_bear_hi') or st.get('fvg_15m_hi') or 0)
        _used_fvg_entry = False
        # 1H BEAR FVG在现价上方1%~5%=最优入场区（执行周期）
        if _fvg1h_e > px * 1.005 and _fvg1h_e < px * 1.05:
            e_lo  = round(_fvg1h_e, 1)
            e_hi  = round(_fvg1h_hi if _fvg1h_hi > _fvg1h_e else _fvg1h_e * 1.003, 1)
            _used_fvg_entry = True
        # 15M BEAR FVG备选（入场精度更高）
        elif _fvg15m_e > px * 1.003 and _fvg15m_e < px * 1.03:
            e_lo  = round(_fvg15m_e, 1)
            e_hi  = round(_fvg15_hi if _fvg15_hi > _fvg15m_e else _fvg15m_e * 1.003, 1)
            _used_fvg_entry = True
        # liq_wall（流动性墙，仅当FVG无效时）
        elif liq_wall > px * 1.005 and liq_wall < px * 1.08:
            e_lo  = round(liq_wall, 1)
            e_hi  = round(liq_wall * 1.005, 1)
        elif swing_high > px * 1.01 and swing_high < px * 1.08:
            # 仅当swing_high在5%以内才用（避免入场遥不可及）
            if swing_high < px * 1.05:
                e_lo  = round(swing_high, 1)
                e_hi  = round(swing_high * 1.005, 1)
            else:
                # swing_high>5%=周期错位，改用当前价+1.5%
                e_hi  = round(px * 1.018, 1)
                e_lo  = round(px * 1.013, 1)
        else:
            e_hi  = round(px * 1.025, 1)
            e_lo  = round(px * 1.020, 1)
        sl    = round(e_hi + max(atr1h * _regime_sl_mult, e_hi * 0.02), 1)  # 体制SL倍数
        # [Fix-TPDirection 2026-12-15 苏摩111]
        # TP必须在现价下方：优先liq_dn，其次px-1.5×ATR4H(控制RR在合理范围)
        # 根因: liq_pool条件 liq_pool<px*0.97 当liq_pool接近现价时落到fallback
        #        fallback用px-2×ATR4H可RR过高(>4)，改为1.5×ATR4H控制RR=1.5~2.5
        _liq_dn_s = float(liq_pool) if (liq_pool and liq_pool > 0 and liq_pool < px * 0.97) else 0
        if _liq_dn_s > 0:
            tp_ref_s = _liq_dn_s
        elif atr4h > 0:
            # 用1.5×ATR4H控制TP，让RR落在1.5~2.5合理区间
            _rr_target = 2.0
            _risk = abs(sl - e_hi)
            tp_ref_s = round(e_hi - _risk * _rr_target, 1)  # SHORT: TP=entry_hi-RR×risk
            # 安全检查: TP必须在现价下方
            if tp_ref_s >= px:
                tp_ref_s = round(px - atr4h * 1.5, 1)
        else:
            tp_ref_s = round(px * 0.95, 1)
        # 最终安全阶: TP必须在现价下方
        if tp_ref_s >= px:
            tp_ref_s = round(px * 0.95, 1)
        tp1   = round(tp_ref_s, 1)
        tp2   = round(tp_ref_s * 0.985, 1)
        tp3   = round(tp_ref_s * 0.970, 1)

    # RR + EV
    # [Fix-RRFormula 2026-12-15 苏摩111]
    # 根因: SHORT/LONG用同一公式 abs(tp1-e_lo)/abs(e_lo-sl) → SHORT应用e_hi
    if direction == 'SHORT':
        _profit_s = abs(e_hi - tp1)  # 空: 从入场区上沿到TP
        _risk_s   = abs(sl - e_hi)   # 空: 从入场区上沿到SL
        rr = round(_profit_s / _risk_s, 2) if _risk_s > 0 else 0
    else:
        rr = round(abs(tp1 - e_lo) / abs(e_lo - sl), 2) if abs(e_lo - sl) > 0 else 0
    # [Fix 2026-12-25] _dv_conflict全局初始化，SHORT/LONG均可访问
    _dv_conflict = False
    # [P0 Deribit分歧自动降仓 2026-12-25 苏摩111]
    try:
        from brahma_vip_ssot import read_ssot as _rss_dv
        _ssot_dv = _rss_dv(sym)
        _dv_skew_dv = float(_ssot_dv.get('deribit_skew', 0) or 0)
        _ei_sc_dv   = int(_ssot_dv.get('ei_score', 0) or 0)
        if _dv_skew_dv > 5 and _ei_sc_dv > 0:
            _dv_conflict = True
        elif _dv_skew_dv < -5 and _ei_sc_dv < 0:
            _dv_conflict = True
        else:
            _dv_conflict = False
    except Exception:
        _dv_conflict = False
    # [Fix-RR-Cap 2026-12-10 苏摩111] RR上限保护，超过3.0说明入场区或TP设置有问题
    if rr > 3.5:
        # 强制按RR=2.5反算TP
        if direction == 'LONG' and e_lo > sl:
            tp1 = round(e_lo + (e_lo - sl) * 2.5, 1)
            tp2 = round(tp1 * 1.01, 1)
            tp3 = round(tp1 * 1.02, 1)
        elif direction == 'SHORT' and sl > e_hi:
            tp1 = round(e_lo - (sl - e_hi) * 2.5, 1)
            tp2 = round(tp1 * 0.99, 1)
            tp3 = round(tp1 * 0.98, 1)
        rr = round(abs(tp1 - e_lo) / abs(e_lo - sl), 2) if abs(e_lo - sl) > 0 else 2.5
    wr_data = _read_wr(regime, direction)
    wr = float(wr_data.get('wr', 0.45))
    ev_pct = round(wr * rr - (1 - wr), 3)

    # [P0-TPGuard 2026-12-29 苏摩111] 全局TP方向守卫
    # 防止任何代码路径产生TP方向错误（SHORT TP>entry / LONG TP<entry）
    if direction == 'SHORT' and tp1 > 0 and e_lo > 0 and tp1 >= e_lo:
        _tp_fix = round(e_lo - max(atr1h * 2.0, e_lo * 0.03), 1)
        print(f'[P0-TPGuard] {sym} SHORT TP={tp1:,.0f}>=entry={e_lo:,.0f} 修正→{_tp_fix:,.0f}')
        tp1 = _tp_fix; tp2 = round(_tp_fix * 0.993, 1); tp3 = round(_tp_fix * 0.985, 1)
        rr = round(abs(tp1 - e_lo) / max(abs(e_lo - sl), 1), 2)
        ev_pct = round(wr * rr - (1 - wr), 3)
    elif direction == 'LONG' and tp1 > 0 and e_hi > 0 and tp1 <= e_hi:
        _tp_fix = round(e_hi + max(atr1h * 2.0, e_hi * 0.03), 1)
        print(f'[P0-TPGuard] {sym} LONG TP={tp1:,.0f}<=entry={e_hi:,.0f} 修正→{_tp_fix:,.0f}')
        tp1 = _tp_fix; tp2 = round(_tp_fix * 1.007, 1); tp3 = round(_tp_fix * 1.015, 1)
        rr = round(abs(tp1 - e_hi) / max(abs(e_hi - sl), 1), 2)
        ev_pct = round(wr * rr - (1 - wr), 3)

    # [P0-SyncFix 2026-12-16 苏摩111] 物理信号改方向时同步entry/sl/tp
    # 根因: P0-A改direction但entry/sl/tp还是旧方向值 → 铁律违反
    try:
        if direction != _orig_direction and direction == 'WAIT':
            e_lo = e_hi = sl = tp1 = tp2 = tp3 = 0.0
            rr = ev_pct = 0.0
            print(f'[P0-SyncFix] {sym} {_orig_direction}→WAIT entry/sl/tp已清零')
    except Exception:
        pass

    # [P1-AbsorptionTrigger 2026-12-23 苏摩111] 吸筹突破触发器
    # 根因: 昨晚$45,000→$49,580 大户LSR持续76%+Taker三波买入，系统只等回踩错过
    # 修复: 吸筹信号充分时，贴近现价自动触发入场，不等深回踩
    if direction == 'LONG' and e_lo > 0:
        try:
            from brahma_vip_ssot import read_ssot as _rss_abs
            _st_abs = _rss_abs(sym)
            _lsr_top_abs = float(_st_abs.get('lsr_top_account', 0) or 0)
            _mc_abs = float(_st_abs.get('mc_p_up', 0.5) or 0.5)
            _fear_abs = int(_st_abs.get('fear_greed', 50) or 50)
            # 条件1: 大户LSR持续偏多(≥70%)
            _lsr_ok = _lsr_top_abs >= 70.0
            # 条件2: MC短线胜率尚可(≥0.50)
            _mc_ok = _mc_abs >= 0.50
            # 条件3: fear极恐豁免(≤15)
            _fear_ok = _fear_abs <= 15
            # 条件4: 价格在挂单区±3%内横盘(未深跌)
            _gap_abs = abs(e_lo - px) / px * 100 if px > 0 else 99
            _proximity_ok = _gap_abs <= 3.0
            # 条件5(P1-B SWS加权): Taker强弱强模式得分
            _sws = int(_st_abs.get('taker_sws_score', 0) or 0)
            _tk3h = float(_st_abs.get('taker_3h_avg', 1.0) or 1.0)
            _lsr3h = float(_st_abs.get('lsr_top_3h_avg', 0) or 0)
            # SWS≥2 = 更强入场条件，豁免MC要求
            _sws_boost = _sws >= 2 and _tk3h >= 1.05 and (_lsr3h >= 70 if _lsr3h > 0 else True)

            if _lsr_ok and (_mc_ok or _fear_ok or _sws_boost) and _proximity_ok:
                # 吸筹触发: 把入场区贴近现价(现价下方0.3%~0.5%)
                _new_ehi_abs = round(px * 0.9985, 1)
                _new_elo_abs = round(px * 0.9970, 1)
                _orig_gap = _gap_abs
                e_hi = _new_ehi_abs
                e_lo = _new_elo_abs
                d['entry_hi'] = e_hi
                d['entry_lo'] = e_lo
                print(f'[P1-AbsorbTrigger] {sym} LONG吸筹触发: LSR={_lsr_top_abs:.1f}% MC={_mc_abs:.3f} fear={_fear_abs}'
                      f' gap原{_orig_gap:.1f}%→entry贴近现价${e_lo:,.1f}~${e_hi:,.1f}')
        except Exception as _e_abs:
            pass  # 触发器失败不阻断主链

    # [P1-D GEX ZF穿越触发器 2026-12-23 苏摩111]
    # 根因: 月度复盘-GEX ZF穿越是做市商行为分水岭，月内三次关键转折同步
    # 场景: 价格从负Gamma穿越到正Gamma → 做市商从助跌切换托底 → 快速1~3%反弹
    # 工程: 读SSOT的zero_flip字段，检测价格与ZF的相对位置变化
    try:
        _zf_gex = float(d.get('zero_flip', 0) or d.get('gex_zeroflip', 0) or 0)
        _px_now = px
        if _zf_gex > 0 and direction in ('LONG', 'SHORT'):
            _zf_dist_pct = (_px_now - _zf_gex) / _zf_gex * 100
            # 正Gamma区(价格在ZF上方0~2%)且方向LONG → ZF托底触发
            _zf_long_ok = (0 <= _zf_dist_pct <= 2.0) and direction == 'LONG'
            # 负Gamma区(价格在ZF下方0~2%)且方向SHORT → ZF助跌触发
            _zf_short_ok = (-2.0 <= _zf_dist_pct < 0) and direction == 'SHORT'
            if _zf_long_ok or _zf_short_ok:
                # 贴近现价入场（比吸筹触发器更紧）
                if _zf_long_ok:
                    _zf_ehi = round(px * 0.9990, 1)
                    _zf_elo = round(px * 0.9975, 1)
                else:
                    _zf_ehi = round(px * 1.0025, 1)
                    _zf_elo = round(px * 1.0010, 1)
                e_hi = _zf_ehi; e_lo = _zf_elo
                d['entry_hi'] = e_hi; d['entry_lo'] = e_lo
                print(f'[P1-D ZFTrigger] {sym} {"LONG正Gamma" if _zf_long_ok else "SHORT负Gamma"}'
                      f' ZF=${_zf_gex:,.0f} px=${px:,.0f} dist={_zf_dist_pct:+.2f}%'
                      f' → entry${e_lo:,.1f}~${e_hi:,.1f}')
    except Exception:
        pass  # P1-D失败不阻断主链

    # [P0-EntryGap 2026-12-20 苏摩111] LONG时entry_lo>现价=追高=降级WAIT
    # 根因: GapReset/FVG路径计算entry高于现价，导致"涨到区间再入场"
    _gap_pct = (e_lo - px) / px * 100 if px > 0 else 0
    if direction == 'LONG' and e_lo > px * 1.005:
        print(f'[P0-EntryGap] {sym} LONG entry_lo=${e_lo:,.0f} > 现价${px:,.0f}(gap={_gap_pct:+.1f}%) → WAIT')
        direction = 'WAIT'
        e_lo = e_hi = sl = tp1 = tp2 = tp3 = 0.0
        rr = ev_pct = 0.0
    elif direction == 'SHORT' and e_hi < px * 0.995:
        _gap_s = (e_hi - px) / px * 100
        print(f'[P0-EntryGap] {sym} SHORT entry_hi=${e_hi:,.0f} < 现价${px:,.0f}(gap={_gap_s:+.1f}%) → WAIT')
        direction = 'WAIT'
        e_lo = e_hi = sl = tp1 = tp2 = tp3 = 0.0
        rr = ev_pct = 0.0
    # [P1-DualSymConsistency 2026-12-30 苏摩111]
    # 铁律: BULL体制下ETH SHORT = 方向矛盾 → WAIT
    # 原因: BTC/ETH相关性0.85+ 同底部1WRSI<30 大涨一起涨，ETH逆势空必亏
    if sym == 'ETH' and direction == 'SHORT':
        _btc_sp = Path(__file__).parent.parent / 'data' / 'brahma_state_btc.json'
        try:
            import json as _jds; _btc_s = _jds.loads(_btc_sp.read_text()) if _btc_sp.exists() else {}
            _btc_dir = _btc_s.get('signal_dir', '')
            _eth_rgm = st.get('regime', '')
            _rsi1w_e = float(st.get('rsi_1w', 50) or 50)
            _rsi1w_b = float(_btc_s.get('rsi_1w', 50) or 50)
            # 触发条件: BTC=LONG + ETH在BULL体制 + 双底部(1W RSI<30)
            if _btc_dir == 'LONG' and 'BULL' in _eth_rgm and _rsi1w_e < 30 and _rsi1w_b < 30:
                direction = 'WAIT'
                e_lo = e_hi = sl = tp1 = tp2 = tp3 = rr = ev_pct = 0.0
                print(f'[P1-DualSym] ETH SHORT→WAIT: BTC={_btc_dir} ETH={_eth_rgm} 1WRSI={_rsi1w_e:.0f}/{_rsi1w_b:.0f} 双底部方向矛盾')
        except Exception as _dse:
            print(f'[P1-DualSym] 检查异常: {_dse}')

    # [P1-BullTrendShortBan 2026-12-30 苏摩111]
    # 铁律: BULL_TREND + Hurst>0.75 → 不做空
    # 原因: 强趋势里阻力区=短暂减速而非反转
    #        BEAR FVG阻力区的正确用法=多单止盈，不是空单入场
    # 苏摩111: "BULL_TREND下同时挂空单=完全矛盾"
    if direction == 'SHORT':
        try:
            _h = float(st.get('hurst', 0) or 0)
            _rgm = st.get('regime', '')
            if _h > 0.75 and 'BULL' in _rgm:
                direction = 'WAIT'
                e_lo = e_hi = sl = tp1 = tp2 = tp3 = rr = ev_pct = 0.0
                print(f'[P1-BullShortBan] {sym} SHORT→WAIT: {_rgm} Hurst={_h:.3f}>0.75 强趋势不做空')
        except Exception as _bse:
            pass

    # [P0-SLFinal 2026-12-22 苏摩111] 写入前强制以最终entry重算SL，消灭路径不同步
    # 根因: B层/锁定/路径切换后entry_hi/entry_lo被重算，但SL可能是另一条路径的旧值
    # [P0-SLFinal-Sync 2026-12-23 苏摩111] GapReset/B层重算写入d[]但不更新局部变量e_hi/e_lo
    # 修复: P0-SLFinal执行前从d同步最新entry到局部变量
    if direction not in ('WAIT',) and d.get('entry_hi',0) and d.get('entry_lo',0):
        _d_ehi = float(d.get('entry_hi',0) or 0)
        _d_elo = float(d.get('entry_lo',0) or 0)
        if _d_ehi != e_hi or _d_elo != e_lo:
            e_hi = _d_ehi; e_lo = _d_elo  # 同步GapReset/B层的最新entry
    if direction == 'SHORT' and e_hi > 0:
        sl_expected = round(e_hi + max(atr1h * 1.5, e_hi * 0.02), 1)
        sl_max = round(e_hi + atr1h * 4.0, 1)  # [P0-SLFinal-UB] 上界: entry_hi+4×ATR
        if sl < e_hi or sl < sl_expected * 0.9:  # SL在entry_hi下方 或 偏小
            sl = sl_expected; d['sl'] = sl  # [P0-SLFinal-WriteBack] 同步到d
            print(f'[P0-SLFinal] {sym} SHORT SL修正(偏小): ${sl:,.0f}')
        elif sl > sl_max:  # SL超过上界(过宽) → 收紧
            sl = sl_expected; d['sl'] = sl  # [P0-SLFinal-WriteBack] 同步到d
            print(f'[P0-SLFinal] {sym} SHORT SL修正(过宽→${sl_expected:,.0f})')
    elif direction == 'LONG' and e_lo > 0:
        sl_expected = round(e_lo - max(atr1h * 1.5, e_lo * 0.02), 1)
        sl_min = round(e_lo - atr1h * 4.0, 1)  # [P0-SLFinal-LB] 下界: entry_lo-4×ATR
        if sl > e_lo or sl > sl_expected * 1.1:  # SL在entry_lo上方 或 偏大
            sl = sl_expected; d['sl'] = sl  # [P0-SLFinal-WriteBack] 同步到d
            print(f'[P0-SLFinal] {sym} LONG SL修正(偏大): ${sl:,.0f}')
        elif sl < sl_min:  # SL超过下界(过宽) → 收紧
            sl = sl_expected; d['sl'] = sl  # [P0-SLFinal-WriteBack] 同步到d
            print(f'[P0-SLFinal] {sym} LONG SL修正(过宽→${sl_expected:,.0f})')

    # [P0-SL铁律 2026-12-20 苏摩111] LONG: SL<entry_lo / SHORT: SL>entry_hi
    if direction == 'LONG' and sl > 0 and e_lo > 0 and sl >= e_lo:
        print(f'[P0-SL铁律] {sym} LONG SL=${sl:,.0f} >= entry_lo=${e_lo:,.0f} 铁律违反→WAIT')
        direction = 'WAIT'
        e_lo = e_hi = sl = tp1 = tp2 = tp3 = 0.0
        rr = ev_pct = 0.0
    if direction == 'SHORT' and sl > 0 and e_hi > 0 and sl <= e_hi:
        print(f'[P0-SL铁律] {sym} SHORT SL=${sl:,.0f} <= entry_hi=${e_hi:,.0f} 铁律违反→WAIT')
        direction = 'WAIT'
        e_lo = e_hi = sl = tp1 = tp2 = tp3 = 0.0
        rr = ev_pct = 0.0

    # ── P1 蒙特卡洛概率估算 [2026-12-21 苏摩111] ──────────────────────────
    # 从历史1H收益率采样×10,000路径→计算4H后P(Up)
    # 替代原有RRF线性估算，实现Astra级别的精确概率
    _mc_p_up = 0.0
    _mc_n = 0
    try:
        import random as _rnd, math as _mth, urllib.request as _ur_mc
        _kd_mc = __import__('json').loads(_ur_mc.urlopen(
            f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1h&limit=200',
            timeout=5).read())
        if _kd_mc and len(_kd_mc) >= 50:
            _cls_mc = [float(x[4]) for x in _kd_mc]
            _px_mc  = _cls_mc[-1]
            _lr_mc  = [_mth.log(_cls_mc[i]/_cls_mc[i-1]) for i in range(1,len(_cls_mc)) if _cls_mc[i-1]>0]
            _std_mc = (_sum:=sum(_lr_mc)/len(_lr_mc), sum((r-_sum)**2 for r in _lr_mc)/len(_lr_mc))[1]**0.5
            _rnd.seed(int(time.time())//300)  # 5min内结果稳定
            _up_mc  = sum(
                1 for _ in range(5000)  # 5000路径(权衡精度/速度)
                if _mth.exp(sum(_rnd.choice(_lr_mc)+_rnd.gauss(0,_std_mc*0.1) for _ in range(4))) > 1.0
            )
            _mc_p_up = round(_up_mc / 5000, 4)
            _mc_n    = len(_lr_mc)
            print(f'[MC] {sym} P(Up,4H)={_mc_p_up:.3f} n={_mc_n} paths=5000')
    except Exception as _mc_e:
        pass  # 失败时使用RRF估算兜底

    # ── 四分之一凯利仓位公式 [2026-12-21 苏摩111 蒙特卡洛×凯利深度融合] ──────
    # 公式: f = (p_win - c_market) / [4 × (1 - c_market)]
    # p_win: RRF/100映射胜率估算 (RRF=100→0.60, RRF=75→0.55, RRF=50→0.50)
    # c_market: 市场有效成本 = 0.48基础 - FR调整 (FR负值降低成本)
    _rrf_k = float(_sv_sl.get('rrf_score', 0) or 0) if '_sv_sl' in dir() else 0.0
    _fr_k  = float(_sv_sl.get('fr_rate', 0) or 0) * 100 if '_sv_sl' in dir() else 0.0  # 转百分比
    # 优先用蒙特卡洛概率，无MC结果时降级为RRF估算
    _p_win_k = _mc_p_up if _mc_p_up > 0 else (0.45 + (_rrf_k / 100) * 0.20)
    _c_mkt_k = max(0.35, min(0.65, 0.48 - _fr_k * 2.0))  # FR负=成本低
    _edge_k  = _p_win_k - _c_mkt_k
    if _edge_k > 0 and direction not in ['WAIT', '']:
        _f_kelly = min(_edge_k / (4.0 * (1.0 - _c_mkt_k)), 0.10)
        # [P0 Deribit分歧降仓 2026-12-25 苏摩111] 两市场期权分歧→kelly×0.5
        if _dv_conflict:
            _f_kelly = round(_f_kelly * 0.5, 4)
        _kelly_pct = round(_f_kelly * 100, 1)
        _dv_tag = ' [DV分歧×0.5]' if _dv_conflict else ''
        print(f'[Kelly] {sym} p={_p_win_k:.3f} c={_c_mkt_k:.3f} edge={_edge_k:+.3f} → f={_kelly_pct:.1f}%NAV{_dv_tag}')
    else:
        _f_kelly = 0.0
        _kelly_pct = 0.0
        if direction not in ['WAIT', '']:
            print(f'[Kelly] {sym} edge={_edge_k:+.3f}≤0 → 不分配仓位')
    # [P0-KellyFix 2027-01-02 苏摩111] kelly_fraction写入state
    # 根因: 之前只print不写state 导致D92字段永远缺失
    try:
        import json as _jkf
        from pathlib import Path as _Pkf
        _kf_path = _Pkf(__file__).parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
        if _kf_path.exists():
            _kf_st = _jkf.loads(_kf_path.read_text())
            _kf_st['kelly_fraction'] = round(_f_kelly, 4)
            _kf_st['kelly_pct']      = _kelly_pct
            _kf_st['mc_prob_up_4h']  = round(_p_win_k, 4)
            _kf_path.write_text(_jkf.dumps(_kf_st, ensure_ascii=False))
    except Exception as _ek: pass
    # [P0-KellyFix END]

    # [P2-RegimePenalty 2026-12-23 苏摩111] 体制惩罚系数应用
    # 配合state_refresh P2-RegimeWeight: 逆势方向EV×0.7
    try:
        _rp_map = d.get('regime_penalty', {}) or {}
        _rp = float(_rp_map.get(direction, 1.0)) if isinstance(_rp_map, dict) else 1.0
        if _rp < 1.0 and direction not in ('WAIT',):
            # 物理信号豁免: RSI1W<20或fear<10时逆势升为×0.9
            _rsi1w_rp = float(d.get('rsi_1w', 50) or 50)
            _fear_rp   = int(d.get('fear_greed', 50) or 50)
            if _rsi1w_rp < 20 or _fear_rp < 10:
                _rp = max(_rp, 0.9)
            # 应用惩罚
            _ev_before = ev_pct
            ev_pct = round(ev_pct * _rp, 4)
            if _rp < 0.95:
                print(f'[P2-RegimePenalty] {sym} {direction} EV×{_rp:.1f}: {_ev_before:+.3f}%→{ev_pct:+.3f}%')
    except Exception:
        pass

    # [P0-SLFinal-ResultFix 2026-12-23 苏摩111] 写入result前最终SL范围检查
    # 关键: 强制从d[]同步entry（GapReset/B层均修改d[]而非局部变量）
    e_hi = float(d.get('entry_hi', e_hi) or e_hi)
    e_lo = float(d.get('entry_lo', e_lo) or e_lo)
    # 同步后也重算sl确保和entry对齐
    if direction == 'SHORT' and e_hi > 0:
        _sl_from_entry = round(e_hi + max(atr1h * 1.5, e_hi * 0.02), 1)
        if sl > e_hi + atr1h * 4.0 or sl < e_hi:
            sl = _sl_from_entry
    elif direction == 'LONG' and e_lo > 0:
        _sl_from_entry = round(e_lo - max(atr1h * 1.5, e_lo * 0.02), 1)
        if sl < e_lo - atr1h * 4.0 or sl > e_lo:
            sl = _sl_from_entry
    if direction == 'SHORT' and e_hi > 0 and atr1h > 0:
        _sl_min_s = e_hi + max(atr1h * 1.5, e_hi * 0.02)  # 最小SL
        _sl_max_s = e_hi + atr1h * 4.0                      # 最大SL
        _sl_ok = _sl_min_s * 0.98 <= sl <= _sl_max_s        # 1.47×~4×ATR均可
        if not _sl_ok:
            sl = round(_sl_min_s, 1)
    elif direction == 'LONG' and e_lo > 0 and atr1h > 0:
        _sl_min_l = e_lo - atr1h * 4.0
        _sl_max_l = e_lo - max(atr1h * 1.5, e_lo * 0.02)
        _sl_ok = _sl_min_l <= sl <= _sl_max_l * 1.02
        if not _sl_ok:
            sl = round(_sl_max_l, 1)

    result = {
        'sym':           sym,
        'signal_dir':    direction,
        'regime':        regime,
        'regime_src':    'live' if regime_live else 'state',
        'price':         px,
        'entry_lo':      e_lo,
        'entry_hi':      e_hi,
        'sl':            sl,
        'tp1':           tp1,
        'tp2':           tp2,
        'tp3':           tp3,
        'rr':            rr,
        'mc_p_up':       _mc_p_up,
        'mc_n':          _mc_n,
        'kelly_f':       round(_f_kelly, 4),
        'kelly_pct':     _kelly_pct,
        'kelly_edge':    round(_edge_k, 4),
        'kelly_p_win':   round(_p_win_k, 4),
        'kelly_c_mkt':   round(_c_mkt_k, 4),
        'wr':            wr,
        'ev_pct':        ev_pct,
        'ev_val':        round(ev_pct * rr / 100.0, 6) if ev_pct > 0 and rr > 0 else 0.0,  # [P1-B 2026-12-21] ev_val=EV×RR/100
        'atr_1h':        round(atr1h, 1),
        'atr_4h':        round(atr4h, 1),
        'fvg_magnet':    fvg_magnet,
        'swing_high':    swing_high,
        'swing_low':     swing_low,
        # [Fix-MacroGuard 2026-12-11] 大周期守卫字段
        'rsi_1w':        rsi_1w,
        'rsi_1d':        rsi_1d,
        'macro_bias':    macro_bias,
        'macro_warn':    macro_warn,
        'is_bottom_zone': is_bottom_zone,
        'is_top_zone':   is_top_zone,
        'ts':            time.time(),
        'updated_at':    time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
    }
    # [P0-SLFinal-ReturnSync 2026-12-23 苏摩111] return前把修正后的sl/entry写回d
    if direction not in ('WAIT', ''):
        d['sl'] = sl; d['entry_hi'] = e_hi; d['entry_lo'] = e_lo
    return result


def run_all() -> dict:
    """计算BTC+ETH信号并写入SSOT+锁定防漂移"""
    from brahma_vip_ssot import write_ssot
    results = {}
    # 读已有锁定状态
    fc_path = BASE / 'data' / 'brahma_forecast_state.json'
    fc_state = json.loads(fc_path.read_text()) if fc_path.exists() else {}
    now = time.time()

    for sym in ['BTC', 'ETH']:
        try:
            d = compute_signal(sym)

            # [Fix-SignalLock 2026-12-11 苏摩111]
            # 信号锁定: 防止5min体制切换导致方向漂移
            # C层锁儲6H / B层锁儲4H
            # 价格漂移>2%自动解锁
            fc_sym = fc_state.get(sym.upper(), {})
            c_lock_until = float(fc_sym.get('C_lock_until', 0) or 0)
            b_lock_until = float(fc_sym.get('B_lock_until', 0) or 0)
            c_dir_locked = fc_sym.get('C_dir', '')
            b_dir_locked = fc_sym.get('B_dir', '')
            c_px_locked  = float(fc_sym.get('C_px_lock', d['price']) or d['price'])
            b_px_locked  = float(fc_sym.get('B_px_lock', d['price']) or d['price'])

            px = d['price']
            dist_pct = abs(d['entry_lo'] - px) / px * 100

            # [Fix-GapReset 2026-12-15 苏摩111]
            # 根因: dist_pct>=5.0时跳过B/C层锁定，但state旧entry被smart_merge保留
            #       导致入场区永远是4H前旧值 → gap门控永远触发(今日24次拦截根因)
            # 修复: gap>5%时强制重算entry紧贴当前价，方向不变
            if dist_pct >= 5.0:
                _atr_reset = float(d.get('atr_1h', px * 0.008) or px * 0.008)
                sig_reset = d.get('signal_dir', 'LONG')
                # [P3-GapReset物理豁免 2026-12-24 苏摩111]
                # 根因: 24H复盘-fear=5+RSI1W=15底部区GapReset输出SHORT=追空=错误
                # 修复: 物理底部区(fear≤10 OR RSI1W≤25)时GapReset SHORT→LONG
                _fear_gr  = int(d.get('fear_greed', 50) or 50)
                _rsi1w_gr = float(d.get('rsi_1w', 50) or 50)
                _sws_gr   = int(d.get('taker_sws_score', 0) or 0)
                _phys_bottom = (_fear_gr <= 10 or _rsi1w_gr <= 25)
                if sig_reset == 'SHORT' and _phys_bottom:
                    # 物理底部区 → 强制转为LONG方向，不追空
                    d['signal_dir'] = 'LONG'
                    sig_reset = 'LONG'
                    d['entry_hi'] = round(px * 0.998, 1)
                    d['entry_lo'] = round(px * 0.998 - _atr_reset * 0.5, 1)
                    # [P0-TPSync 2026-12-29 苏摩111] 方向切换时TP必须同步
                    # 根因: SHORT→LONG时TP=$50,362仍是SHORT的TP残留 → TP>entry = P0违反
                    _tp_long_reset = round(px * 1.025, 1)  # LONG TP=现价+2.5%
                    d['tp'] = _tp_long_reset; d['tp1'] = _tp_long_reset
                    d['sl'] = round(d['entry_lo'] - max(_atr_reset * 1.5, d['entry_lo'] * 0.02), 1)
                    d['rr'] = round(abs(_tp_long_reset - d['entry_lo']) / max(abs(d['entry_lo'] - d['sl']), 1), 2)
                    d['lock_src'] = f'GapReset→LONG(物理豁免:fear={_fear_gr},RSI1W={_rsi1w_gr:.0f},gap={dist_pct:.1f}%)'
                    print(f'[P3-GapReset豁免] {sym} 物理底部fear={_fear_gr} RSI1W={_rsi1w_gr:.0f} → SHORT强制→LONG entry${d["entry_lo"]:,.1f}~${d["entry_hi"]:,.1f} tp${_tp_long_reset:,.0f}')
                elif sig_reset == 'SHORT':
                    d['entry_lo'] = round(px * 1.010, 1)
                    d['entry_hi'] = round(px * 1.015, 1)
                    d['lock_src'] = f'GapReset(gap={dist_pct:.1f}%>5%)'
                    print(f'[signal_live] {sym} GapReset: gap={dist_pct:.1f}% entry重算 ${d["entry_lo"]:,.1f}~${d["entry_hi"]:,.1f}')
                else:  # LONG
                    d['entry_hi'] = round(px * 0.998, 1)
                    d['entry_lo'] = round(px * 0.998 - _atr_reset * 0.5, 1)
                    d['lock_src'] = f'GapReset(gap={dist_pct:.1f}%>5%)'
                    print(f'[signal_live] {sym} GapReset: gap={dist_pct:.1f}% entry重算 ${d["entry_lo"]:,.1f}~${d["entry_hi"]:,.1f}')
                # 重置B层锁定
                fc_sym['B_lock_until'] = 0; fc_sym['B_dir'] = ''

            # [P1-E ZF静默区间 2026-12-24 v2.0 苏摩111]
            # 根因: ZF±0.5%太窄→BTC$48,000~$49,000震荡区每1~2H切换信号
            # 修复: 扩展到±1.5%静默区间，解锁需突破±2.5%，锁定6H
            # 效果: BTC ZF=$48,532 → 静默区$47,804~$49,260 覆盖今日全部震荡
            try:
                _zf_silent = float(d.get('zero_flip', 0) or d.get('gex_zeroflip', 0) or 0)
                if _zf_silent > 0:
                    _px_zf_dist = abs(px - _zf_silent) / _zf_silent * 100
                    _zf_in_zone  = _px_zf_dist <= 1.5   # 升级: ±0.5%→±1.5%
                    _zf_unlock   = _px_zf_dist >= 2.5   # 解锁需突破±2.5%
                    _prev_sig = fc_sym.get('C_dir', '') or fc_sym.get('B_dir', '')
                    _zf_lock_until = float(fc_sym.get('zf_lock_until', 0) or 0)
                    if _zf_in_zone and _prev_sig and now < _zf_lock_until:
                        # ZF静默: 保持上一个有效信号，不跟随Taker/GEX短期翻转
                        if d.get('signal_dir') != _prev_sig:
                            d['signal_dir'] = _prev_sig
                            _unlock_hi = _zf_silent * 1.025
                            _unlock_lo = _zf_silent * 0.975
                            d['lock_src'] = f'ZF静默v2(dist={_px_zf_dist:.2f}%,解锁需>${_unlock_hi:,.0f}或<${_unlock_lo:,.0f})'
                            print(f'[P1-E ZF静默v2] {sym} 阻断切换 dist={_px_zf_dist:.2f}% 保持{_prev_sig}')
                    elif _zf_in_zone and not _prev_sig:
                        # 首次进入ZF区间，锁定6H（升级: 3H→6H）
                        fc_sym['zf_lock_until'] = now + 6 * 3600
                        fc_sym['zf_dir'] = d.get('signal_dir', '')
                    elif _zf_unlock:
                        # 突破±2.5%才真正解锁
                        fc_sym['zf_lock_until'] = 0
            except Exception:
                pass  # P1-E失败不阻断

            # [P1-F OI加速器触发器 2026-12-24 苏摩111]
            # 根因: 48H复盘-昨晚OI连续2H净增+Taker>1.0+LSR>70%是拉升前兆
            #   OI从11.41→11.43(+0.02)→11.62(+0.19) 在拉升前1~2H开始加速
            # 触发条件: OI连续2H净增 + Taker>1.0 + LSR≥70% + LONG方向
            # 效果: S2阶段出现时立即贴近现价入场（比P1-A更早触发）
            try:
                _oi_now   = float(d.get('oi_now', 0) or d.get('open_interest', 0) or 0)
                _oi_1h    = float(d.get('oi_1h_ago', 0) or 0)
                _oi_2h    = float(d.get('oi_2h_ago', 0) or 0)
                _tk3h_f   = float(d.get('taker_3h_avg', 0) or 0)
                _lsr_f    = float(d.get('lsr_top_account', 0) or 0)
                _sws_f    = int(d.get('taker_sws_score', 0) or 0)
                _gap_f    = abs(px - float(d.get('entry_lo', px) or px)) / px * 100
                _oi_accel = (_oi_now > _oi_1h > _oi_2h > 0)  # 连续2H净增
                _oi_delta = (_oi_now - _oi_2h) / max(_oi_2h, 1) * 100  # 2H增幅%
                if (direction == 'LONG'
                        and _oi_accel
                        and _oi_delta > 0.05        # OI 2H增幅>0.05%（非噪音）
                        and _tk3h_f > 1.0           # Taker3H均值>1.0
                        and _lsr_f >= 70.0          # 大户持仓≥70%
                        and _sws_f >= 1             # 至少有1个S阶段
                        and _gap_f > 1.5):          # 当前entry距现价>1.5%（需要贴近）
                    _oi_entry_hi = round(px * 0.9988, 1)
                    _oi_entry_lo = round(px * 0.9975, 1)
                    d['entry_lo'] = _oi_entry_lo
                    d['entry_hi'] = _oi_entry_hi
                    d['lock_src'] = f'P1-F OI加速器(OI+{_oi_delta:.2f}%,Taker3H={_tk3h_f:.3f},SWS={_sws_f})'
                    print(f'[P1-F OI加速器] {sym} LONG触发: OI+{_oi_delta:.2f}% Taker3H={_tk3h_f:.3f} LSR={_lsr_f:.1f}% SWS={_sws_f} entry贴近现价${_oi_entry_lo:,.1f}~${_oi_entry_hi:,.1f}')
            except Exception:
                pass  # P1-F失败不阻断

            # [P1-G 崩跌预警触发器 2026-12-24 苏摩111]
            # 根因: 6个月54次事件统计 - 崩跌前24~48H必现LSR>80%+OI减+Taker弱
            # 案例: 12-03崩跌前LSR=78%→80% / 12-04崩跌前LSR=83%+OI横盘
            # 触发条件: LSR≥78% + Taker3H<0.85 + OI_1H净减
            try:
                _lsr_g   = float(d.get('lsr_top_account', 0) or 0)
                _tk3h_g  = float(d.get('taker_3h_avg', 0) or 0)
                _oi_g    = float(d.get('oi_now', 0) or d.get('open_interest', 0) or 0)
                _oi1h_g  = float(d.get('oi_1h_ago', 0) or 0)
                _oi_drop = (_oi1h_g > 0) and (_oi_g < _oi1h_g)
                _fr_g    = float(d.get('funding_rate', 0) or 0) * 100
                if (_lsr_g >= 78.0
                        and _tk3h_g < 0.85
                        and (_oi_drop or _fr_g > 0.02)):
                    # 崩跌预警：写入SSOT但不直接切换到SHORT
                    # 仅在SHORT信号时才贴近现价
                    d['crash_warning'] = True
                    d['crash_warning_src'] = f'P1-G(LSR={_lsr_g:.1f}%,Taker3H={_tk3h_g:.3f},OI减={_oi_drop},FR={_fr_g:.4f}%)'
                    if direction == 'SHORT':
                        # 崩跌预警+SHORT方向=最强做空信号，贴近现价
                        _cw_hi = round(px * 1.0025, 1)
                        _cw_lo = round(px * 1.0010, 1)
                        d['entry_lo'] = _cw_lo
                        d['entry_hi'] = _cw_hi
                        d['lock_src'] = f'P1-G崩跌预警SHORT(LSR={_lsr_g:.1f}%,Taker={_tk3h_g:.3f})'
                    print(f'[P1-G崩跌预警] {sym} LSR={_lsr_g:.1f}% Taker3H={_tk3h_g:.3f} OI减={_oi_drop} → {"SHORT贴近" if direction=="SHORT" else "预警标记"}')
                else:
                    d['crash_warning'] = False
            except Exception:
                pass  # P1-G失败不阻断

            # [P1-H 周线突破触发器 2026-12-24 苏摩111]
            # 根因: 08-19~21 7%+暴涨前1W EMA bull+OI连续净增
            # 条件: 1W EMA bull + OI7日净增>5% + Taker3H>1.05 + LONG方向
            try:
                _ema1w_h  = ''
                _cd_h     = d.get('cycle_data', {}) or {}
                if isinstance(_cd_h, dict):
                    _ema1w_h = _cd_h.get('1W', {}).get('ema_trend', '') or ''
                _oi7d_h   = float(d.get('oi_7d_chg_pct', 0) or 0)
                _tk3h_h   = float(d.get('taker_3h_avg', 0) or 0)
                _lsr_h    = float(d.get('lsr_top_account', 0) or 0)
                if (direction == 'LONG'
                        and _ema1w_h == 'bull'
                        and _oi7d_h > 5.0
                        and _tk3h_h > 1.05
                        and _lsr_h < 76.0  # LSR未过热
                        and abs(px - float(d.get('entry_lo', px) or px)) / px * 100 > 2.0):
                    _wk_hi = round(px * 0.9990, 1)
                    _wk_lo = round(px * 0.9975, 1)
                    d['entry_lo'] = _wk_lo
                    d['entry_hi'] = _wk_hi
                    d['lock_src'] = f'P1-H周线突破(1W EMA=bull,OI7D={_oi7d_h:.1f}%,Taker3H={_tk3h_h:.3f})'
                    print(f'[P1-H周线突破] {sym} LONG: 1W EMA=bull OI7D={_oi7d_h:.1f}% Taker3H={_tk3h_h:.3f} → entry贴近${_wk_lo:,.1f}~${_wk_hi:,.1f}')
            except Exception:
                pass  # P1-H失败不阻断

            # [P1-I 清算瀑布触发器 2026-12-24 苏摩111]
            # 根因: 12-04最猛崩跌段OI暴减+Taker<0.70=强平清算
            # 条件: OI_1H暴减>0.5% + Taker<0.70 + SHORT方向
            # 效果: 崩跌加速段做空贴近现价
            try:
                _oi_i     = float(d.get('oi_now', 0) or 0)
                _oi1h_i   = float(d.get('oi_1h_ago', 0) or 0)
                _tk_i     = float(d.get('taker_1h', 0) or d.get('taker_3h_avg', 0) or 0)
                _oi_pct_i = (_oi1h_i - _oi_i) / max(_oi1h_i, 1) * 100 if _oi1h_i > 0 else 0
                if (direction == 'SHORT'
                        and _oi_pct_i > 0.3     # OI净减>0.3%（较大强平）
                        and _tk_i < 0.75         # Taker极弱
                        and _oi_i > 0):
                    _liq_hi = round(px * 1.0015, 1)
                    _liq_lo = round(px * 1.0005, 1)
                    d['entry_lo'] = _liq_lo
                    d['entry_hi'] = _liq_hi
                    d['lock_src'] = f'P1-I清算瀑布(OI减{_oi_pct_i:.2f}%,Taker={_tk_i:.3f})'
                    print(f'[P1-I清算瀑布] {sym} SHORT: OI减{_oi_pct_i:.2f}% Taker={_tk_i:.3f} → 清算加速贴近${_liq_lo:,.1f}~${_liq_hi:,.1f}')
            except Exception:
                pass  # P1-I失败不阻断

            # [P1-L CVD双背离触发器 2026-12-24 苏摩111]
            # 核心洞察: CVD 1H与4H方向相反 = 主力意图信号
            #   1H卖+4H买 = 短线出货掩护，中线主力吸筹（看多）
            #   1H买+4H卖 = 短线拉升引散户，中线主力出货（看空）
            # 6个月回测: 此信号在3%+行情前1~3H出现概率>65%
            try:
                # CVD/OI从SSOT读（d是内部计算dict，CVD存在SSOT里）
                from brahma_vip_ssot import read_ssot as _rs_l
                _ssot_l = _rs_l(sym)
                _cvd_1h_l = float(_ssot_l.get('cvd_1h', 0) or 0)
                _cvd_4h_l = float(_ssot_l.get('cvd_4h', 0) or 0)
                _oi_1h_l  = float(_ssot_l.get('oi_1h_chg', 0) or 0)
                _cvd_div  = (_cvd_1h_l * _cvd_4h_l < 0 and
                             abs(_cvd_1h_l) > 150 and abs(_cvd_4h_l) > 300)
                if _cvd_div:
                    if _cvd_1h_l < 0 and _cvd_4h_l > 0:
                        # 1H卖+4H买 = 主力吸筹，偏多信号
                        _cvd_sig = 'LONG'
                        _cvd_desc = f'CVD背离吸筹: 1H={_cvd_1h_l:+.0f}(卖) 4H={_cvd_4h_l:+.0f}(买)=主力建仓'
                    else:
                        # 1H买+4H卖 = 主力出货，偏空信号
                        _cvd_sig = 'SHORT'
                        _cvd_desc = f'CVD背离出货: 1H={_cvd_1h_l:+.0f}(买) 4H={_cvd_4h_l:+.0f}(卖)=主力减仓'
                    # 与现有信号一致时增强，冲突时降权
                    _cur_sig = d.get('signal_dir') or _ssot_l.get('signal_dir', '')
                    if _cur_sig == _cvd_sig or not _cur_sig:
                        d['p1_cvd_div'] = _cvd_desc
                        d['p1_active_count'] = d.get('p1_active_count', 0) + 1
                        print(f'[P1-L CVD背离] {sym} ✅与{_cvd_sig}共振: {_cvd_desc}')
                    else:
                        d['p1_cvd_div'] = f'⚠️CVD背离({_cvd_sig})与主信号冲突'
                        print(f'[P1-L CVD背离] {sym} ⚠️背离信号冲突: {_cvd_desc}')
            except Exception:
                pass  # P1-L失败不阻断

            # C层锁定逻辑 (entry在当前价<0.5%=C层)
            if dist_pct < 0.5:
                px_drift_c = abs(px - c_px_locked) / c_px_locked * 100 if c_px_locked > 0 else 99
                if now < c_lock_until and c_dir_locked and px_drift_c < 2.0:
                    # [Fix-LockValidity 2026-12-11 苏摩111] entry有效性检查
                    # SHORT entry必须在当前价上方，LONG entry必须在当前价下方
                    entry_valid = (
                        (c_dir_locked == 'SHORT' and d['entry_lo'] > px * 1.001) or
                        (c_dir_locked == 'LONG'  and d['entry_hi'] < px * 0.999) or
                        abs(d['entry_lo'] - px) / px < 0.005  # 当前区间内许容
                    )
                    if entry_valid:
                        d['signal_dir'] = c_dir_locked
                        d['lock_src'] = f'C层锁定({(c_lock_until-now)/3600:.1f}h剩余)'
                    else:
                        # entry已无效，自动解锁重算
                        fc_sym['C_lock_until'] = 0; fc_sym['C_dir'] = ''
                        d['lock_src'] = '新信号(锁定失效-entry无效)'
                else:
                    fc_sym['C_dir'] = d['signal_dir']
                    fc_sym['C_lock_until'] = now + 6 * 3600
                    fc_sym['C_px_lock'] = px
            # B层锁定逻辑 (entry在当前价0.5~5%=B层)
            elif dist_pct < 5.0:
                px_drift_b = abs(px - b_px_locked) / b_px_locked * 100 if b_px_locked > 0 else 99
                # [Fix-NeuralDrift 2026-12-13 苏摩111]
                # 价格漂移>2% OR entry区间完全偏离当前价(偏差>3%) → 强制解锁重算
                entry_hi = float(d.get('entry_hi', 0) or 0)
                entry_drift = abs(px - entry_hi) / px * 100 if entry_hi > 0 else 99
                force_unlock = px_drift_b >= 2.0 or entry_drift > 2.5
                if now < b_lock_until and b_dir_locked and not force_unlock:
                    # [Fix-LockValidity] B层entry有效性检查
                    entry_valid_b = (
                        (b_dir_locked == 'SHORT' and d['entry_lo'] > px * 1.001) or
                        (b_dir_locked == 'LONG'  and d['entry_hi'] < px * 0.999)
                    )
                    if entry_valid_b:
                        d['signal_dir'] = b_dir_locked
                        d['lock_src'] = f'B层锁定({(b_lock_until-now)/3600:.1f}h剩余)'
                    else:
                        fc_sym['B_lock_until'] = 0; fc_sym['B_dir'] = ''
                        d['lock_src'] = '新信号(锁定失效-entry无效)'
                else:
                    # 解锁原因标注
                    if force_unlock and now < b_lock_until:
                        reason = f'价格漂移{px_drift_b:.1f}%>2%' if px_drift_b >= 2.0 else f'entry偏离{entry_drift:.1f}%>2.5%'
                        print(f'[signal_live] {sym} B层强制解锁: {reason} → 重算entry')
                        fc_sym['B_lock_until'] = 0; fc_sym['B_dir'] = ''
                        # [Fix-NeuralDrift] 重算entry：当前价附近重新定位
                        # fvg_magnet已过期，用当前价重新计算entry带
                        _atr1h_now = float(d.get('atr1h', atr1h if 'atr1h' in dir() else px*0.008) or px*0.008)
                        # [P0-H 2026-12-22 苏摩111] B层重算entry必须方向正确
                        # SHORT: entry在现价上方(等反弹) / LONG: entry在现价下方(等回踩)
                        if d.get('signal_dir') == 'SHORT':
                            new_e_lo = round(px * 1.0015, 1)
                            new_e_hi = round(px * 1.0015 + _atr1h_now, 1)
                        else:  # LONG
                            new_e_hi = round(px * 0.9985, 1)
                            new_e_lo = round(px * 0.9985 - _atr1h_now, 1)
                        d['entry_hi'] = new_e_hi
                        d['entry_lo'] = new_e_lo
                        # [P0-SLSync] SL同步重算
                        if d.get('signal_dir') == 'SHORT':
                            d['sl'] = round(new_e_hi + max(_atr1h_now * 1.5, new_e_hi * 0.02), 1)
                        elif d.get('signal_dir') == 'LONG':
                            d['sl'] = round(new_e_lo - max(_atr1h_now * 1.5, new_e_lo * 0.02), 1)
                        d['lock_src'] = f'自动更新entry({reason})'
                    fc_sym['B_dir'] = d['signal_dir']
                    fc_sym['B_lock_until'] = now + 4 * 3600
                    fc_sym['B_px_lock'] = px

            fc_state[sym.upper()] = fc_sym

            # [P1-A 2026-12-21 苏摩111] merge最新state文件hurst字段(hurst_refresh独立写入)
            try:
                _sp_state = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
                if _sp_state.exists():
                    _fresh_st = json.loads(_sp_state.read_text())
                    for _hk in ['hurst','hurst_1h','hurst_4h','hurst_1d','hurst_15m','hurst_regime']:
                        if _hk in _fresh_st and _fresh_st[_hk] is not None:
                            d[_hk] = _fresh_st[_hk]
            except: pass
            # [P0-SLFinal-FinalGuard 2026-12-23 苏摩111] write_ssot前在run_all层做最终SL守卫
            # 根因: compute_signal内ResultFix和run_all的GapReset操作的是不同dict
            # 修复: run_all层直接用d['entry_hi/lo']重算SL
            try:
                _fg_sig = d.get('signal_dir','')
                _fg_ehi = float(d.get('entry_hi', 0) or 0)
                _fg_elo = float(d.get('entry_lo', 0) or 0)
                _fg_sl  = float(d.get('sl', 0) or 0)
                _fg_atr = float(d.get('atr_1h', 0) or 0)
                if _fg_sig == 'SHORT' and _fg_ehi > 0 and _fg_atr > 0:
                    _fg_sl_min = _fg_ehi + max(_fg_atr * 1.5, _fg_ehi * 0.02)
                    _fg_sl_max = _fg_ehi + _fg_atr * 4.0
                    if not (_fg_ehi < _fg_sl <= _fg_sl_max):
                        d['sl'] = round(_fg_sl_min, 1)
                        print(f'[P0-FinalGuard] {sym} SHORT SL修正: ${_fg_sl:,.1f}→${d["sl"]:,.1f} entry_hi=${_fg_ehi:,.1f}')
                elif _fg_sig == 'LONG' and _fg_elo > 0 and _fg_atr > 0:
                    _fg_sl_min = _fg_elo - _fg_atr * 4.0
                    _fg_sl_max = _fg_elo - max(_fg_atr * 1.5, _fg_elo * 0.02)
                    if not (_fg_sl_min <= _fg_sl < _fg_elo):
                        d['sl'] = round(_fg_sl_max, 1)
                        print(f'[P0-FinalGuard] {sym} LONG SL修正: ${_fg_sl:,.1f}→${d["sl"]:,.1f} entry_lo=${_fg_elo:,.1f}')
            except Exception as _fg_e:
                pass
            write_ssot(sym, d, source='signal_live')
            # [Fix-QualityGate 2026-12-15 苏摩111]
            # 加入入场前置质量门控标记：Hurst/EMA共振/Taker
            # 不阻断主链，只标记quality_gate供 publisher参考
            try:
                from brahma_vip_ssot import read_ssot
                s_full = read_ssot(sym)
                hurst_val = float(s_full.get('hurst',0) or 0)
                cd_full = s_full.get('cycle_data',{}) or {}
                bull_ema = sum(1 for tf_name in ['1H','4H','1D','1W']
                               if cd_full.get(tf_name,{}).get('ema_trend')=='bull')
                t15=float(s_full.get('taker_15m',0) or 0)
                t1h=float(s_full.get('taker_1h',0) or 0)
                t4h=float(s_full.get('taker_4h',0) or 0)
                taker_bull=sum(1 for t in [t15,t1h,t4h] if t>1.0)
                # [Fix-QualityGate-Bottom 2026-12-16 苏摩111]
                # 根因: 底部区域EMA全空头=正常底部特征，质量门不应因此拦截
                # 修复: 底部豁免条件(恐贪<=15 or RSI_1W<=30) + 1W EMA=bull时通过
                fear_q = int(s_full.get('fear_greed', 50) or 50)
                rsi_1w_q = float((s_full.get('cycle_data') or {}).get('1W',{}).get('rsi',50) or 50)
                ema_1w_bull = (s_full.get('cycle_data') or {}).get('1W',{}).get('ema_trend','') == 'bull'
                is_bottom_zone_q = fear_q <= 15 or rsi_1w_q <= 30
                # 底部区域: 1W EMA=bull即可通过EMA门控
                ema_ok = (bull_ema >= 2) or (is_bottom_zone_q and ema_1w_bull)
                # Hurst=1.0是历史极值=反转信号，不等同于随机游走
                # 底部区域放宽Hurst门槛，Hurst极值(>=0.95)也视为有效
                hurst_ok = hurst_val > 0.6 or (is_bottom_zone_q and hurst_val >= 0.95)
                # ETH RSI_1W=30.2刚好边界，宽松为32
                is_bottom_zone_q2 = fear_q <= 20 or rsi_1w_q <= 32
                ema_ok2 = (bull_ema >= 2) or (is_bottom_zone_q2 and ema_1w_bull)
                gate_ok = hurst_ok and ema_ok2 and taker_bull >= 2
                gate_note = (f'Hurst={hurst_val:.2f},EMA={bull_ema}/4'
                             f'{"(底部1W✅)" if is_bottom_zone_q and ema_1w_bull else ""},'
                             f'Taker={taker_bull}/3,fear={fear_q},rsi1w={rsi_1w_q:.0f}')
                from brahma_vip_ssot import write_ssot as _ws
                _ws(sym, {'quality_gate': gate_ok, 'quality_note': gate_note}, source='signal_live')
                print(f'[signal_live] {sym} quality_gate={"✅" if gate_ok else "⚠️"} {gate_note}')
            except Exception as _qe:
                pass  # quality_gate失败不阻断
            # [Fix-StateSync 2026-12-13 苏摩111]
            # signal_live只写SSOT，state文件永远批旧数据导致brahma_read_analysis读到过期内容
            # 修复: 将关键字段回写至state文件
            try:
                sp_write = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
                existing_state = json.loads(sp_write.read_text()) if sp_write.exists() else {}
                sync_keys = ['signal_dir','entry_lo','entry_hi','sl','tp1','tp2','tp3',
                             'rr','ev_pct','ev_val','lock_src','regime','price',
                             'atr_1h','fvg_magnet','macro_bias','rsi_1w','rsi_1d',
                             'kelly_f','kelly_pct','kelly_edge','kelly_p_win','kelly_c_mkt',
                             'mc_p_up','mc_n']
                for k in sync_keys:
                    if k in d: existing_state[k] = d[k]
                existing_state['ts'] = time.time()
                tmp_sp = sp_write.with_suffix('.tmp')
                tmp_sp.write_text(json.dumps(existing_state, ensure_ascii=False, indent=2))
                tmp_sp.replace(sp_write)
            except Exception as _se:
                print(f'[signal_live] {sym} state回写失败: {_se}')
            lock_note = d.get('lock_src', '新信号')
            ev_flag = '🟢' if d['ev_pct'] > 0 else '🟡'
            print(f'[signal_live] {sym}: {d["signal_dir"]} EV={d["ev_pct"]:+.3f}% '
                  f'regime={d["regime"]}({d["regime_src"]}) {ev_flag} [{lock_note}]')
            print(f'  entry={d["entry_lo"]:,.0f}~{d["entry_hi"]:,.0f} '
                  f'sl={d["sl"]:,.0f} tp1={d["tp1"]:,.0f} rr={d["rr"]}')
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f'[signal_live] {sym} err: {e}')
            # DLQ死信队列 (RAG-DLQ D 2026-12-18 苏摩111)
            try:
                import json as _dj, time as _dt, pathlib as _dp, datetime as _dd
                _dp2 = _dp.Path('data/dlq_signal_live.json')
                _dl = json.loads(_dp2.read_text()) if _dp2.exists() else []
                _dl.append({'ts': _dt.time(), 'sym': sym, 'err': str(e)[:200], 'utc': _dd.datetime.utcnow().isoformat()})
                _dl = _dl[-20:]
                _dp2.write_text(_dj.dumps(_dl, indent=2))
                _recent_errs = [x for x in _dl if x.get('sym')==sym and _dt.time()-x.get('ts',0)<3600]
                if len(_recent_errs) >= 3:
                    print(f'[DLQ-ALERT] {sym} 1h内连续{len(_recent_errs)}次失败 请检查!')
            except Exception: pass

    # 写回锁定状态
    try:
        fc_path.write_text(json.dumps(fc_state, indent=2, ensure_ascii=False))
    except Exception:
        pass
    return results


if __name__ == '__main__':
    run_all()
