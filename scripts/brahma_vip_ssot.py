"""
brahma_vip_ssot.py — VIP策略SSOT写入/读取
[顶层全局系统化 2026-12-10 苏摩111]

设计目标：
  「分析=推送」永远一致
  AI分析后写入 → cron优先读取 → 两套路径输出同一结论

SSOT文件: data/brahma_vip_ssot.json
结构:
{
  "ts": 1234567890.0,           # 写入时间戳
  "timestamp": "2026-12-10 ...",# 可读时间
  "BTC": {
    "signal_dir": "LONG",
    "ev_pct": 0.237,
    "entry_lo": 46403.6,
    "entry_hi": 47894.2,        # 对齐FVG磁铁
    "sl": 45216.0,
    "tp1": 52171.0,
    "tp2": 53783.0,
    "tp3": 54992.0,
    "rr": 2.5,
    "fvg_magnet": 47894.2,
    "regime": "BULL_EARLY",
    "price": 49619.0,
    "vip_card": "🌿 姓赵不宣 | BTC ...",
    "source": "analysis|cron",   # 来源标记
  },
  "ETH": { ... }
}
"""
import json
import time
from pathlib import Path

BASE = Path(__file__).parent.parent
SSOT_PATH = BASE / 'data' / 'brahma_vip_ssot.json'
MAX_AGE_SEC = 7200  # 2小时内有效


def read_ssot(sym: str) -> dict:
    """读取SSOT，超时或不存在返回空dict"""
    try:
        if not SSOT_PATH.exists():
            return {}
        d = json.loads(SSOT_PATH.read_text())
        age = time.time() - float(d.get('ts', 0))
        if age > MAX_AGE_SEC:
            return {}  # 过期
        return d.get(sym.upper(), {})
    except Exception:
        return {}



# [P3-2 字段别名统一 2026-12-21 苏摩111]
# 根因: fr_rate/fr_now/fr等多个字段名指向同一数据
# 修复: write_ssot前统一normalize，read时一律用主字段名
_FIELD_ALIAS_MAP = {
    # ━━━ FR资金费率 ━━━
    'fr_rate': 'fr',
    'fr_now_pct': 'fr_now',
    'fr_pct': 'fr',
    # ━━━ OI持仓量 (顺序不同的别名) ━━━
    'oi_chg_1h': 'oi_1h_chg',      # oi_chg_1h → oi_1h_chg
    'oi_chg_4h': 'oi_4h_chg',
    'oi_chg_15m': 'oi_15m_chg',
    # ━━━ LSR多空比 ━━━
    'lsr_big_long': 'lsr_top_account',
    'lsr_account_long': 'lsr_top_account',
    'lsr_big': 'lsr_top_account',
    'lsr_big_acct': 'lsr_top_account',
    # ━━━ GEX ━━━
    'gex_zf': 'zero_flip',
    'gex_zeroflip': 'zero_flip',
    'zf': 'zero_flip',
    # ━━━ Bybit ━━━
    'bybit_oi': 'multiex_bybit_oi',
    'bybit_oi_chg': 'multiex_bybit_chg',
    # ━━━ Hurst ━━━
    'hurst_4h': 'hurst',
    # ━━━ Taker ━━━
    'taker_ratio_1h': 'taker_1h',
    # ━━━ BB布林带 (顶级别名→cycle_data中实际存储) ━━━
    # 注: BB实际存储在cycle_data.{tf}.bb_width，不在顶级字段
    # 顶级bb_pct_1h = cycle_data读取的快捷访问
    # ━━━ 议会/达摩院字段 ━━━
    'dharma_verdict': 'council_verdict',
    'dharma_score': 'critic_score',
    'council_vote': 'council_verdict',
    'council_ev': 'ev_pct',
    # ━━━ 金字塔 ━━━
    'gex_flipped': 'pyramid_gex_flipped',
}

def normalize_ssot_fields(data: dict) -> dict:
    """把别名字段统一为主字段名"""
    result = dict(data)
    for alias, main in _FIELD_ALIAS_MAP.items():
        if alias in result and result[alias] not in (None, 0, 0.0, '', 'None'):
            if main not in result or result[main] in (None, 0, 0.0, '', 'None'):
                result[main] = result[alias]
    return result

# [刀2-SSOT写入权重守卫 2026-12-21 苏摩111]
# 根因: 44个写入者互相竞争，低权重source覆盖高权重数据
# 修复: source权重分级，核心信号字段只允许主链写入
_SOURCE_WEIGHT = {
    'signal_live': 10, 'state_refresh': 9, 'state_sync': 9,
    'council': 8, 'critic_agent': 7, 'p2_injector': 6,
    'cycle_data': 5, 'liq_map': 5, 'forecast': 5,
    'threeline': 4, 'analysis': 3,
}
# 核心信号字段：只有weight>=8的source可覆盖
_CORE_SIGNAL_FIELDS = {
    'signal_dir','entry_lo','entry_hi','sl','tp1','tp2','tp3',
    'rr','ev_pct','ev_val','regime','price','kelly_f','mc_p_up',
}

def write_ssot(sym: str, data: dict, source: str = 'analysis') -> bool:
    """写入SSOT（原子写）+ source权重守卫"""
    try:
        # 读现有
        existing = {}
        if SSOT_PATH.exists():
            try:
                existing = json.loads(SSOT_PATH.read_text())
            except Exception:
                existing = {}

        now = time.time()
        existing['ts'] = now
        existing['timestamp'] = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(now))
        # [Fix-80D 2026-12-14 苏摩111] 深度合并：保留现有字段，新字段覆盖
        # 防止signal_live/p2_injector写入时清除cycle_data等大字段
        prev = existing.get(sym.upper(), {})
        # [Fix-SSOTPreserveNonEmpty 2026-12-14 苏摩111]
        # 根因: build_ssot_from_state读取state里没有的字段时返回空字符串/0.0
        #   然后{**prev,**data}把之前 smc_structure/liq_map写入的有效字步覆盖成空
        # 修复: 新data中空字符串/0.0的字段，保留prev的有效字
        # normalize字段别名
        data = normalize_ssot_fields(data)
        EMPTY_VALS = ('', 'None', None, 0, 0.0, [], {})
        smart_merge = {**prev}
        _src_weight = _SOURCE_WEIGHT.get(source, 1)
        _prev_weight = _SOURCE_WEIGHT.get(str(prev.get('source','')), 1)
        for k, v in data.items():
            # 核心信号字段：低权重source不能覆盖高权重写入的值
            if k in _CORE_SIGNAL_FIELDS and _src_weight < 8:
                if k in prev and prev[k] not in EMPTY_VALS and _prev_weight >= 8:
                    continue  # 保护高权重写入的核心字段
            if v not in EMPTY_VALS:
                smart_merge[k] = v  # 新有效字，覆盖
            elif k not in prev or prev[k] in EMPTY_VALS:
                smart_merge[k] = v  # prev也没有，配置新值
            # 否则: 新字段是空并且prev有有效字 → 保留prev
        merged = smart_merge
        # [P1-fr_whale别名同步 2026-12-21 苏摩111]
        # whale_fr_now → fr_whale 字段别名对齐（read_analysis读fr_whale）
        if 'whale_fr_now' in merged and merged.get('fr_whale') in (None, 0, 0.0, ''):
            merged['fr_whale'] = merged['whale_fr_now']
        merged['source'] = source
        merged['written_at'] = now
        existing[sym.upper()] = merged

        # 原子写
        tmp = SSOT_PATH.with_suffix('.tmp')
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2))
        tmp.replace(SSOT_PATH)
        return True
    except Exception as e:
        import sys
        print(f'[SSOT] write_err: {e}', file=sys.stderr)
        return False


def _core_f(sym: str, field: str):
    """从brahma_core_{sym}.json读取字段（state_refresh不合并core字段时兜底）"""
    try:
        import json as _j
        p = BASE / 'data' / f'brahma_core_{sym.lower()}.json'
        if not p.exists(): return None
        d = _j.loads(p.read_text())
        v = d.get(field)
        return v if v not in (None, 0, 0.0) else None
    except Exception:
        return None


def _load_council_verdict(sym: str) -> str:
    """[Fix-SSOTMissing 2026-12-14 苏摩111]
    从council_verdict.json兼容读取，供 build_ssot_from_state 调用
    """
    try:
        p = BASE / 'data' / 'council_verdict.json'
        if not p.exists():
            return ''
        d = json.loads(p.read_text())
        age = time.time() - float(d.get('ts', 0))
        if age > 7200:  # 2h过期不信
            return ''
        return d.get(sym.upper(), {}).get('verdict', '')
    except Exception:
        return ''


def build_ssot_from_state(sym: str, state: dict, vip_card: str = '') -> dict:
    """从state dict构建SSOT记录 — 全量字段版
    [Fix-SSOTFullDim 2026-12-14 苏摩111]
    根因: 旧版只映射~25字段，CVD/GEX/FVG/OB/清算/Taker全部缺失
    修复: 显式映射state所有关键维度 → SSOT全量
    """
    def _f(key, default=0.0):
        v = state.get(key)
        if v is None or v == '' or v == 'None': return default
        try: return float(v)
        except: return v if default == '' else default

    def _s(key, default=''):
        v = state.get(key)
        return str(v) if v is not None and v != '' and v != 'None' else default

    fvg = _f('fvg_magnet')
    e_lo = _f('entry_lo')
    e_hi = _f('entry_hi')
    sig = _s('signal_dir', 'LONG')
    px  = _f('price')

    # entry_hi SSOT铁律: LONG方向entry_hi=max(entry_hi, fvg_magnet)
    if sig == 'LONG' and fvg > e_hi and fvg < px * 0.998:
        e_hi = fvg

    return {
        # ── Layer1 价格基础 ──────────────────────────
        'signal_dir':   sig,
        'ev_pct':       _f('ev_pct'),
        'ev_val':       _f('ev_val'),
        'entry_lo':     e_lo,
        'entry_hi':     e_hi,
        'sl':           _f('sl'),
        'tp1':          _f('tp1'),
        'tp2':          _f('tp2'),
        'tp3':          _f('tp3'),
        'rr':           _f('rr'),
        'price':        px,
        'vwap_1h':      _f('vwap_1h') or _core_f(sym, 'vwap_1h'),  # [Fix-VWAP 2026-12-14]
        'atr_1h':       _f('atr_1h'),
        'vip_card':     vip_card,

        # ── Layer2 体制/锁定 ─────────────────────────
        'regime':       _s('regime', 'CHOP_MID'),
        'regime_src':   _s('regime_src'),
        'signal_locked':state.get('signal_locked', False),
        'lock_src':     _s('lock_src'),
        'entry_src':    _s('entry_src'),

        # ── Layer3 OI/资金流 ─────────────────────────
        'oi_consensus': _s('oi_consensus'),
        'oi_15m_chg':   _f('oi_15m_chg'),
        'oi_1h_chg':    _f('oi_chg_1h', _f('oi_1h_chg')),
        'oi_4h_chg':    _f('oi_4h_chg'),
        'fr_now':       _f('fr_now'),
        'taker_15m':    _f('taker_15m', _f('taker_now')),
        'taker_1h':     _f('taker_1h'),
        'taker_4h':     _f('taker_4h'),

        # ── Layer4 CVD ───────────────────────────────
        'cvd_signal':   _s('cvd_signal'),
        'cvd_1h':       _f('cvd_1h'),
        'cvd_4h':       _f('cvd_4h'),

        # ── Layer5 LSR/鲸鱼/L2 ──────────────────────
        'lsr_top_account': _f('lsr_top_account', _f('lsr_top_acct')),
        'lsr_top_position':_f('lsr_top_position', _f('lsr_top_pos')),
        'lsr_retail':   _f('lsr_retail'),
        'lsr_divergence':_f('lsr_divergence'),
        'whale_signal': _s('whale_signal'),
        'whale_score':  _f('whale_score'),
        'l2_obi':       _f('l2_obi'),
        'l2_bid_wall':  _f('l2_bid_wall'),
        'l2_ask_wall':  _f('l2_ask_wall'),

        # ── Layer6 SMC结构 ───────────────────────────
        'smc_bos_4h':   _s('smc_bos_4h'),
        'smc_choch_4h': _s('smc_choch_4h'),
        'smc_bias_4h':  _s('smc_bias_4h'),
        'fvg_magnet':   fvg,
        'fvg_consensus':_s('fvg_consensus'),
        'fvg_1h':       _s('fvg_1h'),
        'fvg_4h':       _s('fvg_4h'),
        'fvg_1h_lo':    _f('fvg_1h_lo'),
        'fvg_1h_hi':    _f('fvg_1h_hi'),
        'fvg_4h_lo':    _f('fvg_4h_lo'),
        'fvg_4h_hi':    _f('fvg_4h_hi'),
        'ob_vol_bull':  _f('ob_vol_bull'),
        'ob_vol_bear':  _f('ob_vol_bear'),

        # ── Layer7 清算密集带 ────────────────────────
        'liq_layers_up': state.get('liq_layers_up', []),
        'liq_layers_dn': state.get('liq_layers_dn', []),
        # nearest由liq_map计算后写入
        'liq_nearest_up':     _f('liq_nearest_up'),
        'liq_nearest_dn':     _f('liq_nearest_dn'),
        'liq_nearest_up_pct': _f('liq_nearest_up_pct'),
        'liq_nearest_dn_pct': _f('liq_nearest_dn_pct'),
        'liq_map_card':       _s('liq_map_card'),

        # ── Layer8 GEX ───────────────────────────────
        'gex_magnet_dist_pct': _f('gex_magnet_dist_pct'),
        'zero_flip':           _f('zero_flip', _f('gex_zero_flip')),
        'fr_whale':            _f('fr_whale', _f('whale_fr_now')),
        'fr_whale_div':        _f('fr_whale_div', 0.0),
        'gex_top_strikes':     state.get('gex_top_strikes', []),

        # ── Layer9 多交所 ────────────────────────────
        'multiex_bybit_oi':  _f('multiex_bybit_oi'),
        'multiex_bybit_chg': _f('multiex_bybit_chg'),
        'multiex_consensus': _s('multiex_consensus'),

        # ── Layer10 P2融合 ───────────────────────────
        'toxic_score':   _f('toxic_score'),
        'stoch_rsi_1h':  _f('stochrsi_k_1h', _f('stoch_rsi_1h')),
        'macro_bias':    _s('macro_bias'),
        'macro_warn':    _s('macro_warn'),
        'is_bottom_zone':state.get('is_bottom_zone', False),
        'hurst':         _f('hurst'),
        'hurst_1h':      _f('hurst_1h') or _f('hurst'),   # [P1-A 2026-12-21] hurst_1h空洞修复
        'hurst_4h':      _f('hurst_4h'),
        'score_final':   _f('score_final', _f('score')),

        # ── Layer11 Hurst/HAR-RV [Fix-SSOTMissing 2026-12-14 苏摩111] ──
        # 根因: har_rv在state中有值但build_ssot_from_state未映射
        'har_rv':            _f('har_rv'),
        'volatility_regime': _s('volatility_regime'),

        # ── Layer12 Taker三周期 [Fix-TakerFullDim 2026-12-14 苏摩111] ──
        # 根因根治: brahma_core_data.py已补写taker_ratio_15m/1h/4h进入state
        # taker优先从brahma_core_{sym}.json读(state_refresh不直接合并core字段)
        'taker_15m': (_core_f(sym,'taker_ratio_15m') or _f('taker_ratio_15m', _f('taker_now'))),
        'taker_1h':  (_core_f(sym,'taker_ratio_1h')  or _f('taker_ratio_1h', _f('taker_1h', _f('taker_1h_avg')))),
        'taker_4h':  (_core_f(sym,'taker_ratio_4h')  or _f('taker_ratio_4h', _f('taker_4h'))),

        # ── Layer13 议会裁决SSOT [Fix-SSOTMissing 2026-12-14 苏摩111] ──
        # council_verdict由brahma_council.py写入，此处从council_verdict.json兜底读取
        'council_verdict': _s('council_verdict') or _load_council_verdict(sym),

        # ── 旧字段兼容 ────────────────────────────────
        'rsi_1h': _f('rsi_1h'),
        'rsi_4h': _f('rsi_4h'),
        'rsi_1d': _f('rsi_1d'),
        'rsi_1w': _f('rsi_1w'),
    }


def sync_from_state(sym: str, state_path: str = None) -> bool:
    """从state文件同步到SSOT（供主链调用）"""
    try:
        if state_path is None:
            sym_lower = sym.lower().replace('usdt', '')
            state_path = str(BASE / 'data' / f'brahma_state_{sym_lower}.json')
        state = json.loads(Path(state_path).read_text())
        ssot_data = build_ssot_from_state(sym, state)
        return write_ssot(sym, ssot_data, source='state_sync')
    except Exception as e:
        import sys
        print(f'[SSOT] sync_err: {e}', file=sys.stderr)
        return False


if __name__ == '__main__':
    import sys
    # 手动同步BTC+ETH state到SSOT
    for s in ['BTC', 'ETH']:
        ok = sync_from_state(s)
        print(f'[SSOT] {s} sync: {"✅" if ok else "❌"}')
        d = read_ssot(s)
        if d:
            print(f'  entry={d.get("entry_lo",0):,.0f}~{d.get("entry_hi",0):,.0f}')
            print(f'  sl={d.get("sl",0):,.0f} tp1={d.get("tp1",0):,.0f}')
            print(f'  ev={d.get("ev_pct",0):+.3f}% signal={d.get("signal_dir")}')
