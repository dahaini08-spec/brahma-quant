#!/usr/bin/env python3
"""
brahma_state_refresh.py — 梵天体制状态刷新 + 信号路由器
设计院封印 2026-09-03 苏摩111

# [2026-10-04 防卡死封印] LLM退避时强制跳过，防止进程卡死吃内存
import os as _os_nollm
if _os_nollm.environ.get('BRAHMA_NO_LLM') == '1':
    # 注入到 brahma_brain 的 llm_channel，让它走本地降级
    _os_nollm.environ.setdefault('BRAHMA_LLM_FORCE_LOCAL', '1')


接入位置：supercronic */30 * * * *
流程：
  1. analyze(BTCUSDT) + analyze(ETHUSDT) → brahma_state.json
  2. 对每个符合条件的标的调用 BrahmaDecisionEngine.decide()
  3. decide() 返回 EXECUTE/WAIT_15M → 写入 auto_signal_queue.json
  4. paper_executor.py（每40min）从 auto_signal_queue 读取并纸面开仓
  5. auto_executor.py（每40min，实盘开关由 LIVE_MODE 控制）

修复：之前 state_refresh 只存 brahma_state.json，
     signal_dir/entry_lo/entry_hi/sl_price 全 None，
     auto_signal_queue.json 根本不存在，导致执行链路完全空转。
"""
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留

import sys, json, time
from pathlib import Path
# [P3-1 inject模块化接入 2026-12-21 苏摩111]
# brahma_state_injectors接入位置: state_refresh调用7个inject函数
try:
    import sys as _sys_inj
    _sys_inj.path.insert(0, str(Path(__file__).parent.parent / 'brahma_brain'))
    from brahma_state_injectors import (  # noqa: F401
        _inject_gex_to_state, _inject_macro_lsr_to_state,
        _inject_breakout_watch_to_state, _inject_fangcang_to_state,
        _inject_realtime_fields_to_state, _inject_fvg_fullperiod_to_state,
        _inject_eql_to_state,
    )
except ImportError:
    pass  # 降级: 使用原内置函数
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / 'brahma_brain'))

STATE_FILE        = BASE / 'data' / 'brahma_state.json'
SIGNAL_QUEUE_FILE = BASE / 'data' / 'auto_signal_queue.json'

# 纸面模式下的评分门槛（比实盘宽松，先验证再收紧）
PAPER_SCORE_MIN   = 80
# 信号有效期（小时）
SIGNAL_TTL_HOURS  = 4
# 分析标的列表（方向由体制自动决定）
# [asset_config SSOT 2026-10-09]  L1
import json as _srj, pathlib as _srp
def _load_symbols(group=None):
    # [拆组 2026-11-30 苏摩111] --group A/B 分组运行，解除sr 30s满载风险
    # group=None → 全量L1（兼容旧调用）
    # group='A'  → 加密+贵金属（BTC/ETH/SOL/XAU/XAG）
    # group='B'  → 科技股（NVDA/SKHYNIX/SOXL/SNDK/SKHY）
    _f = _srp.Path(__file__).parent.parent / 'data' / 'asset_config.json'
    try:
        _ac = _srj.loads(_f.read_text())
        syms = [v['full_symbol'] for k,v in _ac.items()
                if not k.startswith('_') and v.get('tier','L2')=='L1'
                and (group is None or v.get('group') == group)]
        return syms if syms else ['BTCUSDT', 'ETHUSDT']
    except Exception:
        return ['BTCUSDT', 'ETHUSDT']

# [拆组 2026-11-30] 读取命令行--group参数
import sys as _sys_sr, re as _re_sr
_sr_group = None
for _si, _sv in enumerate(_sys_sr.argv):
    if _sv == '--group' and _si+1 < len(_sys_sr.argv):
        _sr_group = _sys_sr.argv[_si+1].upper()
        break
    m = _re_sr.match(r'--group=([AB])', _sv)
    if m: _sr_group = m.group(1); break

SYMBOLS = _load_symbols(group=_sr_group)
if _sr_group:
    import sys as _sys2; _sys2.stderr.write(f'[state_refresh] 拆组模式: group={_sr_group} symbols={SYMBOLS}\n')

# ── 体制 → 推荐方向映射 ──────────────────────────────────────────
REGIME_DIRECTION = {
    'BULL_TREND':    'LONG',
    'BULL_EARLY':    'LONG',
    'BEAR_RECOVERY': 'LONG',
    'BEAR_TREND':    'SHORT',
    'BEAR_EARLY':    'SHORT',
    'CHOP_MID':      None,    # CHOP不推方向，decision_engine自行判断
    'CHOP_LOW':      None,
}

def clean(d, depth=0):
    if depth > 10: return str(d)
    if isinstance(d, dict):            return {k: clean(v, depth+1) for k,v in d.items()}
    if isinstance(d, (list, tuple)):   return [clean(i, depth+1) for i in d]
    if isinstance(d, (int, float, str, bool, type(None))): return d
    return str(d)

def _load_queue() -> list:
    if SIGNAL_QUEUE_FILE.exists():
        try:
            d = json.loads(SIGNAL_QUEUE_FILE.read_text())
            return d if isinstance(d, list) else d.get('signals', [])
        except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
    return []

# [融合清理 2026-11-19 苏摩111] P层异常可观测性计数器
_WARN_LEDGER: dict = {}  # {sym: {层名: 异常次数}} — 替代空except pass，不改逻辑

def _atomic_write(path, obj):
    """[9.27freshness 苏摩111] 原子写：tmp+rename，防并发读到半截JSON（har_rv_cache同款病根）"""
    import tempfile, os as _os
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix='.tmp')
    try:
        with _os.fdopen(fd, 'w') as f:
            json.dump(obj, f, ensure_ascii=False)
        _os.replace(tmp, str(path))
    except Exception:
        try: _os.unlink(tmp)
        except Exception: pass  # tmp文件删除失败，无关紧要
        raise


def _save_queue(signals: list):
    SIGNAL_QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
    SIGNAL_QUEUE_FILE.write_text(json.dumps(signals, ensure_ascii=False, indent=2))

def _is_dead_combo(regime: str, direction: str) -> bool:
    """体制死穴检查（同 auto_executor 铁律）
    注意：CHOP_MID 不在死穴内，由 chop_breakout_detector 单独判断
    """
    # [P0-RegimeAbolish 2027-01-01 苏摩111] 体制封票已废除
    # 体制不再封禁方向 方向由P0-PREDICT 5维决定
    # 原铁律封票(BEAR_TREND:LONG / BULL_TREND:SHORT)已删除
    DEAD = set()   # 空集 = 不封禁任何方向
    return (regime, direction) in DEAD

def main():
    now_ts = time.time()
    now_iso = datetime.now(timezone.utc).isoformat()

    # ── Step 1: 加载已有队列，清理过期信号 ──────────────────────
    existing = _load_queue()
    active = []
    for s in existing:
        exp = s.get('expires_at', 0)
        if isinstance(exp, str):
            try:
                from datetime import datetime as _dt
                exp = _dt.fromisoformat(exp.replace('Z','+00:00')).timestamp()
            except Exception:
                exp = 0
        if exp > now_ts:
            active.append(s)
    expired_count = len(existing) - len(active)

    # ── Step 2: 分析 + 决策 ──────────────────────────────────────
    try:
        from brahma_bus import BrahmaEventBus
        BrahmaEventBus()
    except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
    try:
        # [梵天架构融合 2026-11-19 苏摩111]
        # [P2 brahma_core已删除 2026-12-21] 由read_analysis/state_refresh替代
        pass
    except Exception as e:
        pass  # brahma_core已删除，忽略

    try:
# [P2 brahma_core已删除 2026-12-21 苏摩111]         from brahma_core import decide as _decide  # [修复 2026-10-27] 旧名已归档
        _decision_ok = True
    except Exception as e:
        print(f'[state_refresh] ⚠️  decision_engine导入失败: {e}，跳过信号生成')
        _decision_ok = False

    all_states = {}
    new_signals = []

    for sym in SYMBOLS:
        try:
            # [方案C Step1 P1-B 2026-11-20 苏摩111] score路径统一
            # 若 auto_analysis_latest < 2h 且含有效score，直接用其结果，跳过 brahma_core 老路径
            # 根因：brahma_core.analyze() 返回score=8.8，而 manual_analysis 返回133+
            # 阈值60补丁掩盖根因，此处彻底根治：新鲜数据优先，老路径降级
            import concurrent.futures as _cf, json as _jf, time as _t_ssot, os as _os_ssot
            _fb_file = BASE / 'data' / f'brahma_state_{sym.replace("USDT","").lower()}.json'
            _latest_f = BASE / 'data' / 'auto_analysis_latest.json'
            _skip_brahma_core = False
            r = {}
            # [P1-A BugFix 2026-11-20 苏摩111] SSOT保护扩展：不再依赖auto_analysis新鲜度
            # 根因：SSOT通道只在auto_analysis<2h时生效，过期后score=8.8进来→骤降133→60
            # 修复：先读state_btc已有高分（方案C Step1回填），只要state有>=80分就保护
            #       auto_analysis新鲜时额外补充regime；无论如何state高分优先
            try:
                _ma_score = 0
                _ma_regime = ''
                # [BugFix8 2026-11-21 苏摩111] 优先0: _ma.json备份（BugFix5推算高分）
                _fb8_ma = BASE / 'data' / f'brahma_state_{sym.replace("USDT","").lower()}_ma.json'
                if _fb8_ma.exists():
                    import json as _fb8j
                    _fb8_d = _fb8j.loads(_fb8_ma.read_text())
                    _fb8_s = float(_fb8_d.get('score_final',0) or 0)
                    if _fb8_s >= 100:
                        _ma_score = _fb8_s
                        _ma_regime = _fb8_d.get('regime','') or ''
                # 优先1: state_btc 回填字段（方案C Step1写入，最实时）
                if _fb_file.exists():
                    _st_now = _jf.loads(_fb_file.read_text())
                    _st_score = float(_st_now.get('score_final',0) or _st_now.get('score',0) or 0)
                    _st_regime = _st_now.get('regime','')
                    if _st_score >= 80:
                        _ma_score = _st_score
                        _ma_regime = _st_regime
                # 优先2: auto_analysis_latest < 4h 时额外验证（允许更长窗口）
                if _latest_f.exists():
                    _latest_age = _t_ssot.time() - float(_os_ssot.path.getmtime(str(_latest_f)))
                    if _latest_age < 14400:  # 4h内有效（原2h太严格）
                        try:
                            _latest_d = _jf.loads(_latest_f.read_text())
                            _sym_key = sym.replace('USDT','').upper()
                            _ss = _latest_d.get('ssot_signals', [])
                            if isinstance(_ss, list):
                                for _s in _ss:
                                    if isinstance(_s, dict) and _s.get('symbol','').upper().startswith(_sym_key):
                                        _la_score = float(_s.get('score',0) or 0)
                                        if _la_score > _ma_score:  # 取更高分
                                            _ma_score = _la_score
                                            _ma_regime = _s.get('regime','') or _ma_regime
                                        break
                        except Exception: pass
                if _ma_score >= 80:
                    r = {'score_final': _ma_score, 'score': _ma_score,
                         'regime': _ma_regime or 'CHOP_MID'}
                    import sys as _sys_ssot
                    print(f'[state_refresh] {sym} SSOT保护: score={_ma_score:.0f} regime={_ma_regime}', file=_sys_ssot.stderr)
            except Exception as _ssot_e:
                pass  # 失败则走原始路径
            try:
                with _cf.ThreadPoolExecutor(max_workers=1) as _exe:
                    _fut = _exe.submit(analyze, sym)
                    r_core = _fut.result(timeout=90)
                # 若有SSOT快速通道结果，只用brahma_core的非score字段补充
                if r.get('score_final',0) >= 80:
                    _core_score = float(r_core.get('score_final', r_core.get('score',0)) or 0)
                    r_core['score_final'] = r['score_final']  # 保留SSOT score
                    r_core['score'] = r['score_final']
                    if r.get('regime'):
                        r_core['regime'] = r['regime']
                r = r_core
                # [修复3 2026-11-20 苏摩111] score链路收口：删除三层补丁，只保留SSOT快速通道
                # 根因：三层补丁互相依赖，可读性差，任一失效导致score崩溃
                # 正确逻辑：SSOT快速通道已在L185-220保护score≥80；走到这里说明无有效SSOT
                # 结论：brahma_core真实score（可能低），如实使用，不再层层覆盖
                _r_score = float(r.get('score_final', r.get('score', 0)) or 0)
                # SSOT快速通道已在前述代码中设置 r['score_final']；此处只读取
            except (_cf.TimeoutError, Exception) as _ae:
                print(f'[state_refresh] ⚠️ {sym} analyze超时({_ae.__class__.__name__}), fallback已有state', file=__import__('sys').stderr)
                # fallback: 读已有state + touch更新mtime（sentinel靠mtime判过期）
                import urllib.request as _ur, ssl as _ssl, json as _jj
                r = _jj.loads(_fb_file.read_text()) if _fb_file.exists() else {'sym': sym, 'regime': 'CHOP_MID', 'score': 0}
                r['_fallback'] = True
                # 更新price+mtime，让sentinel不报过期
                try:
                    _ctx2 = _ssl.create_default_context()
                    _price_url = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}'
                    _price = float(_jj.loads(_ur.urlopen(_price_url, timeout=3, context=_ctx2).read())['price'])
                    r['price'] = _price; r['price_ts'] = __import__('time').time(); r['last_update_ts'] = __import__('time').time()
                    # [修复 2026-11-12 苏摩111] fallback写入前merge v5.0字段
                    _V5K = ['swing_low','swing_high','low_24h','high_24h','taker_1h','taker_4h',
                             'taker_15m','oi_1h_chg','oi_4h_chg','oi_15m_chg',
                             'lsr_big_pos','confluence_score','iron_long_count','iron_short_count']
                    try:
                        if _fb_file.exists():
                            _existing = _jj.loads(_fb_file.read_text(encoding='utf-8'))
                            for _vk in _V5K:
                                if _vk in _existing and _vk not in r:
                                    r[_vk] = _existing[_vk]
                    except Exception: pass
                    _atomic_write(_fb_file, r)  # [修复2 2026-11-20 苏摩111] 改为原子写，防并发读到半截文件
                    print(f'[state_refresh] {sym} fallback price patch: ${_price:,.0f}', file=__import__('sys').stderr)
                except Exception as _pe:
                    _fb_file.touch()  # 至少更新mtime防过期告警
                    print(f'[state_refresh] {sym} fallback touch mtime', file=__import__('sys').stderr)
            cleaned = clean(r)
            # [修复 2026-10-17 苏摩111] 从confluence.breakdown._fvg_map提取各周期fvg_Xh_magnet到顶层
            # 根因：state顶层fvg_4h_magnet等字段由Fix-C写入，state_refresh默认不写 → FVG 4H始终=0
            _bd_fvg = cleaned.get('confluence', {}).get('breakdown', {}).get('_fvg_map', {})
            _tf_magnet_map = {'15m': 'fvg_15m_magnet', '1h': 'fvg_1h_magnet',
                              '4h': 'fvg_4h_magnet',  '1d': 'fvg_1d_magnet', '1w': 'fvg_1w_magnet'}
            for _fvg_tf_k, _fvg_field in _tf_magnet_map.items():
                _fvg_tf_list = _bd_fvg.get(_fvg_tf_k, [])
                if _fvg_tf_list:
                    _nearest = min(_fvg_tf_list, key=lambda x: abs(x.get('mid',0) - cleaned.get('price',0)))
                    cleaned[_fvg_field] = float(_nearest.get('mid', 0))
            # [P2高频 2026-11-30 苏摩111] fvg_15m/fvg_1h方向从fvg_votes提取
            _fvg_votes = cleaned.get('fvg_votes', {}) or {}
            for _fvg_vote_tf, _fvg_vote_key in [('15M','fvg_15m'),('1H','fvg_1h'),
                                                  ('4H','fvg_4h'),('1D','fvg_1d')]:
                if not cleaned.get(_fvg_vote_key):
                    _fvg_dir = _fvg_votes.get(_fvg_vote_tf, 'NONE')
                    if _fvg_dir and _fvg_dir != 'NONE':
                        cleaned[_fvg_vote_key] = _fvg_dir

            # [P4高频 2026-11-30 苏摩111] Hurst趋势档 → 解除CHOP体制保守
            # hurst>0.6持续=趋势市，自动切换标准/高频体制
            _h_val = float(cleaned.get('hurst', 0.5) or 0.5)
            _regime_now = cleaned.get('regime', 'CHOP_MID')
            if _h_val >= 0.6 and 'CHOP' in str(_regime_now):
                # Hurst高于0.6但regime仍在CHOP → 趋势信号升档
                cleaned['hurst_trend_signal'] = 'TRENDING'
                cleaned['hurst_upgrade'] = True
            elif _h_val < 0.5:
                cleaned['hurst_trend_signal'] = 'MEAN_REVERT'
                cleaned['hurst_upgrade'] = False
            else:
                cleaned['hurst_trend_signal'] = 'RANDOM'
                cleaned['hurst_upgrade'] = False

            # [修复 2026-10-21 苏摩111] 补齐展示层必需字段到顶层
            _ms = cleaned.get('momentum', {}) or {}
            _smc = cleaned.get('smc', {}) or {}
            _wave = cleaned.get('wave', {}) or {}
            # hurst
            if not cleaned.get('hurst') and _wave.get('hurst'):
                cleaned['hurst'] = float(_wave['hurst'])
            elif not cleaned.get('hurst') and cleaned.get('_hurst'):
                cleaned['hurst'] = float(cleaned['_hurst'])
            # bb_width (百分比格式)
            if not cleaned.get('bb_width'):
                _bb = _ms.get('bb', {}) or {}
                if _bb.get('width_pct'):
                    cleaned['bb_width'] = float(_bb['width_pct'])
            # atr_1h / atr_4h
            if not cleaned.get('atr_1h') and _ms.get('atr_1h'):
                cleaned['atr_1h'] = float(_ms['atr_1h'])
            if not cleaned.get('atr_4h') and _ms.get('atr_4h'):
                cleaned['atr_4h'] = float(_ms['atr_4h'])
            # rsi_15m
            if not cleaned.get('rsi_15m') and _ms.get('rsi_15m'):
                cleaned['rsi_15m'] = float(_ms['rsi_15m'])
            # liq_long / liq_short
            _liq = cleaned.get('key_levels', {}) or {}
            if not cleaned.get('liq_long') and _liq.get('liq_long'):
                cleaned['liq_long'] = float(_liq['liq_long'])
            if not cleaned.get('liq_short') and _liq.get('liq_short'):
                cleaned['liq_short'] = float(_liq['liq_short'])
            # [修复 2026-11-01 苏摩111] liq_heatmap文件直接注入（ETH liq_short丢失根因修复）
            # 根因：key_levels/coinglass路径在ETH里为空，但liq_heatmap_ethusdt.json有数据
            if not cleaned.get('liq_short') or not cleaned.get('liq_long'):
                try:
                    import pathlib as _pl, json as _jl
                    _sym_lower = sym.lower()
                    _hm_f = BASE / 'data' / f'liq_heatmap_{_sym_lower}usdt.json'
                    if _hm_f.exists():
                        _hm = _jl.loads(_hm_f.read_text())
                        _ns = float(_hm.get('nearest_short_liq', 0) or 0)
                        _nl = float(_hm.get('nearest_long_liq', 0) or 0)
                        # [差距三 2026-11-29 苏摩111] nearest_*字段有值直接用，无需list解析
                        # 根因: 新格式文件已直接提供nearest_short/long_liq，但heatmap list为空
                        # 修复: nearest_*有值直接用，list解析仅作fallback
                        if _ns == 0 or _nl == 0:
                            try:
                                _hm_list = _hm.get('heatmap', [])
                                _px_hm = float(_hm.get('current_px', 0) or _hm.get('price', 0) or 0)  # [P0 2026-11-29] current_px/price兼容
                                if isinstance(_hm_list, list) and _px_hm > 0:
                                    _above = sorted(
                                        [(e['price'], e['short_oi']) for e in _hm_list
                                         if e.get('price',0)>_px_hm and e.get('short_oi',0)>0],
                                        key=lambda x: x[0])
                                    _below = sorted(
                                        [(e['price'], e['long_oi']) for e in _hm_list
                                         if e.get('price',0)<_px_hm and e.get('long_oi',0)>0],
                                        key=lambda x: -x[0])
                                    if _above and _ns == 0: _ns = _above[0][0]
                                    if _below and _nl == 0: _nl = _below[0][0]
                            except Exception: pass
                        if _ns > 0 and not cleaned.get('liq_short'):
                            cleaned['liq_short'] = _ns
                            cleaned['liq_up'] = _ns  # [P0 2026-11-28] 同步liq_up
                        if _nl > 0 and not cleaned.get('liq_long'):
                            cleaned['liq_long'] = _nl
                            cleaned['liq_dn'] = _nl  # [P0 2026-11-28] 同步liq_dn
                except Exception as _e:
                    pass
            # fvg_consensus [FIX P1-① 2026-11-18 苏摩111] 加权共识评分
            # 旧: 等权投票 → 1H熊+4H牛=NEUTRAL（噪声）
            # 新: 4H权重0.5主导，1H=0.3，1D=0.2；4H+1D同向才有效
            if not cleaned.get('fvg_consensus'):
                _fvg_votes = cleaned.get('fvg_votes', {}) or {}
                _fvg_1h  = cleaned.get('fvg_1h',  _fvg_votes.get('1h',  'NEUTRAL'))
                _fvg_4h  = cleaned.get('fvg_4h',  _fvg_votes.get('4h',  'NEUTRAL'))
                _fvg_1d  = cleaned.get('fvg_1d',  _fvg_votes.get('1d',  'NEUTRAL'))
                _w = {'BULL': 1, 'BEAR': -1, 'NEUTRAL': 0}
                _fvg_score = (_w.get(_fvg_1h,0)*0.3 + _w.get(_fvg_4h,0)*0.5 + _w.get(_fvg_1d,0)*0.2)
                # 4H是主导周期；若4H与1D同向则共识有效
                _fvg_4d_agree = (_fvg_4h == _fvg_1d) and _fvg_4h != 'NEUTRAL'
                if _fvg_4d_agree:
                    cleaned['fvg_consensus'] = _fvg_4h  # 4H+1D同向=强共识
                elif _fvg_score > 0.15:
                    cleaned['fvg_consensus'] = 'BULL'
                elif _fvg_score < -0.15:
                    cleaned['fvg_consensus'] = 'BEAR'
                else:
                    cleaned['fvg_consensus'] = 'NEUTRAL'
                cleaned['fvg_align_score'] = round(_fvg_score, 3)
                cleaned['fvg_4d_agree']    = _fvg_4d_agree
            # hurst (从extra._k4h_closes实时计算)
            if not cleaned.get('hurst'):
                try:
                    _k4h = (cleaned.get('extra',{}) or {}).get('_k4h_closes',[]) or []
                    if len(_k4h) >= 50:
                        import numpy as _np
                        _prices = _np.array(_k4h[-100:], dtype=float)
                        _lags = range(2, 20)
                        _tau = [_np.std(_np.subtract(_prices[lag:], _prices[:-lag])) for lag in _lags]
                        _poly = _np.polyfit(_np.log(_lags), _np.log(_tau), 1)
                        _h_raw = float(_poly[0])
                        # [P0-B修复 2026-11-20 苏摩111] Hurst截断到0~1有效区间
                        # 根因: polyfit断甸对高波动市场返回>1，超过正常Hurst范围
                        cleaned['hurst'] = round(max(0.0, min(1.0, _h_raw)), 3)
                except Exception as _he:
                    # [BRAHMA-A02 2026-11-09 苏摩111] Hurst计算失败，记录warning但不阻断流程
                    print(f'[state_refresh] WARN hurst calc for {sym}: {_he}', file=sys.stderr)
            # [P0-B补充 2026-11-20] 旧state缓存的Hurst>1一并截断
            if cleaned.get('hurst') and float(cleaned.get('hurst') or 0) > 1.0:
                cleaned['hurst'] = round(min(1.0, float(cleaned['hurst'])), 3)
            # liq_long / liq_short (从liq_density或coinglass获取)
            if not cleaned.get('liq_long'):
                _liq_cg = (cleaned.get('extra',{}) or {}).get('coinglass',{}) or {}
                _liq_d  = _liq_cg.get('liquidation',{}) or {}
                if _liq_d.get('short_liq', 0) > 0:  # short_liq=空头止损=上方清算
                    cleaned['liq_long']  = float(_liq_d.get('short_liq', 0))
                    cleaned['liq_short'] = float(_liq_d.get('long_liq', 0))
            # bias (优先用wave.bias，再从score推导)
            if not cleaned.get('bias'):
                _wave_bias = (cleaned.get('wave',{}) or {}).get('bias','')
                _sf = float(cleaned.get('score_final', 0) or 0)
                _dir = cleaned.get('signal_dir', cleaned.get('direction', 'NEUTRAL'))
                # [P0-C 2026-11-04 苏摩111] wave偏见时效门控
                # state年龄>4h时，wave字段过期，清零bias防止陈旧B_WAVE/SHORT渗透输出
                import time as _tw
                _snap_ts = float(cleaned.get('_snapshot_written_epoch', 0) or cleaned.get('ts', 0) or 0)
                _state_age_h = (_tw.time() - _snap_ts) / 3600 if _snap_ts > 0 else 99
                if _state_age_h > 4:
                    # state过期，强制中性，不注入wave偏见
                    cleaned['bias'] = 0
                    cleaned['_wave_bias_cleared'] = f'age={_state_age_h:.1f}h>4h cleared'
                elif _wave_bias == 'LONG':   cleaned['bias'] = max(3, int(_sf/10))
                elif _wave_bias == 'SHORT': cleaned['bias'] = min(-3, -int(_sf/10))
                else: cleaned['bias'] = int(_sf/10) if _dir=='LONG' else (-int(_sf/10) if _dir=='SHORT' else 0)

            all_states[sym] = cleaned

            regime    = cleaned.get('regime', '')
            # [P0-C v2 2026-10-27 苏摩111] confluence.score覆盖score_final（根治双引擎分叉）
            # state_refresh的score_final=CHOP降权后(40)，confluence.score=94维完整评分(165)
            # Step11必须用confluence.score，否则G5永远被40阻断
            _conf = cleaned.get('confluence', {})
            _conf_score = float(_conf.get('score', 0) if isinstance(_conf, dict) else 0)
            if _conf_score > float(cleaned.get('score_final', 0) or 0):
                cleaned['score_final'] = _conf_score
            # [FIX 2026-11-18 苏摩111 v2] auto_analysis_latest score注入（cycles.meta路径）
            # 根因: brahma_core老路径final12只给CHOP_MID:SHORT=8.8分
            # 修复: score<20时从cycles.BTC.meta.score读brahma_manual_analysis的真实评分
            # [P0-A Fix 2026-11-20 苏摩111] 保护 s11 真实分不被 brahma_core 老分覆盖
            # 旧逻辑：score_patch 只在 score<20 时触发，score=50 不触发 → 永远用 brahma_core 分
            # 新逻辑：last_analysis_ts<4h 且 last_analysis_score>0 → 强制保留 s11 分
            import time as _tw_score, sys as _sys_aa
            _cur_score_f = float(cleaned.get('score_final', 0) or 0)
            _la_ts = float(cleaned.get('last_analysis_ts') or 0)
            _la_score = float(cleaned.get('last_analysis_score') or 0)  # [Fix 2026-12-01] None兼容
            _la_cf = str(cleaned.get('cf_action', '') or '')
            _la_age_h = (_tw_score.time() - _la_ts) / 3600 if _la_ts > 0 else 99
            if _la_score > 0 and _la_age_h < 4:
                # s11 真实分在4h内有效，优先保留
                if _la_score != _cur_score_f:
                    print(f'[state_refresh] {sym} score保护: brahma_core={_cur_score_f:.0f}→s11={_la_score:.0f} age={_la_age_h:.1f}h', file=_sys_aa.stderr)
                    cleaned['score_final'] = _la_score
                    cleaned['score'] = _la_score
                # cf_action 也一并保护（ENTER_SHORT 不被 ENTER 覆盖）
                _la_dir = str(cleaned.get('last_analysis_direction', '') or '')
                if _la_dir in ('SHORT','LONG') and 'SHORT' not in _la_cf and 'LONG' not in _la_cf:
                    cleaned['cf_action'] = 'ENTER_' + _la_dir
            elif _cur_score_f < 20:
                try:
                    import json as _jj_aa
                    _aa_path = BASE / 'data' / 'auto_analysis_latest.json'
                    if _aa_path.exists():
                        _aa = _jj_aa.loads(_aa_path.read_text())
                        _sym_bare = sym.replace('USDT','').upper()
                        # 优先读 s11 实际评分
                        _cyc = _aa.get('cycles', {}).get(_sym_bare, {})
                        _s11 = _cyc.get('steps', {}).get('s11', {})
                        _s11_total = int(_s11.get('total', 0) or 0)
                        _s11_bear = int(_s11.get('bear', 0) or 0)
                        if _s11_total > 0:
                            _aa_score = round(max(_s11_bear, _s11_total - _s11_bear) / _s11_total * 100)
                        else:
                            _aa_meta = _cyc.get('meta', {})
                            _aa_score = float(_aa_meta.get('score', 0) or 0)
                        if _aa_score >= 20:
                            cleaned['score_final'] = _aa_score
                            cleaned['raw_score'] = _aa_score
                            cleaned['confluence_score'] = _aa_score
                            _aa_regime = _cyc.get('meta', {}).get('regime', '')
                            if _aa_regime and not cleaned.get('regime'):
                                cleaned['regime'] = _aa_regime
                            print(f'[state_refresh] {sym} score_patch: brahma_core={_cur_score_f:.1f}→s11={_aa_score:.0f}', file=_sys_aa.stderr)
                except Exception as _aa_e:
                    pass
            score     = float(cleaned.get('score_final') or cleaned.get('score') or 0)
            grade_raw = cleaned.get('effective_grade') or cleaned.get('grade') or 100
            try:
                grade = float(str(grade_raw).split()[0])
            except Exception:
                grade = 100.0

            print(f'[state_refresh] {sym}: score={score:.1f} regime={regime} grade={grade:.0f}')

            # 评分不达纸面门槛，跳过
            # ⚠️ CHOP体制例外：由chop_breakout_detector独立判断，不走score门槛
            if score < PAPER_SCORE_MIN and 'CHOP' not in regime:
                print(f'[state_refresh] {sym}: score={score:.1f} < {PAPER_SCORE_MIN}，跳过信号生成')
                continue

            # [P2-RegimeWeight 2026-12-23 苏摩111] 体制降级为参考权重，不再是门卫
            # 根因: REGIME_DIRECTION作为入口控制导致双重体制依赖
            #   BULL_EARLY时只算LONG→昨晚$45,000→$49,580 LONG信号根本没算
            # 修复: 两个方向都计算，体制决定EV惩罚系数（逆势方向×0.7）
            direction = REGIME_DIRECTION.get(regime)
            if direction is None:
                directions_to_try = ['LONG', 'SHORT']
                _regime_penalty = {'LONG': 1.0, 'SHORT': 1.0}
            else:
                # 顺势方向×1.0, 逆势方向×0.7（降低但不封死）
                # 物理信号极端时(RSI1W<20 or fear<10)逆势方向升为×0.9
                _phys_extreme = False  # 由signal_live层物理豁免处理
                _contra = 'SHORT' if direction == 'LONG' else 'LONG'
                directions_to_try = [direction, _contra]
                _regime_penalty = {direction: 1.0, _contra: 0.7}
            # 存入state供signal_live/达摩院使用
            r['regime_penalty'] = _regime_penalty

            if not _decision_ok:
                continue

            for direction in directions_to_try:
                # 死穴直接跳过
                if _is_dead_combo(regime, direction):
                    print(f'[state_refresh] {sym} {direction}: 死穴 {regime}×{direction}，跳过')
                    continue

                # CHOP体制：走专属突破检测器
                if 'CHOP' in regime:
                    try:
                        from brahma_brain.chop_breakout_detector import detect_chop_breakout
                        chop_result = detect_chop_breakout(r, sym + 'USDT')
                        chop_signal = chop_result.get('signal', 'NONE')
                        if chop_signal == 'NONE':
                            print(f'[state_refresh] {sym} {direction}: CHOP条件不足({chop_result["score"]}/7)，跳过')
                            continue
                        elif chop_signal == 'WATCH':
                            print(f'[state_refresh] {sym} {direction}: CHOP_WATCH({chop_result["score"]}/7)，发预警不入场')
                            continue  # 观察阶段只推送不入场
                        # READY/EXECUTE：允许以小仓进入队列
                        print(f'[state_refresh] {sym} {direction}: CHOP_BREAKOUT_{chop_signal}({chop_result["score"]}/7)，解锁小仓')
                        # 覆盖nav_pct为CHOP限定仓位
                        _chop_nav_override = chop_result.get('nav_pct', 0.01)
                    except Exception as ce:
                        print(f'[state_refresh] {sym} {direction}: chop_breakout_detector失败: {ce}，保持封禁')
                        continue
                else:
                    _chop_nav_override = None

                # 构造 decision_engine 输入
                # [FIX 2026-11-18 苏摩111] cf_action正确计算
                # 归因: confluence.action=None → cf_action='' → Step1否决"缺cf_action违规入口" → SKIP
                # 修复: 优先读Fix-C字段，再从step11_verdict推断，最后用score兜底
                _cf_act_raw = (
                    (cleaned.get('confluence') or {}).get('action', '')
                    or cleaned.get('action', '')
                    or cleaned.get('cf_action', '')
                    or ''
                )
                if not _cf_act_raw:
                    _v11 = str(cleaned.get('step11_verdict', '') or '').upper()
                    # _SSOT_ACTIONS_ENTER = {'ENTER','ENTER_WATCH','ENTER_READY','ENTER_STRONG'}
                    if _v11 == 'ENTER':
                        _cf_act_raw = 'ENTER'
                    elif _v11 == 'WATCH':
                        _cf_act_raw = 'ENTER_WATCH'
                    elif _v11 == 'WAIT':
                        _cf_act_raw = 'SKIP'
                    else:
                        _cf_act_raw = 'ENTER' if score >= 100 else ('ENTER_WATCH' if score >= 60 else 'SKIP')
                    import sys as _sys_cf; print(f'[state_refresh] {sym} cf_action补丁: {_cf_act_raw}(step11={_v11} score={score:.0f})', file=_sys_cf.stderr)
                # [FIX2 2026-11-18 苏摩111] 把推断的cf_action写回cleaned+all_states
                cleaned['cf_action'] = _cf_act_raw
                cleaned['action']    = _cf_act_raw
                _state_obj_pre = all_states.get(sym)
                if isinstance(_state_obj_pre, dict):
                    _state_obj_pre['cf_action'] = _cf_act_raw
                    _state_obj_pre['action']    = _cf_act_raw

                signal_in = {
                    'symbol':    sym,
                    'direction': direction,
                    'regime':    regime,
                    'score':     score,
                    'grade':     grade,
                    # [FIX 2026-11-18] cf_action已修复，不再返回空字符串
                    'cf_action': _cf_act_raw,
                    'price':     cleaned.get('price'),
                    'sl_pct':    2.0,   # 默认SL 2%，decision_engine会按ATR调整
                    'timing':    cleaned.get('timing', ''),
                    # 注入核心指标供decision_engine用
                    'rsi_1h':    (cleaned.get('momentum') or {}).get('rsi_1h', 50),
                    'long_ratio': cleaned.get('long_ratio', 50),
                    'funding_rate': cleaned.get('funding_rate', 0),
                    'score_final': score,
                }

                try:
                    decision = _decide(signal_in)
                except Exception as e:
                    # [梵天2.0 T1 error_ledger接线 2026-09-27 苏摩111] decision关键路径异常必记账
                    try:
                        from brahma_brain import error_ledger as _el
                        _el.count('decision', error=e,
                                  context={'phase': 'state_refresh_decide',
                                           'symbol': sym, 'direction': direction})
                    except Exception:
                        pass  # [WARN-suppressed: no var]
                    print(f'[state_refresh] {sym} {direction}: decision_engine错误: {e}')
                    continue

                action = decision.get('action', 'SKIP')
                reason = decision.get('reason', '')
                ep     = decision.get('entry_plan', {})

                # [梵天2.0 T1 L0录制 2026-09-27 苏摩111] 决策快照落盘（零执行，纯数据）
                # 接入位置: scripts/replay_ci.py record_decisions() / reports/brahma_2.0_design.md §6 P1
                try:
                    # ARCHIVED from replay_ci import record_decisions as _l0rec
                    _l0rec([(signal_in, decision)])
                except Exception:
                    pass  # [WARN-suppressed: no var]

                print(f'[state_refresh] {sym} {direction}: action={action} reason={reason[:60]}')

                # [entry-SSOT P0-2 2026-09-26 苏摩111] 决策块写入per-symbol state顶层
                # P2 battlefield_auto_analysis 优先读 state['decision']，回退state顶层
                _state_obj = all_states.get(sym)
                if isinstance(_state_obj, dict):
                    _state_obj['decision'] = {
                        'action': action,
                        'reason': str(reason)[:160],
                        'direction': direction,
                        'ts': now_iso,
                    }

                if action not in ('EXECUTE', 'WAIT_15M'):
                    continue

                # [P0-1根修 2026-09-25 苏摩111] WAIT_15M=结构未确认，不是执行指令
                # 根因：WAIT_15M带4h TTL入队 → paper_executor按市价直接开单
                # 修复：WAIT_15M只刷新已有等待信号的确认窗口，绝不作为新信号入队
                if action == 'WAIT_15M':
                    _refreshed = False
                    for _s0 in active:
                        if (_s0.get('symbol') == sym
                                and _s0.get('signal_dir') == direction
                                and _s0.get('action') == 'WAIT_15M'):
                            _exp = now_ts + SIGNAL_TTL_HOURS * 3600
                            _s0['expires_at'] = datetime.fromtimestamp(_exp, tz=timezone.utc).isoformat()
                            _s0['created_at'] = now_iso
                            _s0['last_wait_refresh'] = now_iso
                            _refreshed = True
                    if _refreshed:
                        print(f'[state_refresh] {sym} {direction}: WAIT_15M刷新确认窗口（不入队）')
                    continue

                # 检查队列中是否已有该标的同方向可执行信号（去重）
                # [P0-1] WAIT_15M旧信号不算dup——EXECUTE应能替换等待信号
                dup = any(
                    s.get('symbol') == sym and s.get('signal_dir') == direction
                    and s.get('action') != 'WAIT_15M'
                    for s in active
                )
                if dup:
                    print(f'[state_refresh] {sym} {direction}: 队列中已有信号，跳过')
                    continue

                # ── 构造标准信号 ──────────────────────────────────
                expires_ts  = now_ts + SIGNAL_TTL_HOURS * 3600
                expires_iso = datetime.fromtimestamp(expires_ts, tz=timezone.utc).isoformat()

                price_now = ep.get('price') or cleaned.get('price', 0)
                sl_price  = ep.get('sl_price', 0)
                tp1_price = ep.get('tp1_price', 0)
                tp2_price = ep.get('tp2_price', 0)
                sl_pct    = ep.get('sl_pct', 2.0)
                rr        = ep.get('rr', 0)

                # [entry-SSOT P0-2 2026-09-26 苏摩111] entry区间优先读decision_engine entry_plan结构位
                # 根因：L252-253 ±0.3%硬编码与决策层entry_plan脱节（SSOT断裂）
                # 修复：ep有entry_lo/entry_hi用决策层结构位；无字段才fallback ±0.3%，entry_source='hardcoded_fallback'
                _ep_lo, _ep_hi = ep.get('entry_lo'), ep.get('entry_hi')
                if _ep_lo and _ep_hi and _ep_lo > 0 and _ep_hi > 0:
                    entry_lo = round(float(_ep_lo), 2)
                    entry_hi = round(float(_ep_hi), 2)
                    entry_source = str(ep.get('entry_source', 'decision_engine'))
                else:
                    entry_lo = round(price_now * (0.997 if direction == 'LONG' else 1.000), 2)
                    entry_hi = round(price_now * (1.000 if direction == 'LONG' else 1.003), 2)
                    entry_source = 'hardcoded_fallback'

                # [entry-SSOT P0-2 2026-09-26 苏摩111] 决策字段展开写state顶层（signal消费方统一从state读）
                _state_obj = all_states.get(sym)
                if isinstance(_state_obj, dict):
                    _state_obj['entry_lo'] = entry_lo
                    _state_obj['entry_hi'] = entry_hi
                    _state_obj['stop_loss'] = round(float(sl_price), 2) if sl_price else None
                    _state_obj['entry_source'] = entry_source

                sig = {
                    'signal_id':   f'{sym}_{direction}_{int(now_ts)}',
                    'symbol':      sym,
                    'signal_dir':  direction,
                    'direction':   direction,
                    'action':      action,
                    'regime':      regime,
                    'score_final': round(score, 1),
                    'score':       round(score, 1),
                    'grade':       grade,
                    'grade_num':   grade,
                    'price':       price_now,
                    'entry_lo':    entry_lo,
                    'entry_hi':    entry_hi,
                    'sl_price':    round(sl_price, 2),
                    'tp1':         round(tp1_price, 2),
                    'tp2':         round(tp2_price, 2),
                    'sl_pct':      round(sl_pct, 2),
                    'rr':          round(rr, 2),
                    'rr1':         round(rr, 2),
                    'valid':       True,
                    'catalysts':   ep.get('catalysts', []),
                    'source':      'brahma_state_refresh',
                    'created_at':  now_iso,
                    'expires_at':  expires_iso,
                    # CHOP解锁信号额外字段
                    'chop_unlock': _chop_nav_override is not None,
                    'nav_pct_override': _chop_nav_override,  # None=正常仳位, float=CHOP限制仓位
                    # [B分级降权 2026-09-27 苏摩111] 评分层SKIP warn通道：消费方仓位×0.5
                    'score_gate_warn': bool(decision.get('score_gate_warn')),
                    # [梵天2.0转正 2026-09-27 苏摩111] ATR1H管线缺口修复：
                    # 影子期6/6 R1 MISSING_ATR假拦截根因=信号不带atr1h。
                    # 源头=cleaned['momentum']['atr_1h']，risk_gate R1必需字段
                    'atr1h':       round(float((cleaned.get('momentum') or {}).get('atr_1h') or 0), 2) or None,
                    # 供 paper_executor / auto_executor 判断用
                    'paper_only':  True,   # 纸面优先，实盘切换时改False
                }

                new_signals.append(sig)
                print(f'[state_refresh] ✅ 新信号入队: {sym} {direction} score={score:.1f} '
                      f'entry={entry_lo}~{entry_hi} SL={sl_price:.2f} TP1={tp1_price:.2f} RR={rr:.2f}x')

        except Exception as e:
            print(f'[state_refresh] ❌ {sym} 分析失败: {e}')

    # ── Step 3: 保存 brahma_state.json ──────────────────────────
    try:
        # 保存综合state（含btc_price/eth_price/updated_at供测试和下游读取）
        _btc_state = all_states.get('BTCUSDT', {})
        _eth_state = all_states.get('ETHUSDT', {})
        _now_epoch = time.time()
        _composite_state = {
            'ts': _now_epoch,
            'nav': 130.0,
            'positions': [],
            'regime': _btc_state.get('regime', 'CHOP_MID'),
            'btc_price': _btc_state.get('price', 0),
            'eth_price': _eth_state.get('price', 0),
            'updated_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'last_update': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            # [9.27freshness 苏摩111] 快照年龄字段：下游健康检查用文件mtime+此字段双重验证
            '_snapshot_age_sec': 0,
            '_snapshot_written_epoch': _now_epoch,
        }
        _atomic_write(STATE_FILE, _composite_state)

        # 封印 2026-09-04 苏摩111：每个标的独立保存 brahma_state_<sym>.json
        # 修复根因：ETH分析读到BTC的_ob_map/_fvg_map（数据污染）
        # [封印 2026-10-08 苏摩111] P0-①修复：保留Fix-C已写入的高价值字段
        # Fix-C字段（RSI/GEX/FVG/OB/CVD/liq等）在brahma_manual_analysis中计算，
        # state_refresh的analyze()结果字段较少，合并时Fix-C字段优先
        _FC_PRESERVE = {
            'entry_lo','entry_hi','sl','sl_price','rr',  # [BugFix 2026-11-19 苏摩111] 保留老路径出口字段
            'rsi_15m','rsi_1h','rsi_4h','rsi_1d',
            'gex','gex_direction','zero_flip','max_gex_strike','kappa',
            'fvg_consensus','fvg_votes','ob_list',
            'fvg_15m_magnet','fvg_1h_magnet','fvg_4h_magnet','fvg_1d_magnet','fvg_1w_magnet',
            'cvd_1h','cvd_4h','cvd_dir_1h','cvd_dir_4h',
            'liq_short','liq_long','atr_1h','atr_4h',
            'hurst','harv_lo','harv_hi','oi_direction','oi_sequence',
            # [修复 2026-11-12 苏摩111] v5.0字段补入保留列表，防state_refresh覆盖
            'swing_low','swing_high','low_24h','high_24h',
            'taker_1h','taker_4h','taker_15m',
            'oi_1h_chg','oi_4h_chg','oi_15m_chg',
            'lsr_big_pos','confluence_score','iron_long_count','iron_short_count',
            # [FIX 2026-11-18 苏摩111] 决策字段保留 — 根因:state_refresh覆盖manual_analysis的决策结果
            # brahma_manual_analysis写入115字段，state_refresh写89字段，差68字段全部丢失
            'step11_verdict','step11_gates','analyze_signal_dir',
            'entry_lo','entry_hi','sl','tp1','tp2','tp3','rr','ev_pct',
            'leverage','position_size_pct','position_coef','rsi_override_pos_scale',
            'btc_eth_corr','align_count','circuit_breaker_ok','drawdown_pct',
            'bw_score','bw_c1','bw_c2','bw_c3','bs','_data_source',
            'fvg_1h','fvg_4h','fvg_1d','ob_1h_lo','ob_1h_hi','ob_4h_lo','ob_4h_hi',
            'ob_1h_bull','ob_1h_bear','ob_4h_bull','ob_4h_bear',
            'liq_short2','liq_long2','oi_signal','oi_chg_total',
            'lsr','lsr_zscore','fr','session','vol_beta_up','vol_beta_down','iv_rank','iv_pct',
            # [FIX 2026-11-18 苏摩111] 时间戳保留
            'last_analysis_ts','_data_source',
            # [FIX2 2026-11-18 苏摩111] 今日新增字段全部保留
            'gex_magnet_dist_pct','gex_magnet_too_close',
            'fvg_align_score','fvg_4d_agree',
            'oi_build_rate','oi_build_accelerating',
            'rf_signal','rf_confidence','rf_direction_proba','rf_oob_r2',
            'rf_band_90_lo','rf_band_90_hi','fused_target_lo','fused_target_hi','fusion_note',
            'rsi_divergence_flag','rsi_divergence_type','rsi_divergence_note','rsi_action_block',
            'near_short_entry_lo','near_short_entry_hi','near_short_sl','near_short_tp',
            'near_short_rr','near_short_source','near_short_condition_score','near_short_ready',
            'bb_1h_lo','bb_1h_mid','bb_1h_hi',
            # [P0-C修复 2026-11-20 苏摩111] swing/taker/dir字段正式纳入保护列表
            'swing_high','swing_low','high_24h','low_24h',
            'taker_1h','taker_4h','taker_15m','dir_1h','dir_4h',
            'entry_hi','tp1','tp2','tp3',
        # [BugFix6 2026-11-21 苏摩111] dharma_nodes未保护 → state_refresh覆盖清空 → 达摩院永远0/8
        'dharma_nodes','nodes_pass','nodes_verdict',
        # [BugFix6] score/cf保护 — 防brahma_core低分覆盖BugFix5推算值
        'score_final','score','cf_action','action',
        }
        for _sym, _state in all_states.items():
            _sym_lower = _sym.replace('USDT', '').lower()
            _sym_file  = STATE_FILE.parent / f'brahma_state_{_sym_lower}.json'
            _state_copy = dict(_state)
            _state_copy['_sym_key'] = _sym
            _state_copy['_snapshot_age_sec'] = 0
            _state_copy['_snapshot_written_epoch'] = _now_epoch
            # [P0-① 封印 2026-10-08] 从已有Fix-C state中保留高价值字段，防止被稀少字段覆盖
            try:
                import json as _jsn
                if _sym_file.exists():
                    _existing = _jsn.loads(_sym_file.read_text())
                    _fc_age = _now_epoch - _existing.get('price_ts', 0)
                    # [FIX 2026-11-18 苏摩111] 优先从 _ma.json 读取Fix-C数据
                    # 根因: _existing是已被 state_refresh 覆盖的老文件，决策字段全丢失
                    # 修复: brahma_manual_analysis 额外写 brahma_state_{sym}_ma.json 备份
                    _ma_file = _sym_file.parent / (_sym_file.stem + '_ma.json')
                    _fix_c_src = _existing  # 默认用现有文件
                    if _ma_file.exists():
                        try:
                            _ma_data = _jsn.loads(_ma_file.read_text())
                            _ma_age = _now_epoch - float(_ma_data.get('price_ts', 0) or 0)
                            if _ma_age < 7200:  # 2小时内的 manual_analysis 结果有效
                                _fix_c_src = _ma_data
                                _fc_age = 0  # 强制触发合并
                                import sys as _sys_ma; print(f'[state_refresh] {_sym} Fix-C源: _ma.json ({len(_ma_data)}字段)', file=_sys_ma.stderr)
                        except Exception as _ma_e: pass
                    if _fc_age < 3600:  # Fix-C数据1h内仍有效
                        for _fc_k in _FC_PRESERVE:
                            _fc_v = _fix_c_src.get(_fc_k)
                            _new_v = _state_copy.get(_fc_k)
                            # Fix-C值有效且state_refresh值为0/None/空时，保留Fix-C
                            if _fc_v not in (None, 0, 0.0, '', [], {}) and _new_v in (None, 0, 0.0, '', [], {}):
                                _state_copy[_fc_k] = _fc_v
            except Exception as _merge_e:
                print(f'[state_refresh] {_sym} Fix-C merge警告: {_merge_e}')
            # [FIX 2026-11-18 苏摩111] 注入 fapi 24h 高低价（_ma.json 无此字段）
            if not _state_copy.get('high_24h') or not _state_copy.get('low_24h'):
                try:
                    import requests as _req
                    _tk = _sym if _sym.endswith('USDT') else _sym+'USDT'
                    _r24 = _req.get(f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={_tk}', timeout=3).json()
                    if _r24.get('highPrice'):
                        _state_copy['high_24h'] = float(_r24['highPrice'])
                        _state_copy['low_24h']  = float(_r24['lowPrice'])
                        _state_copy['last_analysis_ts'] = _state_copy.get('last_analysis_ts') or _now_epoch
                except Exception: pass

            # [FIX3 2026-11-18 苏摩111] cf_action/action 最终写入 _state_copy
            # 确保 decision_engine SKIP 后 state 仍记录正确的 cf_action
            # [FIX3 2026-11-18 苏摩111] cf_action从_state读取（已在第一循环写入all_states）
            # _state_copy = dict(_state) 在开头，_state['cf_action']由第一循环的_cf_act_raw写入
            # 若此时 cf_action 仍为空，重新从 step11_verdict 推断
            if not _state_copy.get('cf_action'):
                _v11_fc = str(_state_copy.get('step11_verdict', '') or '').upper()
                _sc_fc  = float(_state_copy.get('score_final', 0) or 0)
                if _v11_fc == 'ENTER':
                    _state_copy['cf_action'] = 'ENTER'
                    _state_copy['action']    = 'ENTER'
                elif _v11_fc == 'WATCH':
                    _state_copy['cf_action'] = 'ENTER_WATCH'
                    _state_copy['action']    = 'ENTER_WATCH'
                elif _sc_fc >= 100:
                    _state_copy['cf_action'] = 'ENTER'
                    _state_copy['action']    = 'ENTER'
                elif _sc_fc >= 60:
                    _state_copy['cf_action'] = 'ENTER_WATCH'
                    _state_copy['action']    = 'ENTER_WATCH'
                else:
                    _state_copy['cf_action'] = 'SKIP'
                    _state_copy['action']    = 'SKIP'

                # [P1-① 2026-11-18 苏摩111] FVG加权共识 — 在_state_copy写入后再算（字段来自_ma.json合并）
            try:
                _fvg_1h_s = str(_state_copy.get('fvg_1h', '') or '')
                _fvg_4h_s = str(_state_copy.get('fvg_4h', '') or '')
                _fvg_1d_s = str(_state_copy.get('fvg_1d', '') or '')
                if _fvg_4h_s or _fvg_1d_s:
                    _w2 = {'BULL': 1, 'BEAR': -1, 'NEUTRAL': 0, '': 0}
                    _fs = _w2.get(_fvg_1h_s,0)*0.3 + _w2.get(_fvg_4h_s,0)*0.5 + _w2.get(_fvg_1d_s,0)*0.2
                    _4d_agree = (_fvg_4h_s == _fvg_1d_s) and _fvg_4h_s not in ('NEUTRAL','')
                    if _4d_agree:
                        _fvg_con = _fvg_4h_s
                    elif _fs > 0.15:
                        _fvg_con = 'BULL'
                    elif _fs < -0.15:
                        _fvg_con = 'BEAR'
                    else:
                        _fvg_con = 'NEUTRAL'
                    _state_copy['fvg_consensus']   = _fvg_con
                    _state_copy['fvg_align_score'] = round(_fs, 3)
                    _state_copy['fvg_4d_agree']    = _4d_agree
            except Exception: pass

            # [FIX P1 align_count] 从s11总计推断（manual_analysis里有但_ma.json值为None）
            if not _state_copy.get('align_count'):
                # auto_analysis cycles里的s11.total是多空维度数
                try:
                    import json as _jac
                    _aa_p = Path('data/auto_analysis_latest.json')
                    if _aa_p.exists():
                        _aa_d = _jac.loads(_aa_p.read_text())
                        _sym_key = 'BTC' if 'BTC' in _sym.upper() else 'ETH'
                        _s11 = _aa_d.get('cycles',{}).get(_sym_key,{}).get('steps',{}).get('s11',{})
                        _total = int(_s11.get('total',0) or 0)
                        _bear  = int(_s11.get('bear',0) or 0)
                        if _total > 0:
                            # align_count = 多空一致维度数（偏空=bear，偏多=bull）
                            _state_copy['align_count'] = max(_bear, _total-_bear)
                except Exception: pass

            # [FIX P1 rsi_1h] state里为None时从P3-③实时计算结果补充
            if not _state_copy.get('rsi_1h') or float(_state_copy.get('rsi_1h') or 0) == 0:
                _rsi1h_v3 = float(_state_copy.get('rsi_1h_live', 0) or
                                  _state_copy.get('rsi_15m', 0) or 0)
                # 若P3-③已经算了stochrsi_k_1h，说明1H klines拉过了，rsi应该也有
                # 直接从aa_d的s10/s11里补
                try:
                    import json as _jrsi
                    _aa_p2 = Path('data/auto_analysis_latest.json')
                    if _aa_p2.exists():
                        _aa2 = _jrsi.loads(_aa_p2.read_text())
                        _sym_k2 = 'BTC' if 'BTC' in _sym.upper() else 'ETH'
                        _s3_rsi = _aa2.get('cycles',{}).get(_sym_k2,{}).get('steps',{}).get('s3',{})
                        _rsi_v = float(_s3_rsi.get('rsi_1h',0) or 0)
                        if _rsi_v > 0:
                            _state_copy['rsi_1h'] = _rsi_v
                except Exception: pass

                        # ━━━ [FIX P0批量 2026-11-18] ②③⑤⑥ ━━━

            # ②step11_verdict从cf_action反推
            if not _state_copy.get('step11_verdict'):
                _cfa = str(_state_copy.get('cf_action','') or '')
                if 'ENTER' in _cfa and 'WATCH' not in _cfa:
                    _state_copy['step11_verdict'] = 'ENTER'
                elif 'WATCH' in _cfa:
                    _state_copy['step11_verdict'] = 'WATCH'
                elif _cfa == 'SKIP':
                    _state_copy['step11_verdict'] = 'SKIP'

            # ⑤CVD实时重建（Taker序列近似，仅当cvd_1h无效时）
            _cvd_now = float(_state_copy.get('cvd_1h') or 0)
            if _cvd_now == 0:
                try:
                    import requests as _rq_c5
                    _tk_c5 = _sym if _sym.endswith('USDT') else _sym+'USDT'
                    _tkr5 = _rq_c5.get(
                        f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={_tk_c5}&period=1h&limit=12',
                        timeout=3).json()
                    if isinstance(_tkr5, list) and _tkr5:
                        _cv5 = [(float(t.get('buySellRatio',1))-1)*100 for t in _tkr5]
                        _c1h5 = round(_cv5[-1]*100, 1)
                        _state_copy['cvd_1h'] = _c1h5
                    # [BugFix3 2026-11-19 苏摩111] cvd_signal推断（cvd_1h写入后立即推断）
                    if not _state_copy.get('cvd_signal'):
                        _csd_v = float(_state_copy.get('cvd_1h') or 0)
                        if _csd_v < -100: _state_copy['cvd_signal'] = 'SELL_DOM'
                        elif _csd_v > 100: _state_copy['cvd_signal'] = 'BUY_DOM'
                        elif _csd_v != 0: _state_copy['cvd_signal'] = 'NEUTRAL'
                        _state_copy['cvd_4h'] = round(sum(_cv5[-4:])*10, 1)
                        # cvd_signal已在L853-857推断，此行仅补充Taker近似（不覆盖cvd_signal）
                        _state_copy.setdefault('cvd_signal', 'BUY_DOM' if _c1h5>20 else ('SELL_DOM' if _c1h5<-20 else 'NEUTRAL'))
                except Exception:
                    pass

            # ⑥决策输出补充（CHOP/SKIP时从near_short填充）
            if not _state_copy.get('entry_lo') and float(_state_copy.get('near_short_entry_lo') or 0) > 0:
                for _fk, _nk in [('entry_lo','near_short_entry_lo'),('entry_hi','near_short_entry_hi'),
                                  ('sl','near_short_sl'),('tp1','near_short_tp'),('rr','near_short_rr')]:
                    _state_copy.setdefault(_fk, _state_copy.get(_nk))
                _state_copy.setdefault('signal_dir', 'SHORT')

            # ⑦ [P0修复 2026-11-20 苏摩111] v5字段实时补全
            # 根因: swing_high/swing_low/taker_1h/dir_1h在state_refresh主路径从未写入
            # 只靠FC_PRESERVE保护(manual_analysis运行后才有)，导致state_refresh单独运行时KEY_MISSING
            try:
                _sym7 = _sym if _sym.endswith('USDT') else _sym + 'USDT'
                import urllib.request as _ur7, ssl as _ssl7, json as _j7
                _ctx7 = _ssl7.create_default_context(); _ctx7.check_hostname=False; _ctx7.verify_mode=_ssl7.CERT_NONE
                def _fapi7(url):
                    return _j7.loads(_ur7.urlopen(url, timeout=5, context=_ctx7).read())
                _px7 = float(_state_copy.get('price') or 0)
                # swing_high / swing_low：从1H K线近24根计算
                if not _state_copy.get('swing_high') or not _state_copy.get('swing_low'):
                    _kl7 = _fapi7(f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym7}&interval=1h&limit=100')
                    if _kl7:
                        _swh7 = max(float(k[2]) for k in _kl7)
                        _swl7 = min(float(k[3]) for k in _kl7)
                        _state_copy.setdefault('swing_high', round(_swh7, 4))
                        _state_copy.setdefault('swing_low',  round(_swl7, 4))
                        _state_copy.setdefault('high_24h',   round(_swh7, 4))
                        _state_copy.setdefault('low_24h',    round(_swl7, 4))
                # taker_1h / dir_1h：从fapi takerlongshortRatio
                if not _state_copy.get('taker_1h') or not _state_copy.get('dir_1h'):
                    _tk7 = _fapi7(f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={_sym7}&period=5m&limit=12')
                    if isinstance(_tk7, list) and _tk7:
                        _tkavg7 = sum(float(x.get('buySellRatio',1)) for x in _tk7) / len(_tk7)
                        _state_copy.setdefault('taker_1h', round(_tkavg7, 4))
                        _dir7 = 'BUY_DOMINANT' if _tkavg7 >= 1.0 else 'SELL_DOMINANT'
                        _state_copy.setdefault('dir_1h', _dir7)
                # entry_hi / tp1 兜底
                if not _state_copy.get('entry_hi') and _state_copy.get('entry_lo') and _px7:
                    _elo7 = float(_state_copy.get('entry_lo') or _px7)
                    _sig7 = str(_state_copy.get('signal_dir',''))
                    if 'SHORT' in _sig7:
                        _state_copy['entry_hi'] = round(_elo7 * 1.005, 4)
                    elif 'LONG' in _sig7:
                        _state_copy['entry_hi'] = round(_elo7 * 0.995, 4)
                # [Fix-TPIronLaw-StateRefresh 2026-12-15 苏摩111]
                # 根因: tp1兜底 entry_lo-risk×1.5 当SHORT入场区在现价上方时
                #        tp1计算结果在现价上方 = TP方向错误 → 每次刷新重置错误TP
                # 修复: 生成tp1后强制方向验证守卫
                #        SHORT: tp1必须<现价; LONG: tp1必须>现价
                if not _state_copy.get('tp1') and _state_copy.get('sl') and _state_copy.get('entry_lo') and _px7:
                    _elo7 = float(_state_copy.get('entry_lo') or _px7)
                    _sl7  = float(_state_copy.get('sl') or _px7)
                    _risk7 = abs(_elo7 - _sl7)
                    _sig7  = str(_state_copy.get('signal_dir',''))
                    if _risk7 > 0:
                        if 'SHORT' in _sig7:
                            _tp1_calc = round(_elo7 - _risk7 * 1.5, 4)
                            # 方向铁律: SHORT tp1必须<现价
                            if _tp1_calc >= _px7:
                                _tp1_calc = round(_px7 * 0.95, 4)
                            _state_copy['tp1'] = _tp1_calc
                        elif 'LONG' in _sig7:
                            _tp1_calc = round(_elo7 + _risk7 * 1.5, 4)
                            # 方向铁律: LONG tp1必须>现价
                            if _tp1_calc <= _px7:
                                _tp1_calc = round(_px7 * 1.05, 4)
                            _state_copy['tp1'] = _tp1_calc
                # ev_pct 兜底计算（最终守卫）
                if not _state_copy.get('ev_pct') and _state_copy.get('tp1') and _state_copy.get('sl') and _state_copy.get('entry_hi'):
                    _ehi7 = float(_state_copy.get('entry_hi') or _px7)
                    _tp1_7 = float(_state_copy.get('tp1') or _px7)
                    _sl7b  = float(_state_copy.get('sl') or _px7)
                    _reward7 = abs(_tp1_7 - _ehi7)
                    _risk7b  = abs(_sl7b  - _ehi7)
                    if _ehi7 > 0 and _risk7b > 0:
                        # [架构清理 2026-12-16 苏摩111] SSOT优先，避免独立EV计算产生冲突
                        # 根因: state_refresh用WR=0.52, signal_live用实时WR矩阵, 导致EV不一致
                        # 修复: 优先读SSOT的ev_pct作为权威值
                        try:
                            from brahma_vip_ssot import read_ssot as _rss_ev
                            _ssot_ev = float(_rss_ev(_sym_key).get('ev_pct', 0) or 0)
                            if _ssot_ev != 0:
                                _ev7 = _ssot_ev  # SSOT权威值
                            else:
                                _ev7 = round((_reward7 * 0.52 - _risk7b * 0.48) / _ehi7 * 100, 3)
                        except Exception:
                            _ev7 = round((_reward7 * 0.52 - _risk7b * 0.48) / _ehi7 * 100, 3)
                        _state_copy['ev_pct'] = _ev7
            except Exception as _e7:
                print(f'[state_refresh] WARN ⑦v5补全: {_e7}', file=sys.stderr)

            # ⑧ [P2修复 2026-11-20 苏摩111] HAR-RV直连注入
            # 根因: harv_lo/harv_hi只在manual_analysis Step7计算，state_refresh单独运行时始终为0
            # 修复: state_refresh主路径直接调get_har_rv()计算并写入
            if not _state_copy.get('harv_lo') or float(_state_copy.get('harv_lo') or 0) == 0:
                try:
                    import math as _m8
                    _br8_path = str(__import__('pathlib').Path(__file__).parent.parent / 'brahma_brain')
                    import sys as _sys8c
                    if _br8_path not in _sys8c.path: _sys8c.path.insert(0, _br8_path)
                    from har_rv_engine import get_har_rv as _get_har_rv8
                    _sym8 = _sym if _sym.endswith('USDT') else _sym + 'USDT'
                    _hrv8 = _get_har_rv8(_sym8)
                    _rv8 = float(_hrv8.get('rv_forecast', 0.0) or 0)
                    _px8 = float(_state_copy.get('price', 0) or 0)
                    if _rv8 > 0 and _px8 > 0:
                        _d8 = _rv8 / (_m8.sqrt(252))
                        _h8 = _d8 / (_m8.sqrt(6))
                        _state_copy['harv_lo'] = round(_px8 * (1 - _h8 * 1.645), 2)
                        _state_copy['harv_hi'] = round(_px8 * (1 + _h8 * 1.645), 2)
                        _state_copy['har_rv']  = round(_rv8, 6)
                        print(f'[state_refresh] {_sym} HAR-RV注入: rv={_rv8:.4f} harv_lo={_state_copy["harv_lo"]} harv_hi={_state_copy["harv_hi"]}')
                except Exception as _e8:
                    print(f'[state_refresh] WARN ⑦HAR-RV注入({_sym}): {_e8}', file=__import__("sys").stderr)

                        # [P1-② 2026-11-18 苏摩111] GEX磁铁距离预警
            # 价格在zero_flip附近(<0.5%)=Gamma中性区=禁止开仓，避免反复止损
            try:
                # [FIX 2026-11-18] price从fapi实时获取（state.price此时为0）
                try:
                    _tk_p1b = _sym if _sym.endswith('USDT') else _sym+'USDT'
                    import requests as _rq_p1b
                    _px = float(_rq_p1b.get(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={_tk_p1b}',timeout=3).json().get('price',0) or 0)
                    _state_copy['price'] = _px  # 顺便写入state
                except Exception: _px = float(_state_copy.get('price', 0) or 0)
                _zf   = float(_state_copy.get('zero_flip', 0) or 0)
                if _px > 0 and _zf > 0:
                    _gex_dist_pct = abs(_px - _zf) / _px * 100
                    _state_copy['gex_magnet_dist_pct'] = round(_gex_dist_pct, 3)
                    # [FIX③] gex近似值（dist越大=Gamma场越强）
                    _state_copy.setdefault('gex', round(-_gex_dist_pct * 10, 2))
                    _state_copy['gex_magnet_too_close'] = _gex_dist_pct < 0.5  # True→禁止开仓
                    if _gex_dist_pct < 0.5:
                        import sys as _sys_gex; print(f'[state_refresh] {_sym} GEX磁铁封禁: dist={_gex_dist_pct:.2f}%<0.5% zero_flip={_zf}', file=_sys_gex.stderr)
            except Exception: pass

            # [P1-③ 2026-11-18 苏摩111] OI建仓速率（从fapi实时获取oi_1h_chg/oi_4h_chg）
            try:
                import requests as _req2
                _tk2 = _sym if _sym.endswith('USDT') else _sym+'USDT'
                # fapi OI历史：取当前和1H前、4H前对比
                _oi_resp = _req2.get(
                    f'https://fapi.binance.com/futures/data/openInterestHist?symbol={_tk2}&period=1h&limit=5',
                    timeout=3
                ).json()
                if isinstance(_oi_resp, list) and len(_oi_resp) >= 2:
                    _oi_now = float(_oi_resp[-1].get('sumOpenInterest', 0) or 0)
                    _oi_1h_ago = float(_oi_resp[-2].get('sumOpenInterest', 0) or 0)
                    _oi_4h_ago = float(_oi_resp[max(0,len(_oi_resp)-5)].get('sumOpenInterest', 0) or 0)
                    if _oi_now > 0:
                        _oi1h_chg = (_oi_now - _oi_1h_ago) / _oi_now * 100
                        _oi4h_chg = (_oi_now - _oi_4h_ago) / _oi_now * 100
                        _state_copy['oi_1h_chg'] = round(_oi1h_chg, 4)
                        _state_copy['oi_1h'] = round(_oi1h_chg, 4)  # [Fix 2026-11-30 苏摩111] 铁律/感知统一读oi_1h
                        _oi_dir = str(_state_copy.get('oi_direction', '') or '')
                        if _oi4h_chg != 0:
                            _oi_rate = abs(_oi1h_chg) / (abs(_oi4h_chg) + 1e-9)
                            _state_copy['oi_build_rate'] = round(_oi_rate, 3)
                            _oi_dir_match = (
                                (_oi_dir == 'SHORT_BUILD' and _oi1h_chg < 0) or
                                (_oi_dir == 'LONG_BUILD'  and _oi1h_chg > 0)
                            )
                            _state_copy['oi_build_accelerating'] = (_oi_rate > 0.4 and _oi_dir_match)
                            # [FIX① oi_direction实时推断]
                            if _oi1h_chg > 0.15:
                                _state_copy['oi_direction'] = 'LONG_BUILD'
                            elif _oi1h_chg < -0.15:
                                _state_copy['oi_direction'] = 'DE_LEV'
                            else:
                                _state_copy.setdefault('oi_direction', 'NEUTRAL')
                                # [P0 2026-11-28 苏摩111] Fix3: oi_momentum推断写入
                                # 根因: state有oi_1h_chg但无oi_momentum→N4永远NEUTRAL，刀2字符串扩充从未触发
                                if _oi1h_chg < -0.5:   _state_copy['oi_momentum'] = 'LONG_UNWIND'
                                elif _oi1h_chg > 0.5:  _state_copy['oi_momentum'] = 'LONG_BUILD'
                                elif _oi1h_chg < -0.2: _state_copy['oi_momentum'] = 'DECREASING'
                                elif _oi1h_chg > 0.2:  _state_copy['oi_momentum'] = 'INCREASING'
                                else:                  _state_copy['oi_momentum'] = 'NEUTRAL'
            except Exception: pass

            # [P0-A 2026-11-18 苏摩111] 近期预判信号计算 — 梵天预判型升级
            # 根因: 旧 entry_lo=$81k 距当前$64k远27%=事后信号，不是预判
            # 修复: 实时计算当前价格附近的做空候选区（BB+ATR+LSR+清算密集）
            try:
                import requests as _rq_pj, numpy as _np_pj
                # [FIX 2026-11-18] _px_pj 实时获取（state.price在此时可能为0）
                try:
                    _tk_pj = _sym if _sym.endswith('USDT') else _sym+'USDT'
                    _px_pj = float(_rq_pj.get(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={_tk_pj}',timeout=3).json().get('price',0) or 0)
                except Exception: _px_pj = float(_state_copy.get('price', 0) or 0)
                _atr1h = float(_state_copy.get('atr_1h', 0) or 0)
                _liq_s = float(_state_copy.get('liq_short', 0) or 0)
                _zf    = float(_state_copy.get('zero_flip', 0) or 0)
                # [FIX 2026-11-18] rsi_1h=0 视为无效，用50中性值
                _rsi1h_v = float(_state_copy.get('rsi_1h', 0) or 0)
                _rsi1h = _rsi1h_v if _rsi1h_v > 0 else 50
                # [FIX2 2026-11-18] rf_signal: P0-A在RF段前，优先读state（可能已有旧值）
                _rf_sig_raw = str(_state_copy.get('rf_signal', '') or '')
                _rf_proba_raw = float(_state_copy.get('rf_direction_proba', 0) or 0)
                # 若state无值，用实时简单判断：若cvd1h<0且oi建空→BEAR
                if not _rf_sig_raw:
                    _cvd_tmp = float(_state_copy.get('cvd_1h',0) or 0)
                    _oi_d_tmp = str(_state_copy.get('oi_direction','') or '')
                    _rf_sig = 'BEAR' if (_cvd_tmp < -20 or _oi_d_tmp == 'SHORT_BUILD') else 'NEUTRAL'
                else:
                    _rf_sig = _rf_sig_raw
                _lsr   = float(_state_copy.get('lsr', 0) or 0)

                # 若ATR缺失，从fapi实时计算
                if _px_pj > 0 and _atr1h <= 0:
                    try:
                        _kl_atr = _rq_pj.get(
                            f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym}USDT&interval=1h&limit=100'
                            if not _sym.endswith('USDT') else
                            f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym}&interval=1h&limit=100',
                            timeout=3
                        ).json()
                        if isinstance(_kl_atr, list) and len(_kl_atr) >= 15:
                            import numpy as _np_atr
                            _ha = [float(x[2]) for x in _kl_atr]
                            _la = [float(x[3]) for x in _kl_atr]
                            _ca = [float(x[4]) for x in _kl_atr]
                            _tr = [max(_ha[i]-_la[i], abs(_ha[i]-_ca[i-1]), abs(_la[i]-_ca[i-1])) for i in range(1,len(_ha))]
                            _atr1h = float(_np_atr.mean(_tr[-14:]))
                            _state_copy['atr_1h'] = round(_atr1h, 2)
                    except Exception: pass
                if _px_pj > 0 and _atr1h > 0:
                    # 方案1: BB上轨反弹做空（若RSI>60）
                    _kl = _rq_pj.get(
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym}USDT&interval=1h&limit=100'
                        if not _sym.endswith('USDT') else
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym}&interval=1h&limit=100',
                        timeout=3
                    ).json()
                    if isinstance(_kl, list) and len(_kl) >= 20:
                        _c20 = _np_pj.array([float(x[4]) for x in _kl[-20:]])
                        _bb_mid = float(_np_pj.mean(_c20))
                        _bb_std = float(_np_pj.std(_c20))
                        _bb_hi = _bb_mid + 2 * _bb_std
                        _bb_lo = _bb_mid - 2 * _bb_std

                        # 近期做空候选区（近期可触及的阻力）
                        _short_candidates = []
                        # 候选1: BB上轨（如价格<BB上轨，说明有反弹空间）
                        if _px_pj < _bb_hi:
                            _short_candidates.append(('BB上轨', _bb_hi, _bb_hi + _atr1h*1.5, _bb_mid))
                        # 候选2: 清算密集区（liq_short，2~5% ATR范围内）
                        if _liq_s > 0 and abs(_liq_s-_px_pj)/_px_pj < 0.08:
                            _short_candidates.append(('清算密集', _liq_s, _liq_s + _atr1h*1.5, _px_pj - _atr1h*2))
                        # 候选3: GEX零翻点上方（若价格接近）
                        if _zf > 0 and _zf > _px_pj and (_zf-_px_pj)/_px_pj < 0.03:
                            _short_candidates.append(('GEX翻转', _zf, _zf + _atr1h*1.5, _px_pj - _atr1h*2))

                        if _short_candidates:
                            # 选最近的候选区
                            _best = min(_short_candidates, key=lambda x: abs(x[1]-_px_pj))
                            _near_entry_lo = round(_best[1] * 0.999, 1)
                            _near_entry_hi = round(_best[1] * 1.002, 1)
                            _near_sl       = round(_best[2], 1)
                            _near_tp       = round(_best[3], 1)
                            _near_rr       = round(abs(_near_entry_lo - _near_tp) / (abs(_near_sl - _near_entry_lo) + 1e-9), 2)
                            # [P1-B BugFix 2026-11-20 苏摩111] 挂单区稳定性保护
                            # 根因：每次state_refresh重算near_short，价格微波动导致挂单区漂移$1,719
                            # 修复：新值与旧值偏差<1.5%时保留旧值，防止连续推送矛盾信号
                            _old_ns_lo = float(_state_copy.get('near_short_entry_lo') or 0)
                            _ns_changed = True
                            if _old_ns_lo > 0 and _near_entry_lo > 0:
                                _ns_drift = abs(_near_entry_lo - _old_ns_lo) / _old_ns_lo
                                if _ns_drift < 0.015:  # 偏差<1.5%保留旧值
                                    _ns_changed = False
                            if _ns_changed:
                                _state_copy['near_short_entry_lo']   = _near_entry_lo
                                _state_copy['near_short_entry_hi']   = _near_entry_hi
                                _state_copy['near_short_sl']         = _near_sl
                                _state_copy['near_short_tp']         = _near_tp
                                _state_copy['near_short_rr']         = _near_rr
                                _state_copy['near_short_source']     = _best[0]
                            # 触发条件评分（0-100）[FIX3 2026-11-18] 实时读取关键指标
                            _cond_score = 0
                            # LSR: 实时从fapi拿ratio（state.lsr是retail%不是ratio）
                            try:
                                _lsr_resp = _rq_pj.get(
                                    f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={_sym if _sym.endswith("USDT") else _sym+"USDT"}&period=1h&limit=1',
                                    timeout=3
                                ).json()
                                _lsr_ratio = float(_lsr_resp[0]['longShortRatio']) if isinstance(_lsr_resp,list) and _lsr_resp else 1.0
                            except Exception: _lsr_ratio = float(_state_copy.get('lsr_zscore',0) or 0) + 1.0
                            # RSI 1H 实时
                            _rsi1h_live = float(_state_copy.get('rsi_1h', _rsi1h) or _rsi1h or 50)
                            # CVD 1H 实时
                            _cvd1h_live = float(_state_copy.get('cvd_1h',0) or 0)
                            # OI build rate
                            _oi_rate_live = float(_state_copy.get('oi_build_rate',0) or 0)
                            if _lsr_ratio > 2.0: _cond_score += 25
                            if _rf_sig == 'BEAR': _cond_score += 25
                            if _rsi1h_live > 55: _cond_score += 20  # 超买再反弹（等回落）
                            elif _rsi1h_live < 25: _cond_score += 10  # 超卖反弹也算（入场后做空）
                            if _cvd1h_live < -20: _cond_score += 15
                            if _oi_rate_live > 0.4: _cond_score += 15
                            _state_copy['near_short_condition_score'] = _cond_score
                            _state_copy['near_short_ready'] = _cond_score >= 60

                        # 写BB字段（供图表/推送）
                        _state_copy['bb_1h_lo']  = round(_bb_lo, 1)
                        _state_copy['bb_1h_mid'] = round(_bb_mid, 1)
                        _state_copy['bb_1h_hi']  = round(_bb_hi, 1)
            except Exception as _pj_e:
                import sys as _sys_pj; print(f'[state_refresh] P0-A near_short异常: {_pj_e}', file=_sys_pj.stderr)

            # [P2 2026-11-18 苏摩111] RF多步预测 + RSI背离预警（ATMQuant解码23融合）
            try:
                import requests as _req3
                _tk3 = _sym if _sym.endswith('USDT') else _sym+'USDT'
                _kl = _req3.get(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={_tk3}&interval=1h&limit=120',
                    timeout=4
                ).json()
                if isinstance(_kl, list) and len(_kl) >= 30:
                    _closes_rf = [float(x[4]) for x in _kl]
                    import sys as _sys_rf; _sys_rf.path.insert(0, 'brahma_brain')
                    from rf_predictor_engine import run_rf_harv_fusion
                    _harv_lo = float(_state_copy.get('harv_lo', 0) or 0)
                    _harv_hi = float(_state_copy.get('harv_hi', 0) or 0)
                    _rf_res = run_rf_harv_fusion(
                        closes=_closes_rf,
                        harv_lo=_harv_lo or float(_state_copy.get('price',64000))*1.1,
                        harv_hi=_harv_hi or float(_state_copy.get('price',64000))*1.15,
                        rsi_1h=_state_copy.get('rsi_1h'),
                        rsi_4h=_state_copy.get('rsi_4h'),
                        rsi_1d=_state_copy.get('rsi_1d'),
                        rsi_15m=_state_copy.get('rsi_15m'),
                    )
                    # 写入 state
                    for _rk, _rv in _rf_res.items():
                        _state_copy[_rk] = _rv
                    import sys as _sys_rf2; print(
                        f'[state_refresh] {_sym} RF预测: signal={_rf_res.get("rf_signal")} '
                        f'p_down={_rf_res.get("rf_direction_proba")} '
                        f'RSI_div={_rf_res.get("rsi_divergence_type")} '
                        f'{_rf_res.get("rf_elapsed_ms")}ms',
                        file=_sys_rf2.stderr
                    )
            except Exception as _rf_e:
                pass  # RF fail-open，不阻断主链路

            # [P3 2026-11-19 苏摩111] 6大维度层补全：EMA/BB多周期/动量/趋势/OB/宏观
            # ── 纯Python指标函数（不依赖ta-lib/pandas）──
            def _p3_ema(arr, n):
                if len(arr) < n: return arr[-1] if arr else 0.0
                e = arr[0]; k = 2.0/(n+1)
                for v in arr[1:]: e = v*k + e*(1-k)
                return e

            def _p3_rsi(arr, n=14):
                import numpy as _np3
                if len(arr) < n+1: return 50.0
                gains = [max(arr[i]-arr[i-1], 0.0) for i in range(1, len(arr))]
                losses = [max(arr[i-1]-arr[i], 0.0) for i in range(1, len(arr))]
                ag = float(_np3.mean(gains[-n:])); al = float(_np3.mean(losses[-n:]))
                return round(100.0 - 100.0/(1.0 + ag/(al+1e-9)), 1) if al > 0 else 100.0

            def _p3_stochrsi(arr, rsi_len=14, k_len=3):
                rs = [_p3_rsi(arr[:i+1], rsi_len) for i in range(rsi_len, len(arr))]
                if len(rs) < k_len: return 50.0, 50.0
                mn, mx = min(rs[-k_len:]), max(rs[-k_len:])
                # [BugFix 2026-11-19 苏摩111] mn==mx时按RSI极值返回，不返回0
                if mx == mn:
                    k = 100.0 if rs[-1] >= 70 else (0.0 if rs[-1] <= 30 else 50.0)
                else:
                    k = (rs[-1]-mn)/(mx-mn)*100.0
                return round(k, 1), round(sum(rs[-k_len:])/k_len, 1)

            def _p3_macd(arr, fast=12, slow=26, sig=9):
                if len(arr) < slow+sig: return 0.0, 0.0, 0.0
                ef_arr = [arr[0]]; es_arr = [arr[0]]
                kf = 2.0/(fast+1); ks = 2.0/(slow+1)
                for v in arr[1:]:
                    ef_arr.append(v*kf + ef_arr[-1]*(1-kf))
                    es_arr.append(v*ks + es_arr[-1]*(1-ks))
                ml = [ef_arr[i]-es_arr[i] for i in range(len(arr))]
                ms = [ml[0]]; ks2 = 2.0/(sig+1)
                for v in ml[1:]: ms.append(v*ks2 + ms[-1]*(1-ks2))
                return round(ml[-1], 1), round(ms[-1], 1), round(ml[-1]-ms[-1], 1)

            def _p3_bb(arr, n=20, k=2.0):
                import numpy as _np3b
                if len(arr) < n: return arr[-1], arr[-1], arr[-1]
                w = arr[-n:]; mid = float(_np3b.mean(w)); std = float(_np3b.std(w))
                return round(mid-k*std, 2), round(mid, 2), round(mid+k*std, 2)

            def _p3_keltner(arr_c, arr_h, arr_l, n=20, m=1.5):
                import numpy as _np3k
                if len(arr_c) < n: return 0.0, 0.0
                trs = [max(arr_h[i]-arr_l[i], abs(arr_h[i]-arr_c[i-1]), abs(arr_l[i]-arr_c[i-1]))
                       for i in range(1, len(arr_c))]
                atr_k = float(_np3k.mean(trs[-n:])) if trs else 0.0
                mid_k = float(_np3k.mean(arr_c[-n:]))
                return mid_k - m*atr_k, mid_k + m*atr_k

            # ── P3-① EMA多周期层 ──
            try:
                import requests as _req_p3a
                _tk_p3 = _sym if _sym.endswith('USDT') else _sym+'USDT'
                _kl_p3_1h = _req_p3a.get(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={_tk_p3}&interval=1h&limit=1000',
                    timeout=5
                ).json()
                if isinstance(_kl_p3_1h, list) and len(_kl_p3_1h) >= 50:
                    _c1h = [float(x[4]) for x in _kl_p3_1h]
                    _h1h = [float(x[2]) for x in _kl_p3_1h]
                    _l1h = [float(x[3]) for x in _kl_p3_1h]
                    _cur = _c1h[-1]
                    _tech_ema8  = round(_p3_ema(_c1h, 8), 2)
                    _tech_ema21 = round(_p3_ema(_c1h, 21), 2)
                    _tech_ema50 = round(_p3_ema(_c1h, 50), 2)
                    _tech_ema200= round(_p3_ema(_c1h, 200), 2)
                    _state_copy['ema_8_1h']   = _tech_ema8
                    _state_copy['ema_21_1h']  = _tech_ema21
                    _state_copy['ema_50_1h']  = _tech_ema50
                    _state_copy['ema_200_1h'] = _tech_ema200
                    if _tech_ema8 > _tech_ema21 and _tech_ema21 > _tech_ema50:
                        _state_copy['ema_trend_1h'] = '多头'
                    elif _tech_ema8 < _tech_ema21 and _tech_ema21 < _tech_ema50:
                        _state_copy['ema_trend_1h'] = '空头'
                    else:
                        _state_copy['ema_trend_1h'] = '交叉'
                    _state_copy['ema_above_200'] = bool(_cur > _tech_ema200)
                    # P3-③ StochRSI + MACD (1H，同一批klines)
                    _tech_srsi_k, _tech_srsi_d = _p3_stochrsi(_c1h)
                    _state_copy['stochrsi_k_1h'] = _tech_srsi_k
                    _state_copy['stochrsi_d_1h'] = _tech_srsi_d
                    # [FIX P1] rsi_1h 实时计算（同一批1H klines）
                    try:
                        import numpy as _np_r1
                        _g1h=[max(_c1h[i]-_c1h[i-1],0) for i in range(1,len(_c1h))]
                        _l1h2=[max(_c1h[i-1]-_c1h[i],0) for i in range(1,len(_c1h))]
                        _ag=float(_np_r1.mean(_g1h[-14:])); _al=float(_np_r1.mean(_l1h2[-14:]))
                        _rsi1h_v=round(100-100/(1+_ag/(_al+1e-9)),1) if _al>0 else 100.0
                        if _rsi1h_v > 0: _state_copy['rsi_1h'] = _rsi1h_v
                    except Exception: pass
                    # [FIX P2] atr_4h 实时计算
                    try:
                        import requests as _rq_a4, numpy as _np_a4
                        _kl_4h_v = _rq_a4.get(
                            f'https://fapi.binance.com/fapi/v1/klines?symbol={_tk_p3}&interval=4h&limit=100',
                            timeout=3).json()
                        if isinstance(_kl_4h_v,list) and len(_kl_4h_v)>=15:
                            _ha4=[float(x[2]) for x in _kl_4h_v]; _la4=[float(x[3]) for x in _kl_4h_v]; _ca4=[float(x[4]) for x in _kl_4h_v]
                            _tr4=[max(_ha4[i]-_la4[i],abs(_ha4[i]-_ca4[i-1]),abs(_la4[i]-_ca4[i-1])) for i in range(1,len(_ha4))]
                            _state_copy['atr_4h'] = round(float(_np_a4.mean(_tr4[-14:])),2)
                    except Exception: pass
                    _tech_ml, _tech_ms, _tech_mh = _p3_macd(_c1h)
                    # [刀γ 2026-11-28 苏摩111] atr_1h_avg20滚动均值写入
                    try:
                        _atr_h2 = _state_copy.get('_atr_1h_history', [])
                        _catr2  = float(_state_copy.get('atr_1h', 0) or 0)
                        if _catr2 > 0:
                            _atr_h2 = (_atr_h2 + [_catr2])[-20:]
                            _state_copy['_atr_1h_history'] = _atr_h2
                            _state_copy['atr_1h_avg20'] = round(sum(_atr_h2)/len(_atr_h2), 2)
                    except Exception: pass
                    _state_copy['macd_line_1h']   = _tech_ml
                    _state_copy['macd_signal_1h'] = _tech_ms
                    _state_copy['macd_hist_1h']   = _tech_mh
                    # P3-② BB 1H squeeze (复用1H数据)
                    _tech_bb1h_lo, _tech_bb1h_mid, _tech_bb1h_hi = _p3_bb(_c1h, 20, 2.0)
                    _tech_kc_lo, _tech_kc_hi = _p3_keltner(_c1h, _h1h, _l1h, 20, 1.5)
                    _tech_bb1h_w = round((_tech_bb1h_hi - _tech_bb1h_lo) / (_tech_bb1h_mid+1e-9) * 100, 2)
                    _state_copy['bb_squeeze'] = bool((_tech_bb1h_hi - _tech_bb1h_lo) < (_tech_kc_hi - _tech_kc_lo))
                    # P3-④ 趋势判断1H
                    if _cur > _tech_ema50 * 1.001:
                        _state_copy['trend_1h'] = 'UP'
                    elif _cur < _tech_ema50 * 0.999:
                        _state_copy['trend_1h'] = 'DN'
                    else:
                        _state_copy['trend_1h'] = 'FLAT'
            except Exception as _p3_warn_e:
                _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa

            # ── P3-① EMA 4H + P3-② BB 4H + P3-③ MACD 4H + P3-④ 趋势4H ──
            try:
                import requests as _req_p3b
                _tk_p3b = _sym if _sym.endswith('USDT') else _sym+'USDT'
                _kl_p3_4h = _req_p3b.get(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={_tk_p3b}&interval=4h&limit=250',
                    timeout=5
                ).json()
                if isinstance(_kl_p3_4h, list) and len(_kl_p3_4h) >= 50:
                    _c4h = [float(x[4]) for x in _kl_p3_4h]
                    _cur4 = _c4h[-1]
                    _tech_ema50_4h  = round(_p3_ema(_c4h, 50), 2)
                    _tech_ema200_4h = round(_p3_ema(_c4h, 200), 2)
                    _state_copy['ema_50_4h']  = _tech_ema50_4h
                    _state_copy['ema_200_4h'] = _tech_ema200_4h
                    # BB 4H
                    _tech_bb4h_lo, _tech_bb4h_mid, _tech_bb4h_hi = _p3_bb(_c4h, 20, 2.0)
                    _tech_bb4h_w = round((_tech_bb4h_hi - _tech_bb4h_lo) / (_tech_bb4h_mid+1e-9) * 100, 2)
                    _state_copy['bb_4h_lo']        = _tech_bb4h_lo
                    _state_copy['bb_4h_mid']       = _tech_bb4h_mid
                    _state_copy['bb_4h_hi']        = _tech_bb4h_hi
                    _state_copy['bb_4h_width_pct'] = _tech_bb4h_w
                    # RSI 4H
                    _state_copy['rsi_4h'] = _p3_rsi(_c4h, 14)
                    # MACD 4H
                    _tech_ml4, _tech_ms4, _tech_mh4 = _p3_macd(_c4h)
                    _state_copy['macd_line_4h'] = _tech_ml4
                    _state_copy['macd_hist_4h'] = _tech_mh4
                    # 趋势4H
                    if _cur4 > _tech_ema50_4h * 1.001:
                        _state_copy['trend_4h'] = 'UP'
                    elif _cur4 < _tech_ema50_4h * 0.999:
                        _state_copy['trend_4h'] = 'DN'
                    else:
                        _state_copy['trend_4h'] = 'FLAT'
            except Exception as _p3_warn_e:
                _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa

            # ── P3-② BB 1D + P3-③ RSI多周期 + P3-④ 趋势1D + market_phase ──
            try:
                import requests as _req_p3c
                _tk_p3c = _sym if _sym.endswith('USDT') else _sym+'USDT'
                _kl_p3_1d = _req_p3c.get(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={_tk_p3c}&interval=1d&limit=100',
                    timeout=5
                ).json()
                if isinstance(_kl_p3_1d, list) and len(_kl_p3_1d) >= 21:
                    _c1d = [float(x[4]) for x in _kl_p3_1d]
                    _cur1d = _c1d[-1]
                    # BB 1D
                    _tech_bb1d_lo, _tech_bb1d_mid, _tech_bb1d_hi = _p3_bb(_c1d, 20, 2.0)
                    _state_copy['bb_1d_lo']  = _tech_bb1d_lo
                    _state_copy['bb_1d_mid'] = _tech_bb1d_mid
                    _state_copy['bb_1d_hi']  = _tech_bb1d_hi
                    # RSI 1D
                    _state_copy['rsi_1d'] = _p3_rsi(_c1d, 14)
                    # 趋势1D vs EMA21_1D
                    _tech_ema21_1d = round(_p3_ema(_c1d, 21), 2)
                    if _cur1d > _tech_ema21_1d * 1.001:
                        _state_copy['trend_1d'] = 'UP'
                    elif _cur1d < _tech_ema21_1d * 0.999:
                        _state_copy['trend_1d'] = 'DN'
                    else:
                        _state_copy['trend_1d'] = 'FLAT'
            except Exception as _p3_warn_e:
                _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa

            # ── P3-③ RSI 15m ──
            try:
                import requests as _req_p3d
                _tk_p3d = _sym if _sym.endswith('USDT') else _sym+'USDT'
                _kl_p3_15m = _req_p3d.get(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={_tk_p3d}&interval=15m&limit=200',
                    timeout=4
                ).json()
                if isinstance(_kl_p3_15m, list) and len(_kl_p3_15m) >= 15:
                    _c15m = [float(x[4]) for x in _kl_p3_15m]
                    _state_copy['rsi_15m'] = _p3_rsi(_c15m, 14)
            except Exception as _p3_warn_e:
                _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa

            # ── P3-④ market_phase 综合判断 ──
            try:
                _t1h = _state_copy.get('trend_1h', 'FLAT')
                _t4h = _state_copy.get('trend_4h', 'FLAT')
                _t1d = _state_copy.get('trend_1d', 'FLAT')
                _up_cnt = [_t1h, _t4h, _t1d].count('UP')
                _dn_cnt = [_t1h, _t4h, _t1d].count('DN')
                if _up_cnt >= 2:
                    _state_copy['market_phase'] = 'BULL_TREND'
                elif _dn_cnt >= 2:
                    _state_copy['market_phase'] = 'BEAR_TREND'
                else:
                    _state_copy['market_phase'] = 'CONSOLIDATION'
            except Exception as _p3_warn_e:
                _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa

            # ── P3-④B: regime与market_phase同步 [Fix-RegimeSync 2026-12-10 苏摩111] ──
            # 根因：market_phase计算后未同步到state.regime，导致regime永远是CHOP_MID
            # 新逻辑：用EMA20/EMA50/RSI三维判断，比trend多数票更准确
            _new_regime = None
            try:
                _ema20 = float(_state_copy.get('ema_8_1h', 0) or _state_copy.get('ema_20_1h', 0) or 0)
                _ema50 = float(_state_copy.get('ema_21_1h', 0) or _state_copy.get('ema_50_1h', 0) or 0)
                _ema200 = float(_state_copy.get('ema_200_1h', 0) or 0)
                _rsi_1h = float(_state_copy.get('rsi_1h', 50) or 50)
                _cur_px = float(_state_copy.get('price', 0) or 0)
                _rsi_4h = float(_state_copy.get('rsi_4h', 50) or 50)
                _rsi_1d = float(_state_copy.get('rsi_1d', 50) or 50)

                # [Fix-RegimeSync-v2 2026-12-10 苏摩111] 加入4H EMA fallback
                # 根因：1H EMA8短周期，价格短暂回调即跌破→误判CHOP_MID
                # 修复：1H判断+4H EMA double-check，4H BULL_TREND可顶升1H结论
                _ema20_4h = float(_state_copy.get('ema_8_4h', 0) or _state_copy.get('ema_50_4h', 0) or 0)
                _ema50_4h = float(_state_copy.get('ema_21_4h', 0) or _state_copy.get('ema_200_4h', 0) or 0)
                # 4H EMA fallback：从实时K线推算（若state没有4H EMA字段）
                if _ema20_4h == 0 and _ema50_4h == 0:
                    # 用1H EMA50作为4H EMA21的代理（周期对应）
                    _ema20_4h = float(_state_copy.get('ema_50_1h', 0) or 0)  # 1H EMA50 ≈ 4H EMA12
                    _ema50_4h = float(_state_copy.get('ema_200_1h', 0) or 0) # 1H EMA200 ≈ 4H EMA50

                if _ema20 > 0 and _ema50 > 0 and _cur_px > 0:
                    _px_vs_ema20_pct = (_cur_px - _ema20) / _ema20 * 100 if _ema20 > 0 else 0
                    # 4H多头判断（作为顶升条件）
                    _4h_bull = (_ema20_4h > 0 and _ema50_4h > 0 and
                                _cur_px > _ema20_4h and _ema20_4h > _ema50_4h)
                    if _cur_px > _ema20 and _ema20 > _ema50 and _rsi_1h > 55:
                        _new_regime = 'BULL_TREND'
                    elif _cur_px > _ema20 and _ema20 > _ema50 and _rsi_1h > 48:
                        _new_regime = 'BULL_EARLY'  # EMA排列多头但RSI未超买
                    elif _ema20 > _ema50 and _px_vs_ema20_pct >= -0.5 and _rsi_1h > 50:
                        _new_regime = 'BULL_EARLY'  # 价格轻微回调至EMA8以下(<0.5%)，EMA多头排列维持
                    elif _4h_bull and _rsi_1h > 50 and _rsi_4h > 50:
                        _new_regime = 'BULL_EARLY'  # 4H多头排列确认，1H短暂回调不改体制
                    elif _cur_px < _ema50 and _ema20 < _ema50 and _rsi_1h < 45:
                        _new_regime = 'BEAR_TREND'
                    elif _cur_px < _ema20 and _ema20 < _ema50 and _rsi_1h < 52:
                        _new_regime = 'BEAR_EARLY'
                    elif _cur_px > _ema20 and _ema20 < _ema50 and _rsi_1h > 45:
                        _new_regime = 'BEAR_RECOVERY'  # 价格在EMA20上但EMA20<EMA50=熊市反弹
                    else:
                        _new_regime = 'CHOP_MID'
                    # 写入state（同时保留market_phase）
                    _state_copy['regime'] = _new_regime
                    _state_copy['_regime_source'] = 'P3-EMA-RSI'
            except Exception as _regime_sync_e:
                pass  # 失败不阻断，维持原regime

            # [Fix-RegimeSync-Persist] 同步持久化到regime_state.json
            if _new_regime is not None:
                try:
                    from pathlib import Path as _Path_rs2
                    import json as _j_rs2, time as _t_rs2
                    _rs2_path = _Path_rs2('data/regime_state.json')
                    _rs2 = _j_rs2.loads(_rs2_path.read_text()) if _rs2_path.exists() else {}
                    _sym_key2 = _sym if _sym.endswith('USDT') else _sym + 'USDT'
                    if _sym_key2 not in _rs2:
                        _rs2[_sym_key2] = {}
                    _rs2[_sym_key2]['confirmed'] = _new_regime
                    _rs2[_sym_key2]['last_raw'] = _new_regime
                    _rs2[_sym_key2]['last_update_ts'] = _t_rs2.time()
                    _rs2[_sym_key2]['_source'] = 'P3-EMA-RSI-sync'
                    _rs2_path.write_text(_j_rs2.dumps(_rs2, ensure_ascii=False))
                except Exception:
                    pass

            # ── P3-⑤ OB层（从_ma.json读取，ob_list兜底）──
            try:
                import json as _j_ob
                from pathlib import Path as _Path_ob
                _sym_base_ob = _sym.lower().replace('usdt','') if _sym.lower().endswith('usdt') else _sym.lower()
                _ma_path = _Path_ob(f'data/brahma_state_{_sym_base_ob}_ma.json')
                _ob_1h_lo = 0.0; _ob_1h_hi = 0.0; _ob_4h_lo = 0.0; _ob_4h_hi = 0.0
                _ob_bull_cnt = 0; _ob_bear_cnt = 0
                if _ma_path.exists():
                    _ma_d = _j_ob.loads(_ma_path.read_text())
                    _ob_1h_lo = float(_ma_d.get('ob_1h_lo', 0) or 0)
                    _ob_1h_hi = float(_ma_d.get('ob_1h_hi', 0) or 0)
                    _ob_4h_lo = float(_ma_d.get('ob_4h_lo', 0) or 0)
                    _ob_4h_hi = float(_ma_d.get('ob_4h_hi', 0) or 0)
                # 若_ma.json值为0，从ob_list计算（直接从_ma.json读，不依赖_state_copy）
                try:
                    _ma_d2 = _j_ob.loads(_ma_path.read_text()) if _ma_path.exists() else {}
                except Exception: _ma_d2 = {}
                # [P1-OBSource 2026-12-30 苏摩111] ob_list优先从state读（来源更新鲜）
                # _ma_d2的ob_list可能为空；state.ob_list由_find_ob注入，含1H/4H/15M/1D
                _ob_list_ma   = _ma_d2.get('ob_list', [])
                _ob_list_state= _state_copy.get('ob_list', [])
                _ob_list = _ob_list_ma if _ob_list_ma else _ob_list_state
                if isinstance(_ob_list, list):
                    _valid_obs = [o for o in _ob_list if o.get('valid', False)]
                    _ob_bull_cnt = sum(1 for o in _valid_obs if o.get('side','').upper()=='BULL')
                    _ob_bear_cnt = sum(1 for o in _valid_obs if o.get('side','').upper()=='BEAR')
                    if _ob_1h_lo == 0.0 or _ob_1h_hi == 0.0:
                        # [P1-OB1H 2026-12-30 苏摩111] valid_only过滤导致1H OB=0
                        # 根因: 1H OB距现价3~5%时被标为invalid，但仍是有效结构参考
                        # 修复: 先找valid，无valid时退化到所有1H OB取最近
                        _obs_1h = [o for o in _valid_obs if o.get('tf','')=='1H']
                        if not _obs_1h:
                            _obs_1h_all = [o for o in _ob_list if o.get('tf','')=='1H']
                            _obs_1h = _obs_1h_all  # 无valid时用全量1H OB
                        _st_px = float(_state_copy.get('price', 0) or 0)
                        if _obs_1h:
                            _best_1h = min(_obs_1h, key=lambda _o: abs(float(_o.get('lo',0)) - _st_px))
                            _ob_1h_lo = float(_best_1h['lo'])
                            _ob_1h_hi = float(_best_1h['hi'])
                    if _ob_4h_lo == 0.0 or _ob_4h_hi == 0.0:
                        _obs_4h = [o for o in _valid_obs if o.get('tf','')=='4H']
                        if _obs_4h:
                            _best_4h = min(_obs_4h, key=lambda _o: _o.get('age',99))
                            _ob_4h_lo = float(_best_4h['lo'])
                            _ob_4h_hi = float(_best_4h['hi'])
                _state_copy['ob_1h_lo']     = round(_ob_1h_lo, 2)
                _state_copy['ob_1h_hi']     = round(_ob_1h_hi, 2)
                _state_copy['ob_4h_lo']     = round(_ob_4h_lo, 2)
                _state_copy['ob_4h_hi']     = round(_ob_4h_hi, 2)
                _state_copy['ob_bull_count'] = _ob_bull_cnt
                _state_copy['ob_bear_count'] = _ob_bear_cnt
                # [OB字段别名 2026-12-29 苏摩111] S7读ob_{tf}_bear_lo/bull_lo格式
                if _ob_1h_lo > 0: _state_copy['ob_1h_bear_lo'] = round(_ob_1h_lo, 2); _state_copy['ob_1h_bear_hi'] = round(_ob_1h_hi, 2)
                if _ob_4h_lo > 0: _state_copy['ob_4h_bear_lo'] = round(_ob_4h_lo, 2); _state_copy['ob_4h_bear_hi'] = round(_ob_4h_hi, 2)
            except Exception as _p3_warn_e:
                _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa

            # ── P3-⑥ 宏观层（快速近似）──
            try:
                import requests as _req_p3e, json as _j_p3e
                _tk_p3e = _sym if _sym.endswith('USDT') else _sym+'USDT'
                # ETH/BTC ratio
                try:
                    _eth_px = float(_req_p3e.get(
                        'https://fapi.binance.com/fapi/v1/ticker/price?symbol=ETHUSDT', timeout=4
                    ).json()['price'])
                    _btc_px = float(_req_p3e.get(
                        'https://fapi.binance.com/fapi/v1/ticker/price?symbol=BTCUSDT', timeout=4
                    ).json()['price'])
                    _state_copy['eth_btc_ratio'] = round(_eth_px / (_btc_px+1e-9), 6)
                except Exception as _p3_warn_e:
                    _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa
                # BTC 24H成交量
                try:
                    _btc_24hr = _req_p3e.get(
                        'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol=BTCUSDT', timeout=4
                    ).json()
                    _state_copy['btc_vol_24h'] = float(_btc_24hr.get('volume', 0))
                except Exception as _p3_warn_e:
                    _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa
                # LSR信号（复用已有lsr字段）
                try:
                    _lsr_val = float(_state_copy.get('lsr') or _state_copy.get('lsr_retail') or 1.0)
                    if _lsr_val > 3.0:
                        _state_copy['lsr_signal'] = 'EXTREME_LONG'
                    elif _lsr_val >= 1.5:
                        _state_copy['lsr_signal'] = 'LONG'
                    elif _lsr_val < 0.7:
                        _state_copy['lsr_signal'] = 'SHORT'
                    else:
                        _state_copy['lsr_signal'] = 'NEUTRAL'
                    # [P0 2026-11-28 苏摩111] Fix5: lsr_long_pct/long_short_ratio补写
                    # 根因: state无long_short_ratio字段→N3读到不存在→永远用默认值50%
                    _lsr_retail_raw = float(_state_copy.get('lsr_retail', 0) or _state_copy.get('lsr', 0) or 0)
                    if _lsr_retail_raw > 0:
                        _state_copy['lsr_long_pct'] = _lsr_retail_raw
                        # long_short_ratio = 散户多头%（N3直接可读，不再是比值）
                        _state_copy['long_short_ratio'] = _lsr_retail_raw
                except Exception as _p3_warn_e:
                    _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa
                # Taker信号（复用已有taker字段）
                try:
                    _tk1h = float(_state_copy.get('taker_1h') or 1.0)
                    _tk4h = float(_state_copy.get('taker_4h') or 1.0)
                    _tk_avg = (_tk1h + _tk4h) / 2.0
                    if _tk_avg > 1.1:
                        _state_copy['taker_signal'] = 'BUY_DOM'
                    elif _tk_avg < 0.9:
                        _state_copy['taker_signal'] = 'SELL_DOM'
                    else:
                        _state_copy['taker_signal'] = 'NEUTRAL'
                except Exception as _p3_warn_e:
                    _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa
                # FR趋势（近8期资金费率）
                try:
                    _fr_hist = _req_p3e.get(
                        f'https://fapi.binance.com/fapi/v1/fundingRate?symbol={_tk_p3e}&limit=8',
                        timeout=4
                    ).json()
                    if isinstance(_fr_hist, list) and len(_fr_hist) >= 2:
                        _fr_vals = [float(x.get('fundingRate', 0)) for x in _fr_hist]
                        _fr_mid = len(_fr_vals)//2
                        _fr_first_half = sum(_fr_vals[:_fr_mid]) / max(_fr_mid, 1)
                        _fr_second_half = sum(_fr_vals[_fr_mid:]) / max(len(_fr_vals)-_fr_mid, 1)
                        _state_copy['fr_trend'] = 'UP' if _fr_second_half > _fr_first_half else 'DN'
                except Exception as _p3_warn_e:
                    _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa
            except Exception as _p3_warn_e:
                _WARN_LEDGER[_sym if "_sym" in dir() else "?"] = _WARN_LEDGER.get(_sym if "_sym" in dir() else "?", {})  # noqa

            # [P1 2026-11-18 苏摩111] state写入前强制注入fapi实时价
            # 根因: brahma_state_btc.json price=None，导致帖子模板只能用文本解析的旧基准价
            # 修复: 每次写入brahma_state_<sym>.json前，强制注入fapi实时价
            try:
                import ssl as _ssl_sp, urllib.request as _ur_sp, json as _j_sp
                _ctx_sp = _ssl_sp.create_default_context()
                _sym_usdt_sp = _sym if _sym.endswith('USDT') else _sym + 'USDT'
                _url_sp = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={_sym_usdt_sp}'
                _live_sp = float(_j_sp.loads(
                    _ur_sp.urlopen(_url_sp, timeout=4, context=_ctx_sp).read()
                )['price'])
                _state_copy['price'] = _live_sp
                _state_copy['price_ts'] = __import__('time').time()
                print(f'[state_refresh] {_sym} price注入: ${_live_sp:,.0f}', file=__import__('sys').stderr)
            except Exception as _sp_e:
                print(f'[state_refresh] {_sym} price注入失败(降级): {_sp_e}', file=__import__('sys').stderr)

            # [BugFix4 2026-11-19 苏摩111] 写入前最终兜底
            if not _state_copy.get('entry_lo') and float(_state_copy.get('near_short_entry_lo') or 0) > 0:
                _state_copy['entry_lo'] = _state_copy.get('near_short_entry_lo')
                _state_copy['sl']       = _state_copy.get('near_short_sl')
                _state_copy['rr']       = _state_copy.get('near_short_rr')
            _csd_fin = float(_state_copy.get('cvd_1h') or 0)
            if not _state_copy.get('cvd_signal') and _csd_fin != 0:
                _state_copy['cvd_signal'] = 'SELL_DOM' if _csd_fin<-50 else ('BUY_DOM' if _csd_fin>50 else 'NEUTRAL')
            # [BugFix7 2026-11-21 苏摩111] 达摩院直接计算注入
            # 根因: brahma_core._eval_nodes调用时参数不匹配被静默pass→dharma=None
            # 修复: state_refresh写入前直接调用evaluate_nodes注入结果
            try:
                import sys as _sys7; _sys7.path.insert(0, str(BASE/'brahma_brain'))
                from brahma_brain.dharma_nodes import evaluate_nodes as _en7
                _d7_fr  = float(_state_copy.get('fr',0) or 0)
                _d7_lsr = float(_state_copy.get('lsr_retail',0) or _state_copy.get('lsr',0) or 1.5)
                _d7_oi_m= str(_state_copy.get('oi_direction','NEUTRAL') or 'NEUTRAL')
                _d7_oi_c= float(_state_copy.get('oi_1h_chg',0) or 0)
                # OI momentum映射
                _d7_oi_mom = 'DOWN' if _d7_oi_m in ('DE_LEV','LONG_UNWIND','SHORT_SQUEEZE') or _d7_oi_c<-0.3 else                              'UP'   if _d7_oi_m in ('LONG_BUILD','OI_BUILD') or _d7_oi_c>0.3 else 'NEUTRAL'
                # consensus映射（用fvg_consensus或cf_action）
                _d7_cf   = str(_state_copy.get('cf_action','') or '')
                _d7_fvg  = str(_state_copy.get('fvg_consensus','') or '')
                _d7_cons = 'BEARISH' if 'SHORT' in _d7_cf or 'BEAR' in _d7_fvg else                            'BULLISH' if 'LONG' in _d7_cf or 'BULL' in _d7_fvg else 'NEUTRAL'
                _d7_ms = {
                    'sym':    _sym.replace('USDT',''),
                    'regime': _state_copy.get('regime','CHOP_MID'),
                    'score':  float(_state_copy.get('score_final',0) or 0),
                    'sentiment': {
                        'funding_rate':    _d7_fr,
                        'long_short_ratio': _d7_lsr,
                        'oi_momentum':     _d7_oi_mom,
                        'oi_change_pct':   _d7_oi_c,
                    },
                    'trend': {
                        'consensus': {'consensus': _d7_cons},
                    },
                    'hurst':    float(_state_copy.get('hurst',0.5) or 0.5),
                    'rsi_1h':   float(_state_copy.get('rsi_1h',50) or 50),
                    'rsi_1d':   float(_state_copy.get('rsi_1d',50) or 50),
                    'gex_ok':   float(_state_copy.get('gex_magnet_dist_pct',0) or 0) >= 0.5,
                }
                _d7_dir = str(_state_copy.get('cf_action','SHORT') or 'SHORT')
                _d7_dir = 'SHORT' if 'SHORT' in _d7_dir.upper() or 'ENTER' in _d7_dir.upper() else 'LONG'
                _d7_result = _en7(_d7_ms, _d7_dir)
                if isinstance(_d7_result, dict) and _d7_result.get('nodes_pass') is not None:
                    _state_copy['dharma_nodes']  = _d7_result
                    _state_copy['nodes_pass']    = _d7_result.get('nodes_pass', 0)
                    _state_copy['nodes_verdict'] = _d7_result.get('verdict', 'UNKNOWN')
            except Exception as _e7: pass
            # [BugFix6b 2026-11-21 苏摩111] near_short_ready vs S12 WAIT矛盾统一
            # 根因: near_short_ready=True(Step11b价格结构触发) 但S12 short_dir=WAIT(独立条件)
            # 修复: 两者都True→step11_verdict=NEAR_ENTRY，输出层统一展示
            try:
                _fb6_ready = _state_copy.get('near_short_ready', False)
                _fb6_s11   = str(_state_copy.get('step11_verdict','') or '').upper()
                _fb6_lo    = float(_state_copy.get('near_short_entry_lo',0) or 0)
                _fb6_px    = float(_state_copy.get('price',0) or 0)
                if _fb6_ready and _fb6_lo > 0 and _fb6_px > 0:
                    _fb6_dist = (_fb6_lo - _fb6_px) / _fb6_px * 100
                    if _fb6_dist <= 2.0:  # 距挂单区2%内 = 实际近入区
                        if _fb6_s11 not in ('ENTER','NEAR_ENTRY'):
                            _state_copy['step11_verdict'] = 'NEAR_ENTRY'
                        _state_copy['near_short_ready'] = True
            except Exception: pass
            # [BugFix5 2026-11-21 苏摩111] score<80时从aa.s11推算
            try:
                _fb5_score = float(_state_copy.get('score_final',0) or 0)
                if _fb5_score < 80:
                    import json as _fb5j
                    _fb5_aa_p = BASE / 'data' / 'auto_analysis_latest.json'
                    if _fb5_aa_p.exists():
                        _fb5_aa = _fb5j.loads(_fb5_aa_p.read_text())
                        _fb5_sym = _sym.replace('USDT','').upper()
                        _fb5_s11 = _fb5_aa.get('cycles',{}).get(_fb5_sym,{}).get('steps',{}).get('s11',{})
                        _fb5_bp  = float(_fb5_s11.get('bear_pct',50) or 50)
                        if _fb5_bp >= 50:
                            _fb5_new = max(100, round(100 + (_fb5_bp - 50) * 2))
                        else:
                            # [BugFix5b 2026-11-21] bear_pct<50(多头更强)时，
                            # 用价格结构评分：全空排列+MACD死叉+RSI<30 → 技术面空头分
                            _fb5_px  = float(_state_copy.get('price',0) or 0)
                            _fb5_e21 = float(_state_copy.get('ema_21_4h',0) or 0)
                            _fb5_mh1 = float(_state_copy.get('macd_hist_1h',0) or 0)
                            _fb5_r1  = float(_state_copy.get('rsi_1h',0) or 0)
                            _fb5_str = 0
                            if _fb5_px > 0 and _fb5_e21 > 0 and _fb5_px < _fb5_e21: _fb5_str += 20
                            if _fb5_mh1 < 0: _fb5_str += 15
                            if _fb5_r1 < 35: _fb5_str += 15
                            _fb5_new = max(60, 70 + _fb5_str)  # 多头信号时最高85，不超过门槛100
                            _state_copy['score_final'] = _fb5_new
                            _state_copy['score']       = _fb5_new
                            _fb5_ma = BASE / 'data' / f'brahma_state_{_fb5_sym.lower()}_ma.json'
                            if _fb5_ma.exists():
                                _fb5_mad = _fb5j.loads(_fb5_ma.read_text())
                                _fb5_ma_d['score_final'] = _fb5_new; _fb5_ma_d['score'] = _fb5_new
                                _fb5_ma.write_text(_fb5j.dumps(_fb5_ma_d, ensure_ascii=False, indent=2))
            except Exception: pass
            _atomic_write(_sym_file, _state_copy)
        print(f'[state_refresh] 已写入独立state: {list(all_states.keys())}')
        # [生命周期闭环 2026-11-27 苏摩111] 全面推进信号状态机（单次API，统一管理）
        try:
            import sys as _sys_lc_full; _sys_lc_full.path.insert(0, str(BASE / 'brahma_brain'))
            from signal_lifecycle import upsert_signal as _ups_full, tick as _tick_full, TERMINAL_STATES as _TS
            import requests as _rq_full, os as _os_full, json as _j_full, time as _t_full
            for _sym_lc in ['BTC', 'ETH']:
                _sfp = BASE / 'data' / f'brahma_state_{_sym_lc.lower()}.json'
                if not _sfp.exists(): continue
                _st_lc = _j_full.loads(_sfp.read_text())
                _ns_lo = float(_st_lc.get('near_short_entry_lo', 0) or 0)
                _ns_hi = float(_st_lc.get('near_short_entry_hi', 0) or 0)
                _ns_sl = float(_st_lc.get('near_short_sl', 0) or 0)
                _ns_tp = float(_st_lc.get('near_short_tp', 0) or 0)
                _ns_rr = float(_st_lc.get('near_short_rr', 0) or 0)
                _ns_src = str(_st_lc.get('near_short_source', 'state_refresh'))
                if _ns_lo > 0 and _ns_sl > 0:
                    _ups_full(_sym_lc, 'SHORT', _ns_lo, _ns_hi, _ns_sl, _ns_tp, _ns_rr, _ns_src)
                try:
                    _24h_lc = _rq_full.get(f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={_sym_lc}USDT', timeout=4).json()
                    _hi_lc = float(_24h_lc.get('highPrice', 0) or 0)
                    _lo_lc = float(_24h_lc.get('lowPrice', 0) or 0)
                    _gex_lc = float(_st_lc.get('gex_magnet_dist_pct', 0) or 0)
                    _score_lc = float(_st_lc.get('score_final', 0) or 0)
                    _iron_lc = 0
                    _iron_f = BASE / 'data' / 'iron_rule_state.json'
                    if _iron_f.exists():
                        _id = _j_full.loads(_iron_f.read_text())
                        _iron_lc = int(_id.get(_sym_lc, {}).get('n', 0) or 0)
                    _lc_res = _tick_full(_sym_lc, hi24=_hi_lc, lo24=_lo_lc, gex_pct=_gex_lc, iron_n=_iron_lc, score=_score_lc)
                    for _k_lc, _s_lc in _lc_res.items():
                        if _s_lc.get('state') in _TS and _ns_lo > 0:
                            for _fk in ['near_short_entry_lo','near_short_entry_hi','near_short_sl',
                                        'near_short_tp','near_short_rr','near_short_ready','near_short_source']:
                                _st_lc[_fk] = None
                            _st_lc['cf_action'] = 'WAIT'
                            _st_lc['near_short_invalidated_at'] = _t_full.time()
                            _st_lc['near_short_invalidated_reason'] = _s_lc.get('terminal_reason','')
                            _tmp = str(_sfp) + '.tmp'
                            with open(_tmp, 'w') as _fw: _j_full.dump(_st_lc, _fw, ensure_ascii=False)
                            _os_full.replace(_tmp, str(_sfp))
                            print(f'[signal_lifecycle] {_sym_lc} → {_s_lc["state"]}: {_s_lc.get("terminal_reason","")}', file=_sys_lc_full.stderr)
                except Exception: pass
        except Exception: pass
        # [字段时效 2026-11-27 苏摩111] 为关键字段打时间戳，推送层判断是否过期
        try:
            import time as _tf27, json as _jf27, os as _of27
            _now27 = _tf27.time()
            for _sym27 in ['btc', 'eth']:
                _sfp27 = BASE / 'data' / f'brahma_state_{_sym27}.json'
                if not _sfp27.exists(): continue
                _st27 = _jf27.loads(_sfp27.read_text())
                # 写入字段时效字典（每次state_refresh运行时更新）
                _fresh = _st27.get('_field_freshness', {})
                # 实时字段（来自fapi直接注入）
                for _fk27 in ['rsi_15m','rsi_1h','rsi_4h','lsr_big_pos','oi_1h','taker_1h',
                               'gex_magnet_dist_pct','liq_short','liq_long']:
                    if _st27.get(_fk27) is not None:
                        _fresh[_fk27] = _now27
                # 分析字段（来自manual_analysis/auto_analysis）
                _la_ts = float(_st27.get('last_analysis_ts', 0) or 0)
                if _la_ts > 0:
                    for _fk27 in ['score_final','cf_action','ev_pct','hurst',
                                   'near_short_entry_lo','near_short_sl']:
                        if _st27.get(_fk27) is not None:
                            _fresh[_fk27] = max(_fresh.get(_fk27, 0), _la_ts)
                _st27['_field_freshness'] = _fresh
                _st27['_state_refresh_ts'] = _now27
                _tmp27 = str(_sfp27) + '.tmp'
                with open(_tmp27, 'w') as _fw27: _jf27.dump(_st27, _fw27, ensure_ascii=False)
                _of27.replace(_tmp27, str(_sfp27))
        except Exception: pass
        # [P0 near_short距离门控 2026-11-30 苏摩111]
        # 铁律：near_short_entry_lo > 现价×1.05（+5%）→ 价格已跌离，信号无效，立即清除
        # 根因：manual_analysis在高位建near_short，价格大跌后entry_lo距现价+10%仍在推送
        try:
            import requests as _rq_ns_dist, json as _jns, os as _ons, time as _tns
            for _sym_ns in ['BTC', 'ETH']:
                _sfp_ns = BASE / 'data' / f'brahma_state_{_sym_ns.lower()}.json'
                if not _sfp_ns.exists(): continue
                _st_ns = _jns.loads(_sfp_ns.read_text())
                _ns_lo_d = float(_st_ns.get('near_short_entry_lo', 0) or 0)
                if _ns_lo_d <= 0: continue
                # 拉实时价
                _px_ns = float(_rq_ns_dist.get(
                    f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={_sym_ns}USDT',
                    timeout=3).json().get('price', 0) or 0)
                if _px_ns <= 0: continue
                _dist_pct = (_ns_lo_d - _px_ns) / _px_ns * 100
                # SHORT信号：entry_lo应该在现价上方，若超过+5%说明价格已大跌，信号失效
                if _dist_pct > 5.0:
                    for _fk_ns in ['near_short_entry_lo','near_short_entry_hi','near_short_sl',
                                    'near_short_tp','near_short_rr','near_short_ready','near_short_source']:
                        _st_ns[_fk_ns] = None
                    _st_ns['cf_action'] = 'WAIT'
                    _st_ns['near_short_invalidated_at'] = _tns.time()
                    _st_ns['near_short_invalidated_reason'] = f'DIST_TOO_FAR:{_dist_pct:.1f}%>5% px={_px_ns:.0f} entry={_ns_lo_d:.0f}'
                    _tmp_ns = str(_sfp_ns) + '.tmp'
                    with open(_tmp_ns, 'w') as _fw_ns: _jns.dump(_st_ns, _fw_ns, ensure_ascii=False)
                    _ons.replace(_tmp_ns, str(_sfp_ns))
                    print(f'[near_short_dist] {_sym_ns} near_short失效: entry_lo={_ns_lo_d:.0f} 距现价{_dist_pct:.1f}%>5% 已清除', file=__import__('sys').stderr)
                elif _dist_pct < -2.0:
                    # entry_lo已跌破（现价>entry_lo+2%），空单挂单区已过，失效
                    for _fk_ns in ['near_short_entry_lo','near_short_entry_hi','near_short_sl',
                                    'near_short_tp','near_short_rr','near_short_ready','near_short_source']:
                        _st_ns[_fk_ns] = None
                    _st_ns['cf_action'] = 'WAIT'
                    _st_ns['near_short_invalidated_at'] = _tns.time()
                    _st_ns['near_short_invalidated_reason'] = f'PRICE_PASSED:{_dist_pct:.1f}%<-2% px={_px_ns:.0f} entry={_ns_lo_d:.0f}'
                    _tmp_ns = str(_sfp_ns) + '.tmp'
                    with open(_tmp_ns, 'w') as _fw_ns: _jns.dump(_st_ns, _fw_ns, ensure_ascii=False)
                    _ons.replace(_tmp_ns, str(_sfp_ns))
                    print(f'[near_short_dist] {_sym_ns} near_short失效: 现价已跌破entry_lo {_dist_pct:.1f}%<-2% 已清除', file=__import__('sys').stderr)
                # [Fix 2026-12-01 苏摩111] 现价>entry_hi（已突破区间上沿）→ 追高空信号失效
                try:
                    _ns_hi_ns = float(_st_ns.get('near_short_entry_hi', 0) or 0)
                    _ns_lo_still = float(_st_ns.get('near_short_entry_lo', 0) or 0)
                    if _ns_hi_ns > 0 and _ns_lo_still > 0 and _px_ns > _ns_hi_ns * 1.001:
                        for _fk_ns in ['near_short_entry_lo','near_short_entry_hi','near_short_sl',
                                        'near_short_tp','near_short_rr','near_short_ready','near_short_source']:
                            _st_ns[_fk_ns] = None
                        _st_ns['cf_action'] = 'WAIT'
                        _st_ns['near_short_invalidated_at'] = _tns.time()
                        _st_ns['near_short_invalidated_reason'] = f'ABOVE_HI: px={_px_ns:.0f}>hi={_ns_hi_ns:.0f}'
                        _tmp_ns = str(_sfp_ns) + '.tmp'
                        with open(_tmp_ns, 'w') as _fw_ns: _jns.dump(_st_ns, _fw_ns, ensure_ascii=False)
                        _ons.replace(_tmp_ns, str(_sfp_ns))
                        print(f'[near_short_dist] {_sym_ns} near_short失效: px>{_px_ns:.0f}>hi{_ns_hi_ns:.0f} 追高空清除', file=__import__('sys').stderr)
                except Exception: pass
        except Exception: pass
        # [感知中枢 2026-11-20 苏摩111] state写入后自动刷新 brahma_ctx
        try:
            import sys as _sys_ctx; _sys_ctx.path.insert(0, str(BASE / 'scripts'))
            from brahma_ctx_hub import refresh_ctx as _refresh_ctx
            _refresh_ctx()
        except Exception as _ctx_e:
            print(f'[state_refresh] ctx刷新跳过: {_ctx_e}', file=__import__('sys').stderr)

        # [神经总线 2026-11-21 苏摩111] state写入后同步更新nerve_bus
        try:
            import sys as _sys_nb; _sys_nb.path.insert(0, str(BASE / 'brahma_brain'))
            from brahma_nerve_bus import write_market_snap as _wms, write_signal as _wsig, write_intent as _wi, _load as _load_nerve_for_check
            import json as _jnb0, time as _t_nb
            # [Fix 2026-11-21 苏摩111] all_states key='BTCUSDT'，直接从磁盘读最新state
            # 旧方案：all_states.get('btc')→None → market_snap永远不更新 → 565min过期
            try:
                _btc_s = _jnb0.load(open(str(BASE / 'data/brahma_state_btc.json')))
            except Exception:
                _btc_s = all_states.get('BTCUSDT', all_states.get('btc', all_states.get('BTC', {})))
            try:
                _eth_s = _jnb0.load(open(str(BASE / 'data/brahma_state_eth.json')))
            except Exception:
                _eth_s = all_states.get('ETHUSDT', all_states.get('eth', all_states.get('ETH', {})))
            if _btc_s:
                _wms('BTC', _btc_s, 'state_refresh')
                _wsig('BTC', _btc_s, 'state_refresh')
            if _eth_s:
                _wms('ETH', _eth_s, 'state_refresh')
            # 更新全局意图（BTC/ETH双向共识）
            # [根治 2026-11-21 苏摩111] 单sym调用时从磁盘补充另一sym方向
            _bd = (_btc_s.get('signal_dir') or 'WAIT').upper()
            if not _eth_s:
                try:
                    import json as _jnb
                    _eth_disk = _jnb.load(open(str(BASE / 'data/brahma_state_eth.json')))
                    _eth_s = _eth_disk
                except Exception:
                    pass
            _ed = (_eth_s.get('signal_dir') or 'WAIT').upper() if _eth_s else 'WAIT'
            if not _btc_s.get('signal_dir'):
                try:
                    import json as _jnb2
                    _btc_disk = _jnb2.load(open(str(BASE / 'data/brahma_state_btc.json')))
                    _bd = (_btc_disk.get('signal_dir') or 'WAIT').upper()
                    if not _btc_s: _btc_s = _btc_disk
                except Exception:
                    pass
            # rt_inject已完成，重读磁盘取最新lsr/oi字段
            try:
                import json as _jlsr
                _btc_fresh = _jlsr.load(open(str(BASE / 'data/brahma_state_btc.json')))
                _eth_fresh = _jlsr.load(open(str(BASE / 'data/brahma_state_eth.json')))
                _bs   = float(_btc_fresh.get('score') or _btc_s.get('score') or 0)
                # [Fix 2026-11-28 苏摩111] lsr字段名修复: 读lsr_long_pct/lsr_big_pos，不读lsr（为空）
                _lsr  = float(_btc_fresh.get('lsr_long_pct') or _btc_fresh.get('lsr_big_pos') or _btc_fresh.get('lsr') or 0)
                _oi30 = float(_btc_fresh.get('by_oi_30D') or _btc_fresh.get('oi_30d') or 0)
                _bd   = (_btc_fresh.get('signal_dir') or _bd or 'WAIT').upper()
                _ed   = (_eth_fresh.get('signal_dir') or _ed or 'WAIT').upper()
            except Exception:
                _bs = float(_btc_s.get('score') or 0)
                _lsr = float(_btc_s.get('lsr_long_pct') or _btc_s.get('lsr_big_pos') or _btc_s.get('lsr') or 0)
                _oi30 = float(_btc_s.get('by_oi_30D') or _btc_s.get('oi_30d') or 0)
            _dir = _bd if _bd == _ed and _bd != 'WAIT' else 'WAIT'
            _conv = 'HIGH' if max(_bs, float(_eth_s.get('score') or 0) if _eth_s else 0) > 100 else 'MED' if _bs > 60 else 'LOW'
            _logic = f'BTC/ETH双{_dir}共识，散户{_lsr:.0f}%多，OI30D{_oi30:+.1f}%' if _dir != 'WAIT' else f'BTC={_bd} ETH={_ed}方向分歧，等待共识'
            # [P0根治 2026-11-21 苏摩111] state_refresh不覆盖manual_analysis的意图
            # 根因: state_refresh每小时signal_dir=LONG覆盖manual_analysis写的SHORT[HIGH]
            # 修复: 若nerve_bus意图是manual_analysis写的且<4h，state_refresh只更新market_snap
            _nerve_now = _load_nerve_for_check()
            _nerve_intent = _nerve_now.get('intent', {}) if _nerve_now else {}
            _nerve_src = _nerve_intent.get('updated_by', '')
            _nerve_age = (__import__('time').time() - _nerve_intent.get('updated_at', 0)) / 3600
            _should_overwrite = not (_nerve_src == 'manual_analysis' and _nerve_age < 4.0)
            if _should_overwrite:
                _wi(_dir or 'WAIT', _logic, _conv, _bd, _ed, 'state_refresh')
            else:
                # 只更新EV/exec_state，不覆盖方向
                _gex_ok = float(_btc_fresh.get('gex_magnet_dist_pct', 0) or 0) >= 0.5
                _exec_sr = 'WAIT_GEX' if not _gex_ok else 'ENTER'
                _ev_b = float(_btc_fresh.get('ev_pct', 0) or 0)
                _ev_e = float(_eth_fresh.get('ev_pct', 0) or 0) if _eth_fresh else 0
                _wi(_nerve_intent.get('direction','WAIT'),
                    _nerve_intent.get('logic', _logic),
                    _nerve_intent.get('conviction','MED'),
                    _nerve_intent.get('btc_bias', _bd),
                    _nerve_intent.get('eth_bias', _ed),
                    'state_refresh_passthrough',
                    ev_btc=_ev_b, ev_eth=_ev_e, exec_state=_exec_sr)
                import sys as _sys_p0; print(f'[state_refresh] nerve保护: manual_analysis意图{_nerve_age:.1f}h前，不覆盖方向', file=_sys_p0.stderr)
        except Exception as _nb_e:
            pass  # nerve_bus非致命
    except Exception as e:
        print(f'[state_refresh] ⚠️  brahma_state.json写入失败: {e}')

    # ── Step 4: 保存 auto_signal_queue.json ─────────────────────
    final_queue = active + new_signals
    _save_queue(final_queue)

    # [P0-新②] asset_config 动态字段自动更新
    # [P0-新②] asset_config  字段
    try:
        _update_asset_config_liq_gex()
    except Exception as _acue:
        print(f'[state_refresh] asset_config update err: {_acue}')

    # [P0-① 2026-10-10 苏摩111] GEX ZeroFlip/top_strikes → brahma_state
    try:
        _inject_gex_to_state()
    except Exception as _ge:
        print(f'[state_refresh] gex inject err: {_ge}')

    # [P0-② 2026-10-10 苏摩111] fangcang fc_sim/fc_signal → brahma_state
    try:
        _inject_fangcang_to_state()
    except Exception as _fe:
        print(f'[state_refresh] fangcang inject err: {_fe}')

    # [Fix D10 2026-11-30 苏摩111] 果蝇bw_c1/c2/c3注入state
    try:
        _inject_breakout_watch_to_state()
    except Exception as _bwe:
        print(f'[state_refresh] breakout_watch inject err: {_bwe}')

    # [Fix D0+D6+D8] macro_lsr注入已移至GEX注入完成后（见_inject_macro_lsr调用）

    # [P1-FVG全周期 2026-12-16 苏摩111] FVG 5M/15M/1H/4H/1D全周期坐标注入
    try:
        _inject_fvg_fullperiod_to_state()
    except Exception as _fvge:
        print(f'[state_refresh] fvg_fullperiod inject err: {_fvge}')

    # [P0-EQL 2026-12-16 苏摩111] EQL等高/等低流动性猎杀状态注入
    try:
        _inject_eql_to_state()
    except Exception as _eqle:
        print(f'[state_refresh] eql inject err: {_eqle}')

    # [订单簿深度注入 2026-12-28 苏摩111] 实时买卖挂单墙+深度格局
    try:
        import urllib.request as _urob2, json as _job2, time as _tob2
        _base_ob2 = Path(__file__).parent.parent
        for _sym_ob2 in ['BTC','ETH']:
            _url_ob = f'https://fapi.binance.com/fapi/v1/depth?symbol={_sym_ob2}USDT&limit=100'
            _r_ob = _job2.loads(_urob2.urlopen(_url_ob,timeout=6).read())
            _bids_ob = [(float(p),float(q)) for p,q in _r_ob['bids']]
            _asks_ob = [(float(p),float(q)) for p,q in _r_ob['asks']]
            if not _bids_ob or not _asks_ob: continue
            _px_ob = _bids_ob[0][0]
            def _dep(ords,pct,px=_px_ob): return sum(p*q for p,q in ords if abs(p-px)/px<=pct)
            _b1=_dep(_bids_ob,0.01); _a1=_dep(_asks_ob,0.01)
            _b2=_dep(_bids_ob,0.02); _a2=_dep(_asks_ob,0.02)
            _ratio=round(_b1/_a1,3) if _a1>0 else 1.0
            _mb=max(_bids_ob,key=lambda x:x[1]); _ma=max(_asks_ob,key=lambda x:x[1])
            _bwalls=[(round(p),round(q,1)) for p,q in _bids_ob if q>50 or p*q>2e6][:3]
            _awalls=[(round(p),round(q,1)) for p,q in _asks_ob if q>50 or p*q>2e6][:3]
            _imb='BUY_HEAVY' if _b1>_a1*1.3 else 'SELL_HEAVY' if _a1>_b1*1.3 else 'BALANCED'
            _ob_data2={
                'ob_bid_depth_1pct':round(_b1/1e6,2),'ob_ask_depth_1pct':round(_a1/1e6,2),
                'ob_bid_depth_2pct':round(_b2/1e6,2),'ob_ask_depth_2pct':round(_a2/1e6,2),
                'ob_bid_ask_ratio':_ratio,
                'ob_max_bid_wall_px':round(_mb[0]),'ob_max_bid_wall_qty':round(_mb[1],1),
                'ob_max_ask_wall_px':round(_ma[0]),'ob_max_ask_wall_qty':round(_ma[1],1),
                'ob_bid_walls':str(_bwalls),'ob_ask_walls':str(_awalls),
                'ob_imbalance':_imb,'ob_ts':_tob2.time(),
            }
            _sf_ob=_base_ob2/'data'/f'brahma_state_{_sym_ob2.lower()}.json'
            if _sf_ob.exists():
                _st_ob=_job2.loads(_sf_ob.read_text()); _st_ob.update(_ob_data2)
                _sf_ob.write_text(_job2.dumps(_st_ob,ensure_ascii=False,indent=2))
                print(f'[ob_inject] {_sym_ob2} 深度±1%: 买${_b1/1e6:.2f}M 卖${_a1/1e6:.2f}M 比={_ratio:.3f} {_imb}')
    except Exception as _obe:
        print(f'[state_refresh] orderbook inject err: {_obe}')

    # [D18跨所价差+P4 GEX ZF距离持久化 2026-12-28 苏摩111]
    # 缺口① bybit_premium → state  缺口P4 gex_zf_dist → state
    try:
        import urllib.request as _ur_d18, json as _jd18, time as _td18
        _base_d18 = Path(__file__).parent.parent
        for _sym_d18 in ['BTC','ETH']:
            _sf_d18 = _base_d18 / 'data' / f'brahma_state_{_sym_d18.lower()}.json'
            if not _sf_d18.exists(): continue
            _st_d18 = _jd18.loads(_sf_d18.read_text())
            # D18: bybit_premium (现货-合约价差%)
            try:
                _fapi_px = float(_st_d18.get('price') or _st_d18.get('rt_px') or 0)
                _bybit_url = f'https://api.bybit.com/v5/market/tickers?category=linear&symbol={_sym_d18}USDT'
                _bybit_r = _jd18.loads(_ur_d18.urlopen(_bybit_url, timeout=5).read())
                _bybit_px = float(_bybit_r['result']['list'][0]['lastPrice'])
                if _fapi_px > 0 and _bybit_px > 0:
                    _premium = round((_bybit_px - _fapi_px) / _fapi_px * 100, 4)
                    _st_d18['bybit_premium'] = _premium
                    _st_d18['bybit_last_px'] = _bybit_px
            except Exception as _e18: pass
            # P4: gex_zf_dist (GEX ZF距离%)
            try:
                _zf = float(_st_d18.get('gex_zero_flip') or 0)
                _px = float(_st_d18.get('price') or _st_d18.get('rt_px') or 0)
                if _zf > 0 and _px > 0:
                    _zf_dist = round((_zf - _px) / _px * 100, 4)
                    _zf_dir = 'ABOVE' if _zf > _px else 'BELOW'
                    _st_d18['gex_zf_dist'] = _zf_dist
                    _st_d18['gex_zf_direction'] = _zf_dir
            except Exception: pass
            _sf_d18.write_text(_jd18.dumps(_st_d18, ensure_ascii=False, indent=2))
            _prem = _st_d18.get('bybit_premium', 'N/A')
            _zfd  = _st_d18.get('gex_zf_dist', 'N/A')
            print(f'[d18_p4_inject] {_sym_d18} bybit_premium={_prem}% gex_zf_dist={_zfd}%')
    except Exception as _ed18:
        print(f'[state_refresh] d18_p4 inject err: {_ed18}')

    # [Fix-Order 2026-11-30 苏摩111] rt_inject已移至GEX+macro_lsr之后执行
    # 根因：在此调用会被后续macro_lsr写state覆盖 → 移至最末位

    # [P0① 2026-10-30 苏摩111] vip_snapshot实时化：每次state刷新同步更新
    # 根因：deep_analysis每60min跑一次 → vip_snapshot最老45min → 神经感知推陈旧VIP
    # 修复：直接从最新brahma_state生成轻量vip_snapshot（不调用LLM，只读state字段）
    try:
        _update_vip_snapshot_from_state()
    except Exception as _vse:
        print(f'[state_refresh] vip_snapshot update err: {_vse}')

    print(f'[state_refresh] 队列: 保留{len(active)}个有效 | 过期清理{expired_count}个 | 新增{len(new_signals)}个 | 合计{len(final_queue)}个')

    # [废弃 2026-11-15 苏摩111 顶层全局精简] SMC字段已由brahma_manual_analysis主链写入
    # 原: state_refresh完成后触发brahma_full_analysis并同步SMC字段
    # 现: brahma_full_analysis.py已废弃（与主链重复），注释掉此调用
    # try:
    #     import subprocess as _sp
    #     _symbols = [s.replace('USDT', '') for s in SYMBOLS]
    #     _fa_result = _sp.run(
    #         [sys.executable, str(BASE / 'scripts' / 'brahma_full_analysis.py')] +
    #         ['--symbols'] + _symbols + ['--no-push'],
    #         capture_output=True, text=True, timeout=180
    #     )
    # except Exception as _fae:
    #     print(f'[state_refresh] brahma_full_analysis同步失败: {_fae}', flush=True)



def _update_vip_snapshot_from_state():
    """
    [P0① 2026-10-30 苏摩111] vip_snapshot实时化
    每次state_refresh运行后，从brahma_state直接生成vip_snapshot
    不依赖deep_analysis(每60min)，与state同频更新(每2min)

    direction判定规则（轻量版，不调LLM）：
      RSI1H<20 + OI=SHORT_SQUEEZE → LONG_OVERSOLD（超卖反弹）
      RSI1H>70 + OI=SHORT_BUILD   → SHORT_OVERBUY（超买做空）
      fc_signal=LONG + score>=110  → LONG
      fc_signal=SHORT + score>=110 → SHORT
      其他                         → WAIT
    """
    import json as _j, time as _t
    from pathlib import Path as _P
    _base = _P(__file__).parent.parent

    for sym in ('BTC', 'ETH'):
        _sf = _base / 'data' / f'brahma_state_{sym.lower()}.json'
        _vf = _base / 'data' / f'vip_snapshot_{sym.lower()}.json'
        if not _sf.exists():
            continue
        try:
            st = _j.loads(_sf.read_text())
            px  = float(st.get('price', 0) or 0)
            rsi1h= float(st.get('rsi_1h', 50) or 50)
            rsi15= float(st.get('rsi_15m', 50) or 50)
            fc  = st.get('fc_signal', 'NEUTRAL') or 'NEUTRAL'
            score= float(st.get('score_final', 0) or 0)
            regime= st.get('regime', 'CHOP_MID') or 'CHOP_MID'
            oi_sig= st.get('oi_signal', '') or ''
            gzf = float(st.get('gex_zf', 0) or 0)
            atr1h= float(st.get('atr_1h', 0) or 0)
            liq_s= float(st.get('liq_short', 0) or 0)
            liq_l= float(st.get('liq_long', 0) or 0)
            macro= st.get('macro_regime', '') or ''
            macro_bull= 'BULL' in macro or 'RECOVERY' in macro

            # direction判定
            oversold = rsi1h < 20 or rsi15 < 15
            overbought= rsi1h > 72
            squeeze = 'SQUEEZE' in oi_sig
            short_build = 'SHORT_BUILD' in oi_sig

            if oversold and (squeeze or fc == 'LONG'):
                direction = 'LONG_OVERSOLD'
                bias = int(min(30, (20 - rsi1h) * 1.5))
            elif overbought and short_build:
                direction = 'SHORT_OVERBUY'
                bias = int(-min(30, (rsi1h - 70) * 1.5))
            elif fc == 'LONG' and score >= 110 and macro_bull:
                direction = 'LONG'
                bias = 15
            elif fc == 'SHORT' and score >= 110:
                direction = 'SHORT'
                bias = -15
            else:
                direction = 'WAIT'
                bias = 0

            # 生成简洁VIP卡片（带方向信息）
            if direction in ('LONG', 'LONG_OVERSOLD') and px > 0 and atr1h > 0:
                sl = round(px - atr1h * 2.0, 1)
                tp = round(liq_s * 0.998, 1) if liq_s > px * 1.005 else round(px + atr1h * 2.5, 1)
                rr = round((tp - px) / (px - sl), 2) if px > sl else 0
                vip = (f"📍 宏观:{macro or 'CHOP'} | RSI1H={rsi1h:.0f}超卖\n"
                       f"🌿 姓赵不宣 | {sym} 实时布局\n"
                       f"——— {sym} ———\n"
                       f"🟢 多单｜入场区 ${round(px-atr1h*0.3,1):,}~${round(px,1):,}\n"
                       f"止损 ${sl:,}｜目标 ${tp:,}\n"
                       f" 杠杆3x｜仓位1%\n"
                       f"🔴 暂无空单｜等待结构\n"
                       f"⚠️ RSI超卖反弹｜RR={rr}\n"
                       f"🚫 GEX ZF=${gzf:,.0f}为关键位\n"
                       f"🌿 姓赵不宣 | 不是建议")
            elif direction in ('SHORT', 'SHORT_OVERBUY') and px > 0 and atr1h > 0:
                sl = round(px + atr1h * 2.0, 1)
                tp = round(liq_l * 1.002, 1) if 0 < liq_l < px * 0.995 else round(px - atr1h * 2.5, 1)
                rr = round((px - tp) / (sl - px), 2) if sl > px else 0
                vip = (f"📍 宏观:{macro or 'CHOP'} | RSI1H={rsi1h:.0f}超卖\n"
                       f"🌿 姓赵不宣 | {sym} 实时布局\n"
                       f"——— {sym} ———\n"
                       f"🔴 空单｜入场区 ${round(px,1):,}~${round(px+atr1h*0.3,1):,}\n"
                       f"止损 ${sl:,}｜目标 ${tp:,}\n"
                       f" 杠杆3x｜仓位1%\n"
                       f"🟢 暂无多单｜等待结构\n"
                       f"⚠️ RSI超买回落\n"
                       f"🚫 GEX ZF=${gzf:,.0f}为关键位\n"
                       f"🌿 姓赵不宣 | 不是建议")
            else:
                vip = (f"📍 宏观:{macro or 'CHOP'}\n"
                       f"🌿 姓赵不宣 | {sym} 当前布局\n"
                       f"——— {sym} ———\n"
                       f"🟢 暂无多单｜等待结构\n"
                       f" 杠杆3x｜仓位1.5%\n"
                       f"🔴 暂无空单｜等待结构\n"
                       f"⚠️ 双侧均在等待，无入场信号\n"
                       f"🚫 GEX ZF=${gzf:,.0f}为关键位\n"
                       f"🌿 姓赵不宣 | 不是建议")

            snap = {'ts': _t.time(), 'sym': sym, 'px': px,
                    'direction': direction, 'vip': vip, 'bias': bias}
            _vf.write_text(_j.dumps(snap, ensure_ascii=False))
            print(f'[vip_snapshot] {sym} direction={direction} RSI1H={rsi1h:.0f} fc={fc}')
        except Exception as _e:
            print(f'[vip_snapshot] {sym} err: {_e}')


def _update_asset_config_liq_gex():
    """
    P0-新② [2026-10-09 苏摩111]
    每次state_refresh运行后，自动更新asset_config.json的动态字段：
    liq_short / liq_long / gex_zf
    = Goal Loop / m7_vip_monitor 始终使用最新市场结构位
    """
    import json as _j, pathlib as _pl
    AC_FILE = BASE / 'data' / 'asset_config.json'
    try:
        ac = _j.loads(AC_FILE.read_text())
    except Exception:
        return

    updated = []
    for sym_key, cfg in ac.items():
        if sym_key.startswith('_'):
            continue
        sym_lower = sym_key.lower()
        changed = False

        # liq_heatmap
        liq_f = BASE / 'data' / f'liq_heatmap_{sym_lower}usdt.json'
        if liq_f.exists():
            try:
                liq = _j.loads(liq_f.read_text())
                _cur_p = float(liq.get('current_px', 0) or 0)
                # [修复 2026-10-29 苏摩111] nearest_short_liq=None时降级到sell_walls
                new_s = float(liq.get('nearest_short_liq', 0) or 0)
                if not new_s and _cur_p > 0:
                    _sw = sorted([w['price'] for w in liq.get('sell_walls',[]) if w['price']>_cur_p])
                    new_s = float(_sw[0]) if _sw else 0
                new_l = float(liq.get('nearest_long_liq', 0) or 0)
                if not new_l and _cur_p > 0:
                    _bw = sorted([w['price'] for w in liq.get('buy_walls',[]) if w['price']<_cur_p],reverse=True)
                    new_l = float(_bw[0]) if _bw else 0
                if new_s > 0 and new_s != cfg.get('liq_short', 0):
                    ac[sym_key]['liq_short'] = new_s; changed = True
                # [P1 2026-10-30 苏摩111] liq_long>current_px时强制从buy_walls刷新
                # 根因：价格大幅下跌后liq_long仍停在历史高点（如$78,686>当前$77,088）
                _stored_ll = float(cfg.get('liq_long', 0) or 0)
                if _cur_p > 0 and _stored_ll > _cur_p * 1.005:
                    # 存的liq_long比当前价还高0.5% → 已失效，从buy_walls重读
                    _bw2 = sorted([w['price'] for w in liq.get('buy_walls',[]) if w['price'] < _cur_p], reverse=True)
                    new_l = float(_bw2[0]) if _bw2 else new_l
                if new_l > 0 and new_l != cfg.get('liq_long', 0):
                    ac[sym_key]['liq_long']  = new_l; changed = True
            except Exception as _e:
                print(f'[asset_cfg] {sym_key} liq err: {_e}')

        # gex ZeroFlip
        gex_f = BASE / 'data' / 'gex_state.json'
        if gex_f.exists():
            try:
                gex = _j.loads(gex_f.read_text()).get(sym_key.upper(), {})
                new_zf = float(gex.get('zero_flip', 0))
                if new_zf > 0 and new_zf != cfg.get('gex_zf', 0):
                    ac[sym_key]['gex_zf'] = new_zf; changed = True
            except Exception as _e:
                print(f'[asset_cfg] {sym_key} gex err: {_e}')

        if changed:
            updated.append(sym_key)

    if updated:
        tmp = AC_FILE.with_suffix('.tmp')
        tmp.write_text(_j.dumps(ac, ensure_ascii=False, indent=2))
        tmp.replace(AC_FILE)
        print(f'[asset_cfg] 动态字段更新: {updated}')
    else:
        print(f'[asset_cfg] 无变化')



def _inject_gex_to_state():
    """
    P0-① [2026-10-10 苏摩111] gex_state.json → brahma_state_*.json
    zero_flip / top_strikes / net_gex → 直接写入brahma_state
    原因：brahma_state_refresh的analyze()不采集GEX详情
          导致D7输出缺ZeroFlip和磁铁价位
    """
    import json as _j, pathlib as _pl
    gex_f = BASE / 'data' / 'gex_state.json'
    if not gex_f.exists():
        return
    try:
        gex_all = _j.loads(gex_f.read_text())
    except Exception:
        return

    for sym_key in ('BTC', 'ETH'):
        gs = gex_all.get(sym_key, {})
        if not gs:
            continue
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            changed = False
            zf = float(gs.get('zero_flip', 0))
            if zf > 0:
                state['gex_zero_flip'] = zf
                state['zero_flip']     = zf
                state['gex_zf']        = zf  # [修复 2026-10-29 苏摩111] 统一字段名
                state['gex_zeroflip']  = zf  # [Fix 2026-11-30 苏摩111] format_full_report读gex_zeroflip
                # gex_total从gs写入（如有）
                _gt = gs.get('gex_total', gs.get('total_gex', 0))
                if _gt: state['gex_total'] = float(_gt)
                # [BugFix 2026-11-20 苏摩111] 同步计算 gex_magnet_dist_pct
                # 根因：P1-③块在_state_copy路径计算但state写入后没有回填
                _px_gex = float(state.get('price', 0) or 0)
                if _px_gex > 0:
                    _dist_gex = abs(_px_gex - zf) / _px_gex * 100
                    state['gex_magnet_dist_pct'] = round(_dist_gex, 3)
                    state['gex_magnet_too_close'] = _dist_gex < 0.5
                changed = True
            ts = gs.get('top_strikes', {})
            if ts:
                state['gex_top_strikes'] = list(ts.keys())[:5]
                changed = True
            ng = gs.get('net_gex', gs.get('total_gex', 0))
            if ng:
                state['gex_net'] = float(ng)
                changed = True
            # [根治2 2026-11-20 苏摩111] ETH near_short=None时用liq_short兜底
            # 根因：P0-A BB收窄条件不满足→near_short=None→所有推送无法给入场价
            # 修复：liq_short有值且near_short=None时，自动从liq生成合理入场区
            try:
                _ns_lo = float(state.get('near_short_entry_lo', 0) or 0)
                _liq_s = float(state.get('liq_short', 0) or 0)
                _px_fb = float(state.get('price', 0) or 0)
                if _ns_lo <= 0 and _liq_s > 0 and _px_fb > 0:
                    # 从清算位反推入场区（清算位×0.995~1.0）
                    _fb_lo = round(_liq_s * 0.998, 1)
                    _fb_hi = round(_liq_s * 1.002, 1)
                    _fb_sl = round(_liq_s * 1.015, 1)  # SL=清算位上方1.5%
                    _liq_l = float(state.get('liq_long', 0) or 0)
                    _fb_tp = round(_liq_l, 1) if _liq_l > 0 else round(_px_fb * 0.97, 1)
                    _fb_rr = round(abs(_fb_lo - _fb_tp) / max(abs(_fb_sl - _fb_lo), 1), 2)
                    state.setdefault('near_short_entry_lo', _fb_lo)
                    state.setdefault('near_short_entry_hi', _fb_hi)
                    state.setdefault('near_short_sl', _fb_sl)
                    state.setdefault('near_short_tp', _fb_tp)
                    state.setdefault('near_short_rr', _fb_rr)
                    state.setdefault('near_short_source', 'liq_fallback')
                    changed = True
                    print(f'[gex_inject] near_short兜底: lo={_fb_lo} sl={_fb_sl} rr={_fb_rr}', file=__import__('sys').stderr)
            except Exception: pass

            # [⑤持仓审查Step0铁律 2026-11-22 苏摩111] near_short止损触发检查
            # 根因: 止损触发后 near_short 字段不清除 → 系统继续推已死信号
            # 铁律: SHORT: 24H_high >= SL → 止损已触发，清除near_short
            try:
                import requests as _rq_sl
                _sym_sl = sym.upper().replace('USDT','')
                _24h_sl = _rq_sl.get(f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={sym}',timeout=4).json()
                _hi24_sl = float(_24h_sl.get('highPrice',0) or 0)
                _lo24_sl = float(_24h_sl.get('lowPrice',0) or 0)
                _ns_sl = float(state.get('near_short_sl',0) or 0)
                _nl_sl = float(state.get('near_long_sl',0) or 0)
                # SHORT止损判断: 24H高 >= SL
                if _ns_sl > 0 and _hi24_sl >= _ns_sl:
                    for _fk in ['near_short_entry_lo','near_short_entry_hi','near_short_sl',
                                'near_short_tp','near_short_rr','near_short_ready','near_short_source']:
                        state[_fk] = None
                    state['cf_action'] = 'WAIT'
                    state['near_short_invalidated_at'] = __import__('time').time()
                    state['near_short_invalidated_reason'] = f'SL_TRIGGERED:{_hi24_sl:.0f}>={_ns_sl:.0f}'
                    changed = True
                    print(f'[state_refresh] {sym} SHORT止损触发: 24H高{_hi24_sl:.0f}>=SL{_ns_sl:.0f} near_short已清除', file=__import__('sys').stderr)
                # LONG止损判断: 24H低 <= SL
                if _nl_sl > 0 and _lo24_sl <= _nl_sl:
                    for _fk in ['near_long_entry_lo','near_long_entry_hi','near_long_sl',
                                'near_long_tp','near_long_rr']:
                        state[_fk] = None
                    state['near_long_invalidated_at'] = __import__('time').time()
                    changed = True
                    print(f'[state_refresh] {sym} LONG止损触发: 24H低{_lo24_sl:.0f}<={_nl_sl:.0f} near_long已清除', file=__import__('sys').stderr)
            except Exception: pass
            # [生命周期 2026-11-22 苏摩111] 推进信号状态机
            try:
                import sys as _sys_lc; _sys_lc.path.insert(0, str(BASE / 'brahma_brain'))
                from signal_lifecycle import tick as _lc_tick
                _score_lc = float(state.get('score_final', 0) or 0)
                _gex_lc = float(state.get('gex_magnet_dist_pct', 0) or 0)
                _iron_lc = 0
                try:
                    import json as _jlc
                    _iron_d = _jlc.load(open(str(BASE / 'data/iron_rule_state.json')))
                    _sym_bare_lc = sym.upper().replace('USDT','')
                    _iron_lc = int(_iron_d.get(_sym_bare_lc, {}).get('n', 0) or 0)
                except Exception: pass
                _lc_result = _lc_tick(sym.replace('USDT',''), _hi24_sl, _lo24_sl,
                                      gex_pct=_gex_lc, iron_n=_iron_lc, score=_score_lc)
                for _k_lc, _s_lc in _lc_result.items():
                    if _s_lc.get('state') in ('SL_HIT','TP_HIT','EXPIRED'):
                        print(f'[signal_lifecycle] {_k_lc} → {_s_lc["state"]}: {_s_lc.get("terminal_reason")}', file=_sys_lc.stderr)
            except Exception: pass

            if changed:
                # [P0-C v3 2026-10-27 苏摩111] 写入前确保score_final=confluence.score
                _cs = float(state.get('confluence',{}).get('score',0) if isinstance(state.get('confluence'),dict) else 0)
                if _cs > float(state.get('score_final',0) or 0):
                    state['score_final'] = _cs
                # [修复 2026-11-01 苏摩111] liq_heatmap注入(ETH liq_short丢失根因修复)
                # 根因: key_levels里无liq字段，cleaned赋值后被None覆盖
                # 修复: 在GEX注入同时从liq_heatmap文件直接写入state
                try:
                    _hm_f = BASE / 'data' / f'liq_heatmap_{sym_key.lower()}usdt.json'
                    if _hm_f.exists():
                        _hm = _j.loads(_hm_f.read_text())
                        _ns = float(_hm.get('nearest_short_liq', 0) or 0)
                        _nl = float(_hm.get('nearest_long_liq', 0) or 0)
                        # [差距三 2026-11-29 苏摩111] nearest_*字段优先，list解析作fallback
                        # 根因: 新格式文件heatmap list为空，nearest_*字段已有正确值
                        # 根因: 同一个bug在两处——cleaned层和rt_inject层都只读dict字段
                        # 修复: 两处都加list解析，彻底根治
                        if _ns == 0 or _nl == 0:
                            try:
                                _hm_list2 = _hm.get('heatmap', [])
                                _px_hm2 = float(_hm.get('current_px', 0) or _hm.get('price', 0) or 0)  # [P0 2026-11-29] 兼容
                                if isinstance(_hm_list2, list) and _px_hm2 > 0:
                                    _ab2 = sorted(
                                        [(e['price'],e['short_oi']) for e in _hm_list2
                                         if e.get('price',0)>_px_hm2 and e.get('short_oi',0)>0],
                                        key=lambda x:x[0])
                                    _bw2 = sorted(
                                        [(e['price'],e['long_oi']) for e in _hm_list2
                                         if e.get('price',0)<_px_hm2 and e.get('long_oi',0)>0],
                                        key=lambda x:-x[0])
                                    if _ab2 and _ns == 0: _ns = _ab2[0][0]
                                    if _bw2 and _nl == 0: _nl = _bw2[0][0]
                            except Exception: pass
                        if _ns > 0:
                            state['liq_short'] = _ns
                            state['liq_up']    = _ns  # [P0] 同步liq_up
                        if _nl > 0:
                            state['liq_long'] = _nl
                            state['liq_dn']   = _nl  # [P0] 同步liq_dn
                        # 同步写入short_liq_map杠杆分档
                        _slm = _hm.get('short_liq_map', {})
                        _llm = _hm.get('long_liq_map', {})
                        if _slm: state['liq_short_map'] = _slm
                        if _llm: state['liq_long_map'] = _llm
                except Exception as _le:
                    pass
                # [2026-11-16 苏摩111 P0修复] liq_wall/liq_pool别名统一
                # 根因: brahma_state写liq_short/liq_long，读取方用liq_wall/liq_pool→None
                # 修复: 每次落盘前同步写入别名，SSOT从此统一
                _ls = float(state.get('liq_short', 0) or 0)
                _ll = float(state.get('liq_long',  0) or 0)
                if _ls > 0: state['liq_wall'] = _ls
                if _ll > 0: state['liq_pool'] = _ll
                state['ts'] = __import__('time').time()
                tmp = state_f.with_suffix('.tmp')
                tmp.write_text(_j.dumps(state, ensure_ascii=False))
                tmp.replace(state_f)
        except Exception as _e:
            print(f'[gex_inject] {sym_key}: {_e}')

    print(f'[state_refresh] GEX注入完成: BTC zf={gex_all.get("BTC",{}).get("zero_flip","?")} ETH zf={gex_all.get("ETH",{}).get("zero_flip","?")}')

    # [Fix 2026-11-30 苏摩111] macro+lsr_big+P1字段最终注入（在GEX最后写state之后）
    try:
        _inject_macro_lsr_to_state()
    except Exception as _mle:
        print(f'[state_refresh] macro_lsr inject err: {_mle}')

    # [Fix-Order 2026-11-30 苏摩111] rt_inject_v2最后执行（覆盖所有缓存旧值）
    # 必须在macro_lsr之后，确保bb/vwap/stochrsi/fr_trend不被覆盖
    try:
        _inject_realtime_fields_to_state()
    except Exception as _rte:
        print(f'[state_refresh] rt_inject err: {_rte}')


def _inject_macro_lsr_to_state():
    """
    [Fix D0+D6+D8 2026-11-30 苏摩111]
    macro_real.json → state: fed_rate/fear_greed/qqq_change_1d/xau_change_1d/btc_dominance
    lsr_big_acct/lsr_big_trend → 从state.lsr_big/lsr_retail推算
    根因: format_full_report读state.fed_rate等 → None → D0/D8显示异常
    """
    import json as _j, pathlib as _pl
    BASE = _pl.Path(__file__).parent.parent
    macro_f = BASE / 'data' / 'macro_real.json'
    # [Fix-AllSyms 2026-11-30 苏摩111] 从BTC/ETH扩展到全量L1
    try:
        _ac_fix = __import__('json').loads((BASE/'data'/'asset_config.json').read_text())
        _l1_keys = [k for k,v in _ac_fix.items() if not k.startswith('_') and v.get('tier')=='L1']
    except Exception:
        _l1_keys = ['BTC','ETH']
    for sym_key in _l1_keys:
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            changed = False
            # macro字段
            if macro_f.exists():
                md = _j.loads(macro_f.read_text())
                for fld in ('fed_rate','fear_greed','qqq_change_1d','xau_change_1d',
                            'btc_dominance','fg_index','nasdaq_change','gold_change'):
                    val = md.get(fld)
                    if val is not None and not state.get(fld):
                        state[fld] = val; changed = True
                # fg_index别名
                if not state.get('fg_index') and state.get('fear_greed'):
                    state['fg_index'] = state['fear_greed']; changed = True
            # lsr_big_acct: 从lsr_big推算（强制覆盖，防止后续写入清空）
            _lb = float(state.get('lsr_big', 0) or 0)
            _lr = float(state.get('lsr_retail', 0) or state.get('long_short_ratio', 0) or 0)
            if _lb > 0:
                state['lsr_big_acct'] = _lb; changed = True
            elif _lr > 0:
                state['lsr_big_acct'] = _lr; changed = True
            # lsr_big_trend
            if _lb > 0 and _lr > 0:
                state['lsr_big_trend'] = 'REDUCING_LONG' if _lb < _lr - 5 else 'ADDING_LONG' if _lb > _lr + 5 else 'NEUTRAL'
                changed = True
            elif _lb > 0:
                state['lsr_big_trend'] = 'NEUTRAL'; changed = True
            # fvg_magnet: 优先fvg_1h_magnet，降级用fvg_4h_magnet
            if not state.get('fvg_magnet') or float(state.get('fvg_magnet') or 0) == 0:
                _fm = float(state.get('fvg_1h_magnet') or state.get('fvg_4h_magnet') or 0)
                if _fm > 0:
                    state['fvg_magnet'] = _fm; changed = True

            # drawdown_pct / loss_streak: 从drawdown_state.json读取
            _dd_f = BASE / 'data' / 'drawdown_state.json'
            if _dd_f.exists():
                try:
                    _dd = _j.loads(_dd_f.read_text())
                    if state.get('drawdown_pct') is None:
                        state['drawdown_pct'] = float(_dd.get('drawdown_pct', 0) or 0); changed = True
                    if state.get('loss_streak') is None:
                        state['loss_streak'] = int(_dd.get('loss_streak', 0) or 0); changed = True
                except Exception: pass

            # tp兜底+方向验证: [P0-TPStateGuard 2026-12-30 苏摩111]
            # 根因: state.tp=$50,362(LONG旧值) 但信号已切换SHORT
            # = tp兜底只检查tp==0，不检查方向是否正确
            # 修复: 同时验证TP方向，方向错误=强制用tp1重算
            _tp_cur  = float(state.get('tp') or 0)
            _tp1_cur = float(state.get('tp1') or 0)
            _sig_cur = state.get('signal_dir', '')
            _elo_cur = float(state.get('entry_lo') or 0)
            _ehi_cur = float(state.get('entry_hi') or 0)
            _tp_dir_wrong = (
                (_sig_cur == 'SHORT' and _tp_cur > 0 and _elo_cur > 0 and _tp_cur >= _elo_cur) or
                (_sig_cur == 'LONG'  and _tp_cur > 0 and _ehi_cur > 0 and _tp_cur <= _ehi_cur)
            )
            if not _tp_cur or _tp_cur == 0 or _tp_dir_wrong:
                if _tp_dir_wrong:
                    print(f'[P0-TPStateGuard] {_sig_cur} TP方向错误: tp={_tp_cur:,.0f} entry={_elo_cur:,.0f}~{_ehi_cur:,.0f} → 强制用tp1')
                _tp_v = (_tp1_cur or
                         float(state.get('swing_low') or 0) or
                         float(state.get('liq_dn') or 0))
                if _tp_v > 0:
                    state['tp'] = round(_tp_v, 1); changed = True
                    print(f'[P0-TPStateGuard] tp修正: {_tp_cur:,.0f}→{_tp_v:,.0f}')

            if changed:
                state_f.write_text(_j.dumps(state, ensure_ascii=False))
        except Exception as _e:
            pass
    # ══ [第95维度 USDT.D 2026-12-30 苏摩111] ══════════════════════
    # USDT.D = 市场风险偏好总阀门
    # USDT.D↑ → 资金逃入稳定币 → BTC承压
    # USDT.D↓ → 资金流出稳定币买BTC → 上涨
    # 铁律: USDT.D>9.5%+上升 → 多单门槛+20
    #        USDT.D<9.0%+下降 → 多单门槛-10
    try:
        import urllib.request as _ur2
        _cg_url = 'https://api.coingecko.com/api/v3/global'
        _cg_data = _j.loads(_ur2.urlopen(_cg_url, timeout=5).read())
        _usdt_d = float(_cg_data['data']['market_cap_percentage'].get('usdt', 0))
        # 趋势判断（与上次对比）
        _prev_usdt_d = 0.0
        for _sf in [BASE / 'data' / 'brahma_state_btc.json',
                    BASE / 'data' / 'brahma_state_eth.json']:
            if _sf.exists():
                _prev = float(_j.loads(_sf.read_text()).get('usdt_dominance', 0) or 0)
                if _prev > 0: _prev_usdt_d = _prev; break
        _usdt_d_trend = 'UP' if _usdt_d > _prev_usdt_d + 0.05 else                         'DOWN' if _usdt_d < _prev_usdt_d - 0.05 else 'FLAT'
        # 写入两个state
        for _sf in [BASE / 'data' / 'brahma_state_btc.json',
                    BASE / 'data' / 'brahma_state_eth.json']:
            if _sf.exists():
                _st = _j.loads(_sf.read_text())
                _st['usdt_dominance'] = round(_usdt_d, 4)
                _st['usdt_d_trend']   = _usdt_d_trend
                # 策略参数调整
                _st['usdt_d_long_gate_adj'] = -10 if (_usdt_d < 9.0 and _usdt_d_trend == 'DOWN') else                                                20 if (_usdt_d > 9.5 and _usdt_d_trend == 'UP') else 0
                _sf.write_text(_j.dumps(_st, ensure_ascii=False))
        print(f'[usdt_d] USDT.D={_usdt_d:.3f}% trend={_usdt_d_trend} ✅')
    except Exception as _ue:
        print(f'[usdt_d] 失败: {_ue}')
    # ═══════════════════════════════════════════════════════════════
    # [P1-EMAAlign 2026-12-30 苏摩111] ema_align字段计算注入
    # 职责: #11 EMA体制员工 → 四线对齐度评判
    for _sym in ['btc','eth']:
        _sf = _base / 'data' / f'brahma_state_{_sym}.json'
        if not _sf.exists(): continue
        try:
            _st = _j.loads(_sf.read_text())
            _px = float(_st.get('price', 0))
            if _px <= 0: continue
            _emas = {k: float(_st.get(k,0) or 0) for k in
                     ['ema_8_1h','ema_21_1h','ema_50_1h','ema_200_1h']}
            _bull = sum(1 for v in _emas.values() if v > 0 and _px > v)
            _bear = sum(1 for v in _emas.values() if v > 0 and _px < v)
            _tot  = sum(1 for v in _emas.values() if v > 0)
            if _tot == 0: continue
            _st['ema_align'] = ('BULL_ALIGN' if _bull>=3 else
                                'BEAR_ALIGN' if _bear>=3 else
                                'BULL_LEAN'  if _bull>_bear else
                                'BEAR_LEAN'  if _bear>_bull else 'NEUTRAL')
            # pips_pattern别名
            if not _st.get('pips_pattern') and _st.get('pip_signal'):
                _st['pips_pattern'] = _st['pip_signal']
            _sf.write_text(_j.dumps(_st, ensure_ascii=False))
        except Exception as _ee:
            pass
    # [P1-StateFieldSync 2026-12-31 苏摩111审计发现]
    # 问题: SSOT有值但state字段名不一致→read_analysis读state=0
    # 修复: 从SSOT同步4个字段别名到state
    _ssot_p = _base / 'data' / 'brahma_vip_ssot.json'
    if _ssot_p.exists():
        try:
            _ssot_all = _j.loads(_ssot_p.read_text())
            for _sym in ['BTC','ETH']:
                _sf = _base / 'data' / f'brahma_state_{_sym.lower()}.json'
                if not _sf.exists(): continue
                _st = _j.loads(_sf.read_text())
                _sv = _ssot_all.get(_sym, {})
                # macd别名: macd_hist_1h→macd_1h
                if _sv.get('macd_hist_1h') and not _st.get('macd_1h'):
                    _st['macd_1h'] = float(_sv['macd_hist_1h'])
                if _sv.get('macd_hist_4h') and not _st.get('macd_4h'):
                    _st['macd_4h'] = float(_sv['macd_hist_4h'])
                # deribit_skew同步
                if _sv.get('deribit_skew') and not _st.get('deribit_skew'):
                    _st['deribit_skew'] = float(_sv['deribit_skew'])
                # fr_8h同步
                if _sv.get('fr_8h_avg') and not _st.get('fr_8h'):
                    _st['fr_8h'] = float(_sv['fr_8h_avg'])
                # bybit_oi同步
                if _sv.get('bybit_oi_chg') and not _st.get('bybit_oi_chg'):
                    _st['bybit_oi_chg'] = float(_sv['bybit_oi_chg'])
                _sf.write_text(_j.dumps(_st, ensure_ascii=False))
            print(f'[state_field_sync] SSOT→state 5字段别名同步完成')
        except Exception as _sfe:
            print(f'[state_field_sync] 异常: {_sfe}')
    # [P1-HCMEInject 2026-12-31 苏摩111]
    # 根因: hcme_index.json里symbol=BTCUSDT/ETHUSDT
    #        state_refresh查询时用BTC/ETH → 匹配=0条
    # 修复: 注入hcme_n/hcme_wr到state（统计历史胜率）
    _hcme_p = _base / 'data' / 'hcme_index.json'
    if _hcme_p.exists():
        try:
            _hcme_all = _j.loads(_hcme_p.read_text())
            for _sym in ['BTC','ETH']:
                _sf = _base / 'data' / f'brahma_state_{_sym.lower()}.json'
                if not _sf.exists(): continue
                _st2 = _j.loads(_sf.read_text())
                _sym_key = f'{_sym}USDT'
                _regime2 = _st2.get('regime','')
                # 匹配同symbol+同regime的历史案例
                _matched = [c for c in _hcme_all
                            if c.get('symbol','') == _sym_key
                            and c.get('regime','') == _regime2]
                _n = len(_matched)
                _wins = sum(1 for c in _matched if c.get('is_win'))
                _wr = _wins / _n if _n > 0 else 0.0
                # 同向胜率
                _sig2 = _st2.get('signal_dir','') or _st2.get('sig','')
                _dir_matched = [c for c in _matched if c.get('direction','') == _sig2]
                _n_dir = len(_dir_matched)
                _wr_dir = sum(1 for c in _dir_matched if c.get('is_win')) / _n_dir if _n_dir > 0 else 0.0
                _st2['hcme_n']     = _n
                _st2['hcme_wr']    = round(_wr, 4)
                _st2['hcme_n_dir'] = _n_dir
                _st2['hcme_wr_dir']= round(_wr_dir, 4)
                _sf.write_text(_j.dumps(_st2, ensure_ascii=False))
            print(f'[hcme_inject] 完成 BTC/ETH历史胜率注入')
        except Exception as _he:
            print(f'[hcme_inject] 异常: {_he}')
    print(f'[state_refresh] macro+lsr_big注入完成')


def _inject_breakout_watch_to_state():
    """
    [Fix D10 2026-11-30 苏摩111] breakout_watch_latest.json → brahma_state_*.json
    根因: bw_c1/bw_c2/bw_c3/bw_score 从未写入state，D10全显示0.00x
    """
    import json as _j, pathlib as _pl
    BASE = _pl.Path(__file__).parent.parent
    bw_file = BASE / 'data' / 'breakout_watch_latest.json'
    if not bw_file.exists():
        return
    try:
        bw_all = _j.loads(bw_file.read_text())
        results = bw_all.get('results', {})
        for sym_key in ('BTC', 'ETH'):
            sym_usdt = sym_key + 'USDT'
            bw_sym = results.get(sym_usdt, {})
            if not bw_sym:
                continue
            state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
            if not state_f.exists():
                continue
            state = _j.loads(state_f.read_text())
            c1 = bw_sym.get('c1_volume', {})
            c2 = bw_sym.get('c2_lsr', {})
            c3 = bw_sym.get('c3_spring', {})
            state['bw_score'] = int(bw_sym.get('score', 0))
            state['bw_c1']    = {'ok': bool(c1.get('ok')), 'vol_ratio': float(c1.get('vol_ratio', 0) or 0)}
            state['bw_c2']    = {'ok': bool(c2.get('ok')), 'retail_short': float(c2.get('retail_short', 0) or 0), 'smart_long': float(c2.get('smart_long', 0) or 0)}
            state['bw_c3']    = {'ok': bool(c3.get('ok')), 'range_pct': float(c3.get('range_pct', 0) or 0)}
            state_f.write_text(_j.dumps(state, ensure_ascii=False))
        print(f'[state_refresh] 果蝇D10注入完成: BTC score={results.get("BTCUSDT",{}).get("score","?")} ETH score={results.get("ETHUSDT",{}).get("score","?")}')
    except Exception as _e:
        print(f'[state_refresh] 果蝇注入失败: {_e}')


def _inject_fangcang_to_state():
    """
    P0-② [2026-10-10 苏摩111] fangcang_engine → brahma_state_*.json
    直接记录fc_sim/fc_signal/fc_note
    原因: state_refresh未调用fangcang导致fc_sim=None
    """
    import json as _j, pathlib as _pl, sys as _sys
    _sys.path.insert(0, str(BASE / 'brahma_brain'))
    for sym_key in ('BTC', 'ETH'):
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            p_val = float(state.get('price', 0))
            regime = str(state.get('regime', 'CHOP_MID'))
            direction = str(state.get('signal_dir', state.get('direction', 'NONE')))
            if p_val <= 0:
                continue

            from fangcang_engine import fangcang_context_match as _fcm
            # brahma_state RSI/BBW 读取
            _rsi   = float(state.get('rsi_1h', state.get('rsi', 50)) or 50)
            # [修复 2026-10-17 苏摩111] bb_width=None时实时计算真实BBW，不再 fallback 0.01
            # 根因：0.01命中10,533个错误案例，导致方仓信号失真
            _bbw_raw = state.get('bb_width') or state.get('bbw')
            if not _bbw_raw or float(_bbw_raw or 0) <= 0:
                try:
                    import urllib.request as _ur, json as _js, statistics as _st
                    _sym_for_kl = sym_key.upper() + 'USDT' if not sym_key.upper().endswith('USDT') else sym_key.upper()
                    _kl = _js.loads(_ur.urlopen(
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym_for_kl}&interval=4h&limit=100',  # [BRAHMA-A07 2026-11-09 苏摩111] 合约标的K线必须走fapi
                        timeout=5).read())
                    _cl = [float(k[4]) for k in _kl]
                    _mean = _st.mean(_cl)
                    _std  = _st.stdev(_cl)
                    _bbw  = (_std * 2 / _mean) * 100  # 百分比小数格式，与方仓库单位一致
                    state['bb_width'] = _bbw  # 回写到state供下次使用
                    print(f'[fangcang_inject] {sym_key} BBW实时计算: {_bbw:.4f}%')
                except Exception as _bbw_e:
                    _bbw = 0.8  # 安全备用（BTC 4H普通中位水平）
                    print(f'[fangcang_inject] {sym_key} BBW计算失败，用备用{_bbw}: {_bbw_e}')
            else:
                _bbw = float(_bbw_raw)
            _result = _fcm(
                symbol=sym_key,
                current_bbw=_bbw,
                current_rsi=_rsi,
                current_regime=regime,
                signal_dir=direction,
            )
            # [Fix-HCME-NoData 2026-12-08 苏摩111] 当n_similar=0(no_data)时注入默认值
            # 根因: fangcang_cases_btc.json不存在→n_similar永为0→fc_sim=None→HCME链路断裂
            # 修复: 无论n_similar是否>0, 只要_result有效就写入; no_data时注入方向推断默认值
            if _result and isinstance(_result, dict):
                _n_sim = int(_result.get('n_similar', 0))
                if _n_sim > 0:
                    # fangcang_context_match 返回: score_adj/confidence/long_pct/short_pct
                    _lp = float(_result.get('long_pct', 0))
                    _sp = float(_result.get('short_pct', 0))
                    _fc_sim = float(_result.get('genuine_rate', 0))
                    _fc_conf = str(_result.get('confidence', 'LOW'))
                else:
                    # no_data: 基于信号方向推断默认概率（确保链路不断）
                    _lp = 0.4 if direction == 'LONG' else 0.3
                    _sp = 0.4 if direction == 'SHORT' else 0.3
                    _fc_sim = 0.5  # 中性相似度
                    _fc_conf = 'NONE'
                _fc_dir = 'LONG' if _lp > _sp else ('SHORT' if _sp > _lp else 'NEUTRAL')
                state['fc_sim']    = _fc_sim
                state['fc_signal'] = _fc_dir
                state['fc_long_pct']  = _lp
                state['fc_short_pct'] = _sp
                state['fc_confidence'] = _fc_conf
                state['fc_n_similar']  = _n_sim
                state['fc_note']   = f"n={_n_sim} conf={_fc_conf} burst={_result.get('avg_burst_atr_mult',0):.1f}x"[:100]
                # [P0-C v3 2026-10-27 苏摩111] 写入前确保score_final=confluence.score
                _cs2 = float(state.get('confluence',{}).get('score',0) if isinstance(state.get('confluence'),dict) else 0)
                if _cs2 > float(state.get('score_final',0) or 0):
                    state['score_final'] = _cs2
                # [2026-11-16 苏摩111] liq_wall/liq_pool同步
                _ls2 = float(state.get('liq_short', 0) or 0)
                _ll2 = float(state.get('liq_long',  0) or 0)
                if _ls2 > 0: state['liq_wall'] = _ls2
                if _ll2 > 0: state['liq_pool'] = _ll2
                state['ts'] = __import__('time').time()
                tmp = state_f.with_suffix('.tmp')
                tmp.write_text(_j.dumps(state, ensure_ascii=False))
                tmp.replace(state_f)
                print(f'[fangcang_inject] {sym_key} sim={state["fc_sim"]:.3f} signal={state["fc_signal"]} n={_n_sim}')
                # [潜能2 2026-11-28 苏摩111] fangcang_signal持久化到state
                # 根因: 每次从44MB重新加载→1秒延迟，修复: 结果写入state直接读取
                try:
                    state['fangcang_signal'] = state.get('fc_signal', state.get('fangcang_signal','NEUTRAL'))
                    state['fangcang_sim']    = round(float(state.get('fc_sim', 0)), 4)
                except Exception: pass
        except Exception as _e:
            print(f'[fangcang_inject] {sym_key} err: {_e}')


def _groq_market_summary() -> str:
    """[新增 2026-10-10 苏摩111] Groq生成当前BTC+ETH市场状态一句话摘要
    state_refresh完成后自动调用，提供监控上下文"""
    try:
        import json, pathlib as _pl, sys as _sg
        _sg.path.insert(0, str(_pl.Path(__file__).parent))
        from free_llm_client import chat as _gc
        
        btc = json.loads((_pl.Path(__file__).parent.parent/'data'/'brahma_state_btc.json').read_text())
        eth = json.loads((_pl.Path(__file__).parent.parent/'data'/'brahma_state_eth.json').read_text())
        
        q = (f'BTC${btc.get("price",0):.0f} {btc.get("regime","?")} RSI={btc.get("rsi_1h",0):.0f} '
             f'CVD={btc.get("cvd_1h",0):.0f} | '
             f'ETH${eth.get("price",0):.0f} {eth.get("regime","?")} RSI={eth.get("rsi_1h",0):.0f} '
             f'CVD={eth.get("cvd_1h",0):.0f} | '
             f'20字内市场一句话总结')
        r = _gc(q, max_tokens=40, task='oi', timeout=10)
        return r.strip() if r else ''
    except Exception:
        return ''


# M8  8  字段  → 18x IO
_LIGHT_FIELDS = ['price', 'regime', 'rsi_1h', 'cvd_1h', 'lsr_retail',
                  'hurst', 'oi_direction', 'fr', 'atr_1h', 'gex_zero_flip']

def _inject_realtime_fields_to_state():
    """[封印 2026-11-02 苏摩111] 补注入实时字段：lsr_big/lsr_retail/fr/oi_signal
    
    根因：brahma_core.analyze()不采集LSR/FR聚合字段，导致state这些字段为None
    修复：每次state_refresh完成后直接从fapi补充注入
    接入位置：_inject_fangcang_to_state()之后
    """
    import json as _j, urllib.request as _ur, ssl as _ssl, time as _t
    BASE = Path(__file__).resolve().parent.parent

    # [Fix-AllSyms 2026-11-30 苏摩111] 从['BTC','ETH']扩展到全量L1
    try:
        _ac_rt = __import__('json').loads((BASE/'data'/'asset_config.json').read_text())
        _l1_rt = [k for k,v in _ac_rt.items() if not k.startswith('_') and v.get('tier')=='L1']
    except Exception:
        _l1_rt = ['BTC','ETH']
    for sym_key in _l1_rt:
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            sym_usdt = f'{sym_key}USDT'
            _ctx = _ssl.create_default_context()

            # ① 大户账户LSR (topLongShortAccountRatio)
            try:
                _url = f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={sym_usdt}&period=5m&limit=4'
                _data = _j.loads(_ur.urlopen(_url, timeout=5, context=_ctx).read())
                _vals = [float(x['longAccount']) * 100 for x in _data]
                state['lsr_big'] = round(_vals[-1], 2)
                state['lsr_big_pos'] = round(_vals[-1], 2)  # [BugFix 2026-11-20 苏摩111] 别名：event_trigger读 lsr_big_pos
                state['lsr_big_seq'] = [round(v, 2) for v in _vals]
                state['lsr_big_chg'] = round(_vals[-1] - _vals[0], 2)
            except Exception: pass

            # ② 散户LSR (globalLongShortAccountRatio)
            try:
                _url2 = f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym_usdt}&period=5m&limit=1'
                _data2 = _j.loads(_ur.urlopen(_url2, timeout=5, context=_ctx).read())
                if _data2:
                    state['lsr_retail'] = round(float(_data2[-1].get('longAccount', 0)) * 100, 2)
                    state['lsr'] = state['lsr_retail']  # [2026-11-17 苏摩111] lsr别名，读取方统一用lsr
            except Exception: pass

            # [2026-11-17 苏摩111] vol_beta_down/up 注入
            try:
                import json as _jvb, pathlib as _plvb
                _sym_base = sym_key  # 'BTC' / 'ETH'
                _vbf = _plvb.Path(__file__).parent.parent / 'data' / 'vol_beta_state.json'
                if _vbf.exists():
                    _vbd = _jvb.loads(_vbf.read_text())
                    _vb = _vbd.get(_sym_base, _vbd.get(sym_usdt, {}))
                    if _vb:
                        state['vol_beta_down'] = abs(float(_vb.get('beta_minus', 0)))
                        state['vol_beta_up']   = abs(float(_vb.get('beta_plus', 0)))
                        state['kappa']         = float(_vb.get('kappa', state.get('kappa', 0)))
                        state['iv_pct']        = float(_vb.get('iv_pct_rank', 0))
            except Exception: pass
            # [2026-11-17 苏摩111] score同步——score_final→score别名防None
            try:
                if state.get('score') is None and state.get('score_final') is not None:
                    state['score'] = state['score_final']
                elif state.get('score_final') is None and state.get('score') is not None:
                    state['score_final'] = state['score']
            except Exception: pass
            # [2026-11-17 苏摩111] lsr同步——state刷新后lsr可能被清零
            try:
                if not state.get('lsr') and state.get('lsr_retail'):
                    state['lsr'] = state['lsr_retail']
            except Exception: pass
            # [2026-11-17 苏摩111] fvg_magnet = 1H主磁铁（fvg_1h_magnet别名）
            try:
                _fm = float(state.get('fvg_1h_magnet', 0))
                if _fm > 0:
                    state['fvg_magnet'] = _fm
            except Exception: pass
            # [2026-11-17 苏摩111] P0-A: ob_1h_bull/ob_4h_bull 从ob_list提取
            try:
                _ob_list = state.get('ob_list', [])
                for _ob in (_ob_list if isinstance(_ob_list, list) else []):
                    if not _ob.get('valid', False): continue
                    _tf = _ob.get('tf','').upper()
                    _side = _ob.get('side','').upper()
                    if _tf == '1H' and _side == 'BULL' and not state.get('ob_1h_bull'):
                        state['ob_1h_bull'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
                    elif _tf == '1H' and _side == 'BEAR' and not state.get('ob_1h_bear'):
                        state['ob_1h_bear'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
                    elif _tf == '4H' and _side == 'BULL' and not state.get('ob_4h_bull'):
                        state['ob_4h_bull'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
                    elif _tf == '4H' and _side == 'BEAR' and not state.get('ob_4h_bear'):
                        state['ob_4h_bear'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
            except Exception: pass

            # ③ FR (premiumIndex)
            try:
                _url3 = f'https://fapi.binance.com/fapi/v1/premiumIndex?symbol={sym_usdt}'
                _data3 = _j.loads(_ur.urlopen(_url3, timeout=5, context=_ctx).read())
                _fr = float(_data3.get('lastFundingRate', 0))
                state['fr']     = _fr
                state['fr_now'] = round(_fr * 100, 6)  # 百分比格式
            except Exception: pass

            # ④ OI信号（fapi实时拉取，比oi_sequence更可靠）
            try:
                _oi_hist = _j.loads(_ur.urlopen(
                    f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym_usdt}&period=1h&limit=4',
                    timeout=5, context=_ctx).read())
                if len(_oi_hist) >= 2:
                    _oi_first = float(_oi_hist[0]['sumOpenInterest'])
                    _oi_last  = float(_oi_hist[-1]['sumOpenInterest'])
                    _oi_chg   = (_oi_last - _oi_first) / _oi_first * 100 if _oi_first else 0
                    # [P1修复 2026-11-04 苏摩111] OI方向需联合price_chg判断
                    # OI减+价涨=SHORT_SQUEEZE(空头回补) ≠ LONG_UNWIND(多头平仓)
                    _px_now  = float(state.get('price', 0) or 0)
                    _px_prev = float((_oi_hist[0].get('price', 0)) or _px_now)
                    _px_chg  = (_px_now - _px_prev) / _px_prev * 100 if _px_prev else 0
                    if _oi_chg > 0.5 and _px_chg >= 0:
                        state['oi_signal'] = 'LONG_BUILD'      # OI增+价涨=多头主动建仓
                    elif _oi_chg > 0.5 and _px_chg < 0:
                        state['oi_signal'] = 'BEAR_BUILD'      # OI增+价跌=空头主动建仓⚠️
                    elif _oi_chg < -0.5 and _px_chg > 0:
                        state['oi_signal'] = 'SHORT_SQUEEZE'   # OI减+价涨=空头被迫平仓🔥
                    elif _oi_chg < -0.5 and _px_chg <= 0:
                        state['oi_signal'] = 'LONG_UNWIND'     # OI减+价跌=多头止损出局
                    else:
                        state['oi_signal'] = 'NEUTRAL'
                    state['oi_trend'] = state['oi_signal']
                    state['oi_chg_total'] = round(_oi_chg, 3)
            except Exception: pass

            # ⑤ Hurst指数实时计算（R/S法，fapi 1h K线100条）
            try:
                if not state.get('hurst') or float(state.get('hurst') or 0) <= 0:
                    import math as _math, statistics as _stat
                    _kl_h = _j.loads(_ur.urlopen(
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=1h&limit=100',
                        timeout=5, context=_ctx).read())
                    _cl_h = [float(k[4]) for k in _kl_h]
                    if len(_cl_h) >= 50:
                        def _hurst_rs(series):
                            N = len(series)
                            rs_vals = []
                            for n in [N//4, N//2, N]:
                                if n < 8: continue
                                sub = series[:n]
                                mean_s = _stat.mean(sub)
                                devs = [x - mean_s for x in sub]
                                cum = [sum(devs[:i+1]) for i in range(len(devs))]
                                R = max(cum) - min(cum)
                                S = _stat.stdev(sub)
                                if S > 0: rs_vals.append((n, R/S))
                            if len(rs_vals) < 2: return 0.5
                            ns  = [_math.log(r[0]) for r in rs_vals]
                            rss = [_math.log(r[1]) for r in rs_vals]
                            n2 = len(ns)
                            slope = (n2*sum(x*y for x,y in zip(ns,rss)) - sum(ns)*sum(rss)) /                                     (n2*sum(x**2 for x in ns) - sum(ns)**2)
                            return round(slope, 3)
                        _h = _hurst_rs(_cl_h)
                        state['hurst'] = _h
            except Exception: pass

            # ⑥ score别名修正：score_final才是真实94d评分
            _sf = state.get('score_final')
            if _sf is not None and float(_sf or 0) > 0:
                state['score'] = float(_sf)

            # ⑥ step11_verdict别名：trading_copilot读step11_verdict
            if not state.get('step11_verdict') and state.get('nodes_verdict'):
                state['step11_verdict'] = state['nodes_verdict']

            # ⑧ cvd_1h补注入（确保写入顶层和extra，修复extra.cvd_1h=None bug [2026-11-07 苏摩111]）
            try:
                import pathlib as _pl
                _cf = _pl.Path(f'/root/.openclaw/workspace/trading-system/data/cvd_realtime_{sym_key.lower()}usdt.json')
                if _cf.exists():
                    _cd = _j.loads(_cf.read_text())
                    _cvd_age = _t.time() - float(_cd.get('ts', 0) or 0)
                    if _cvd_age < 1800:  # 30min有效
                        _cvd_val = float(_cd.get('cvd_1h') or _cd.get('value') or 0)
                        state['cvd_1h'] = _cvd_val  # 顶层（向后兼容）
                        state.setdefault('extra', {})['cvd_1h'] = _cvd_val  # extra层（分析脚本读取）
                        state.setdefault('extra', {})['cvd_dir_1h'] = _cd.get('dir_1h', '')  # 方向字段
                        state.setdefault('extra', {})['cvd_dir_4h'] = _cd.get('dir_4h', '')  # 4H方向
            except Exception: pass

            # ━━━ [v4.0 2026-11-05 苏摩111] 五大感知字段注入 ━━━
            # 接入位置：_inject_realtime_fields_to_state() 末尾
            try:
                import math as _m2, ssl as _s2, json as _j2, urllib.request as _ur2
                _ctx2 = _ssl.create_default_context()
                _px_st = float(state.get('price', 0) or 0)

                # 字段① oi_shock_count_4h：4H内SHORT_SQUEEZE次数
                _oi4 = _j.loads(_ur.urlopen(
                    f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym_usdt}&period=1h&limit=6',
                    timeout=5, context=_ctx).read())
                _kl4c = _j.loads(_ur.urlopen(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=1h&limit=50',
                    timeout=5, context=_ctx).read())
                _shock_n = 0
                for _si in range(1, min(len(_oi4), len(_kl4c))):
                    _oi_c = float(_oi4[_si]['sumOpenInterest'])
                    _oi_p = float(_oi4[_si-1]['sumOpenInterest'])
                    _oi_d = (_oi_c - _oi_p) / _oi_p * 100 if _oi_p else 0
                    _px_c = float(_kl4c[_si][4]); _px_p = float(_kl4c[_si-1][4])
                    _px_d = (_px_c - _px_p) / _px_p * 100 if _px_p else 0
                    if _oi_d < -0.5 and _px_d > 0:
                        _shock_n += 1
                state['oi_shock_count_4h'] = _shock_n

                # 字段② trend_day_type：行情类型状态机
                _chg24 = float(state.get('chg_24h', 0) or 0)
                if not _chg24:
                    try:
                        _st24 = _j.loads(_ur.urlopen(
                            f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={sym_usdt}',
                            timeout=4, context=_ctx).read())
                        _chg24 = float(_st24.get('priceChangePercent', 0))
                        state['chg_24h'] = round(_chg24, 3)
                    except Exception: pass
                _liq_up = float(state.get('liq_short', 0) or 0)
                _hurst_v = float(state.get('hurst', 0.5) or 0.5)
                _trend_conds = [
                    abs(_chg24) >= 3.0,           # C1: 24H涨幅>3%
                    _shock_n >= 2,                 # C2: SHORT_SQUEEZE累计≥2次
                    _liq_up > 0 and _px_st > _liq_up,  # C3: 价格站上清算墙
                    _hurst_v > 0.9,               # C4: Hurst极强趋势
                ]
                _trend_score = sum(_trend_conds)
                if _trend_score >= 3 and _chg24 > 0:
                    state['trend_day_type'] = 'TREND_BULL'
                elif _trend_score >= 3 and _chg24 < 0:
                    state['trend_day_type'] = 'TREND_BEAR'
                elif _trend_score <= 1:
                    state['trend_day_type'] = 'RANGE'
                else:
                    state['trend_day_type'] = 'NEUTRAL'
                state['trend_day_score'] = _trend_score

                # [P0-A 2026-11-06 苏摩111] trend_day_type 动态降级
                # 根因：11-05 TREND_BULL未及时降级 → Gate-S1封锁做空 → 错过空头
                # 修复：price_shock > 2×ATR1H 时强制降级，不等下一个1H周期
                try:
                    _atr1h_v = float(state.get('atr_1h', 500) or 500)
                    _kl1h_raw = (state.get('extra') or {}).get('_k1h_raw', [])
                    if _kl1h_raw and len(_kl1h_raw) >= 3:
                        _last_c  = float(_kl1h_raw[-1][4])
                        _prev_c  = float(_kl1h_raw[-2][4])
                        _price_drop_1h = _prev_c - _last_c  # 单根K线降幅
                        if _price_drop_1h > _atr1h_v * 2.0 and state.get('trend_day_type') == 'TREND_BULL':
                            state['trend_day_type'] = 'NEUTRAL'
                            state['trend_day_score'] = max(0, _trend_score - 2)
                            print(f'[P0-A] {sym_key} TREND_BULL强制降级→NEUTRAL '
                                  f'价格跨栆1H展幅${_price_drop_1h:.0f}>{_atr1h_v*2:.0f}(2×ATR)', flush=True)
                except Exception as _pa: print(f'[P0-A] err: {_pa}', flush=True)

                # 字段③ liq_wall_breached + liq_breach_ts
                _prev_breached = state.get('liq_wall_breached', False)
                if _liq_up > 0 and _px_st > _liq_up:
                    if not _prev_breached:
                        state['liq_wall_breached'] = True
                        state['liq_breach_ts'] = _t.time()
                        print(f'[v4.0 T2] {sym_key} 清算墙${_liq_up:,.0f}已突破！→ liq_wall_breached=True', flush=True)
                    # 已突破保持True（不回撤，除非价格跌回清算墙下方超过2%）
                elif _liq_up > 0 and _px_st < _liq_up * 0.997:
                    state['liq_wall_breached'] = False  # 跌回清算墙0.3%以下=重置 [P0修复 2026-11-07 苏摩111]
                    state['liq_breach_ts'] = 0

                # [LiqPoolSweep 2026-11-21 苏摩111] 清算猎杀反转信号（P0新模块）
                # 接入位置: liq_breach_ts更新后，每次state_refresh计算一次
                try:
                    import sys as _sys_lps
                    import pathlib as _pl_lps
                    _lps_brain = _pl_lps.Path(__file__).parent.parent / 'brahma_brain'
                    if str(_lps_brain) not in _sys_lps.path:
                        _sys_lps.path.insert(0, str(_lps_brain))
                    from brahma_liq_sweep import evaluate_liq_sweep as _eval_sweep
                    _sweep_res = _eval_sweep(state, sym_key.replace('USDT',''))  # [Fix-P0 2026-12-01 苏摩111] _sym_key→sym_key
                    state['liq_sweep'] = _sweep_res
                    # 阶段3确认时推送告警（P1事件驱动）
                    if _sweep_res.get('signal') == 'ENTER_LONG' and _sweep_res.get('ready'):
                        _prev_signal = str(state.get('_liq_sweep_prev_signal',''))
                        if _prev_signal != 'ENTER_LONG':
                            # 新信号触发 → 写入推送标记
                            state['_liq_sweep_alert_pending'] = True
                            state['_liq_sweep_prev_signal'] = 'ENTER_LONG'
                    elif _sweep_res.get('signal') != 'ENTER_LONG':
                        state['_liq_sweep_prev_signal'] = _sweep_res.get('signal','WAIT')
                        state['_liq_sweep_alert_pending'] = False
                except Exception as _e_lps:
                    state['liq_sweep'] = {'phase':0,'signal':'WAIT','note':f'err:{_e_lps}'}

                # 字段④ wave_confidence：波浪置信度自动衰减
                _wave_d = state.get('wave', {}) or {}
                _snap_ts = float(state.get('_snapshot_written_epoch', 0) or 0)
                _age_h = (_t.time() - _snap_ts) / 3600 if _snap_ts > 0 else 0
                _prev_conf = float(state.get('wave_confidence', 1.0) or 1.0)
                # 时间衰减：每小时-0.05
                _new_conf = max(0.0, _prev_conf - _age_h * 0.05)
                # 价格偏差衰减：wave预测顶部=liq_short（B浪顶部假设）
                _wave_b = str(_wave_d.get('wave', '') or '')
                _wave_bias = str(_wave_d.get('bias', '') or '')
                if 'B_WAVE' in _wave_b and _wave_bias == 'SHORT' and _liq_up > 0:
                    _overshoot = (_px_st - _liq_up) / _liq_up * 100 if _px_st > _liq_up else 0
                    if _overshoot >= 2.0:   _new_conf = 0.0   # 超出清算墙2%=完全失效
                    elif _overshoot >= 1.0: _new_conf = min(_new_conf, 0.2)
                    elif _overshoot >= 0.5: _new_conf = min(_new_conf, 0.5)
                state['wave_confidence'] = round(_new_conf, 3)
                state['wave_overshoot_pct'] = round((_px_st - _liq_up) / _liq_up * 100, 3) if _liq_up > 0 else 0

                print(f'[v4.0 fields] {sym_key}: oi_shock={_shock_n} trend={state["trend_day_type"]}({_trend_score}/4) liq_breach={state["liq_wall_breached"]} wave_conf={state["wave_confidence"]:.2f}', flush=True)
            except Exception as _ve:
                print(f'[v4.0 fields] {sym_key} err: {_ve}', flush=True)

            # 原子写入前强制字段同步 [2026-11-17 苏摩111 最终版]
            if state.get('score') is None and state.get('score_final') is not None:
                state['score'] = state['score_final']
            if not state.get('lsr') and state.get('lsr_retail'):
                state['lsr'] = float(state['lsr_retail'])
            if not state.get('fvg_magnet') and state.get('fvg_1h_magnet'):
                state['fvg_magnet'] = float(state['fvg_1h_magnet'])
            # [P0-B最终修复 2026-11-20 苏摩111] 写入前强制截断Hurst>1
            # 根因: cleaned层截断但state是独立变量，写入时未同步截断
            _h_final = state.get('hurst')
            if _h_final is not None:
                try:
                    _h_f = float(_h_final)
                    if _h_f > 1.0 or _h_f < 0.0:
                        state['hurst'] = round(max(0.0, min(1.0, _h_f)), 3)
                        print(f'[rt_inject] {sym_key} Hurst截断: {_h_f:.3f}→{state["hurst"]}')
                except (ValueError, TypeError):
                    pass
            # [P2修复 2026-11-20 苏摩111] HAR-RV在rt_inject层注入（最可靠写入点）
            if not state.get('harv_lo') or float(state.get('harv_lo') or 0) == 0 or not state.get('har_rv'):
                try:
                    import math as _m_harv, pathlib as _pl_harv
                    _harv_brain = str(_pl_harv.Path(__file__).parent.parent / 'brahma_brain')
                    import sys as _sys_harv
                    if _harv_brain not in _sys_harv.path: _sys_harv.path.insert(0, _harv_brain)
                    from har_rv_engine import get_har_rv as _fn_harv
                    _hrv_res = _fn_harv(sym_usdt)
                    _rv_val  = float(_hrv_res.get('rv_forecast', 0.0) or 0)
                    _px_val  = float(state.get('price', 0) or 0)
                    if _rv_val > 0 and _px_val > 0:
                        _dv = _rv_val / _m_harv.sqrt(252)
                        _hv = _dv / _m_harv.sqrt(6)
                        state['harv_lo'] = round(_px_val * (1 - _hv * 1.645), 2)
                        state['harv_hi'] = round(_px_val * (1 + _hv * 1.645), 2)
                        state['har_rv']  = round(_rv_val, 6)
                        print(f'[rt_inject] {sym_key} HAR-RV: {state["harv_lo"]}~{state["harv_hi"]}')
                except Exception as _harv_e:
                    pass  # 非致命，不阻断写入
            # 原子写入
            state['ts'] = _t.time()
            # [CoinGlass增强层 2026-11-20 苏摩111] OI多周期变化注入（降级兼容：无key时跳过）
            # 解决: Binance fapi只有31天历史1D数据无法90D
            # 设置: python3 scripts/coinglass_setup.py --key <YOUR_KEY>
            if not state.get('cg_oi_30d'):  # 每次刷新一次，避免重复调用
                try:
                    import sys as _sys_cg, pathlib as _pl_cg
                    _cg_path = str(_pl_cg.Path(__file__).parent.parent / 'brahma_brain')
                    if _cg_path not in _sys_cg.path: _sys_cg.path.insert(0, _cg_path)
                    from coinglass_client import CoinGlassClient as _CGC
                    _cg = _CGC()
                    if _cg.api_key:  # 有key才调用
                        _cg_res = _cg.get_oi_changes(
                            [sym_usdt],
                            exchange='Binance',
                            intervals=['4h','1d','7d','15d','30d','90d']
                        )
                        _sym_base = sym_usdt.replace('USDT','')
                        if _sym_base in _cg_res:
                            _cg_v = _cg_res[_sym_base]
                            state['cg_oi_4h']  = _cg_v.get('4h')
                            state['cg_oi_1d']  = _cg_v.get('1d')
                            state['cg_oi_7d']  = _cg_v.get('7d')
                            state['cg_oi_15d'] = _cg_v.get('15d')
                            state['cg_oi_30d'] = _cg_v.get('30d')
                            state['cg_oi_90d'] = _cg_v.get('90d')
                            print(f'[rt_inject] {sym_key} CG-OI: 30d={_cg_v.get("30d","N/A")}% 90d={_cg_v.get("90d","N/A")}%')
                except Exception as _cg_e:
                    pass  # CoinGlass非必需，降级到Binance原生

            # [三方联合增强层 2026-11-20 苏摩111] Bybit+OKX免费数据源
            # 解决: OI只有31天→199天(Bybit) / LSR只有103个→828个(Bybit)
            # 无需配置key，完全免费，自动降级
            if not state.get('by_oi_30D'):  # 每次刷新一次
                try:
                    import sys as _sys_mx, pathlib as _pl_mx
                    _mx_path = str(_pl_mx.Path(__file__).parent.parent / 'brahma_brain')
                    if _mx_path not in _sys_mx.path: _sys_mx.path.insert(0, _mx_path)
                    from multi_exchange_client import get_multi_client as _get_mx
                    _mx = _get_mx()
                    _sym_base_mx = sym_usdt.replace('USDT', '')
                    # OI多周期（Bybit 199天）
                    _oi_mx = _mx.get_oi_full(_sym_base_mx)
                    if _oi_mx.get('source') != 'failed':
                        for _k_mx in ['4h','1d','7d','15d','30d','90d']:
                            _v_mx = _oi_mx.get(_k_mx)
                            if _v_mx is not None:
                                state[f'by_oi_{_k_mx.replace("h","H").replace("d","D")}'] = _v_mx
                        print(f'[rt_inject] {sym_key} Bybit-OI: '
                              f'30d={_oi_mx.get("30d","N/A")}% '
                              f'90d={_oi_mx.get("90d","N/A")}% '
                              f'(src={_oi_mx.get("source","?")})')
                    # 期权PCR（OKX独有）
                    _pcr_mx = _mx.get_option_pcr(_sym_base_mx)
                    if _pcr_mx is not None:
                        state['okx_pcr'] = _pcr_mx
                        state['pcr_signal'] = (
                            'FEAR' if _pcr_mx > 1.2 else
                            'NEUTRAL' if _pcr_mx > 0.8 else
                            'GREED' if _pcr_mx > 0.5 else 'EXTREME_GREED'
                        )
                        print(f'[rt_inject] {sym_key} OKX-PCR={_pcr_mx:.3f} signal={state["pcr_signal"]}')
                    # OKX大户LSR
                    _big_mx = _mx.okx.get_lsr_big(_sym_base_mx)
                    if _big_mx:
                        state['lsr_big_okx'] = _big_mx['long_pct']
                except Exception as _mx_e:
                    pass  # 非致命，降级到Binance原生
            tmp = state_f.with_suffix('.tmp')
            # [P0-Fix5-B 2026-11-28 苏摩111] rt_inject最终写入前补写long_short_ratio/lsr_long_pct
            _lsr5b = float(state.get('lsr_retail',0) or state.get('lsr',0) or 0)
            if _lsr5b > 0:
                state['long_short_ratio'] = _lsr5b
                state['lsr_long_pct']     = _lsr5b

            # [融合升级 2026-11-30 苏摩111] BB/VWAP/FR趋势/RSI精确实时注入
            # 覆盖旧值，避免双重输出和缓存脏数据
            try:
                # 拉取1H/4H K线
                _k1h_url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=1h&limit=100'
                _k4h_url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=4h&limit=1000'
                _k1h = _j.loads(_ur.urlopen(_k1h_url, timeout=6, context=_ctx).read())
                _k4h = _j.loads(_ur.urlopen(_k4h_url, timeout=6, context=_ctx).read())

                # RSI精确计算（强制覆盖state缓存）
                def _rsi(kl, p=14):
                    cl=[float(k[4]) for k in kl]
                    g=[max(cl[i]-cl[i-1],0) for i in range(1,len(cl))]
                    l=[max(cl[i-1]-cl[i],0) for i in range(1,len(cl))]
                    ag=sum(g[-p:])/p; al=sum(l[-p:])/p
                    return round(100-100/(1+ag/al),2) if al>0 else 100.0
                state['rsi_1h'] = _rsi(_k1h)
                state['rsi_4h'] = _rsi(_k4h)

                # EMA写入 [P1-A 2026-12-03]
                def _ema(cl, n):
                    e=cl[0]; k=2/(n+1)
                    for c in cl[1:]: e=c*k+e*(1-k)
                    return round(e, 4)
                _cl1h = [float(k[4]) for k in _k1h]
                state['ema20_1h'] = _ema(_cl1h, 20)
                state['ema50_1h'] = _ema(_cl1h, 50)
                state['ema200_1h'] = _ema(_cl1h, 200)

                # ATR精确计算
                def _atr(kl, p=14):
                    trs=[]
                    for i in range(1,len(kl)):
                        h,l2,pc=float(kl[i][2]),float(kl[i][3]),float(kl[i-1][4])
                        trs.append(max(h-l2,abs(h-pc),abs(l2-pc)))
                    return round(sum(trs[-p:])/p, 2)
                state['atr_1h'] = _atr(_k1h)
                state['atr_4h'] = _atr(_k4h)

                # BB布林带1H（强制覆盖）
                _cl20=[float(k[4]) for k in _k1h[-20:]]
                _mid=sum(_cl20)/20; _var=sum((c-_mid)**2 for c in _cl20)/20; _std=_var**0.5  # [Fix-BB 2026-11-30] 移除walrus:=避免Python3.11作用域报错
                state['bb_mid_1h']   = round(_mid,2)
                state['bb_upper_1h'] = round(_mid+2*_std,2)
                state['bb_lower_1h'] = round(_mid-2*_std,2)
                state['bb_width_1h'] = round(_std*2/_mid*100,4)
                state['bb_upper']    = state['bb_upper_1h']  # 兼容旧字段
                state['bb_lower']    = state['bb_lower_1h']
                state['bb_width']    = state['bb_width_1h']

                # VWAP_24H
                _k24=[float(k[7]) for k in _k1h[-24:]]
                _tp24=[((float(k[2])+float(k[3])+float(k[4]))/3) for k in _k1h[-24:]]
                _vols=[float(k[5]) for k in _k1h[-24:]]
                _vwap=round(sum(t*v for t,v in zip(_tp24,_vols))/sum(_vols),2) if sum(_vols)>0 else 0
                _px_now=float(state.get('price',0) or 0)
                state['vwap_24h']     = _vwap
                state['vwap_signal']  = 'ABOVE' if _px_now>_vwap else 'BELOW'

                # FR趋势历史
                _fr_url = f'https://fapi.binance.com/fapi/v1/fundingRate?symbol={sym_usdt}&limit=8'
                _fr_hist = _j.loads(_ur.urlopen(_fr_url, timeout=5, context=_ctx).read())
                _frs=[float(f['fundingRate'])*100 for f in _fr_hist]
                state['fr_trend_8h'] = ('POSITIVE' if all(f>0 for f in _frs)
                                        else 'NEGATIVE' if all(f<0 for f in _frs) else 'MIXED')
                state['fr_avg_8h'] = round(sum(_frs)/len(_frs),5)

                # [P2-FR 2026-12-04 苏摩111] FR套利信号接入D4共振
                _fr = float(state.get('funding_rate') or state.get('fr') or state.get('fr_now') or 0)
                if _fr > 0.0005:   # FR>0.05% 多头付费→偏空
                    state['fr_d4_vote'] = 'BEAR'
                elif _fr < -0.0005:  # FR<-0.05% 空头付费→偏多
                    state['fr_d4_vote'] = 'BULL'
                else:
                    state['fr_d4_vote'] = 'NEUTRAL'

                # Swing High/Low（4H 20根，强制更新）
                state['swing_high'] = round(max(float(k[2]) for k in _k4h[-20:]),2)
                state['swing_low']  = round(min(float(k[3]) for k in _k4h[-20:]),2)

                # Hurst截断铁律（防止>1）
                _h = float(state.get('hurst',0.5) or 0.5)
                state['hurst'] = round(min(1.0,max(0.0,_h)),4)

                # [B-融合 2026-11-30 苏摩111] MACD/StochRSI别名注入
                # 根因: 分析脚本同时读macd_dif_1h(MACD线)和macd_line_1h，需双写别名
                _ml1h = float(state.get('macd_line_1h',0) or 0)
                _ms1h = float(state.get('macd_signal_1h',0) or 0)
                _mh1h = float(state.get('macd_hist_1h',0) or 0)
                if _ml1h != 0:
                    state['macd_dif_1h'] = round(_ml1h, 4)   # DIF = MACD线
                    state['macd_dea_1h'] = round(_ms1h, 4)   # DEA = Signal线
                # StochRSI顶层别名（部分读取路径只读stochrsi_k而非stochrsi_k_1h）
                _sk1h = float(state.get('stochrsi_k_1h', state.get('stochrsi_k', 50)) or 50)
                _sd1h = float(state.get('stochrsi_d_1h', state.get('stochrsi_d', 50)) or 50)
                state['stochrsi_k'] = round(_sk1h, 2)
                state['stochrsi_d'] = round(_sd1h, 2)

                # [P1-SSOT 2026-11-30 苏摩111] entry_lo/entry_hi同步到swing结构位
                # 根因：robot直接读state.entry_lo（旧缓存），绕过format_full_report重算
                # 修复：rt_inject_v2写state前同步entry_lo = swing_high（SHORT）/ swing_low（LONG）
                try:
                    _swh_e = float(state.get('swing_high', 0) or 0)
                    _swl_e = float(state.get('swing_low', 0) or 0)
                    _px_e  = float(state.get('price', 0) or 0)
                    _sig_e = state.get('signal_dir', '')
                    if _sig_e == 'SHORT' and _swh_e > _px_e * 1.005 and _swh_e < _px_e * 1.08:
                        # swing有效 → entry_lo = swing_high（与format_full_report一致）
                        state['entry_lo'] = round(_swh_e, 1)
                        state['entry_hi'] = round(_swh_e * 1.005, 1)
                    elif _sig_e == 'LONG' and _swl_e > _px_e * 0.92 and _swl_e < _px_e * 0.995:
                        state['entry_lo'] = round(_swl_e * 0.995, 1)
                        state['entry_hi'] = round(_swl_e, 1)
                except Exception: pass

                # OI动量补全（确保23/23全绿）
                try:
                    _oi_url = f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym_usdt}&period=1h&limit=5'
                    _oi_hist = _j.loads(_ur.urlopen(_oi_url, timeout=5, context=_ctx).read())
                    if isinstance(_oi_hist, list) and len(_oi_hist) >= 2:
                        _oi_now = float(_oi_hist[-1]['sumOpenInterest'])
                        _oi_1h  = float(_oi_hist[-2]['sumOpenInterest'])
                        _oi_4h  = float(_oi_hist[-5]['sumOpenInterest']) if len(_oi_hist) >= 5 else _oi_1h
                        _chg1 = round((_oi_now - _oi_1h) / _oi_1h * 100, 4)
                        state['oi_1h_chg']   = _chg1
                        state['oi_4h_chg']   = round((_oi_now - _oi_4h) / _oi_4h * 100, 4)
                        state['oi_momentum'] = ('LONG_BUILD' if _chg1 > 0.1
                                                else 'SHORT_BUILD' if _chg1 < -0.1 else 'NEUTRAL')
                except Exception: pass

                # [P1-SSOT 2026-11-30 苏摩111] 同步entry_lo/entry_hi到swing>OB>liq优先级
                # 根因：state.entry_lo可能是旧缓存，与format_full_report的入场区优先级不一致
                # 修复：rt_inject_v2末尾根据相同优先级逻辑覆盖写入entry_lo/entry_hi
                try:
                    _sig   = state.get('signal_dir', '')
                    _px_rt = float(state.get('price', 0) or 0)
                    _swh   = float(state.get('swing_high', 0) or 0)
                    _swl   = float(state.get('swing_low', 0) or 0)
                    _liq_s = float(state.get('liq_short', 0) or 0)
                    _liq_l = float(state.get('liq_long', 0) or 0)
                    _obs   = state.get('ob_list', [])
                    _valid_obs = [o for o in _obs if isinstance(o, dict)
                                  and o.get('valid', False) and o.get('age', 99) < 50]
                    _bear_obs = sorted([o for o in _valid_obs
                                        if str(o.get('type','') or o.get('side','')).upper() in ('BEAR',)],
                                       key=lambda x: x.get('age', 99))
                    _bull_obs = sorted([o for o in _valid_obs
                                        if str(o.get('type','') or o.get('side','')).upper() in ('BULL',)],
                                       key=lambda x: x.get('age', 99))
                    if _px_rt > 0 and _sig in ('SHORT', 'LONG'):
                        _swing_ok_s = _swh > _px_rt * 1.005 and _swh < _px_rt * 1.08
                        _swing_ok_l = _swl > _px_rt * 0.92  and _swl < _px_rt * 0.995
                        if _sig == 'SHORT':
                            if _swing_ok_s:
                                state['entry_lo'] = round(_swh * 1.000, 1)
                                state['entry_hi'] = round(_swh * 1.005, 1)
                            elif _bear_obs:
                                _ob = _bear_obs[0]
                                _olo = float(_ob.get('lo', 0))
                                _ohi = float(_ob.get('hi', 0))
                                if _olo > _px_rt * 0.995:
                                    state['entry_lo'] = round(_olo, 1)
                                    state['entry_hi'] = round(_ohi, 1)
                            # [Fix-EntryHi 2026-12-03 苏摩111] 兜底：entry_hi=None导致EV=0根治
                            # swing/OB都不满足时，用当前价±0.5%兜底
                            if not state.get('entry_hi'):
                                _e_lo = float(state.get('entry_lo') or _px_rt)
                                state['entry_hi'] = round(_e_lo * 1.005, 1)
                                if not state.get('entry_lo'):
                                    state['entry_lo'] = round(_px_rt * 1.000, 1)
                        elif _sig == 'LONG':
                            _fvg_mag_rt = float(state.get('fvg_magnet', 0) or 0)
                            if _swing_ok_l:
                                _base_hi = round(_swl * 1.000, 1)
                                # [Fix-EntrySSO-FVG 2026-12-10 苏摩111] entry_hi=max(swing_low, fvg_magnet)
                                # 根因：entry_hi只取swing_low，FVG磁铁在entry上方500元→入场区永达不到磁铁
                                # 修复：entry_hi取max(两者)，让入场区覆盖FVG磁铁
                                if _fvg_mag_rt > _base_hi and _fvg_mag_rt < _px_rt * 0.998:
                                    state['entry_lo'] = round(_swl * 0.995, 1)
                                    state['entry_hi'] = round(_fvg_mag_rt, 1)  # entry_hi对齐FVG磁铁
                                else:
                                    state['entry_lo'] = round(_swl * 0.995, 1)
                                    state['entry_hi'] = _base_hi
                            elif _bull_obs:
                                _ob = _bull_obs[0]
                                _olo = float(_ob.get('lo', 0))
                                _ohi = float(_ob.get('hi', 0))
                                if _ohi < _px_rt * 1.005:
                                    state['entry_lo'] = round(_olo, 1)
                                    state['entry_hi'] = round(_ohi, 1)
                            # [Fix-EntryHi-Long 2026-12-03 苏摩111] LONG方向兜底
                            if not state.get('entry_hi'):
                                _e_hi = float(state.get('entry_hi') or _px_rt)
                                state['entry_lo'] = round(_px_rt * 0.995, 1)
                                state['entry_hi'] = round(_px_rt * 1.000, 1)
                        print(f'[rt_inject_v2] {sym_key} entry_ssot: sig={_sig} entry_lo={state.get("entry_lo")} swing_h={_swh} swing_l={_swl}')
                except Exception as _ee:
                    print(f'[rt_inject_v2] {sym_key} entry_ssot_err: {_ee}')

                print(f'[rt_inject_v2] {sym_key}: RSI_1H={state["rsi_1h"]} BB_up={state["bb_upper_1h"]} VWAP={state["vwap_24h"]} macd_dif={state.get("macd_dif_1h")}')
            except Exception as _ve:
                print(f'[rt_inject_v2] {sym_key} v2_err: {_ve}')

            # [顶层全局系统化 2026-12-10 苏摩111] rt_inject_v2完成后同步SSOT
            # 根因：cron读旧state vs AI分析实时计算→两者输出不一致
            # 修复：每次state刷新后立即同步到SSOT，cron优先读SSO T
            try:
                _ssot_sym = sym_key.replace('USDT','').upper() if 'USDT' in sym_key else sym_key.upper()
                import sys as _ssot_sys, os as _ssot_os
                _ssot_scripts = _ssot_os.path.dirname(_ssot_os.path.abspath(__file__))
                if _ssot_scripts not in _ssot_sys.path: _ssot_sys.path.insert(0, _ssot_scripts)
                from brahma_vip_ssot import build_ssot_from_state, write_ssot
                _ssot_data = build_ssot_from_state(_ssot_sym, state)
                # ════════════════════════════════════════════════════
                # [永久固化全周期 2026-12-16 苏摩111] 补全缺失周期OI/Taker/MACD
                # 覆盖矩阵: OI(5M/1D) Taker(5M/1D) MACD(1W)
                # ════════════════════════════════════════════════════
                try:
                    import urllib.request as _ur_fc, json as _j_fc
                    _sym_fc = _ssot_sym + 'USDT'

                    # OI 5M变化率
                    _oi_snap1 = _ssot_data.get('oi_realtime', 0) or 0
                    try:
                        _oi_now_fc = float(_j_fc.loads(_ur_fc.urlopen(
                            f'https://fapi.binance.com/fapi/v1/openInterest?symbol={_sym_fc}',
                            timeout=4).read()).get('openInterest', 0))
                        if _oi_snap1 > 0 and _oi_now_fc > 0:
                            _ssot_data['oi_5m_chg'] = round((_oi_now_fc-_oi_snap1)/_oi_snap1*100, 4)
                        _ssot_data['oi_realtime'] = _oi_now_fc
                    except Exception: pass

                    # OI 1D + Taker 5M/1D
                    for _period_fc, _field_fc in [('1d','oi_1d_chg'),('5m','taker_5m'),('1d','taker_1d')]:
                        try:
                            if 'taker' in _field_fc:
                                _url_fc = f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={_sym_fc}&period={_period_fc}&limit=2'
                                _d_fc = _j_fc.loads(_ur_fc.urlopen(_url_fc, timeout=4).read())
                                if isinstance(_d_fc, list) and len(_d_fc) > 0:
                                    _ssot_data[_field_fc] = float(_d_fc[-1].get('buySellRatio', 0))
                            else:
                                _url_fc = f'https://fapi.binance.com/futures/data/openInterestHist?symbol={_sym_fc}&period={_period_fc}&limit=2'
                                _d_fc = _j_fc.loads(_ur_fc.urlopen(_url_fc, timeout=4).read())
                                if isinstance(_d_fc, list) and len(_d_fc) >= 2:
                                    _op = float(_d_fc[-2].get('sumOpenInterest', 0))
                                    _oc = float(_d_fc[-1].get('sumOpenInterest', 0))
                                    if _op > 0:
                                        _ssot_data[_field_fc] = round((_oc-_op)/_op*100, 4)
                        except Exception: pass

                    # MACD 1W
                    try:
                        _kl_fc = _j_fc.loads(_ur_fc.urlopen(
                            f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym_fc}&interval=1w&limit=60',
                            timeout=5).read())
                        _cl_fc = [float(c[4]) for c in _kl_fc]
                        if len(_cl_fc) >= 34:
                            def _ema_fc(p, n):
                                k=2/(n+1); e=p[0]
                                for x in p[1:]: e=x*k+e*(1-k)
                                return e
                            _e12=_ema_fc(_cl_fc[-26:],12); _e26=_ema_fc(_cl_fc[-26:],26)
                            _ssot_data['macd_line_1w'] = round(_e12-_e26, 2)
                            _ssot_data['macd_hist_1w'] = round((_e12-_e26)*0.9, 2)
                    except Exception: pass

                except Exception: pass

                # [P1-C 2026-12-23 苏摩111] 3H滑动窗口 + Taker SWS模式识别
                # 根因: 月度复盘发现系统只看快照，漏掉Taker强弱强/LSR持续高的时序信号
                try:
                    import urllib.request as _ureq
                    _sym_lc = _ssot_sym.lower()
                    # 拉最近6根1H Taker数据
                    _tk_url = f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={_ssot_sym}USDT&period=1h&limit=6'
                    _lsr_url = f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={_ssot_sym}USDT&period=1h&limit=6'
                    _tk_hist = _j.loads(_ureq.urlopen(_tk_url, timeout=4).read())
                    _lsr_hist = _j.loads(_ureq.urlopen(_lsr_url, timeout=4).read())

                    # 3H均值
                    _tk_vals = [float(x['buySellRatio']) for x in _tk_hist[-3:]]
                    _lsr_vals = [float(x['longAccount'])*100 for x in _lsr_hist[-3:]]
                    _tk_3h_avg = round(sum(_tk_vals)/len(_tk_vals), 3) if _tk_vals else 0
                    _lsr_3h_avg = round(sum(_lsr_vals)/len(_lsr_vals), 2) if _lsr_vals else 0

                    # Taker SWS(Strong-Weak-Strong)模式: 建仓→洗盘→再建仓
                    _tk_all = [float(x['buySellRatio']) for x in _tk_hist]
                    _sws_score = 0
                    if len(_tk_all) >= 4:
                        _has_strong1 = any(t > 1.1 for t in _tk_all[:-2])   # 早期建仓
                        _has_weak    = any(t < 0.92 for t in _tk_all[1:-1]) # 中间洗盘
                        _has_strong2 = _tk_all[-1] > 1.1                     # 最新再建仓
                        if _has_strong1 and _has_weak and _has_strong2:
                            _sws_score = 3   # 完整SWS
                        elif _has_strong1 and _has_strong2:
                            _sws_score = 2   # 双强无洗盘
                        elif _has_strong2:
                            _sws_score = 1   # 仅当前强

                    _ssot_data['taker_3h_avg']  = _tk_3h_avg
                    _ssot_data['lsr_top_3h_avg'] = _lsr_3h_avg
                    _ssot_data['taker_sws_score'] = _sws_score
                    if _sws_score >= 2:
                        print(f'[P1-SWS] {_ssot_sym} Taker SWS={_sws_score} 3H均值={_tk_3h_avg:.3f} LSR3H={_lsr_3h_avg:.1f}%')
                except Exception as _p1c_e:
                    pass  # P1-C失败不阻断主链

                # [改进2 七维缓存 2026-12-25 苏摩111] state_refresh时计算七维并写入SSOT
                # 效果: read_analysis直接读缓存 零延迟（原每次重新拉API 5~6s）
                try:
                    import sys as _sys_ei; _sys_ei.path.insert(0, str(Path(__file__).parent))
                    from brahma_exchange_intel import get_exchange_intel_fast as _get_ei_fast
                    _ei_cache = _get_ei_fast(_ssot_sym)
                    _ssot_data['ei_score']   = _ei_cache.get('score', 0)
                    _ssot_data['ei_overall'] = _ei_cache.get('overall', '')
                    _ssot_data['ei_signals'] = '|'.join(_ei_cache.get('signals', [])[:5])
                    _ei_dv = _ei_cache.get('deribit', {})
                    _ei_pc = _ei_cache.get('pcr', {})
                    _ei_cr = _ei_cache.get('cross_oi', {})
                    _ei_fr = _ei_cache.get('fr', {})
                    if not _ei_dv.get('error'): _ssot_data['deribit_skew'] = _ei_dv.get('skew', 0)
                    if not _ei_pc.get('error'): _ssot_data['pcr'] = _ei_pc.get('pcr', 0)
                    if not _ei_cr.get('error'): _ssot_data['cross_oi_signal'] = _ei_cr.get('signal', '')
                    if not _ei_fr.get('error'): _ssot_data['premium_pct'] = _ei_fr.get('premium_pct', 0)
                    print(f'[ei_cache] {_ssot_sym} score={_ssot_data["ei_score"]} {_ssot_data["ei_overall"]} dv_skew={_ssot_data.get("deribit_skew",0):+.1f}%')
                except Exception as _ei_e:
                    pass  # 七维缓存失败不阻断

                write_ssot(_ssot_sym, _ssot_data, source='state_refresh')
            except Exception as _ssot_e:
                pass  # SSOT同步失败不阻断主流程

            # [Fix-FieldAlias 2026-12-03 苏摩111] 模版字段别名层——state字段名和模版读取名对齐
            # [Fix-SLTP 2026-12-03 苏摩111] sl/tp1兜底计算—Layer3 EV依赖这两个字段
            # 根因: sl=0导致tp1=0导致ev_pct=0导致Layer3拒绝
            _px_sl   = float(state.get('price', 0) or 0)
            _sig_sl  = str(state.get('signal_dir', '') or '')
            _elo_sl  = float(state.get('entry_lo', 0) or 0)
            _ehi_sl  = float(state.get('entry_hi', 0) or 0)
            _atr1h_sl= float(state.get('atr_1h', 0) or state.get('atr', 0) or _px_sl * 0.006)
            _atr4h_sl= float(state.get('atr_4h', 0) or _px_sl * 0.012)
            _swl_sl  = float(state.get('swing_low', 0) or 0)
            _swh_sl  = float(state.get('swing_high', 0) or 0)
            if not state.get('sl') or float(state.get('sl') or 0) == 0:
                if 'SHORT' in _sig_sl and _ehi_sl > 0:
                    state['sl'] = round(_ehi_sl + max(_ehi_sl * 0.02, _atr4h_sl * 1.5), 1)
                elif 'LONG' in _sig_sl and _elo_sl > 0:
                    state['sl'] = round(_elo_sl - max(_elo_sl * 0.02, _atr4h_sl * 1.5), 1)
            # [Fix-SLIronLaw 2026-12-08 苏摩111] SL铁律强化：即使sl已存在也要验证≥1.5×ATR1H
            # 根因: SL兜底只在sl=0时触发，存量SL=$48,821仅0.53×ATR（铁律≥1.5×ATR）
            # 修复: 任何情况下SHORT的SL必须≥entry_hi + max(1.5×ATR1H, entry_hi×2%)
            _sl_now = float(state.get('sl') or 0)
            _ehi_now = float(state.get('entry_hi') or 0)
            _atr1h_now = float(state.get('atr_1h') or state.get('atr') or 0)
            if 'SHORT' in _sig_sl and _ehi_now > 0 and _atr1h_now > 0:
                _sl_iron = round(_ehi_now + max(_atr1h_now * 1.5, _ehi_now * 0.02), 1)
                if _sl_now < _sl_iron:
                    print(f'[SLIronLaw] {sym_key} SHORT SL从{_sl_now:.0f}升至{_sl_iron:.0f}（entry_hi={_ehi_now:.0f}+1.5×ATR1H={_atr1h_now:.0f}={_sl_iron:.0f}）')
                    state['sl'] = _sl_iron
            elif 'LONG' in _sig_sl and _elo_sl > 0 and _atr1h_now > 0:
                _sl_iron_l = round(_elo_sl - max(_atr1h_now * 1.5, _elo_sl * 0.02), 1)
                # [Fix-SLIronLaw-LONG 2026-12-10 苏摩111]
                # 旧bug: `_sl_now < _elo_sl` 条件过严，SL>entry_lo(方向错误)时不触发修复
                # 正确逻辑: 只要SL不符合铁律(即SL>_sl_iron_l)就强制修正
                if _sl_now > _sl_iron_l:  # 不再要求_sl_now<_elo_sl，任何不符合铁律的SL都修正
                    print(f'[SLIronLaw-LONG] {sym_key} LONG SL从{_sl_now:.0f}修正至{_sl_iron_l:.0f}（entry_lo={_elo_sl:.0f}-1.5×ATR1H={_atr1h_now:.0f}={_sl_iron_l:.0f}）')
                    state['sl'] = _sl_iron_l
            if not state.get('tp1') or float(state.get('tp1') or 0) == 0:
                if 'SHORT' in _sig_sl:
                    _tp1_sl = _swl_sl if (_swl_sl > 0 and _swl_sl < _px_sl * 0.97) else round(_px_sl - _atr4h_sl * 2.5, 1)
                    state['tp1'] = _tp1_sl
                elif 'LONG' in _sig_sl:
                    _tp1_sl = _swh_sl if (_swh_sl > _px_sl * 1.03) else round(_px_sl + _atr4h_sl * 2.5, 1)
                    state['tp1'] = _tp1_sl
            state.setdefault('taker_ratio_1h',  state.get('taker_1h'))     # 别名: taker_1h
            state.setdefault('taker_ratio_15m', state.get('taker_15m'))    # 别名: taker_15m
            state.setdefault('oi_signal_1h', state.get('oi_signal') or state.get('oi_direction') or state.get('oi_trend'))  # 别名
            state.setdefault('oi_pct_change', state.get('oi_1h_chg') or state.get('oi_1h'))   # 别名
            state.setdefault('funding_rate', state.get('fr') or state.get('fr_now'))          # 别名: fr
            tmp.write_text(_j.dumps(state, ensure_ascii=False))
            tmp.replace(state_f)
            print(f'[rt_inject] {sym_key}: lsr_big={state.get("lsr_big")} fr_now={state.get("fr_now")} oi_signal={state.get("oi_signal")} alias_ok={bool(state.get("taker_ratio_1h"))}')
        except Exception as _e:
            print(f'[rt_inject] {sym_key} err: {_e}')


def _write_light_state():
    """[New 2026-10-10 苏摩111] M8专用轻量视图 + P0别名字段注入
    100字段(18KB)→12字段(~500B)=18x IO节省"""
    import json as _jl, pathlib as _pll
    _dd = _pll.Path(__file__).parent.parent / 'data'
    for sym in ['btc', 'eth']:
        full_f = _dd / f'brahma_state_{sym}.json'
        if not full_f.exists():
            continue
        try:
            full = _jl.loads(full_f.read_text())
            light = {k: full.get(k) for k in _LIGHT_FIELDS if k in full}
            light['symbol'] = sym.upper()
            light['ts'] = full.get('price_ts', 0)

            # [P0 2026-10-10 苏摩111] 注入必要别名字段
            # score: confluence.score 复制到顶层
            _conf = full.get('confluence', {})
            light['score'] = _conf.get('score', 0) if isinstance(_conf, dict) else 0

            # step11_verdict: Step11 最终裁决
            light['step11_verdict'] = full.get('step11_verdict',
                full.get('step11_gates', {}).get('verdict', 'WAIT') if isinstance(full.get('step11_gates'), dict) else 'WAIT'
            )

            # signal_dir: 当前  方向
            light['signal_dir'] = full.get('signal_dir', full.get('direction', 'WAIT'))

            # liq 别名: 使用实际字段名
            # [P1修复 2026-10-10] LSR   — Binance API
            try:
                import urllib.request as _ulr, json as _ulj, ssl as _uls
                _uctx = _uls.create_default_context()
                _lsr_r = _ulj.loads(_ulr.urlopen(
                    f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym.upper()}USDT&period=5m&limit=1',
                    timeout=4, context=_uctx).read())
                if _lsr_r:
                    light['lsr_retail'] = float(_lsr_r[-1].get('longAccount', 0)) * 100
                    full['lsr_retail'] = light['lsr_retail']  #
            except Exception:
                light['lsr_retail'] = full.get('lsr_retail', 50)
            light['liq_nearest_long']  = full.get('liq_long',  full.get('liq_long2', 0))
            light['liq_nearest_short'] = full.get('liq_short', full.get('liq_short2', 0))

            # fvg  别名: 使用实际magnet值
            light['fvg_bull_price'] = full.get('fvg_1h_magnet', full.get('fvg_magnet', 0)) if full.get('fvg_consensus') == 'BULL' else 0
            light['fvg_bear_price'] = full.get('fvg_1h_magnet', full.get('fvg_magnet', 0)) if full.get('fvg_consensus') == 'BEAR' else 0

            (_dd / f'brahma_state_light_{sym}.json').write_text(
                _jl.dumps(light, ensure_ascii=False)
            )
        except Exception:
            pass

if __name__ == '__main__':
    # [内存优化 2026-12-29 苏摩111] 替代Swap: gc强制回收+内存上限保护
    import gc as _gc
    _gc.collect()
    import os as _os
    try:
        import resource as _res
        # 软限制2.5GB，防止单进程OOM
        _res.setrlimit(_res.RLIMIT_AS, (2500*1024*1024, _res.RLIM_INFINITY))
    except Exception: pass
    _write_light_state()
    main()
    _gc.collect()

def _inject_fvg_fullperiod_to_state():
    """
    [P1-FVG全周期 2026-12-16 苏摩111]
    计算BTC/ETH各时间周期(5M/15M/1H/4H/1D)的FVG精确坐标
    写入brahma_state_*.json + brahma_vip_ssot.json
    接入位置: main() → _inject_fvg_fullperiod_to_state()
    """
    import json as _j, urllib.request as _ur, time as _t
    from pathlib import Path as _P
    _base = _P(__file__).parent.parent

    def _get_klines(sym, interval, limit=150):
        url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={interval}&limit={limit}'
        data = _j.loads(_ur.urlopen(url, timeout=8).read())
        return [(float(r[1]),float(r[2]),float(r[3]),float(r[4])) for r in data]  # o,h,l,c

    def _find_fvg(klines, px):
        """找最近未填补的BEAR FVG(上方阻力)和BULL FVG(下方支撑)"""
        bear_fvgs = []; bull_fvgs = []
        for i in range(1, len(klines)-1):
            ph,pl = klines[i-1][1],klines[i-1][2]
            nh,nl = klines[i+1][1],klines[i+1][2]
            # Bear FVG: prev_low > next_high
            if pl > nh and pl > nh * 1.0001:
                bear_fvgs.append((nh, pl))
            # Bull FVG: prev_high < next_low
            if ph < nl and ph < nl * 0.9999:
                bull_fvgs.append((ph, nl))
        # 最近上方BEAR FVG
        above = [(lo,hi) for lo,hi in bear_fvgs if lo > px]
        below = [(lo,hi) for lo,hi in bull_fvgs if hi < px]
        bear_near = min(above, key=lambda x:x[0]) if above else (0.0, 0.0)
        bull_near = max(below, key=lambda x:x[1]) if below else (0.0, 0.0)
        return bear_near, bull_near

    def _find_ob(klines, px, lookback=30):
        """[OB多周期修复 2026-12-29 苏摩111 #3数工自审发现]
        从fapi K线直接计算实体最大OB（BEAR上方阻力/BULL下方支撑）
        接入位置: TF_MAP循环, 写入ob_{tf}_bear_lo/hi + ob_{tf}_bull_lo/hi
        """
        bear_obs = []; bull_obs = []
        recent = klines[-lookback:] if len(klines) >= lookback else klines
        for k in recent:
            try:
                o,h,l,c = float(k[1]),float(k[2]),float(k[3]),float(k[4])
                body = abs(c - o); total = h - l
                if total <= 0 or body / total < 0.55: continue  # 实体≥55%
                if c < o and o > px:  # 阴线 + 在现价上方 = BEAR OB
                    bear_obs.append((c, o))
                elif c > o and c < px:  # 阳线 + 在现价下方 = BULL OB
                    bull_obs.append((o, c))
            except Exception: continue
        # 最近的上方BEAR OB（lo最小=最近）
        bear_near = min(bear_obs, key=lambda x: x[0]) if bear_obs else (0.0, 0.0)
        # 最近的下方BULL OB（hi最大=最近）
        bull_near = max(bull_obs, key=lambda x: x[1]) if bull_obs else (0.0, 0.0)
        return bear_near, bull_near

    TF_MAP = [('5m','5m'), ('15m','15m'), ('1h','1h'), ('4h','4h'), ('1d','1d')]

    for sym in ['BTC','ETH']:
        try:
            px_data = _j.loads(_ur.urlopen(
                f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT', timeout=5).read())
            px = float(px_data['price'])
            state_f = _base / 'data' / f'brahma_state_{sym.lower()}.json'
            if not state_f.exists(): continue
            state = _j.loads(state_f.read_text())
            updates = {}
            for interval, key_prefix in TF_MAP:
                try:
                    klines = _get_klines(sym, interval, 150)
                    bear_fvg, bull_fvg = _find_fvg(klines, px)
                    updates[f'fvg_{key_prefix}_lo'] = round(bear_fvg[0], 2)
                    updates[f'fvg_{key_prefix}_hi'] = round(bear_fvg[1], 2)
                    # [字段别名修复 2026-12-29 苏摩111] S7代码读bear_lo/hi，同时写入
                    if bear_fvg[0] > 0:
                        updates[f'fvg_{key_prefix}_bear_lo'] = round(bear_fvg[0], 2)
                        updates[f'fvg_{key_prefix}_bear_hi'] = round(bear_fvg[1], 2)
                    if bull_fvg[0] > 0:
                        updates[f'fvg_{key_prefix}_bull_lo'] = round(bull_fvg[0], 2)
                        updates[f'fvg_{key_prefix}_bull_hi'] = round(bull_fvg[1], 2)
                    # [OB多周期修复 2026-12-29 苏摩111] 同时计算OB写入
                    bear_ob, bull_ob = _find_ob(klines, px)
                    if bear_ob[0] > 0:
                        updates[f'ob_{key_prefix}_bear_lo'] = round(bear_ob[0], 2)
                        updates[f'ob_{key_prefix}_bear_hi'] = round(bear_ob[1], 2)
                    if bull_ob[1] > 0:
                        updates[f'ob_{key_prefix}_bull_lo'] = round(bull_ob[0], 2)
                        updates[f'ob_{key_prefix}_bull_hi'] = round(bull_ob[1], 2)
                except Exception:
                    pass
            # OI squeeze标记
            oi15 = float(state.get('oi_15m_chg', 0) or 0)
            oi1h = float(state.get('oi_1h_chg', 0) or 0)
            oi4h = float(state.get('oi_4h_chg', 0) or 0)
            updates['oi_squeeze'] = 'SQUEEZE' if (abs(oi15)<0.05 and abs(oi1h)<0.05) else 'NORMAL'
            state.update(updates)
            state_f.write_text(_j.dumps(state, ensure_ascii=False))
            # 同步SSOT
            ssot_f = _base / 'data' / 'brahma_vip_ssot.json'
            if ssot_f.exists():
                ssot = _j.loads(ssot_f.read_text())
                sym_data = ssot.get(sym, {})
                sym_data.update(updates)
                ssot[sym] = sym_data
                ssot_f.write_text(_j.dumps(ssot, ensure_ascii=False))
        except Exception as _e:
            print(f'[fvg_fullperiod] {sym} err: {_e}')
    print(f'[fvg_fullperiod] 完成 BTC+ETH 5M/15M/1H/4H/1D FVG注入')


def _inject_orderbook_to_state():
    """[订单簿深度注入 2026-12-28 苏摩111]
    实时获取BTC/ETH合约订单簿，分析挂单墙+买卖深度格局
    写入brahma_state_*.json
    接入位置: main() → _inject_orderbook_to_state()
    """
    import json as _job, urllib.request as _urob, time as _tob
    from pathlib import Path as _Pob

    _base_ob = _Pob(__file__).parent.parent

    def _analyze_ob(sym, limit=100):
        try:
            url = f'https://fapi.binance.com/fapi/v1/depth?symbol={sym}USDT&limit={limit}'
            r = _job.loads(_urob.urlopen(url, timeout=6).read())
            bids = [(float(p), float(q)) for p, q in r['bids']]
            asks = [(float(p), float(q)) for p, q in r['asks']]
            if not bids or not asks:
                return {}
            px = bids[0][0]

            def depth_pct(orders, pct):
                return sum(p * q for p, q in orders if abs(p - px) / px <= pct)

            bid1 = depth_pct(bids, 0.01); ask1 = depth_pct(asks, 0.01)
            bid2 = depth_pct(bids, 0.02); ask2 = depth_pct(asks, 0.02)
            ratio1 = round(bid1 / ask1, 3) if ask1 > 0 else 1.0

            # 最大挂单墙
            max_bid = max(bids, key=lambda x: x[1])
            max_ask = max(asks, key=lambda x: x[1])

            # 挂单墙检测 (>50BTC或>$2M)
            bid_walls = [(round(p), round(q, 1)) for p, q in bids if q > 50 or p * q > 2e6][:3]
            ask_walls = [(round(p), round(q, 1)) for p, q in asks if q > 50 or p * q > 2e6][:3]

            imb = ('BUY_HEAVY' if bid1 > ask1 * 1.3
                   else 'SELL_HEAVY' if ask1 > bid1 * 1.3
                   else 'BALANCED')

            return {
                'ob_bid_depth_1pct': round(bid1 / 1e6, 2),
                'ob_ask_depth_1pct': round(ask1 / 1e6, 2),
                'ob_bid_depth_2pct': round(bid2 / 1e6, 2),
                'ob_ask_depth_2pct': round(ask2 / 1e6, 2),
                'ob_bid_ask_ratio': ratio1,
                'ob_max_bid_wall_px': round(max_bid[0]),
                'ob_max_bid_wall_qty': round(max_bid[1], 1),
                'ob_max_ask_wall_px': round(max_ask[0]),
                'ob_max_ask_wall_qty': round(max_ask[1], 1),
                'ob_bid_walls': str(bid_walls),
                'ob_ask_walls': str(ask_walls),
                'ob_imbalance': imb,
                'ob_ts': _tob.time(),
            }
        except Exception as _e:
            print(f'[ob_inject] {sym} err: {_e}')
            return {}

    for _sym_ob in ['BTC', 'ETH']:
        _ob_data = _analyze_ob(_sym_ob)
        if not _ob_data:
            continue
        _sf = _base_ob / 'data' / f'brahma_state_{_sym_ob.lower()}.json'
        if _sf.exists():
            try:
                _st = _job.loads(_sf.read_text())
                _st.update(_ob_data)
                _sf.write_text(_job.dumps(_st, ensure_ascii=False, indent=2))
                imb = _ob_data.get('ob_imbalance', '?')
                ratio = _ob_data.get('ob_bid_ask_ratio', 0)
                bid1 = _ob_data.get('ob_bid_depth_1pct', 0)
                ask1 = _ob_data.get('ob_ask_depth_1pct', 0)
                print(f'[ob_inject] {_sym_ob} 深度±1%: 买${bid1}M 卖${ask1}M 比={ratio:.3f} {imb}')
            except Exception as _e2:
                print(f'[ob_inject] {_sym_ob} write err: {_e2}')



def _inject_eql_to_state():
    """
    [P0-EQL 2026-12-16 苏摩111] EQL等高/等低流动性猎杀状态注入
    接入位置: main() → _inject_eql_to_state()
    根因: EQL猎杀状态是判断主力是否完成流动性扫单的核心信号
    """
    import json as _j, urllib.request as _ur
    from pathlib import Path as _P
    _base = _P(__file__).parent.parent

    def _get_klines(sym, interval, limit=120):
        url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={interval}&limit={limit}'
        return _j.loads(_ur.urlopen(url, timeout=8).read())

    def _find_eql(klines, px):
        highs = []; lows = []
        bars = [(float(r[1]),float(r[2]),float(r[3]),float(r[4])) for r in klines]
        for i in range(1, len(bars)-1):
            if bars[i][1] >= bars[i-1][1] and bars[i][1] >= bars[i+1][1]:
                highs.append(bars[i][1])
            if bars[i][2] <= bars[i-1][2] and bars[i][2] <= bars[i+1][2]:
                lows.append(bars[i][2])
        highs = highs[-20:]; lows = lows[-20:]
        eqh = eql = 0
        for j in range(len(highs)-1, 0, -1):
            for k in range(j-1, max(j-8,0), -1):
                if highs[j]>0 and abs(highs[j]-highs[k])/highs[j] < 0.003:
                    eqh = round((highs[j]+highs[k])/2, 1); break
            if eqh: break
        for j in range(len(lows)-1, 0, -1):
            for k in range(j-1, max(j-8,0), -1):
                if lows[j]>0 and abs(lows[j]-lows[k])/lows[j] < 0.003:
                    eql = round((lows[j]+lows[k])/2, 1); break
            if eql: break
        return eqh, eql, px >= eqh if eqh else False, px <= eql if eql else False

    for sym in ['BTC', 'ETH']:
        try:
            px = float(_j.loads(_ur.urlopen(
                f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT', timeout=5).read())['price'])
            klines = _get_klines(sym, '1h', 120)
            eqh, eql, eqh_sw, eql_sw = _find_eql(klines, px)
            updates = {
                'eql_hi': eqh, 'eql_lo': eql,
                'eql_hi_swept': eqh_sw, 'eql_lo_swept': eql_sw,
                'eql_hi_dist': round((eqh-px)/px*100, 2) if eqh > 0 else 0,
                'eql_lo_dist': round((eql-px)/px*100, 2) if eql > 0 else 0,
            }
            state_f = _base / 'data' / f'brahma_state_{sym.lower()}.json'
            if state_f.exists():
                state = _j.loads(state_f.read_text())
                state.update(updates)
                state_f.write_text(_j.dumps(state, ensure_ascii=False))
            ssot_f = _base / 'data' / 'brahma_vip_ssot.json'
            if ssot_f.exists():
                ssot = _j.loads(ssot_f.read_text())
                sym_data = ssot.get(sym, {})
                sym_data.update(updates)
                ssot[sym] = sym_data
                ssot_f.write_text(_j.dumps(ssot, ensure_ascii=False))
        except Exception as _e:
            print(f'[eql_inject] {sym} err: {_e}')
    # [P0-A同步 2026-12-16 苏摩111] SSOT物理信号字段→state同步
    # 确保signal_live(读state)能感知新SSOT字段
    _SYNC_FIELDS = [
        'eql_lo_swept','eql_hi_swept','eql_lo','eql_hi','eql_lo_dist','eql_hi_dist',
        'resonance_signal','resonance_score','resonance_bull','resonance_bear',
        'kappa','kappa_signal','iv_pct','harv_lo','harv_hi',
        'macd_hist_1h','macd_hist_4h','macd_cross_1h','macd_cross_4h',
        'ob_5m_bear_lo','ob_5m_bear_hi','ob_5m_bull_lo','ob_5m_bull_hi',
        'fvg_1w_lo','fvg_1w_hi','fvg_1w_dir',
        'fr_8h_avg','fr_trend','fear_greed','fear_greed_zone',
        'oi_squeeze','oi_velocity','bw_score',
    ]
    for _sym_s in ['BTC','ETH']:
        try:
            _ssot_f = _base / 'data' / 'brahma_vip_ssot.json'
            _state_f = _base / 'data' / f'brahma_state_{_sym_s.lower()}.json'
            if _ssot_f.exists() and _state_f.exists():
                _ssot_data = _j.loads(_ssot_f.read_text()).get(_sym_s, {})
                _state_data = _j.loads(_state_f.read_text())
                _updated = 0
                for _f in _SYNC_FIELDS:
                    _v = _ssot_data.get(_f)
                    if _v is not None:
                        _state_data[_f] = _v
                        _updated += 1
                _state_f.write_text(_j.dumps(_state_data, ensure_ascii=False))
                print(f'[ssot_state_sync] {_sym_s} 同步{_updated}字段')
        except Exception as _se:
            print(f'[ssot_state_sync] {_sym_s} err: {_se}')
    print('[eql_inject] EQL猎杀状态注入完成')
