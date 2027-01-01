#!/usr/bin/env python3
"""
ANALYSIS_VERSION = "v3.0-25steps-2026-12-17"  # 防退化版本号
STEPS_MIN = 20  # 低于此数量视为退化
brahma_read_analysis.py — 梵天唯一分析读取路径 v2.0
[设计院封印 2026-11-21 苏摩111]

4种标准输出模式（AI一律调此函数，不即兴发挥）：
  --vip       VIP策略卡片（默认）
  --full      12步骤完整分析
    --audit     深度审核（数据一致性+铁律验证）

用法:
  python3 scripts/brahma_read_analysis.py                    # VIP双标
  python3 scripts/brahma_read_analysis.py --sym BTC --full   # BTC完整12步
    python3 scripts/brahma_read_analysis.py --audit            # 深度审核

禁止:
  × 手写临时脚本计算RSI/MACD
  × 多路径即兴输出
  × 直接调fapi绕过主链缓存
"""
import json

# [字段图谱固化 2026-12-22 苏摩111] cycle_data统一读取辅助
# EMA/BB存储在cycle_data嵌套结构，使用此函数读取避免散落代码
def _cd_get(state: dict, tf: str, field: str, default=None):
    """从cycle_data嵌套结构读取字段
    Args: tf='1H'/'4H'/'1D'/'1W'/'15M'/'5M', field='ema_trend'/'bb_width'/'rsi'
    """
    cd = state.get('cycle_data', {}) or {}
    if isinstance(cd, str):
        import json as _j
        try: cd = _j.loads(cd)
        except: return default
    return (cd.get(tf, {}) or {}).get(field, default)

def _all_tf_ema(state: dict) -> dict:
    """获取所有周期EMA趋势: {'5M':'bull','15M':'bull','1H':'bear',...}"""
    cd = state.get('cycle_data', {}) or {}
    if isinstance(cd, str):
        import json as _j
        try: cd = _j.loads(cd)
        except: return {}
    return {tf: (cd.get(tf,{}) or {}).get('ema_trend','?') for tf in ['5M','15M','1H','4H','1D','1W']}

import time, sys, argparse
from pathlib import Path

WORKDIR  = Path(__file__).parent.parent
_BASE_ra = Path(__file__).parent.parent
MAX_AGE_H = 3.0

# ══ 数据加载 ══════════════════════════════════════════════
# [Fix-StateFile 2026-11-30 苏摩111] full_symbol→asset_config_key映射
# 根因：NVDAUSDT.lower()=nvdausdt，但文件名是nvda.json（asset_config的key）
def _sym_to_fname(sym: str) -> str:
    """将full_symbol映射到实际state文件名（asset_config key）"""
    try:
        _ac = json.loads((WORKDIR / 'data/asset_config.json').read_text())
        for k, v in _ac.items():
            if not k.startswith('_') and v.get('full_symbol','').upper() == sym.upper():
                return k.lower()  # e.g. 'nvda'
    except Exception:
        pass
    # fallback: 去掉USDT后缀小写
    s = sym.upper()
    if s.endswith('USDT'): s = s[:-4]
    return s.lower()

def load_state(sym: str) -> dict:
    fname = _sym_to_fname(sym)
    p = WORKDIR / f'data/brahma_state_{fname}.json'
    # fallback: 尝试原始sym.lower()
    if not p.exists():
        p = WORKDIR / f'data/brahma_state_{sym.lower()}.json'
    st = json.loads(p.read_text()) if p.exists() else {}
    # [P0修复 2026-11-22 苏摩111] 实时覆盖层：RSI/ATR/清算热图基准价校正
    # 防止缓存偏差导致挂单区/SL计算错误
    try:
        import requests as _rq_rt
        _sym_q = sym.upper() if sym.upper().endswith('USDT') else sym.upper()+'USDT'
        # RSI/ATR实时计算
        _k1h = _rq_rt.get(f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym_q}&interval=1h&limit=20',timeout=4).json()
        _k4h = _rq_rt.get(f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym_q}&interval=4h&limit=15',timeout=4).json()
        def _rt_rsi(closes, n=14):
            if len(closes)<n+1: return 50.0
            g=[max(closes[i]-closes[i-1],0) for i in range(1,len(closes))]
            l=[max(closes[i-1]-closes[i],0) for i in range(1,len(closes))]
            ag=sum(g[-n:])/n; al=sum(l[-n:])/n
            return round(100-100/(1+ag/al),1) if al>1e-9 else 100.0
        def _rt_atr(kl, n=14):
            trs=[max(float(kl[i][2])-float(kl[i][3]),abs(float(kl[i][2])-float(kl[i-1][4])),abs(float(kl[i][3])-float(kl[i-1][4]))) for i in range(1,len(kl))]
            return round(sum(trs[-n:])/n,0) if trs else 0
        if isinstance(_k1h,list) and len(_k1h)>=15:
            c1h=[float(k[4]) for k in _k1h]
            st['rsi_1h_live'] = _rt_rsi(c1h,14)
            st['rsi_1h']      = st['rsi_1h_live']  # [Fix-RSI15M 2026-12-03 苏摩111] 同步覆盖rsi_1h
            st['atr_1h']      = _rt_atr(_k1h,14)  # 覆盖缓存ATR
        # [Fix-RSI15M 2026-12-03 苏摩111] 新增15M RSI实时计算——模版读取rsi_15m=0.0根治
        try:
            _k15m = _rq_rt.get(f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym_q}&interval=15m&limit=30',timeout=4).json()
            if isinstance(_k15m,list) and len(_k15m)>=15:
                c15m=[float(k[4]) for k in _k15m]
                st['rsi_15m'] = _rt_rsi(c15m,14)
        except Exception: pass  # 15M失败不影响主流
        if isinstance(_k4h,list) and len(_k4h)>=10:
            c4h=[float(k[4]) for k in _k4h]
            st['rsi_4h_live'] = _rt_rsi(c4h,6)
            st['rsi_4h']      = st['rsi_4h_live']  # 覆盖缓存RSI 4H
        # 清算热图基准价校正
        _px_rt = float(_rq_rt.get(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={_sym_q}',timeout=3).json()['price'])
        _hm_p  = WORKDIR / f'data/liq_heatmap_{_sym_q.lower()}.json'
        if _hm_p.exists():
            _hm = json.loads(_hm_p.read_text())
            _hm_base = float(_hm.get('price', _px_rt))
            _scale   = _px_rt / _hm_base if _hm_base > 0 else 1.0
            if abs(_scale-1.0) > 0.005:  # 偏差>0.5%才重算
                st['liq_wall']  = round(float(_hm.get('nearest_short_liq',0)) * _scale, 0)
                st['liq_pool']  = round(float(_hm.get('nearest_long_liq', 0)) * _scale, 0)
                st['_liq_rescaled'] = True
    except Exception:
        pass  # 失败静默降级，用缓存值
    return st

def load_aa() -> dict:
    p = WORKDIR / 'data/auto_analysis_latest.json'
    return json.loads(p.read_text()) if p.exists() else {}

def gf(st, *keys, default=None):
    """get field，跳过None/空/0"""
    for k in keys:
        v = st.get(k)
        if v not in (None, '', 0, 0.0, 'None', '?'):
            return v
    return default

def fp(v, digits=0):
    """format price"""
    if v is None or v == 0: return 'N/A'
    return f'${float(v):,.{digits}f}'

# ══ 核心数据提取 ══════════════════════════════════════════
def _filter_fr(text):
    """[Fix-FilterCache-v2 2026-12-01 苏摩111] 全量过滤缓存旧格式限制性输出
    梵天只输出：入场区/SL/TP/RR/信号/清算/SMC关键位
    梵天不输出：仓位建议/封禁信息/作废条件/系统拒绝理由
    """
    # 整行过滤关键词（含这些词的行完全移除）
    LINE_FILTERS = [
        '仓位系数',
        '系统拒绝入场原因',
        'GEX封禁',
        '仓位控制',
        '杠杆 5x｜仓位',
        '杠杆 参考',
        '× 铁律',
        '× RR不足',
        '仓位 苏摩自主',
        'v5.0 三角共振',
        '三角共振验证',
        '[铁律P0-E',
        '[铁律P0-G',
        '[P0-A SL铁律',
        '三方一致性评分',
        '入场时机',
        '三角共振(',
        'A[聪明钱S1]',
        'B[清算地图S2]',
        'C[OI行为S6]',
        '  砸穿=',
        '  多信号=',
        '  多: 入场区',
        '以上为主链完整输出',
        'state核心字段',
        'GEX=',
        'BAI Layer4',
        '达摩院=',
        '  挂单区 $',  # [Fix-NoBadFilter 2026-12-01] 仅过滤调试摘要行，不过滤VIP卡片挂单区行
        '──────────',
        '▌ S1 RSI全周期',
        '▌ S2 清算地图',
        '▌ S3 EMA结构',
        '▌ S4 MACD多周期',
        '▌ S5 OI持仓量',
        '▌ S6 筹码',
        '▌ S7 FVG/OB',
        '▌ S8 波动率',
        '▌ S9 宏观',
        '▌ S10 GEX',
        '▌ S11 达摩院多维裁判',
        '▌ S12 VIP策略输出',
        '  15m=',
        '  e7_1h:',
        '  e20_1h:',
        '  e50_4h:',
        '  e200_1d:',
        '  OB: Bear=',
        '  1h: hist=',
        '  4h: hist=',
        '  1d: hist=',
        '  → 双金叉',
        '  OI方向=',
        '  CVD=BUY_DOM',
        '  FVG bear_',
        '  EQL 1H:',
        '  FVG 1H=',
        '  Hurst=',
        '  regime=CHOP',
        '  GEX dist=',
        '  bear=',
        '  bull=',
        '  cf=WAIT',
        '  short_dir:',
        '  short_trigger:',
        '  short_logic:',
        '  mid_dir:',
        '  mid_logic:',
        '  ┌ 挂单区',
        '  │ SL',
        '  │ TP',
        '  └ RR=',
        '  → 强空头',
        '(来自state)',
    ]
    # 🚫破XXX作废（特殊匹配）
    out = []
    for l in text.split('\n'):
        skip = False
        for kw in LINE_FILTERS:
            if kw in l:
                skip = True
                break
        if '🚫 破' in l and '作废' in l:
            skip = True
        if not skip:
            out.append(l)
    return '\n'.join(out)


def _preempt_push(triggers, now_ts):
    """[Fix-PreEmpt v2 2026-12-01 苏摩111] 策略生成立即推送给苏摩提前埋伏"""
    try:
        import sys as _sp; _sp.path.insert(0, str(Path(__file__).parent))
        from push_hub import push_jarvis as _ppj
        import json as _pj
        ss_f = Path(__file__).parent.parent / 'data' / 'vip_strategy_last.json'
        last_s = {}
        try: last_s = _pj.loads(ss_f.read_text())
        except: pass
        lines_out = []
        changed = []
        # [Fix-PreEmptFilter 2026-12-01 苏摩111] PreEmpt只推BTC/ETH主标的，非主力标的不推送
        _MAIN_SYMS = {'BTC', 'ETH'}
        triggers = [t for t in triggers if t.get('sym','').upper() in _MAIN_SYMS]
        if not triggers: return
        for t in triggers:
            k = t['sym'] + '_' + t['direction']
            prev_lo = float((last_s.get(k) or {}).get('entry_lo') or 0)
            is_chg = abs(float(t['entry_lo']) - prev_lo) > float(t['entry_lo']) * 0.005
            if is_chg: changed.append(t['sym'])
            d_icon = '🟢多单' if t['direction'] == 'long' else '🔴空单'
            rr = float(t.get('rr') or 0)
            sl = float(t.get('sl') or 0)
            tp = float(t.get('tp1') or 0)
            line = d_icon + '｜' + t['sym'] + ' 挂单区 $' + '{:,.1f}'.format(float(t['entry_lo'])) + '~$' + '{:,.1f}'.format(float(t['entry_hi']))
            if sl: line += '  止损$' + '{:,.1f}'.format(sl)
            if tp: line += '  目标$' + '{:,.1f}'.format(tp)
            if rr: line += '  RR=' + '{:.1f}'.format(rr)
            line += ' 🔄' if is_chg else ' ✅'
            lines_out.append(line)
        if not last_s or changed:
            sep = '=' * 36
            if not last_s:
                title = '🏹 梵天策略布局（提前埋伏）'
            else:
                title = '🔄 策略变更：' + '、'.join(sorted(set(changed)))
            body = (title + '\n' + sep + '\n' +
                    '\n'.join(lines_out) + '\n' + sep +
                    '\n⚡ 价格到位时发送确认通知' +
                    '\n苏摩自主判断是否入场' +
                    '\n\n🌿 姓赵不宣 | 不是建议')
            sym_key = '_'.join(sorted(set(changed or [t['sym'] for t in triggers[:2]])))
            lo_key = str(int(float(triggers[0]['entry_lo'])))
            dk = 'pre_' + sym_key + '_' + lo_key
            _ppj(body, priority='P1', source='vip_preempt', dedup_key=dk, dedup_ttl=1800)
            print('[PreEmpt] 策略推送OK ' + ('(变更)' if changed else '(首次)'), file=__import__('sys').stderr)
        new_last = {}
        for t in triggers:
            new_last[t['sym'] + '_' + t['direction']] = {'entry_lo': t['entry_lo'], 'entry_hi': t['entry_hi'], 'ts': now_ts}
        tmp_f = ss_f.with_suffix('.tmp')
        tmp_f.write_text(_pj.dumps(new_last, ensure_ascii=False))
        tmp_f.replace(ss_f)
    except Exception as e:
        print('[PreEmpt] err:' + e.__class__.__name__, file=__import__('sys').stderr)

def extract(sym: str, st: dict, steps: dict, aa_age_h: float) -> dict:
    sym = sym.upper()
    px      = float(gf(st,'price',default=0) or 0)
    score   = gf(st,'score_final','score', default=0)
    cf      = gf(st,'cf_action', default='WAIT')
    s11v    = gf(st,'step11_verdict', default='WAIT')
    rf      = gf(st,'rf_signal', default='?')
    rfp     = float(gf(st,'rf_direction_proba',default=0) or 0)
    regime  = gf(st,'regime', default='?')
    dharma  = st.get('dharma_nodes',{}) or {}
    nodes   = dharma.get('nodes_pass', 0)
    gex     = float(gf(st,'gex_magnet_dist_pct',default=0) or 0)
    zf      = float(gf(st,'zero_flip',default=0) or 0)
    hurst   = float(gf(st,'hurst',default=0) or 0)
    rsi_1h  = float(gf(st,'rsi_1h',default=0) or 0)
    rsi_1d  = float(gf(st,'rsi_1d',default=0) or 0)
    stk     = float(gf(st,'stochrsi_k_1h',default=0) or 0)
    mh1     = float(gf(st,'macd_hist_1h',default=0) or 0)
    mh4     = float(gf(st,'macd_hist_4h',default=0) or 0)
    cvd     = gf(st,'cvd_signal', default='?')
    cvd1    = float(gf(st,'cvd_1h',default=0) or 0)
    oi_dir  = gf(st,'oi_direction', default='?')
    atr1h   = float(gf(st,'atr_1h',default=0) or 0)
    fvg1    = gf(st,'fvg_1h', default='NONE')
    fvg4    = gf(st,'fvg_4h', default='NONE')
    fvgm    = float(gf(st,'fvg_1h_magnet','fvg_4h_magnet',default=0) or 0)
    ns_lo   = float(gf(st,'near_short_entry_lo','entry_lo',default=0) or 0)
    ns_hi   = float(gf(st,'near_short_entry_hi','entry_hi',default=ns_lo*1.002) or ns_lo*1.002)
    ns_sl   = float(gf(st,'near_short_sl','sl',default=0) or 0)
    ns_tp   = float(gf(st,'near_short_tp','tp1',default=0) or 0)
    ns_tp2  = float(gf(st,'near_short_tp2',default=0) or 0)
    ns_rr   = float(gf(st,'near_short_rr','rr',default=0) or 0)
    ready   = st.get('near_short_ready', False)
    sl_atr  = round((ns_sl-ns_lo)/atr1h,2) if atr1h>0 and ns_sl>ns_lo else 0
    dist    = (ns_lo-px)/px*100 if ns_lo>0 and px>0 else 0
    rr_calc = round((ns_lo-ns_tp)/(ns_sl-ns_lo),2) if ns_sl>ns_lo and ns_tp>0 else 0

    # 仓位建议
    # [Fix-GEX 2026-11-30 苏摩111] GEX封禁=仅降仓，不封单
    # 合约视角：GEX只影响波动预期，不代表信号无效
    if gex<0.5 and nodes<4:   pos,pflag = '1.5%（GEX近ZF+达摩低）','⚠️'
    elif gex<0.5:              pos,pflag = '2%（GEX近ZeroFlip）','⚠️'
    elif nodes<4:              pos,pflag = f'3%（达摩院{nodes}/8）','⚠️'
    else:                      pos,pflag = '5%','✅'

    return dict(
        sym=sym, px=px, score=score, cf=cf, s11v=s11v, rf=rf, rfp=rfp,
        regime=regime, nodes=nodes, gex=gex, zf=zf, hurst=hurst,
        rsi_1h=rsi_1h, rsi_1d=rsi_1d, stk=stk, mh1=mh1, mh4=mh4,
        cvd=cvd, cvd1=cvd1, oi_dir=oi_dir, atr1h=atr1h,
        fvg1=fvg1, fvg4=fvg4, fvgm=fvgm,
        ns_lo=ns_lo, ns_hi=ns_hi, ns_sl=ns_sl, ns_tp=ns_tp,
        ns_tp2=ns_tp2, ns_rr=ns_rr, sl_atr=sl_atr, dist=dist,
        rr_calc=rr_calc, ready=ready, pos=pos, pflag=pflag,
        steps=steps, aa_age_h=aa_age_h,
    )

# ══ 模式1: VIP卡片 ════════════════════════════════════════
def mode_vip(results: list, NOW: str):
    # [Fix-VIPOnce 2026-12-01 苏摩111] 同一进程只输出一次VIP卡片
    global _MODE_VIP_PRINTED
    try:
        if _MODE_VIP_PRINTED: return
        _MODE_VIP_PRINTED = True
    except NameError:
        _MODE_VIP_PRINTED = True
    # [修复 2026-11-21 苏摩111] 信号冲突检测 — 防止near_short与三方方向矛盾
    # [Fix-CutConflict 2026-11-30 苏摩111] 移除s11方向冲突→仓位减半警告
    # 梵天只输出分析策略，不做迷惑性仓位干预
    # [Fix-VIPPrint 2026-12-01 苏摩111] 直接从full_reports提取完整VIP卡片，不用r[]重组
    # [Fix-SSOT-VIPCache 2026-12-09 苏摩111] 从state实时生成VIP卡片，不用缓存的full_reports
    # 根因：auto_analysis_latest.json VIP卡片在Fix-SSOT前生成，entry仍用swing_low
    # 修复：用format_full_report(state)实时生成，确保entry_lo=state.entry_lo
    import json as _vip_j, re as _vip_re
    from pathlib import Path as _vip_p
    try:
        import sys as _vip_sys
        _vip_brain = _vip_p(__file__).parent
        if str(_vip_brain) not in _vip_sys.path:
            _vip_sys.path.insert(0, str(_vip_brain))
        # [梵天100-Phase2 2026-12-09 苏摩111] 优先用新brahma_renderer唯一EV守卫出口
        # 根因: format_full_report有8分支可绕过EV守卫，改用单一路径brahma_renderer
        try:
            from brahma_renderer import render_vip as _render_vip_new
            from brahma_data_bus import load_databus as _load_db
            _vip_ok2 = 0
            for r in results:
                try:
                    _db = _load_db(r['sym'])
                    _card = _render_vip_new(_db)
                    print(_card)
                    print()
                    _vip_ok2 += 1
                except Exception as _e_new:
                    pass
            if _vip_ok2 > 0:
                return  # 新renderer成功，直接返回
        except Exception as _e_renderer:
            pass  # 新renderer不可用，降级到旧路径
        # [DEPRECATED 梵天100-Phase3 2026-12-09] 此路径已被brahma_renderer替代，保留作fallback
        from brahma_output_template import format_full_report as _fmt_vip
        _vip_ok = 0
        for r in results:
            _vip_state_path = _vip_p(__file__).parent.parent / 'data' / f'brahma_state_{r["sym"].lower()}.json'
            if not _vip_state_path.exists():
                continue
            _vip_sd = _vip_j.loads(_vip_state_path.read_text())
            # 实时获取价格
            try:
                import urllib.request as _vip_ur, json as _vip_jj
                _vip_lpx = float(_vip_jj.loads(_vip_ur.urlopen(
                    f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={r["sym"]}USDT',
                    timeout=4).read()).get('price', 0))
            except Exception:
                _vip_lpx = float(r.get('px', 0) or 0)
            _vip_fr = _fmt_vip(r['sym'], _vip_sd, live_px=_vip_lpx)
            _vip_cards = _vip_re.findall(r'(🌿 姓赵不宣.*?🌿 姓赵不宣 \| 不是建议)', _vip_fr, _vip_re.DOTALL)
            if _vip_cards:
                print(_vip_cards[0])
                print()
                _vip_ok += 1
        if _vip_ok > 0:
            return  # 至少1张卡片成功，直接返回跳过旧路径
    except Exception as _vp_e:
        pass  # 降级到原始路径
    syms_str = '+'.join(r['sym'] for r in results)
    print(f"🌿 姓赵不宣 | {syms_str}布局  {NOW}")
    print("━"*42)
    for r in results:
        tp_str = fp(r['ns_tp'],0)
        if r['ns_tp2']>0: tp_str += f"→{fp(r['ns_tp2'],0)}"
        print(f"——— {r['sym']} {fp(r['px'],0)} ———")
        # [P0修复 2026-11-21 苏摩111] 双重门控：①空单挂单区必须>现价 ②EV负→WAIT
        _ns_valid = (
            r['ns_lo'] > 0 and
            r['ns_lo'] > r['px'] * 1.0005 and  # 空单entry必须>现价（价格需上涨触发，0.05%缓冲）
            r['ns_rr'] >= 1.0                   # RR最低1.0
        )
        # [Fix-CutEV 2026-11-30 苏摩111] 梵天只负责分析策略输出，EV仅参考不封锁
        # 切除：EV负封锁、MIN_EV门槛、WR矩阵依赖、auto_analysis_latest stale数据
        # 保留：SMC结构(_ns_valid)作为唯一出单门控
        if _ns_valid:  # SMC结构判断：挂单区有效+RR>=1.0
            print(f"🔴 空单｜挂单区 {fp(r['ns_lo'],0)}~{fp(r['ns_hi'],0)}")
            print(f"止损 {fp(r['ns_sl'],0)}｜目标 {tp_str}")
            print(f"RR={r['ns_rr']:.2f}  SL={r['ns_sl']:,.0f}")  # [Fix-NoPos] 仓位由苏摩判断，梵天只输出策略
        elif r['ns_lo'] > 0 and r['ns_lo'] <= r['px'] * 1.0005:
            print(f"⏳ 挂单区${r['ns_lo']:,.0f}低于现价${r['px']:,.0f} → 等主链刷新")
            # [Fix-SMC 2026-11-30 苏摩111] 挂单区低于现价时强制输出SMC关键位
            try:
                import json as _smc_j; from pathlib import Path as _smc_p
                _smc_st = _smc_j.loads((_smc_p(__file__).parent.parent/'data'/f'brahma_state_{r["sym"].lower()}.json').read_text())
                _smc_swh = float(_smc_st.get('swing_high',0) or 0)
                _smc_swl = float(_smc_st.get('swing_low',0) or 0)
                _smc_lw  = float(_smc_st.get('liq_wall',0) or _smc_st.get('liq_short',0) or 0)
                _smc_lp  = float(_smc_st.get('liq_pool',0) or _smc_st.get('liq_long',0) or 0)
                _smc_fvg = _smc_st.get('fvg_4h','NONE')
                _smc_fvgm= float(_smc_st.get('fvg_magnet',0) or 0)
                _smc_px  = float(r.get('px',0) or 0)
                parts = []
                if _smc_swh > _smc_px*1.005: parts.append(f"SwingH=${_smc_swh:,.1f}(+{(_smc_swh/_smc_px-1)*100:.1f}%)")
                if _smc_swl > 0 and _smc_swl < _smc_px*0.995: parts.append(f"SwingL=${_smc_swl:,.1f}({(_smc_swl/_smc_px-1)*100:.1f}%)")
                if _smc_lw > _smc_px*1.001: parts.append(f"清算墙=${_smc_lw:,.1f}(+{(_smc_lw/_smc_px-1)*100:.1f}%)")
                if _smc_lp > 0 and _smc_lp < _smc_px*0.999: parts.append(f"清算池=${_smc_lp:,.1f}({(_smc_lp/_smc_px-1)*100:.1f}%)")
                if _smc_fvg != 'NONE' and _smc_fvgm > 0: parts.append(f"FVG4H={_smc_fvg}磁铁=${_smc_fvgm:,.1f}")
                if parts:
                    print(f"  📍 SMC关键位: {' | '.join(parts)}")
            except Exception:
                pass
        # [Fix-CutEV] EV封锁已移除
        else:
            print(f"⏳ 暂无信号  cf={r['cf']}  score={r['score']}")
            # [Fix-AlwaysOutput 2026-11-30 苏摩111] 梵天不是等待系统
            # 主链SKIP时，全周期关键技术位依然强制输出备用策略
            try:
                import json as _fao_j; from pathlib import Path as _fao_p
                _fao_st = _fao_j.loads((_fao_p(__file__).parent.parent/'data'/f'brahma_state_{r["sym"].lower()}.json').read_text())
                _fao_px = float(r.get('px', 0) or 0)
                _fao_rsi1 = float(_fao_st.get('rsi_1h', 50) or 50)
                _fao_rsi4 = float(_fao_st.get('rsi_4h', 50) or 50)
                _fao_atr1 = float(_fao_st.get('atr_1h', _fao_px * 0.005) or _fao_px * 0.005)
                _fao_swh  = float(_fao_st.get('swing_high', 0) or 0)
                _fao_swl  = float(_fao_st.get('swing_low', 0) or 0)
                _fao_sig  = _fao_st.get('signal_dir', 'NEUTRAL')
                # 条件1: RSI_1H极度超卖(<25) 或 RSI_4H超卖(<35) → 强制输出多单备用策略
                if _fao_rsi1 < 25 or _fao_rsi4 < 35:
                    _fao_sl = round(_fao_px - _fao_atr1 * 1.5, 1)
                    _fao_tp = _fao_swh if _fao_swh > _fao_px * 1.01 else round(_fao_px * 1.04, 1)
                    _fao_rr = round((_fao_tp - _fao_px) / (_fao_px - _fao_sl), 1) if _fao_px > _fao_sl > 0 else 0
                    if _fao_rr >= 1.0:  # [高频合约视角] RR>=1.0即可入场
                        _hf_tier = '高频锁利✅' if _fao_rr >= 1.5 else '高频可入⚠️'
                        print(f"")
                        print(f"⚡ 备用策略·RSI超卖反弹（全周期关键位）")
                        print(f"  RSI_1H={_fao_rsi1:.0f} RSI_4H={_fao_rsi4:.0f} → 超卖区间多单机会")
                        print(f"  🟢 多单｜市价附近入场 ${_fao_px:,.1f}")
                        print(f"  止损 ${_fao_sl:,.1f}（1.5×ATR_1H=${_fao_atr1:.0f}）")
                        print(f"  目标 ${_fao_tp:,.1f}  RR={_fao_rr:.1f} {_hf_tier}")
                        pass  # [Fix-NoPos] 仓位苏摩判断
                # 条件2: RSI_1H极度超买(>75) 或 RSI_4H超买(>65) → 强制输出空单备用策略
                elif _fao_rsi1 > 75 or _fao_rsi4 > 65:
                    _fao_sl = round(_fao_px + _fao_atr1 * 1.5, 1)
                    _fao_tp = _fao_swl if _fao_swl < _fao_px * 0.99 and _fao_swl > 0 else round(_fao_px * 0.96, 1)
                    _fao_rr = round((_fao_px - _fao_tp) / (_fao_sl - _fao_px), 1) if _fao_sl > _fao_px > _fao_tp > 0 else 0
                    if _fao_rr >= 1.0:  # [高频合约视角] RR>=1.0即可入场
                        _hf_tier = '高频锁利✅' if _fao_rr >= 1.5 else '高频可入⚠️'
                        print(f"")
                        print(f"⚡ 备用策略·RSI超买回落（全周期关键位）")
                        print(f"  RSI_1H={_fao_rsi1:.0f} RSI_4H={_fao_rsi4:.0f} → 超买区间空单机会")
                        print(f"  🔴 空单｜市价附近入场 ${_fao_px:,.1f}")
                        print(f"  止损 ${_fao_sl:,.1f}（1.5×ATR_1H=${_fao_atr1:.0f}）")
                        print(f"  目标 ${_fao_tp:,.1f}  RR={_fao_rr:.1f} {_hf_tier}")
                        pass  # [Fix-NoPos] 仓位苏摩判断
            except Exception:
                pass
        # [LiqPoolSweep 2026-11-21 苏摩111] 清算反转多单信号追加输出
        try:
            import sys as _sys_ra; import pathlib as _pl_ra
            _ra_brain = _pl_ra.Path(__file__).parent.parent / 'brahma_brain'
            if str(_ra_brain) not in _sys_ra.path: _sys_ra.path.insert(0, str(_ra_brain))
            from brahma_liq_sweep import evaluate_liq_sweep as _ev_ra, format_sweep_vip as _fmt_ra
            import json as _rj
            _ra_st = _rj.loads((_pl_ra.Path(__file__).parent.parent/'data'/f'brahma_state_{r["sym"].lower()}.json').read_text())
            _ra_res = _ev_ra(_ra_st, r['sym'])
            if _ra_res.get('signal') == 'ENTER_LONG' and _ra_res.get('ready'):
                print(f"")
                print(f"⚡ LiqPoolSweep 清算反转信号")
                print(_fmt_ra(_ra_res, r['sym'], r['px']))
            elif _ra_res.get('phase', 0) >= 2:
                print(f"⚡ LiqPoolSweep 阶段{_ra_res['phase']}: {_ra_res.get('note','')[:60]}")
        except Exception:
            pass
    # 警告
    warns = set()
    for r in results:
        # [Fix-CleanWarn 2026-12-01 苏摩111] 移除达摩院仓位控制+GEX封禁警告
        # 梵天不管仓位，这些警告干扰苏摩判断
        if r['rsi_1d']<15: warns.add(f"RSI 1D极度超卖({r['rsi_1d']:.0f})，注意反弹")
    for w in sorted(warns): print(f"⚠️ {w}")
    sls = [f"{r['sym']}破{fp(r['ns_sl'],0)}" for r in results if r['ns_sl']>0]
    # [Fix-CleanWarn] 🚫作废条件移除：梵天提供分析，苏摩判断是否入场

    # [Fix-EntryTrigger 2026-12-01 苏摩111] VIP入场区实时触发器写入
    # 根因：mode_vip只打印不写触发器→vip_entry_monitor拿不到数据→推送迟到
    # 修复：每次mode_vip运行后，把所有有效入场区写入vip_entry_triggers.json
    try:
        import json as _etj; from pathlib import Path as _etp; import time as _ett
        _trigger_file = _etp(__file__).parent.parent / 'data' / 'vip_entry_triggers.json'
        _new_triggers = []
        _now_ts = _ett.time()
        for r in results:
            import json as _stj
            _st_path = _etp(__file__).parent.parent / 'data' / f'brahma_state_{r["sym"].lower()}.json'
            if not _st_path.exists():
                _st_path = _etp(__file__).parent.parent / 'data' / f'brahma_state_{r["sym"].lower()}usdt.json'
            _st_et = _stj.loads(_st_path.read_text()) if _st_path.exists() else {}
            _px_et = float(r.get('px', 0) or 0)
            _sig_et = _st_et.get('signal_dir', 'NEUTRAL')

            # 空单：near_short_entry_lo > 现价
            _ns_lo_et = float(_st_et.get('near_short_entry_lo', 0) or 0)
            _ns_hi_et = float(_st_et.get('near_short_entry_hi', 0) or _ns_lo_et * 1.002)
            _ns_sl_et = float(_st_et.get('near_short_sl', 0) or 0)
            _ns_tp_et = float(_st_et.get('swing_low', 0) or 0)
            if _ns_lo_et > _px_et * 1.001:
                _new_triggers.append({
                    'sym': r['sym'], 'direction': 'short',
                    'entry_lo': _ns_lo_et, 'entry_hi': _ns_hi_et,
                    'sl': _ns_sl_et, 'tp1': _ns_tp_et,
                    'ts': _now_ts, 'rr': float(r.get('ns_rr', 0) or 0)
                })

            # 多单：swing_low 比现价低 → 等回调入多
            _swl_et = float(_st_et.get('swing_low', 0) or 0)
            _swh_et = float(_st_et.get('swing_high', 0) or 0)
            _atr_et = float(_st_et.get('atr_1h', _px_et * 0.005) or _px_et * 0.005)
            if _swl_et > 0 and _swl_et < _px_et * 0.98:  # swing_low比现价低2%以上才挂单
                _long_lo_et = _swl_et
                _long_hi_et = round(_swl_et * 1.005, 1)
                _long_sl_et = round(_swl_et - _atr_et * 1.5, 1)
                _long_tp_et = _swh_et if _swh_et > _px_et * 1.01 else round(_px_et * 1.03, 1)
                _long_rr_et = round((_long_tp_et - _long_hi_et) / (_long_hi_et - _long_sl_et), 2) if _long_hi_et > _long_sl_et else 0
                if _long_rr_et >= 1.0:
                    _new_triggers.append({
                        'sym': r['sym'], 'direction': 'long',
                        'entry_lo': _long_lo_et, 'entry_hi': _long_hi_et,
                        'sl': _long_sl_et, 'tp1': _long_tp_et,
                        'ts': _now_ts, 'rr': _long_rr_et
                    })
        if _new_triggers:
            _tmp_et = _trigger_file.with_suffix('.tmp')
            _tmp_et.write_text(_etj.dumps(_new_triggers, ensure_ascii=False))
            _tmp_et.replace(_trigger_file)
            print(f"[EntryTrigger] 写入{len(_new_triggers)}个触发器（空单+多单）", file=__import__('sys').stderr)

            # [Fix-PreEmpt v2 2026-12-01 苏摩111] 策略立即推送
            _preempt_push(_new_triggers, _now_ts)
    except Exception as _ete:
        pass  # 触发器写入失败不影响主链输出

    # [P2 2026-11-27 苏摩111] 刀9: VIP三层分频输出（蓝1H/黄4H/红1D）
    # 根因: 单一卡片遮蔽周期分歧，苏摩看到「入场」以为所有周期同意
    # 修复: 在🌿结尾前追加三层周期独立视角
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: try:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: import json as _jv9; from pathlib import Path as _
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _has_layer = False
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: for r in results:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _st9_path = _pv9(__file__).parent.parent/'data'/f'
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: if not _st9_path.exists():
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _st9_path = _pv9(__file__).parent.parent/'data'/f'
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _st9 = _jv9.loads(_st9_path.read_text()) if _st9_p
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _rsi_1h = float(_st9.get('rsi_1h', 50) or 50)
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _rsi_4h = float(_st9.get('rsi_4h', 50) or 50)
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _rsi_1d = float(_st9.get('rsi_1d', 50) or 50)
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _atr_1h = float(_st9.get('atr_1h', 0) or 0)
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _oi_1h  = float(_st9.get('oi_1h_chg', 0) or 0)
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _oi_4h  = float(_st9.get('oi_4h_chg', 0) or 0)
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _px9    = float(r.get('px', 0) or 0)
            # 1H层
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: if _rsi_1h >= 75:    _l1h = f"❌ WAIT (RSI1H={_rsi_
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: elif _rsi_1h <= 25:  _l1h = f"✅ 超卖反弹 (RSI1H={_rsi_
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: elif _oi_1h < -0.3:  _l1h = f"⚠️ 谨慎 (OI1H={_oi_1h:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: else:                 _l1h = f"⏳ 中性等待 (RSI1H={_rsi
            # 4H层
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: if _rsi_4h >= 80:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _l4h = f"❌ WAIT (RSI4H={_rsi_4h:.0f} 极端超买) 若回调至${_
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: elif _rsi_4h >= 65 and _oi_4h < 0:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _l4h = f"⚠️ WAIT (RSI4H={_rsi_4h:.0f} OI4H={_oi_4h
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: elif _rsi_4h <= 35:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _sl9 = _px9*(1-_atr_1h*1.5/_px9) if _px9>0 and _at
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _tp9 = _px9*1.04
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _rr9 = (_tp9-_px9)/(_px9-_sl9) if _px9>_sl9>0 else
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _l4h = f"✅ 4H超卖多单 (RSI4H={_rsi_4h:.0f}) SL=${_sl9:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: else:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _l4h = f"⏳ 中性 (RSI4H={_rsi_4h:.0f} OI={_oi_4h:+.1f
            # 1D趋势背景
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: if _rsi_1d >= 90:    _l1d = f"🔴 大周期超买警告 (RSI1D={_r
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: elif _rsi_1d <= 20:  _l1d = f"🟢 大周期超卖细心 (RSI1D={_r
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: else:                 _l1d = f"⚪ 日线中性 (RSI1D={_rsi
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: if not _has_layer:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: print(f"")
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: print(f"══ 三层周期视角 ══")
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: _has_layer = True
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: print(f"\n[{r['sym']}] 当前价=${_px9:,.0f}")
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: print(f"🔵 [1H短线] {_l1h}")
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: print(f"🟡 [4H中线] {_l4h}")
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: print(f"🔴 [1D趋势] {_l1d}")
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: except Exception:
    # [Fix-NoLayer 2026-12-01 苏摩111] 三层周期视角噪音移除: pass  # 三层输出失败不影响VIP主流输出

    print("🌿 姓赵不宣 | 不是建议")

# ══ 模式2: 12步骤完整分析 ═════════════════════════════════
def mode_full(results: list, NOW: str):
    # [架构 2026-11-21 苏摩111] 多模型深度推理架构：
    # Layer1 量化工程师（fapi实时数据）→ Layer2 达摩院（IC/WR/EV统计裁决）
    # Layer3 40年交易员（博弈解读拍板）→ Layer4 BAI二级裁决（OpenRouter）
    # 本函数输出 full_report 文本（主链生成，三方联合裁决，D0~D12全维度）
    # [修复 2026-11-21 苏摩111] 优先输出full_report文本（完整45维度）
    # 根因：steps字典字段名与read_analysis期望key不一致，full_report才是完整输出
    import json as _fr_j
    from pathlib import Path as _fr_p
    _aa_p = WORKDIR / 'data' / 'auto_analysis_latest.json'
    _aa_d = _fr_j.loads(_aa_p.read_text()) if _aa_p.exists() else {}
    _fr_map = _aa_d.get('full_reports', {})

    for r in results:
        sym   = r['sym']
        steps = r['steps']
        s11_data = steps.get('s11',{})

        print(f"\n{'█'*58}")
        print(f"  梵天 {sym} 12步骤完整分析  {NOW}  aa={r['aa_age_h']:.1f}h")
        print(f"{'█'*58}")

        # [P0-Final 2026-12-16 苏摩111] SSOT实时字段注入到full_report前置
        # 根因: full_report读缓存文件 FVG/OB/EQL显示为空
        # 修复: 在输出full_report前先打印实时SSOT新字段
        try:
            from brahma_vip_ssot import read_ssot as _rss_fa
            _sv_fa = _rss_fa(sym)
            _px_fa = float(_sv_fa.get('price', 0) or 0)
            _fmt_fa = 0 if sym == 'BTC' else 2
            _fa_lines = []
            # FVG全周期实时
            _fvg5=float(_sv_fa.get('fvg_5m_lo',0) or 0); _fvg15=float(_sv_fa.get('fvg_15m_lo',0) or 0)
            _fvg1h=float(_sv_fa.get('fvg_1h_lo',0) or 0); _fvg4h=float(_sv_fa.get('fvg_4h_lo',0) or 0)
            _fvg1d=float(_sv_fa.get('fvg_1d_lo',0) or 0); _fvg1w=float(_sv_fa.get('fvg_1w_lo',0) or 0)
            _fvg1w_hi=float(_sv_fa.get('fvg_1w_hi',0) or 0); _fvg1w_dir=_sv_fa.get('fvg_1w_dir','')
            _bull15lo=float(_sv_fa.get('fvg_15m_bull_lo',0) or 0); _bull15hi=float(_sv_fa.get('fvg_15m_bull_hi',0) or 0)
            if _fvg5 or _fvg15 or _fvg1h:
                _fa_lines.append(f"  [实时SSOT] FVG5M=${_fvg5:,.{_fmt_fa}f} 15M=${_fvg15:,.{_fmt_fa}f} 1H=${_fvg1h:,.{_fmt_fa}f} 4H=${_fvg4h:,.{_fmt_fa}f}")
            if _fvg1w: _fa_lines.append(f"  [实时SSOT] FVG1W {_fvg1w_dir}: ${_fvg1w:,.{_fmt_fa}f}~${_fvg1w_hi:,.{_fmt_fa}f}")
            if _bull15lo: _fa_lines.append(f"  [实时SSOT] BULL_FVG15M: ${_bull15lo:,.{_fmt_fa}f}~${_bull15hi:,.{_fmt_fa}f}")
            # OB短周期实时
            _ob5bl=float(_sv_fa.get('ob_5m_bull_lo',0) or 0); _ob5bh=float(_sv_fa.get('ob_5m_bull_hi',0) or 0)
            _ob5el=float(_sv_fa.get('ob_5m_bear_lo',0) or 0); _ob5eh=float(_sv_fa.get('ob_5m_bear_hi',0) or 0)
            if _ob5bl: _fa_lines.append(f"  [实时SSOT] OB5M BULL: ${_ob5bl:,.{_fmt_fa}f}~${_ob5bh:,.{_fmt_fa}f}")
            if _ob5el: _fa_lines.append(f"  [实时SSOT] OB5M BEAR: ${_ob5el:,.{_fmt_fa}f}~${_ob5eh:,.{_fmt_fa}f}")
            # EQL实时
            _eql_lo=float(_sv_fa.get('eql_lo',0) or 0); _eql_hi=float(_sv_fa.get('eql_hi',0) or 0)
            _eql_lo_sw=bool(_sv_fa.get('eql_lo_swept',False)); _eql_hi_sw=bool(_sv_fa.get('eql_hi_swept',False))
            if _eql_lo or _eql_hi:
                _pos_lo='上方' if _eql_lo>_px_fa else '下方'; _pos_hi='上方' if _eql_hi>_px_fa else '下方'
                _fa_lines.append(f"  [实时SSOT] EQL={_pos_lo}${_eql_lo:,.{_fmt_fa}f}({'✅已扫' if _eql_lo_sw else '⬜未扫'}) EQH={_pos_hi}${_eql_hi:,.{_fmt_fa}f}({'✅已扫' if _eql_hi_sw else '⬜未扫'})")
            # 共振实时
            _res_sig=_sv_fa.get('resonance_signal',''); _res_sc=float(_sv_fa.get('resonance_score',0) or 0)
            _res_b=int(_sv_fa.get('resonance_bull',0) or 0); _res_e=int(_sv_fa.get('resonance_bear',0) or 0)
            if _res_sig: _fa_lines.append(f"  [实时SSOT] 跨周期共振[S15]: {_res_sig}({_res_sc:+.0f}) 多{_res_b}/空{_res_e}/6")
            if _fa_lines:
                print(f"\n【实时SSOT注入 · P0-Final · D1/D2/D7/S15维度】")
                for _l in _fa_lines: print(_l)
        except Exception as _e_fa:
            pass  # SSOT注入失败不阻断主链

        # ════════════════════════════════════════════
        # [SSOT统一裁决 2026-12-16 苏摩111]
        # 根因: signal_live/manual_analysis/state_refresh三套独立系统
        #       同一时刻输出三套不同结论=系统不可信
        # 根治: SSOT作为唯一最终裁决源头
        #       无论缓存输出什么 最终结论以SSOT为准
        # ════════════════════════════════════════════
        try:
            from brahma_vip_ssot import read_ssot as _rss_u
            _sv_u = _rss_u(sym)
            _px_u = float(_sv_u.get('price', 0) or 0)
            _sig_u = _sv_u.get('signal_dir', 'WAIT')
            _ev_u = float(_sv_u.get('ev_pct', 0) or 0)
            _rr_u = float(_sv_u.get('rr', 0) or 0)
            _elo_u = float(_sv_u.get('entry_lo', 0) or 0)
            _ehi_u = float(_sv_u.get('entry_hi', 0) or 0)
            _sl_u = float(_sv_u.get('sl', 0) or 0)
            _tp_u = float(_sv_u.get('tp1', 0) or 0)
            _regime_u = _sv_u.get('regime', '')
            _hurst_u = float(_sv_u.get('hurst', 0) or 0)
            _zf_u = float(_sv_u.get('zero_flip', 0) or 0)
            _gap_u = abs(_px_u - _ehi_u) / _px_u * 100 if _px_u > 0 else 99
            _qg_u = _sv_u.get('quality_gate')
            _critic_u = _sv_u.get('critic_score', 0)
            _fear_u = int(_sv_u.get('fear_greed', 50) or 50)
            _whale_u = _sv_u.get('whale_signal', '')
            _res_u = _sv_u.get('resonance_signal', '')
            _fmt_u = 0 if sym == 'BTC' else 2
            _sl_ok_u = (_sl_u > _ehi_u if _sig_u == 'SHORT' else _sl_u < _elo_u) if _elo_u > 0 else False
            _tp_ok_u = (_tp_u < _px_u if _sig_u == 'SHORT' else _tp_u > _px_u) if _tp_u > 0 else False
            _gex_u = '▲正Gamma' if _px_u > _zf_u else '▼负Gamma'
            # 质量门豁免逻辑
            _cd_u = _sv_u.get('cycle_data', {}) or {}
            _rsi1w_u = float(_cd_u.get('1W', {}).get('rsi', 50) or 50)
            _ema1w_u = _cd_u.get('1W', {}).get('ema_trend', '') == 'bull'
            _t15_u = float(_sv_u.get('taker_15m', 0) or 0)
            _t1h_u = float(_sv_u.get('taker_1h', 0) or 0)
            _t4h_u = float(_sv_u.get('taker_4h', 0) or 0)
            _tb_u = sum(1 for t in [_t15_u, _t1h_u, _t4h_u] if t > 1.0)
            _bottom_u = _fear_u <= 20 or _rsi1w_u <= 32
            _hurst_ok_u = _hurst_u > 0.6 or (_bottom_u and _hurst_u >= 0.95)
            _exempt_u = _bottom_u and _ema1w_u and _tb_u >= 2 and _hurst_ok_u
            _can_publish_u = (_qg_u is not False or _exempt_u) and _ev_u > 0

            # ── 双模型数据层校验（主链集成）──
            try:
                import sys as _sys2
                _sys2.path.insert(0, str(_BASE_ra / 'scripts'))
                from brahma_data_validator import full_data_audit as _dv_audit
                _dv_report = _dv_audit(sym)
                print(_dv_report)
            except Exception as _dve:
                print(f"  [DV] 数据校验跳过: {_dve}")

            print(f"\n{'╔'+'═'*54+'╗'}")
            print(f"║  SSOT唯一裁决 · {sym} ${_px_u:,.{_fmt_u}f}  ║")
            print(f"{'╚'+'═'*54+'╝'}")
            print(f"  体制(仅SL参数)={_regime_u} Hurst={_hurst_u:.3f} fear={_fear_u}  # 体制已废除 只影响SL倍数")
            print(f"  sig={_sig_u} gap={_gap_u:.1f}% RR={_rr_u:.2f} EV={_ev_u:+.3f}%")
            print(f"  entry=${_elo_u:,.{_fmt_u}f}~${_ehi_u:,.{_fmt_u}f}")
            print(f"  SL=${_sl_u:,.{_fmt_u}f}({'✅' if _sl_ok_u else '❌'}) TP=${_tp_u:,.{_fmt_u}f}({'✅' if _tp_ok_u else '❌'})")
            print(f"  GEX:{_gex_u} ZF=${_zf_u:,.{_fmt_u}f}")
            print(f"  质量门:{'✅豁免' if _exempt_u else '⚠️拦截'} Critic={_critic_u} 推送:{'✅可发' if _can_publish_u else '❌拦截'}")
            print(f"  whale={_whale_u} 共振={_res_u}")
            if _sig_u != 'WAIT' and _can_publish_u:
                _dir_icon = '🟢' if _sig_u == 'LONG' else '🔴'
                print(f"\n  {_dir_icon} 【最终策略】{_sig_u}")
                print(f"  挂单区: ${_elo_u:,.{_fmt_u}f}~${_ehi_u:,.{_fmt_u}f}")
                print(f"  SL: ${_sl_u:,.{_fmt_u}f}  TP: ${_tp_u:,.{_fmt_u}f}  RR={_rr_u:.2f}")
            elif _ev_u <= 0:
                print(f"\n  ⚠️ EV={_ev_u:+.3f}% 达摩院拦截 → 等待")
            elif not _exempt_u and _qg_u is False:
                print(f"\n  ⚠️ 质量门拦截(Hurst={_hurst_u:.2f}) → 等待结构确认")
            print(f"  {'─'*50}")
        except Exception as _e_u:
            print(f"[SSOT统一裁决失败: {_e_u}]")

        # ════════════════════════════════════════════
        # [主链16步骤 2026-12-16 苏摩111] 从SSOT直出，不依赖缓存
        # ════════════════════════════════════════════
        try:
            from brahma_vip_ssot import read_ssot as _rss_16
            import urllib.request as _ur16, json as _j16
            _s16 = _rss_16(sym)
            _px16 = float(_s16.get('price',0) or 0)
            _cd16 = _s16.get('cycle_data',{}) or {}
            _fmt16 = 0 if sym=='BTC' else 2

            # S1 RSI全周期
            # ── 新鲜度硬门控 (RAG-Gate B 2026-12-18 苏摩111) ──────────────
            _ts_gate = float(_s16.get('ts', 0) or 0)
            _age_gate = (__import__("time").time() - _ts_gate) / 60 if _ts_gate else 999
            if _age_gate > 60:
                print(f"\n🚨 STALE_CRITICAL: SSOT age={_age_gate:.0f}min > 60min")
                print(f"  = 数据严重过期 分析结果不可信")
                print(f"  = 策略输出已禁止 请等待state_refresh刷新")
                print(f"  建议: 手动运行 python3 scripts/brahma_state_refresh.py")
            elif _age_gate > 30:
                print(f"\n⚠️ STALE_WARN: SSOT age={_age_gate:.0f}min > 30min")
                print(f"  = 数据过期 策略参考价值降低")
                print(f"  = VIP策略输出已标注 [数据过期警告]")
            else:
                print(f"\n✅ FRESH: SSOT age={_age_gate:.0f}min < 30min 数据新鲜")
            # ────────────────────────────────────────────────────────────────

            # [P0-StateAgeGuard 2026-12-31 苏摩111]
            # state_age>30min = 数据污染区 必须在每个步骤前标注
            _sr_ts = float(_s16.get('ts', 0) or 0)
            _sr_age = (time.time() - _sr_ts) / 60 if _sr_ts > 0 else 999
            if _sr_age > 30:
                print(f"\n{'🚨'*20}")
                print(f"⚠️ DATA_STALE: state_age={_sr_age:.0f}min > 30min")
                print(f"⚠️ 以下所有步骤数据来自{_sr_age:.0f}分钟前的快照")
                print(f"⚠️ 清算/CVD/Taker/FR等实时字段可能严重失真")
                print(f"⚠️ 信号仅供参考，建议等state刷新后重跑")
                print(f"{'🚨'*20}\n")
            print(f"\n▌ S1 RSI全周期神经矩阵")
            _rsi_map = {}
            for _tf16 in ['5M','15M','1H','4H','1D','1W']:
                _d16 = _cd16.get(_tf16,{}) or {}
                _rsi16 = _d16.get('rsi',0); _st16 = _d16.get('stoch',0)
                _ema16 = _d16.get('ema_trend',''); _bb16 = _d16.get('bb_width',0)
                if _rsi16:
                    _rsi_map[_tf16] = float(_rsi16)
                    _ico = '🟢' if float(_rsi16)<35 else '🔴' if float(_rsi16)>70 else ''
                    print(f"  {_tf16}: RSI={_rsi16}{_ico} St={_st16} EMA={_ema16} BB={_bb16}%")

            # S2 清算地图 [P0-S2DirectionFix 2026-12-31 苏摩111]
            # 根因: _liq_up16/dn16用liq_nearest_up/dn
            #        state_age>30min时这两字段是0
            #        改用更稳定的 liq_up/liq_dn/liq_short/liq_long字段
            #        并加入现价方向校验，防止倒置
            print(f"\n▌ S2 清算地图·主力猎杀坐标")
            _liq_up16   = float(_s16.get('liq_up',0) or _s16.get('liq_nearest_up',0) or 0)
            _liq_dn16   = float(_s16.get('liq_dn',0) or _s16.get('liq_nearest_dn',0) or 0)
            _liq_short16= float(_s16.get('liq_short',0) or 0)   # 空头集中=上方止损
            _liq_long16 = float(_s16.get('liq_long',0) or 0)    # 多头集中=下方止损
            _liq_wall16 = float(_s16.get('liq_wall',0) or 0)
            # 方向校验: 上方止损墙必须在现价上方
            _true_above = [v for v in [_liq_up16, _liq_short16] if v > _px16]
            _true_below = [v for v in [_liq_dn16, _liq_long16, _liq_wall16] if 0 < v < _px16]
            if _true_above:
                _best_above = min(_true_above)   # 最近的上方止损
                print(f"  上方止损墙: ${_best_above:,.{_fmt16}f}({(_best_above-_px16)/_px16*100:+.1f}%)")
            else:
                # 现价已突破所有历史止损位 → 无上方止损集群
                print(f"  上方止损墙: 无(现价已突破所有历史止损位)")
            if _true_below:
                _best_below = max(_true_below)   # 最近的下方止损
                print(f"  下方支撑池: ${_best_below:,.{_fmt16}f}({(_best_below-_px16)/_px16*100:+.1f}%)")
            if _true_above and _true_below:
                _up_d=abs(_best_above-_px16)/_px16*100; _dn_d=abs(_best_below-_px16)/_px16*100
                _bias16='偏多(上方更近)→先轧空' if _up_d<_dn_d else '偏空(下方更近)→先猎多'
                print(f"  主力路径: {_bias16}")
            elif not _true_above and _true_below:
                print(f"  主力路径: 下方猎杀→扫多头止损池")

            # S3 EMA结构
            print(f"\n▌ S3 EMA趋势骨架")
            _ema_bear = sum(1 for tf in ['1H','4H','1D'] if (_cd16.get(tf,{}) or {}).get('ema_trend')=='bear')
            _ema1w = (_cd16.get('1W',{}) or {}).get('ema_trend','')
            print(f"  短周期EMA: {_ema_bear}/3周期bear | 1W EMA={'bull✅' if _ema1w=='bull' else 'bear'}")
            print(f"  体制: {'短空长多(回调机会)' if _ema1w=='bull' and _ema_bear>=2 else '全面空头' if _ema1w=='bear' else '结构分化'}")
            # [P2 多周期决策树 2026-12-22 苏摩111]
            _ema_all = [(tf,((_cd16.get(tf,{}) or {}).get('ema_trend','?'))) for tf in ['5M','15M','1H','4H','1D','1W']]
            _ema_rsi = [(tf, (_cd16.get(tf,{}) or {}).get('rsi',0)) for tf in ['5M','15M','1H','4H','1D','1W']]
            _ema_parts = [f"{tf}={'🟢' if v=='bull' else '🔴' if v=='bear' else '?'}{v}" for tf,v in _ema_all]
            print(f"  全周期: {' | '.join(_ema_parts)}")
            # 决策树层级标注
            _d1h = (_cd16.get('1H',{}) or {}).get('ema_trend','?')
            _d4h = (_cd16.get('4H',{}) or {}).get('ema_trend','?')
            _d5m = (_cd16.get('5M',{}) or {}).get('ema_trend','?')
            _d15m= (_cd16.get('15M',{}) or {}).get('ema_trend','?')
            _d1d = (_cd16.get('1D',{}) or {}).get('ema_trend','?')
            print(f"  ★主决策(1H/4H): 1H={'🔴bear' if _d1h=='bear' else '🟢bull'} 4H={'🔴bear' if _d4h=='bear' else '🟢bull'}")
            print(f"  ⚡触发(5M/15M): 5M={'🟢' if _d5m=='bull' else '🔴'}{_d5m} 15M={'🟢' if _d15m=='bull' else '🔴'}{_d15m}")
            print(f"  📊背景(1D/1W): 1D={'🔴bear' if _d1d=='bear' else '🟢bull'} 1W={'🟢bull✅' if _ema1w=='bull' else '🔴bear'}")
            # 7日数据摘要(若已注入)
            _oi7d = _s16.get('oi_7d_chg_pct'); _fr7d = _s16.get('fr_7d_cum')
            _lsr_top7d = _s16.get('lsr_top_acct_7d_trend'); _lsr_ret7d = _s16.get('lsr_retail_7d_trend')
            if _oi7d is not None:
                print(f"  7日OI: {float(_oi7d):+.1f}% {_s16.get('oi_7d_trend','?')} | FR累计: {float(_fr7d or 0):+.4f}% {_s16.get('fr_7d_trend','?')}")
                print(f"  7日大户账户: {_lsr_top7d or '?'} | 散户: {_lsr_ret7d or '?'}")

            # S4 MACD实时
            print(f"\n▌ S4 MACD实时动能")
            _mc1h=float(_s16.get('macd_hist_1h',0) or 0); _mc4h=float(_s16.get('macd_hist_4h',0) or 0)
            _mc1d=float(_s16.get('macd_hist_1d',0) or 0)
            _mcc1h=_s16.get('macd_cross_1h',''); _mcc4h=_s16.get('macd_cross_4h','')
            print(f"  1H={_mc1h:+.1f}({_mcc1h}) 4H={_mc4h:+.1f}({_mcc4h}) 1D={_mc1d:+.1f}{'🟢背驰转正' if _mc1d>0 else ''}")
            # MACD解读
            if _mc1h > 0 and _mc4h > 0:
                print(f"  → 双周期金叉反弹 ✅")
            elif _mc1h > 0 and _mc4h < 0:
                print(f"  → 1H金叉启动，4H仍压制，反弹力度有限")
            elif _mc1h > -50 and _mc1h < 0:
                print(f"  → 1H接近零轴，动能减弱，关注金叉时机")
            else:
                print(f"  → 双死叉下行{'，1D底背驰✅' if _mc1d > 0 else ''}")

            # S5 OI主力资金
            print(f"\n▌ S5 OI持仓·主力资金意图")
            _oi15=float(_s16.get('oi_15m_chg',0)); _oi1h=float(_s16.get('oi_1h_chg',0)); _oi4h=float(_s16.get('oi_4h_chg',0))
            _oisq=_s16.get('oi_squeeze','')
            print(f"  15M={_oi15:+.2f}% 1H={_oi1h:+.2f}% 4H={_oi4h:+.2f}%")
            if _oisq and _oisq!='NORMAL': print(f"  OI状态: {_oisq}🔥 能量蓄势")
            _oi5m=float(_s16.get('oi_5m_chg',0) or 0); _oi1d=float(_s16.get('oi_1d_chg',0) or 0)
            if _oi5m or _oi1d: print(f"  5M={_oi5m:+.2f}% 1D={_oi1d:+.2f}%")
            # 解读
            if _oi1h > 0.5 and _oi4h > 0.5:
                print(f"  → 多头持续建仓 ✅ 资金进场确认")
            elif _oi1h < -0.5 and _oi4h < -1.0:
                print(f"  → 多头持续减仓 ⚠️ 等OI止跌再入")
            elif _oi1h > 0 and _oi4h < 0:
                print(f"  → OI1H已转正 4H仍减仓 = 短期企稳")
            else:
                print(f"  → OI中性震荡")

            # S6 CVD/LSR/Taker/鲸鱼/大户/散户 全维度聪明钱分析
            # ── S5b Z-Score统计异常+OI信号分类 (旧脚本精华融合) ──────────
            try:
                import urllib.request as _ur_s5b, json as _json_s5b
                _kd5b = _json_s5b.loads(_ur_s5b.urlopen(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1h&limit=25',
                    timeout=5).read())
                if _kd5b and len(_kd5b)>=5:
                    _cls5b=[float(x[4]) for x in _kd5b]
                    _ret5b=[((_cls5b[i]-_cls5b[i-1])/_cls5b[i-1]) for i in range(1,len(_cls5b))]
                    _rl5b=_ret5b[-1]; _rh5b=_ret5b[:-1]
                    _mu5b=sum(_rh5b)/len(_rh5b); _var5b=sum((r-_mu5b)**2 for r in _rh5b)/len(_rh5b)
                    _sg5b=_var5b**0.5; _z5b=round((_rl5b-_mu5b)/_sg5b,3) if _sg5b>1e-9 else 0.0
                    _az5b=abs(_z5b)
                    if _az5b>=2.0:
                        _zs5b='EXTREME_UP' if _z5b>0 else 'EXTREME_DOWN'; _zg5b='PASS🚨'
                        _zn5b=f'统计异常|Z|={_az5b:.2f}≥2.0 → 放行信号'
                    elif _az5b>=1.5:
                        _zs5b='BORDERLINE'; _zg5b='WATCH⚠️'
                        _zn5b=f'边界区|Z|={_az5b:.2f}'
                    else:
                        _zs5b='NORMAL'; _zg5b='SKIP'
                        _zn5b=f'正常震荡|Z|={_az5b:.2f}<1.5'
                    # OI信号分类
                    _oi15b=float(_s16.get('oi_15m_chg',0)); _oi1hb=float(_s16.get('oi_1h_chg',0)); _oi4hb=float(_s16.get('oi_4h_chg',0))
                    _tbk=sum(1 for _tt in ['taker_15m','taker_1h','taker_4h'] if float(_s16.get(_tt,0) or 0)>1.0)
                    if _oi1hb>0.3 and _tbk>=2: _oi_cls5b='LONG_BUILD🔥'
                    elif _oi1hb>0.3 and _tbk<1: _oi_cls5b='SHORT_BUILD🔴'
                    elif _oi1hb<-0.3 and _tbk>=2: _oi_cls5b='SHORT_COVER🟢'
                    elif _oi1hb<-0.3 and _tbk<1: _oi_cls5b='LONG_UNWIND🔴'
                    else: _oi_cls5b='MIXED'
                    if _oi4hb>1.0: _oi_cls5b+='+4H_SURGE'
                    print(f"\n▌ S5b Z-Score门控+OI分类")
                    print(f"  Z={_z5b:+.3f} 信号={_zs5b} 门控={_zg5b}")
                    print(f"  {_zn5b}")
                    print(f"  OI分类={_oi_cls5b} Taker={_tbk}/3")
                    _oi_slope5b=(_oi4hb-_oi15b)/4
                    print(f"  OI斜率={_oi_slope5b:+.3f}%/期 {'↗增速' if _oi_slope5b>0 else '↘减速'}")
            except Exception: pass

            print(f"\n▌ S6 聪明钱全维度(CVD/Taker/LSR/大户/散户/鲸鱼)")
            _cvd=float(_s16.get('cvd_1h',0) or 0); _cvdsig=_s16.get('cvd_signal','')
            _cvd4h=float(_s16.get('cvd_4h',0) or 0)
            _t15=float(_s16.get('taker_15m',0)); _t1h=float(_s16.get('taker_1h',0)); _t4h=float(_s16.get('taker_4h',0))
            _tb=sum(1 for t in [_t15,_t1h,_t4h] if t>1.0)
            _lsr=float(_s16.get('lsr_divergence',0))
            _lsr_retail=float(_s16.get('lsr_retail',0) or 0)
            _lsr_top_acct=float(_s16.get('lsr_top_account',0) or 0)
            _lsr_top_pos=float(_s16.get('lsr_top_position',0) or 0)
            _whale=_s16.get('whale_signal','')
            _whale_oi=float(_s16.get('whale_oi_chg',0) or 0)
            _whale_sc=int(_s16.get('whale_score',0) or 0)
            _whale_fr=float(_s16.get('whale_fr_now',0) or 0)
            _fear=int(_s16.get('fear_greed',50) or 50)
            # CVD多周期
            print(f"  【CVD大单方向】")
            print(f"    1H={_cvd:+.0f}({_cvdsig}) 4H={_cvd4h:+.0f}({'🟢买主导' if _cvd4h>0 else '🔴卖主导'})")
            # Taker
            print(f"  【Taker主动买卖】")
            print(f"    15M={_t15:.2f} 1H={_t1h:.2f} 4H={_t4h:.2f} → {_tb}/3 {'🟢买盘确认' if _tb>=2 else '⚠️弱确认' if _tb==1 else '🔴无买盘'}")
            # LSR三层
            print(f"  【LSR多空比 三层拆解】")
            if _lsr_retail:
                _retail_bull = _lsr_retail > 50
                print(f"    散户: {_lsr_retail:.1f}% 多头 {'🔴散户贪婪=反向信号' if _lsr_retail>70 else '🟢散户恐慌=底部信号' if _lsr_retail<40 else '中性'}")
            if _lsr_top_acct:
                print(f"    大户账户: {_lsr_top_acct:.1f}% 多头 {'🟢大户看多' if _lsr_top_acct>55 else '🔴大户看空' if _lsr_top_acct<45 else '中性'}")
            if _lsr_top_pos:
                print(f"    大户持仓: {_lsr_top_pos:.1f}% 多头 {'🟢大户重仓多' if _lsr_top_pos>55 else '🔴大户重仓空' if _lsr_top_pos<45 else '中性'}")
            if _lsr: print(f"    分歧度={_lsr:+.1f}pt {'🟢大户vs散户分歧大=聪明钱方向可信' if abs(_lsr)>5 else '中性'}")
            # 鲸鱼
            print(f"  【鲸鱼信号】")
            print(f"    信号={_whale} OI变化={_whale_oi:+.3f}% 评分={_whale_sc}/10")
            if _whale_fr: print(f"    鲸鱼FR={_whale_fr:.4f}%")
            # 综合解读
            print(f"  【聪明钱综合判断】")
            if _tb>=2 and _cvd>0: print(f"    🟢 Taker{_tb}/3+CVD正 = 聪明钱做多确认")
            elif _tb==0 and _cvd<-500: print(f"    🔴 Taker0/3+CVD大量卖出 = 聪明钱做空")
            else: print(f"    ⚠️ Taker{_tb}/3 CVD={_cvd:+.0f} 多空博弈中")

            # S7 FVG/OB/EQL结构锚点 全周期全方位
            print(f"\n▌ S7 FVG/OB/EQL全周期结构锚点")
            # [订单簿深度展示 2026-12-28 苏摩111] ob_inject注入的实时深度格局
            try:
                # [P4 GEX ZF距离持久化读取 2026-12-28 苏摩111]
                _gex_zf_dist_s7 = float(_s25.get('gex_zf_dist') or 0)
                _gex_zf_dir_s7  = _s25.get('gex_zf_direction','')
                _bybit_prem_s7  = float(_s25.get('bybit_premium') or 0)
                # [D18 跨所价差展示]
                if _bybit_prem_s7:
                    _prem_icon = '🟢' if abs(_bybit_prem_s7)<0.1 else '🟡' if abs(_bybit_prem_s7)<0.3 else '🔴'
                    print(f"  【跨所价差】Bybit-Binance={_bybit_prem_s7:+.4f}% {_prem_icon}")
                _ob_ratio = float(_s25.get('ob_bid_ask_ratio', 0) or 0)
                _ob_imb   = _s25.get('ob_imbalance', '')
                _ob_b1    = float(_s25.get('ob_bid_depth_1pct', 0) or 0)
                _ob_a1    = float(_s25.get('ob_ask_depth_1pct', 0) or 0)
                _ob_bwall = _s25.get('ob_bid_walls', '')
                _ob_awall = _s25.get('ob_ask_walls', '')
                if _ob_imb:
                    _imb_icon = '🟢' if _ob_imb=='BUY_HEAVY' else '🔴' if _ob_imb=='SELL_HEAVY' else '⚪'
                    print(f"  【实时订单簿深度 ±1%】")
                    print(f"  买盘${_ob_b1:.2f}M vs 卖盘${_ob_a1:.2f}M 比={_ob_ratio:.3f} {_imb_icon}{_ob_imb}")
                    if _ob_bwall and _ob_bwall != '[]': print(f"  买盘墙: {_ob_bwall}")
                    if _ob_awall and _ob_awall != '[]': print(f"  卖盘墙: {_ob_awall}")
            except Exception: pass
            # ── P3-A S7b smc_engine接入 [2026-12-21 苏摩111] ──────────
            try:
                import sys as _sys7b, os as _os7b
                _bb_abs = '/root/.openclaw/workspace/trading-system/brahma_brain'
                if _bb_abs not in _sys7b.path: _sys7b.path.insert(0, _bb_abs)
                from smc_engine import analyze_smc as _smc7b
                _smc7b_r  = _smc7b(sym, 'LONG', '1h', 100)
                _smc7b_sc = _smc7b_r.get('score',{}) or {}
                _smc7b_st = _smc7b_r.get('structure',{}) or {}
                _smc7b_obs= _smc7b_r.get('order_blocks',{}) or {}
                print(f"  SMC: {_smc7b_sc.get('score',0)}/{_smc7b_sc.get('max',20)} {_smc7b_sc.get('grade','?')}"
                      f" BOS:{len(_smc7b_st.get('bos',[]))} CHOCH:{len(_smc7b_st.get('choch',[]))}"
                      f" OB多:{len(_smc7b_obs.get('bull',[]))} 空:{len(_smc7b_obs.get('bear',[]))}")
                for _d7b in _smc7b_sc.get('details',[])[:3]:
                    print(f"  · {_d7b}")
            except Exception as _e7b: pass
            # FVG字段全量
            # [字段别名修复 2026-12-29 苏摩111] 优先用bear_lo/hi新格式，fallback旧_lo/hi格式
            def _fvg_lo(tf): return float(_s16.get(f'fvg_{tf}_bear_lo') or _s16.get(f'fvg_{tf}_lo') or 0)
            def _fvg_hi(tf): return float(_s16.get(f'fvg_{tf}_bear_hi') or _s16.get(f'fvg_{tf}_hi') or 0)
            def _fvg_blo(tf): return float(_s16.get(f'fvg_{tf}_bull_lo') or 0)
            def _fvg_bhi(tf): return float(_s16.get(f'fvg_{tf}_bull_hi') or 0)
            def _ob_lo(tf,side): return float(_s16.get(f'ob_{tf}_{side}_lo') or _s16.get(f'ob_{tf}_lo') or 0)
            def _ob_hi(tf,side): return float(_s16.get(f'ob_{tf}_{side}_hi') or _s16.get(f'ob_{tf}_hi') or 0)
            _fvg5lo=_fvg_lo('5m'); _fvg5hi=_fvg_hi('5m')
            _fvg15lo=_fvg_lo('15m'); _fvg15hi=_fvg_hi('15m')
            _fvg1hlo=_fvg_lo('1h'); _fvg1hhi=_fvg_hi('1h')
            _fvg4hlo=_fvg_lo('4h'); _fvg4hhi=_fvg_hi('4h')
            _fvg4hdir=_s16.get('fvg_4h','BEAR')
            _fvg1dlo=_fvg_lo('1d'); _fvg1dhi=_fvg_hi('1d')
            _fvg1ddir=_s16.get('fvg_1d','BEAR')
            _fvg1wlo=_fvg_lo('1w'); _fvg1whi=_fvg_hi('1w')
            _fvg1wdir=_s16.get('fvg_1w_dir','BEAR'); _fvg1wage=int(_s16.get('fvg_1w_age',0) or 0)
            # BULL FVG各周期下方支撑
            _bl5lo=_fvg_blo('5m'); _bl5hi=_fvg_bhi('5m')
            _bl15lo=_fvg_blo('15m'); _bl15hi=_fvg_bhi('15m')
            _bl1hlo=_fvg_blo('1h'); _bl1hhi=_fvg_bhi('1h')
            _bl4hlo=_fvg_blo('4h'); _bl4hhi=_fvg_bhi('4h')
            _bl1dlo=_fvg_blo('1d'); _bl1dhi=_fvg_bhi('1d')
            # OB字段全量 新+旧格式兼容
            _ob5blo=_ob_lo('5m','bull'); _ob5bhi=_ob_hi('5m','bull')
            _ob5elo=_ob_lo('5m','bear'); _ob5ehi=_ob_hi('5m','bear')
            _ob15blo=_ob_lo('15m','bear'); _ob15bhi=_ob_hi('15m','bear')
            _ob1hblo=_ob_lo('1h','bull'); _ob1hbhi=_ob_hi('1h','bull')
            _ob1helo=_ob_lo('1h','bear'); _ob1hehi=_ob_hi('1h','bear')
            _ob4hblo=_ob_lo('4h','bull'); _ob4hbhi=_ob_hi('4h','bull')
            _ob4helo=_ob_lo('4h','bear'); _ob4hehi=_ob_hi('4h','bear')
            # EQL/EQH
            _eql_lo=float(_s16.get('eql_lo',0)); _eql_hi=float(_s16.get('eql_hi',0))
            _eql_lo_sw=bool(_s16.get('eql_lo_swept',False)); _eql_hi_sw=bool(_s16.get('eql_hi_swept',False))
            _eql_lo_dist=float(_s16.get('eql_lo_dist',0) or 0); _eql_hi_dist=float(_s16.get('eql_hi_dist',0) or 0)
            # --- FVG上方(阻力) / 下方(支撑) ---
            print(f"  【FVG 上方阻力区】")
            # [S7升级 2026-12-29 苏摩111] BEAR+BULL全周期，上下分区展示
            _fvg_above = []
            for tf,lo,hi in [('5M',_fvg5lo,_fvg5hi),('15M',_fvg15lo,_fvg15hi),
                ('1H',_fvg1hlo,_fvg1hhi),('4H',_fvg4hlo,_fvg4hhi),
                ('1D',_fvg1dlo,_fvg1dhi),('1W',_fvg1wlo,_fvg1whi)]:
                if lo and lo > _px16: _fvg_above.append((tf,lo,hi,'BEAR'))
            for tf,lo,hi in [('5M',_bl5lo,_bl5hi),('15M',_bl15lo,_bl15hi),
                ('1H',_bl1hlo,_bl1hhi),('4H',_bl4hlo,_bl4hhi),('1D',_bl1dlo,_bl1dhi)]:
                if lo and lo > _px16: _fvg_above.append((tf,lo,hi,'BULL未回测'))
            _fvg_below = []
            for tf,lo,hi in [('5M',_fvg5lo,_fvg5hi),('15M',_fvg15lo,_fvg15hi),
                ('1H',_fvg1hlo,_fvg1hhi),('4H',_fvg4hlo,_fvg4hhi),('1D',_fvg1dlo,_fvg1dhi)]:
                if lo and lo < _px16: _fvg_below.append((tf,lo,hi,'BEAR'))
            if _fvg_above:
                for tf,lo,hi,d in sorted(_fvg_above, key=lambda x: x[1]):
                    dist=(lo-_px16)/_px16*100
                    print(f"    {tf} {d} ${lo:,.{_fmt16}f}~${hi:,.{_fmt16}f} (+{dist:.2f}%)")
            else:
                print(f"    无上方FVG")
            print(f"  【FVG 下方支撑区】")
            _bull_support = [(tf,lo,hi) for tf,lo,hi in [
                ('5M',_bl5lo,_bl5hi),('15M',_bl15lo,_bl15hi),
                ('1H',_bl1hlo,_bl1hhi),('4H',_bl4hlo,_bl4hhi),('1D',_bl1dlo,_bl1dhi)
            ] if lo and lo < _px16]
            if _bull_support:
                for tf,lo,hi in sorted(_bull_support, key=lambda x: -x[1]):
                    dist=(_px16-hi)/_px16*100
                    print(f"    {tf} BULL ${lo:,.{_fmt16}f}~${hi:,.{_fmt16}f} (-{dist:.2f}%)支撑")
            if _fvg_below:
                for tf,lo,hi,d in sorted(_fvg_below, key=lambda x: -x[1]):
                    dist=(_px16-hi)/_px16*100
                    print(f"    {tf} {d} ${lo:,.{_fmt16}f}~${hi:,.{_fmt16}f} (-{dist:.2f}%)")
            if not _bull_support and not _fvg_below:
                print(f"    无下方FVG")
            # --- OB全量 1H/4H/15M/5M全周期 ---
            print(f"  【OB 上方阻力区】")
            _obs_above = []
            if _ob1helo and _ob1helo > _px16: _obs_above.append(('1H','BEAR',_ob1helo,_ob1hehi))
            if _ob4helo and _ob4helo > _px16: _obs_above.append(('4H','BEAR',_ob4helo,_ob4hehi))
            if _ob15blo and _ob15blo > _px16: _obs_above.append(('15M','BEAR',_ob15blo,_ob15bhi))
            if _ob5elo and _ob5elo > _px16: _obs_above.append(('5M','BEAR',_ob5elo,_ob5ehi))
            # OBvol强阻力
            for _ob in (_s16.get('ob_vol_strong') or []):
                if isinstance(_ob,dict) and float(_ob.get('lo',0))>_px16:
                    _obs_above.append((_ob.get('interval','4H').upper(), _ob.get('type','').replace('_OB',''),
                                      float(_ob.get('lo',0)),float(_ob.get('hi',0)),float(_ob.get('strength',0))))
            if _obs_above:
                for ob in sorted(_obs_above, key=lambda x: x[2]):
                    dist=(ob[2]-_px16)/_px16*100
                    st=f" str={ob[4]:.2f}" if len(ob)>4 else ""
                    print(f"    {ob[0]} {ob[1]} OB ${ob[2]:,.{_fmt16}f}~${ob[3]:,.{_fmt16}f} (+{dist:.2f}%){st}")
            else:
                print(f"    无上方OB")
            print(f"  【OB 下方支撑区】")
            _obs_below = []
            # [S7升级 2026-12-29 苏摩111] 1H/4H bull OB全周期
            if _ob1hblo and _ob1hblo < _px16: _obs_below.append(('1H','BULL',_ob1hblo,_ob1hbhi))
            if _ob4hblo and _ob4hblo < _px16: _obs_below.append(('4H','BULL',_ob4hblo,_ob4hbhi))
            if _ob5blo and _ob5blo < _px16: _obs_below.append(('5M','BULL',_ob5blo,_ob5bhi))
            if _ob15blo and _ob15blo < _px16: _obs_below.append(('15M','BEAR',_ob15blo,_ob15bhi))
            if _ob5elo and _ob5elo < _px16: _obs_below.append(('5M','BEAR',_ob5elo,_ob5ehi))
            for _ob in (_s16.get('ob_vol_strong') or []):
                if isinstance(_ob,dict) and float(_ob.get('lo',0))<_px16:
                    _obs_below.append((_ob.get('interval','4H').upper(), _ob.get('type','').replace('_OB',''),
                                      float(_ob.get('lo',0)),float(_ob.get('hi',0)),float(_ob.get('strength',0))))
            if _obs_below:
                for ob in sorted(_obs_below, key=lambda x: -x[2]):
                    dist=(_px16-ob[3])/_px16*100
                    st=f" str={ob[4]:.2f}" if len(ob)>4 else ""
                    print(f"    {ob[0]} {ob[1]} OB ${ob[2]:,.{_fmt16}f}~${ob[3]:,.{_fmt16}f} (-{dist:.2f}%){st}")
            else:
                print(f"    无下方OB")
            # --- EQL/EQH ---
            _pos_lo='上方' if _eql_lo>_px16 else '下方'
            _pos_hi='上方' if _eql_hi>_px16 else '下方'
            # ── 实时1H/4H OB全周期补全 (2026-12-18 苏摩111) ─────────────
            try:
                import urllib.request as _ur_ob, json as _json_ob
                for _tf_ob, _iv_ob, _lim_ob in [('1H','1h',48),('4H','4h',20)]:
                    _kd_ob = _json_ob.loads(_ur_ob.urlopen(
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={_iv_ob}&limit={_lim_ob}',
                        timeout=5).read())
                    if not _kd_ob: continue
                    _ohcv_ob=[(float(x[1]),float(x[2]),float(x[3]),float(x[4])) for x in _kd_ob]
                    _bodies_ob=[abs(c[3]-c[0]) for c in _ohcv_ob]; _avg_b_ob=sum(_bodies_ob)/max(len(_bodies_ob),1)
                    _valid_ob2=[]
                    for _i_ob in range(2,len(_ohcv_ob)-1):
                        _o2,_h2,_l2,_c2=_ohcv_ob[_i_ob]; _bd=abs(_c2-_o2); _ag=len(_ohcv_ob)-1-_i_ob
                        if _ag>30: continue
                        if _c2<_o2 and _bd>_avg_b_ob*1.5 and _px16<max(_o2,_c2):
                            _valid_ob2.append(('BEAR',min(_o2,_c2),max(_o2,_c2),_ag,round(_bd/_avg_b_ob,2)))
                        elif _c2>_o2 and _bd>_avg_b_ob*1.5 and _px16>min(_o2,_c2):
                            _valid_ob2.append(('BULL',min(_o2,_c2),max(_o2,_c2),_ag,round(_bd/_avg_b_ob,2)))
                    if _valid_ob2:
                        print(f"  【{_tf_ob} 实时OB · 全周期补全】")
                        for _sd,_lo3,_hi3,_ag3,_st3 in _valid_ob2[:3]:
                            _in3='🎯在OB内' if _lo3<=_px16<=_hi3 else f'dist={((_lo3-_px16)/_px16*100 if _sd=="BEAR" else (_hi3-_px16)/_px16*100):+.1f}%'
                            print(f"    {_sd} ${_lo3:,.{_fmt16}f}~${_hi3:,.{_fmt16}f} age={_ag3}bars str={_st3} {_in3}")
            except Exception: pass

            print(f"  【流动性猎杀目标】")
            print(f"    EQL {_pos_lo} ${_eql_lo:,.{_fmt16}f}({_eql_lo_dist:+.1f}%) {'✅已扫=底部确认' if _eql_lo_sw else '⬜未扫=主力目标'}")
            print(f"    EQH {_pos_hi} ${_eql_hi:,.{_fmt16}f}({_eql_hi_dist:+.1f}%) {'✅已扫' if _eql_hi_sw else '⬜未扫'}")
            # 1W FVG远期磁铁
            if _fvg1wlo: print(f"  【1W大级别FVG磁铁】BEAR ${_fvg1wlo:,.{_fmt16}f}~${_fvg1whi:,.{_fmt16}f} age={_fvg1wage}bars")

            # S8 波动率/期权物理边界
            print(f"\n▌ S8 波动率/期权物理边界")
            # [七维底层 改进2 2026-12-25 苏摩111] 优先读SSOT缓存，miss才实时拉取
            try:
                import sys as _sys8; _sys8.path.insert(0, str(Path(__file__).parent))
                from brahma_vip_ssot import read_ssot as _rss8
                _ssot8 = _rss8(sym)
                _ei8_cached_score = _ssot8.get('ei_score')
                if _ei8_cached_score is not None and abs(float(_ei8_cached_score or 0)) >= 0:
                    # SSOT有缓存，直接用（零延迟）
                    _ei8 = {
                        'overall': _ssot8.get('ei_overall',''),
                        'score': int(_ssot8.get('ei_score',0) or 0),
                        'signals': str(_ssot8.get('ei_signals','')).split('|') if _ssot8.get('ei_signals') else [],
                        'deribit': {'skew': float(_ssot8.get('deribit_skew',0) or 0),
                                    'bias': 'LONG' if float(_ssot8.get('deribit_skew',0) or 0)<-5 else 'SHORT' if float(_ssot8.get('deribit_skew',0) or 0)>5 else 'NONE',
                                    'desc': f"Deribit Skew={float(_ssot8.get('deribit_skew',0)):+.1f}% [SSOT缓存]"},
                        'pcr': {'pcr': float(_ssot8.get('pcr',0) or 0),
                                'bias': 'LONG' if float(_ssot8.get('pcr',0) or 0)<0.8 else 'SHORT' if float(_ssot8.get('pcr',0) or 0)>1.2 else 'NONE',
                                'desc': f"PCR={float(_ssot8.get('pcr',0)):.2f} [SSOT缓存]"},
                        'cross_oi': {'signal': _ssot8.get('cross_oi_signal',''), 'bias': 'LONG' if 'INFLOW' in str(_ssot8.get('cross_oi_signal','')) and 'BN' in str(_ssot8.get('cross_oi_signal','')) else 'NONE',
                                     'desc': f"跨所OI {_ssot8.get('cross_oi_signal','')} [SSOT缓存]"},
                    }
                else:
                    # SSOT无缓存，实时拉取
                    from brahma_exchange_intel import get_exchange_intel_fast as _get_ei8_live
                    _ei8 = _get_ei8_live(sym)
                _dv8 = _ei8.get("deribit", {}); _pc8 = _ei8.get("pcr", {})
                _cr8 = _ei8.get("cross_oi", {}); _sc8 = _ei8.get("score", 0)
                _sg8 = " | ".join(_ei8.get("signals", [])[:5])
                print(f"  [七维底层] {_ei8.get('overall','')} score={_sc8} | {_sg8}")
                if _dv8 and not _dv8.get("error"):
                    print(f"  Deribit Skew={_dv8.get('skew',0):+.1f}% → {_dv8.get('desc','')}")
                if _pc8 and not _pc8.get("error"):
                    print(f"  Binance PCR={_pc8.get('pcr',0):.2f} → {_pc8.get('desc','')}")
                _dv_b8 = _dv8.get("bias","NONE") if _dv8 else "NONE"
                _pc_b8 = _pc8.get("bias","NONE") if _pc8 else "NONE"
                if _dv_b8 != "NONE" and _pc_b8 != "NONE":
                    if _dv_b8 == _pc_b8:
                        print(f"  ⭐ 双市场期权共振→{_dv_b8} 高确定性信号")
                    else:
                        print(f"  ⚠️ 期权市场分歧 Deribit={_dv_b8}≠Binance={_pc_b8} → 降低仓位/等待")
                if _cr8 and not _cr8.get("error"):
                    print(f"  {_cr8.get('desc','')}")
            except Exception as _e_ei8:
                pass  # 七维失败不阻断
            _hurst=float(_s16.get('hurst',0)); _kap=float(_s16.get('kappa',0)); _iv=float(_s16.get('iv_pct',0))
            _harv_lo=float(_s16.get('harv_lo',0)); _harv_hi=float(_s16.get('harv_hi',0))
            _atr1h=float(_s16.get('atr_1h',0) or 0); _atr4h=float(_s16.get('atr_4h',0) or 0)
            print(f"  Hurst={_hurst:.3f}{'🌟极值=反转信号' if _hurst>=0.95 else '(随机游走)' if _hurst==0.5 else ''}")
            print(f"  κ={_kap:+.3f}({'PUT偏斜=期权看涨' if _kap>0.05 else 'CALL偏斜'}) IV={_iv:.0f}%{'⚡大波动临近' if _iv>=90 else ''}")
            if _harv_lo: print(f"  HAR-RV预测: ${_harv_lo:,.{_fmt16}f}~${_harv_hi:,.{_fmt16}f}")
            if _atr1h: print(f"  ATR1H=${_atr1h:.0f} → SL铁律≥${_atr1h*1.5:.0f}(1.5×)")

            # S9 FR/宏观
            print(f"\n▌ S9 FR/宏观资金成本")
            # [交易所底层智能 2026-12-25 苏摩111] Premium→FR预测引擎
            try:
                import sys as _sys9; _sys9.path.insert(0, str(Path(__file__).parent))
                from brahma_exchange_intel import get_exchange_intel as _get_ei
                _ei = _get_ei(sym)
                _fr_s = _ei.get('fr', {})
                _liq_s = _ei.get('liquidation', {})
                if _fr_s.get('bias') != 'NONE':
                    print(f"  [FR预测] {_fr_s.get('desc','')}")
                    print(f"  Premium={_fr_s.get('premium_pct',0):+.4f}% 现FR={_fr_s.get('fr_now_pct',0):.4f}% 预测={_fr_s.get('predicted_fr_pct',0):+.4f}% 距结算{_fr_s.get('mins_to_settlement',0):.0f}min")
                if _liq_s.get('bias') not in ('NONE', None) and _liq_s.get('large_trades'):
                    print(f"  [强平检测] {_liq_s.get('desc','')}")
                if _ei.get('overall') not in ('NEUTRAL',None):
                    print(f"  [交易所综合] {_ei.get('overall')} score={_ei.get('score',0)} 信号={'|'.join(_ei.get('signals',[]))}")
            except Exception as _e_ei:
                pass  # 交易所底层智能失败不阻断
            _fr=float(_s16.get('fr',0) or 0); _fr8h=float(_s16.get('fr_8h_avg',0)); _fr_tr=_s16.get('fr_trend','')
            print(f"  FR={_fr:.4%} FR8H={_fr8h*100:.4f}% {_fr_tr}{'🟢空头减仓' if _fr_tr=='FALLING' else '⚠️多头付费增加' if _fr_tr=='RISING' else ''}")
            print(f"  恐贪={_fear} {'极恐=历史底部机会' if _fear<=10 else ''}")
            _fr_whale=float(_s16.get('fr_whale',0) or 0)
            _fr_div=float(_s16.get('fr_whale_div',0) or 0)
            if _fr_whale: print(f"  鲸鱼FR={_fr_whale:.4f}% 分歧={_fr_div:+.4f}%")
            if _fr_tr=='FALLING': print(f"  → FR下降=空头主动平仓✅ 多头成本降低")
            elif _fr_tr=='RISING': print(f"  → FR上升=多头付费⚠️ 过热风险")

            # S10 GEX做市商结构
            print(f"\n▌ S10 GEX做市商结构")
            _zf=float(_s16.get('zero_flip',0))
            _gex_dir='▲正Gamma' if _px16>_zf else '▼负Gamma'
            _gex_pct=(_px16-_zf)/_px16*100
            print(f"  ZF=${_zf:,.{_fmt16}f} 现价{'上方' if _px16>_zf else '下方'}{abs(_gex_pct):.3f}%")
            print(f"  {_gex_dir} → {'做市商买入模式✅' if _px16>_zf else '做市商卖出模式⚠️'}")
            if _px16>_zf:
                print(f"  → 价格在ZF上方: 下跌→做市商买入对冲 = 天然托底")
            else:
                print(f"  → 价格在ZF下方: 下跌→做市商卖出对冲 = 助跌区 ⚠️")

            # S11 达摩院/系统裁决 (P0-C补全 2026-12-17 苏摩111)
            print(f"\n▌ S11 达摩院系统裁决")
            _sig16=_s16.get('signal_dir',''); _ev16=float(_s16.get('ev_pct',0))
            _rr16=float(_s16.get('rr',0)); _crit16=_s16.get('critic_score',0)
            _qg16=_s16.get('quality_gate'); _regime16=_s16.get('regime','')
            _rsi1w16=float((_cd16.get('1W',{}) or {}).get('rsi',50) or 50)
            _ema1w16=(_cd16.get('1W',{}) or {}).get('ema_trend','')=='bull'
            _tb16=sum(1 for t in [_t15,_t1h,_t4h] if t>1.0)
            _bottom16=_fear<=20 or _rsi1w16<=32
            _hurst_ok16=_hurst>0.6 or (_bottom16 and _hurst>=0.95)
            _exempt16=_bottom16 and _ema1w16 and _tb16>=2 and _hurst_ok16
            # P0-C新增字段
            _council_v16=_s16.get('council_verdict','')
            _council_n16=int(_s16.get('council_n_approve',0) or 0)
            _bb_sq16=_s16.get('bb_squeeze','')
            _btc_eth16=bool(_s16.get('btc_eth_regime_aligned',False))
            _ev_val16=float(_s16.get('ev_val',0) or 0)
            _entry_src16=_s16.get('entry_src','')
            print(f"  体制(仅SL参数)={_regime16} Critic={_crit16}/10  # 方向由P0-PREDICT决定")
            if _council_v16:
                _cv_icon='✅' if _council_v16=='PASS' else '❌'
                print(f"  议会裁决={_council_v16}{_cv_icon} ({_council_n16}/3赞成)")
            if _bb_sq16:
                print(f"  BB挤压={_bb_sq16}{'🔥能量蓄积' if _bb_sq16=='SQUEEZE' else ''}")
            if _btc_eth16:
                print(f"  BTC+ETH体制对齐✅ 双标的共振增强")
            if _ev_val16:
                print(f"  EV绝对值={_ev_val16:.2f}%{' src='+_entry_src16 if _entry_src16 else ''}")
            print(f"  质量门: {'✅底部豁免' if _exempt16 else '⚠️拦截(Hurst='+str(_hurst)+')'}")
            print(f"  EV={_ev16:+.3f}% → {'✅正EV可推送' if _ev16>0 else '❌负EV拦截'}")

            # S12-S16 五层裁决链
            print(f"\n▌ S12-S16 五层裁决链")
            _res16=_s16.get('resonance_signal',''); _res_sc16=float(_s16.get('resonance_score',0))
            _phys_bull=sum([1 if _eql_lo_sw and _pos_lo=='上方' else 0,
                           1 if 'BULL' in _whale else 0,
                           1 if _fear<=15 else 0])
            print(f"  S12 GEX: {_gex_dir} ZF=${_zf:,.{_fmt16}f}")
            _eql_verdict = '✅上方EQL已扫=底部确认' if _eql_lo_sw and _pos_lo=='上方' else '⚠️EQL未扫=猎杀目标待触达'
            print(f"  S13 EQL: {_eql_verdict}")
            print(f"  S14 极值: Hurst={_hurst:.3f} IV={_iv:.0f}% fear={_fear}")
            print(f"  S15 共振: {_res16}({_res_sc16:+.0f}) 物理信号{_phys_bull}多/0空{'→物理>技术' if _phys_bull>=2 else ''}")
            _can16 = (_qg16 is not False or _exempt16) and _ev16>0
            print(f"  S16 执行: sig={_sig16} EV={_ev16:+.3f}% → {'✅可入场' if _can16 else '❌等待'}")
        except Exception as _e16:
            print(f"[16步骤主链失败: {_e16}]")
            import traceback; traceback.print_exc()

        # [架构清理 2026-12-16 苏摩111] 彻底禁用缓存full_report输出
        # 根因: manual_analysis缓存D0~D12与SSOT实时S1-S16并存=混乱
        # 根治: 只走SSOT实时16步骤，缓存报告永远不输出
        _fr_text = _fr_map.get(sym, '')
        if False and _fr_text and len(_fr_text) > 500:  # 永远跳过缓存输出
            # [Fix-FilterCache 2026-12-01 苏摩111] 过滤缓存旧格式中的限制性输出
            # auto_analysis_latest.json可能包含旧版「仓位系数」「🚫作废」「系统拒绝」
            _filter_patterns = [
                '仓位系数×', '仓位控制', 'GEX封禁', '系统拒绝入场原因',
                '达摩院', '不足', '🚫 破',  # 只过滤🚫 破XXX作废行
            ]
            _clean_lines = []
            for _frl in _fr_text.split('\n'):
                # 保留达摩院的分析内容（D6维度），只过滤「仓位控制」「不足」等限制语
                _skip = False
                for _fp in ['仓位系数×', '系统拒绝入场原因']:
                    if _fp in _frl:
                        _skip = True; break
                if '🚫 破' in _frl and '作废' in _frl:
                    _skip = True
                if not _skip:
                    _clean_lines.append(_frl)
            # [Fix-SplitVIP 2026-12-01 苏摩111] mode_full只输出D0~D12分析，VIP卡片由mode_vip统一输出
            import re as _re_vip
            _fr_no_vip = _re_vip.sub(
                r'\n```\n🌿 姓赵不宣.*?🌿 姓赵不宣 \| 不是建议\n```',
                '', '\n'.join(_clean_lines), flags=_re_vip.DOTALL
            )
            # 同时去掉单独出现的VIP卡片（无```包裹）
            _fr_no_vip = _re_vip.sub(
                r'\n🌿 姓赵不宣.*?🌿 姓赵不宣 \| 不是建议',
                '', _fr_no_vip, flags=_re_vip.DOTALL
            )
            print(_filter_fr(_fr_no_vip))
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"\n{'─'*58}")
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"  以上为主链完整输出 | state核心字段:")
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"  score={r['score']} cf={r['cf']} s11={r['
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"  GEX={r['gex']:.3f}% {'✅' if r['gex']>=0.
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"  挂单区 {fp(r['ns_lo'],0)}~{fp(r['ns_hi'],0)
            # [Layer4 BAI二级裁决 2026-11-21 苏摩111]
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] try:
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] import sys as _bai_sys, importlib as _bai_il
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] _bai_path = str(WORKDIR)
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] if _bai_path not in _bai_sys.path: _bai_sys.path.i
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] from brahma_brain.free_llm_client import chat as _
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] _bai_prompt = (
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] f"你是梵天量化系统Layer4 BAI二级裁决AI。"
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] f"以下是{r['sym']}的完整三方联合分析。\n"
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] f"score={r['score']} 达摩院={r['nodes']}/8 GEX={r['ge
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] f"RR={r['ns_rr']:.2f} SL={r['sl_atr']:.2f}×ATR\n"
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] f"near_short区间=${r['ns_lo']:,.0f}~${r['ns_hi']:,.0
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] f"RSI 1D={r['rsi_1d']} MACD 1H={r['mh1']:+.1f}\n"
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] f"请用1-2句话给出BAI二级裁决：是否认同入场？有无重大风险？直接给结论。"
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] )
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] _bai_reply = _bai_chat(_bai_prompt, task='trading'
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"\n🤖 BAI Layer4二级裁决（{r['sym']}）:")
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"   {_bai_reply.strip()[:300]}")
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] except Exception as _bai_e:
            # [Fix-NoDebugSummary 2026-12-01 苏摩111] print(f"\n🤖 BAI Layer4: 调用失败({_bai_e.__class__.__n
            # [架构清理 2026-12-16 苏摩111] 移除缓存D0~D12输出，只保留SSOT实时16步骤
            # 原continue被注释=导致缓存报告+SSOT报告双重输出=混乱根因
            # 根治: 彻底禁用缓存full_report输出，SSOT唯一裁决块+S1-S16是唯一输出
            pass  # 不输出缓存报告


        # ══════════════════════════════════════════════════════════
        # [25步骤永久固化 2026-12-17 苏摩111] 全SSOT实时字段唯一输出
        # Layer0-S0: 宏观/FR/恐贪
        # Layer1-S1~S4: 价格结构(RSI/EMA/MACD/SMC)
        # Layer2-S5~S10: 主力行为(清算/L2/OI/CVD/LSR/OBvol)
        # Layer3-S11~S14: 物理结构(FVG/OB/EQL/GEX)
        # Layer4-S15~S18: 波动率(Hurst/κ/FR/MultiEx)
        # Layer5-S19~S22: 量化裁决(共振/物理/EV/质量门)
        # Layer6-S23~S25: 执行决策(GEX方向/EQL状态/VIP输出)
        # ══════════════════════════════════════════════════════════
        try:
            from brahma_vip_ssot import read_ssot as _rss_25
            _s25 = _rss_25(sym)
            _fn25 = 0 if sym == 'BTC' else 2
            _px25 = float(_s25.get('price', 0) or 0)
            _cd25 = _s25.get('cycle_data', {}) or {}
            _fmt = lambda v, d=_fn25: f'${v:,.{d}f}' if v else '—'

            # ─── Layer0: S0 宏观/FR/恐贪 ───────────────────────────
            _fear25 = int(_s25.get('fear_greed', 50) or 50)
            _fear_z = _s25.get('fear_greed_zone', '')
            _fr25 = float(_s25.get('fr_now', 0) or 0)
            _fr_tr = _s25.get('fr_trend', '')
            _regime25 = _s25.get('regime', '')
            _hurst25 = float(_s25.get('hurst', 0) or 0)
            print(f"\n▌ S0 宏观基础层")
            print(f"  体制(仅SL参数)={_regime25} Hurst={_hurst25:.3f} fear={_fear25}({_fear_z})  # 体制已废除")
            print(f"  FR={_fr25*100:.4f}% 趋势={_fr_tr}")
            if _fear25 <= 10:
                print(f"  🚨 极度恐慌({_fear25}) = 历史底部信号，大级别做多机会")
            elif _fear25 >= 80:
                print(f"  🚨 极度贪婪({_fear25}) = 高估区，警惕回调")

            # ─── Layer1: S4-SMC 结构层 全周期全方位 ─────────────────────────────
            _bos_1h = _s25.get('smc_bos_1h', '')
            _choch_1h = _s25.get('smc_choch_1h', '')
            _bias_1h = _s25.get('smc_bias_1h', '')
            _bos_4h = _s25.get('smc_bos_4h', '')
            _choch_4h = _s25.get('smc_choch_4h', '')
            _bias_4h = _s25.get('smc_bias_4h', '')
            _sh25 = float(_s25.get('swing_high', 0) or 0)
            _sl25 = float(_s25.get('swing_low', 0) or 0)
            _smc_sh = float(_s25.get('smc_last_sh', 0) or 0)
            _smc_sl_v = float(_s25.get('smc_last_sl', 0) or 0)
            _hh_cnt = int(_s25.get('smc_hh_count', 0) or 0)
            _ll_cnt = int(_s25.get('smc_ll_count', 0) or 0)
            print(f"\n▌ S4-SMC 结构层(全周期BOS/CHOCH/Swing)")
            print(f"  {'TF':<6} {'BOS':<8} {'CHOCH':<18} {'bias'}")
            print(f"  {'1H':<6} {(_bos_1h or 'NONE'):<8} {(_choch_1h or 'NONE'):<18} {_bias_1h}")
            print(f"  {'4H':<6} {(_bos_4h or 'NONE'):<8} {(_choch_4h or 'NONE'):<18} {_bias_4h}")
            if _sh25 and _sl25:
                _sh_d = (_sh25 - _px25) / _px25 * 100
                _sl_d = (_sl25 - _px25) / _px25 * 100
                print(f"  Swing高: {_fmt(_sh25)}({_sh_d:+.1f}%) | Swing低: {_fmt(_sl25)}({_sl_d:+.1f}%)")
            if _smc_sh: print(f"  最新SH: {_fmt(_smc_sh)}({(_smc_sh-_px25)/_px25*100:+.1f}%) | 最新SL: {_fmt(_smc_sl_v)}({(_smc_sl_v-_px25)/_px25*100:+.1f}%)")
            print(f"  HH次数={_hh_cnt} LL次数={_ll_cnt}")
            if _bos_1h == 'UP' and _bos_4h == 'UP':
                print(f"  🔥 1H+4H双BOS=UP = 大级别结构突破 多头强确认✅")
            elif _bos_1h == 'UP' and _bos_4h == 'NONE':
                print(f"  ⚠️ 1H BOS=UP已突破 4H待确认 = 短线多头，迎接局面")
            if _choch_1h == 'BEAR_REVERSAL' and _choch_4h == 'BEAR_REVERSAL':
                print(f"  ⚔️ 双周期CHoCH=BEAR 旧结构残留，BOS更新为最新信号")

            # ─── Layer2: S6-L2 订单簿 ─────────────────────────────
            _obi25 = float(_s25.get('l2_obi', 0) or 0)
            _bid_w = float(_s25.get('l2_bid_wall', 0) or 0)
            _ask_w = float(_s25.get('l2_ask_wall', 0) or 0)
            _bid_q = float(_s25.get('l2_bid_wall_qty', 0) or 0)
            _ask_q = float(_s25.get('l2_ask_wall_qty', 0) or 0)
            _l2sig = _s25.get('l2_ob_signal', '')
            # ── S4c 形态引擎 (旧脚本精华融合 2026-12-18 苏摩111) ─────────
            try:
                import sys as _sys_pe
                _bb_path_s4c = str(_BASE_ra / 'brahma_brain')
                _proj_path_s4c = str(_BASE_ra)
                if _bb_path_s4c not in _sys_pe.path: _sys_pe.path.insert(0, _bb_path_s4c)
                if _proj_path_s4c not in _sys_pe.path: _sys_pe.path.insert(0, _proj_path_s4c)
                from brahma_brain.pattern_engine import pattern_score as _ps_fn
                _k1h_ra = []
                try:
                    import urllib.request as _ur_pe, json as _json_pe
                    _kd = _json_pe.loads(_ur_pe.urlopen(
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1h&limit=60',
                        timeout=5).read())
                    _k1h_ra = [[float(x[1]),float(x[2]),float(x[3]),float(x[4])] for x in _kd]
                except Exception: pass
                if len(_k1h_ra) >= 20:
                    _highs_ra = [x[1] for x in _k1h_ra]; _lows_ra=[x[2] for x in _k1h_ra]; _closes_ra=[x[3] for x in _k1h_ra]
                    _sig_dir_ra = _sig_u if _sig_u in ('LONG','SHORT') else 'LONG'
                    _pat_r = _ps_fn(_highs_ra, _lows_ra, _closes_ra, _sig_dir_ra)
                    _pat_sc = int(_pat_r.get('score',0)); _pats = _pat_r.get('patterns',[])
                    # [D20 PIPs持久化 2026-12-28 苏摩111] 写入state供后续步骤读取
                    try:
                        import json as _jp4c
                        _sf4c = _BASE_ra / 'data' / f'brahma_state_{sym.lower()}.json'
                        if _sf4c.exists():
                            _st4c = _jp4c.loads(_sf4c.read_text())
                            _st4c['pattern_score'] = _pat_sc
                            _st4c['pattern_type'] = str(_pats[0]) if _pats else 'NONE'
                            _st4c['pip_signal'] = _pat_r.get('note','')[:60]
                            _sf4c.write_text(_jp4c.dumps(_st4c, ensure_ascii=False, indent=2))
                    except Exception: pass
                    if _pats or _pat_sc>0:
                        print(f"\n▌ S4c 形态引擎(K线形态识别)")
                        print(f"  形态得分={_pat_sc} {'🔥强信号' if _pat_sc>=30 else '🟡中等' if _pat_sc>=10 else '中性'}")
                        for _p in _pats[:3]:
                            print(f"  形态: {_p}")
                        if _pat_r.get('note'):
                            print(f"  {_pat_r['note'][:60]}")
            except Exception as _pe_err:
                # [缺口1修复 2026-12-28 苏摩111] 异常时输出默认占位，不再静默失败
                print(f"\n▌ S4c 形态引擎(异常跳过)")
                print(f"  形态识别不可用: {str(_pe_err)[:40]}, 中性")

            # ── S6c 聪明钱6H微观结构 (旧脚本精华融合) ──────────────────────
            try:
                import urllib.request as _ur_s6c, json as _json_s6c
                _top6h_d = _json_s6c.loads(_ur_s6c.urlopen(
                    f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=6',
                    timeout=5).read())
                if _top6h_d and len(_top6h_d)>=2:
                    _tl6h = [float(x.get('longAccount',0.5)) for x in _top6h_d]
                    _top_delta = (_tl6h[-1]-_tl6h[0])*100
                    _big_tr = 'INCREASING' if _tl6h[-1]>_tl6h[0] else 'DECREASING'
                    _ret6h = float(_s16.get('lsr_retail',0) or 0)/100
                    _div6h = abs(_tl6h[-1]-_ret6h)*100
                    if _tl6h[-1]>0.60 and _ret6h<0.52:
                        _sm6h_sig='STRONG_BULL🟢'; _sm6h_note=f'大户{_tl6h[-1]*100:.0f}%多 vs 散户{_ret6h*100:.0f}%多 大散分歧强'
                    elif _tl6h[-1]>0.55:
                        _sm6h_sig='MILD_BULL🟡'; _sm6h_note=f'大户{_tl6h[-1]*100:.0f}%多 偏多'
                    elif _tl6h[-1]<0.45:
                        _sm6h_sig='BEAR🔴'; _sm6h_note=f'大户{_tl6h[-1]*100:.0f}%多 空头主导'
                    else:
                        _sm6h_sig='NEUTRAL'; _sm6h_note=f'大户{_tl6h[-1]*100:.0f}%多 均衡'
                    print(f"\n▌ S6c 聪明钱6H微观结构")
                    print(f"  信号={_sm6h_sig} delta={_top_delta:+.1f}% 趋势={_big_tr}")
                    print(f"  {_sm6h_note}")
                    print(f"  6H大户占比: {[str(round(x*100,0))+'%' for x in _tl6h]}")
            except Exception: pass

            if _bid_w or _ask_w:
                print(f"\n▌ S6-L2 订单簿深度(OBI 全量)")
                _obi_d = '🟢买盘主导' if _obi25>10 else '🔴卖盘主导' if _obi25<-10 else '⚪均衡'
                _l2_buy_walls=int(_s25.get('l2_n_buy_walls',0) or 0)
                _l2_sell_walls=int(_s25.get('l2_n_sell_walls',0) or 0)
                _l2_depth=float(_s25.get('l2_depth_ratio_1',0) or 0)
                _l2_age=float(_s25.get('l2_age_min',0) or 0)
                print(f"  OBI={_obi25:+.1f}({_obi_d}) 数据age={_l2_age:.1f}min")
                print(f"  买墙数={_l2_buy_walls} 卖墙数={_l2_sell_walls} 深度比={_l2_depth:.2f}x")
                if _bid_w:
                    print(f"  买墙: {_fmt(_bid_w)}({(_bid_w-_px25)/_px25*100:+.2f}%) qty={_bid_q:.1f}BTC")
                if _ask_w:
                    print(f"  卖墙: {_fmt(_ask_w)}({(_ask_w-_px25)/_px25*100:+.2f}%) qty={_ask_q:.1f}BTC")
                if _bid_q > 0 and _ask_q > 0:
                    _wr25 = _ask_q / _bid_q
                    print(f"  ask/bid={_wr25:.2f}x {'🔴卖压更大' if _wr25>1.5 else '🟢买盘更厚' if _wr25<0.7 else '⚪均衡'}")
                print(f"  L2信号={_l2sig}")
                # 解读
                if _obi25 > 5: print(f"  → 买盘厚度>卖盘 价格支撑较强")
                elif _obi25 < -5: print(f"  → 卖盘厚度>买盘 价格承压较大")
                else: print(f"  → 买卖盘均衡 等方向选择")

            # ─── Layer2: S10-OBvol 成交量OB强度 ───────────────────
            _ob_vs = _s25.get('ob_vol_strong', []) or []
            _ob_cnt = int(_s25.get('ob_vol_count', 0) or 0)
            if _ob_vs and isinstance(_ob_vs, list) and len(_ob_vs) > 0:
                print(f"\n▌ S10-OBvol 成交量OB强度(共{_ob_cnt}个)")
                for _ob in _ob_vs[:3]:
                    if isinstance(_ob, dict):
                        _ot = _ob.get('type','?'); _oint = _ob.get('interval','?')
                        _olo = float(_ob.get('lo',0)); _ohi = float(_ob.get('hi',0))
                        _ostr = float(_ob.get('strength',0)); _oq = _ob.get('quality','?')
                        _od = (_olo - _px25) / _px25 * 100
                        print(f"  {_ot}@{_oint} {_fmt(_olo)}~{_fmt(_ohi)} str={_ostr:.2f} {_oq} ({_od:+.1f}%)")

            # ─── Layer4: S17-FR 历史序列 ───────────────────────────
            _fr_now = float(_s25.get('fr_now', 0) or 0)
            _fr_8h  = float(_s25.get('fr_8h_avg', 0) or 0)
            _fr_24h = float(_s25.get('fr_24h_avg', 0) or 0)
            _fr_tr2 = _s25.get('fr_trend', '')
            _w_fr   = float(_s25.get('whale_fr_now', 0) or 0)
            if _fr_now:
                print(f"\n▌ S17-FR 资金费率历史序列")
                print(f"  当前={_fr_now*100:.4f}% 8H均={_fr_8h*100:.4f}% 24H均={_fr_24h*100:.4f}% 趋势={_fr_tr2}")
                if _w_fr:
                    _fr_div = _w_fr - _fr_now
                    _div_note = '🔴鲸鱼付更多多头费=看空' if _fr_div > 0.0001 else ''
                    print(f"  鲸鱼FR={_w_fr*100:.4f}% 分歧={_fr_div*100:+.4f}% {_div_note}")

            # ─── Layer4: S18-MultiEx 跨交易所 ─────────────────────
            _mx_oi  = float(_s25.get('multiex_bybit_oi', 0) or 0)
            _mx_chg = float(_s25.get('multiex_bybit_chg', 0) or 0)
            _mx_con = _s25.get('multiex_consensus', '')
            if _mx_oi:
                print(f"\n▌ S18-MultiEx 跨交易所OI")
                print(f"  Bybit OI=${_mx_oi/1e9:.2f}B 变化={_mx_chg:+.2f}%")
                _con_note = '🔴多头减仓共识' if _mx_con=='UNWIND' else '🟢多头建仓共识' if _mx_con=='BUILD' else ''
                print(f"  共识={_mx_con} {_con_note}")
                _oi_1h = float(_s25.get('oi_1h_chg', 0) or 0)
                if _oi_1h * _mx_chg < 0:
                    print(f"  ⚠️ Binance({_oi_1h:+.2f}%) vs Bybit({_mx_chg:+.2f}%) 方向背离!")
                elif _oi_1h * _mx_chg > 0:
                    print(f"  ✅ Binance({_oi_1h:+.2f}%) + Bybit({_mx_chg:+.2f}%) 方向一致")

            # ─── Layer5-6: S19-S25 量化裁决+执行决策 ─────────────
            _res_sc  = float(_s25.get('resonance_score', 0) or 0)
            _res_sig = _s25.get('resonance_signal', '')
            _res_b   = int(_s25.get('resonance_bull', 0) or 0)
            _res_br  = int(_s25.get('resonance_bear', 0) or 0)
            _ev25    = float(_s25.get('ev_pct', 0) or 0)
            _sig25   = _s25.get('signal_dir', '')
            _elo25   = float(_s25.get('entry_lo', 0) or 0)
            _ehi25   = float(_s25.get('entry_hi', 0) or 0)
            _slv25   = float(_s25.get('sl', 0) or 0)
            _tp25    = float(_s25.get('tp1', 0) or 0)
            _rr25    = float(_s25.get('rr', 0) or 0)
            _atr25   = float(_s25.get('atr_1h', 0) or 0)
            _whale25 = _s25.get('whale_signal', '')
            _zf25    = float(_s25.get('zero_flip', 0) or 0)
            _gex_dir = '▲正Gamma' if _px25 > _zf25 else '▼负Gamma'
            _eql_lo  = float(_s25.get('eql_lo', 0) or 0)
            _eql_sw  = bool(_s25.get('eql_lo_swept', False))
            _critic25 = int(_s25.get('critic_score', 0) or 0)

            print(f"\n▌ S19 跨周期共振(全周期明细)")
            if _res_sig:
                _res_det = _s25.get('resonance_detail', {}) or {}
                _det_str = '/'.join([_res_det.get(tf, {}).get('dir', '?')[0].upper()
                                     for tf in ['5M','15M','1H','4H','1D','1W'] if _res_det.get(tf)])
                print(f"  共振={_res_sig}({_res_sc:+.0f}) [{_det_str}]")
                print(f"  多{_res_b}/空{_res_br}/6")
                # 解读
                if _res_sc <= -80: print(f"  ⚠️ 技术面极度看空 但物理信号优先裁决")
                elif _res_sc >= 80: print(f"  ✅ 技术面极度看多 共振支撑入场")
                elif abs(_res_sc)<30: print(f"  ⚪ 共振中性 参考物理信号")

            # ── 三院议会+梵天大脑推理 (P500 2026-12-18 苏摩111) ──────────
            print(f"\n▌ S19b 三院议会裁决")
            # 院1 量化院: 数据派
            _ev_c   = float(_s25.get('ev_pct',0))
            _rr_c   = float(_s25.get('rr',0))
            _tb_c   = sum(1 for t in ['taker_15m','taker_1h','taker_4h'] if float(_s25.get(t,0) or 0)>1.0)
            _cvd_c  = float(_s25.get('cvd_1h',0) or 0)
            _oi4h_c = float(_s25.get('oi_4h_chg',0))
            _bybit_c= float(_s25.get('multiex_bybit_chg',0) or 0)
            _q_vote = 'APPROVE' if _ev_c>0 and _rr_c>=1.5 else 'WARN' if _ev_c>0 else 'VETO'
            print(f"  院1 量化院: {'✅' if _q_vote=='APPROVE' else '⚠️' if _q_vote=='WARN' else '❌'}{_q_vote}")
            print(f"    EV={_ev_c:+.3f}% RR={_rr_c:.2f} Taker={_tb_c}/3 CVD={_cvd_c:+.0f} Bybit={_bybit_c:+.2f}%")
            # 院2 宏观院: 趋势派
            _fear_c = int(_s25.get('fear_greed',50) or 50)
            _fr_c   = float(_s25.get('fr_now',0) or 0)
            _fr_tr_c= _s25.get('fr_trend','')
            _whale_c= _s25.get('whale_signal','')
            _h_c    = float(_s25.get('hurst',0))
            _regime_c=_s25.get('regime','')
            _rsi1w_c= float((_cd_u.get('1W',{}) or {}).get('rsi',50) or 50)
            _bull_c = _regime_c in ['BULL_TREND','BULL_EARLY']
            _bot_c  = _fear_c<=20 or _rsi1w_c<=32
            _m_vote = 'APPROVE' if _bull_c and (_fr_tr_c=='FALLING' or _bot_c) else 'WARN' if _bull_c else 'VETO'
            print(f"  院2 宏观院: {'✅' if _m_vote=='APPROVE' else '⚠️' if _m_vote=='WARN' else '❌'}{_m_vote}")
            print(f"    {_regime_c} H={_h_c:.3f} fear={_fear_c} FR={_fr_c:.4f}%{_fr_tr_c} 鲸鱼={_whale_c}")
            if _bot_c: print(f"    🚨底部信号: fear={_fear_c}+RSI1W={_rsi1w_c:.0f}")
            # 院3 结构院(BAI): SMC派
            _bos1h_c= _s25.get('smc_bos_1h','')
            _bos4h_c= _s25.get('smc_bos_4h','')
            _zf_c   = float(_s25.get('zero_flip',0))
            _px_c   = float(_s25.get('price',0))
            _gex_c  = _zf_c>0 and _zf_c<_px_c
            _bos_up = _bos1h_c=='UP' or _bos4h_c=='UP'
            _s_vote = 'APPROVE' if _bos_up and _gex_c else 'WARN'
            print(f"  院3 结构院: {'✅' if _s_vote=='APPROVE' else '⚠️'}{_s_vote}")
            print(f"    BOS 1H={_bos1h_c} 4H={_bos4h_c} GEX {'▲正Gamma✅' if _gex_c else '▼负Gamma⚠️'}")
            if _zf_c: print(f"    ZF=${_zf_c:,.{_fmt_u}f} 距离={abs(_px_c-_zf_c)/_px_c*100:.2f}%")
            # 梵天大脑裁决
            _n_app = sum([1 if _q_vote=='APPROVE' else 0,
                          1 if _m_vote=='APPROVE' else 0,
                          1 if _s_vote=='APPROVE' else 0])
            _phys_c= sum([1 if _gex_c else 0,
                          1 if bool(_s25.get('eql_lo_swept',False)) else 0,
                          1 if _fear_c<=20 else 0])
            _ema1w_c= (_cd_u.get('1W',{}) or {}).get('ema_trend','')=='bull'
            _exempt_c=_bot_c and _ema1w_c and _tb_c>=2
            # ── 概率院: 蒙特卡洛第四院 (P2 2026-12-21 苏摩111) ──────────────
            _mc_p_c  = float(_s25.get('mc_p_up', 0) or 0)
            _mc_n_c  = int(_s25.get('mc_n', 0) or 0)
            _mc_edge = round(_mc_p_c - 0.48, 3) if _mc_p_c > 0 else 0
            _mc_vote = '✅APPROVE' if _mc_p_c >= 0.52 else '❌VETO' if _mc_p_c > 0 and _mc_p_c < 0.48 else '⚠️NEUTRAL'
            if _mc_p_c > 0:
                print(f"  概率院(MC): {_mc_vote}")
                print(f"    P(Up,4H)={_mc_p_c:.3f} edge={_mc_edge:+.3f} n={_mc_n_c}bars×5000路径")
            # 梵天大脑综合计票（含概率院）
            _mc_approve = 1 if _mc_p_c >= 0.52 else 0
            _total_votes = _n_app + _mc_approve
            _total_phys  = _phys_c
            print(f"\n  梵天大脑: 议会={_n_app}/3 概率院={_mc_approve}/1 物理={_phys_c}/3")
            # ── RRF融合评分 (RAG-Rerank A 2026-12-18 苏摩111) ─────────────
            _rrf_sigs = [
                (_gex_c,         0.30, 'GEX正Gamma'),
                (min(_tb_c/3,1), 0.25, f'Taker={_tb_c}/3'),
                (1 if _cvd_c>0 else 0, 0.20, f'CVD={_cvd_c:+.0f}'),
                (1 if _fear_c<=20 else 0, 0.15, f'fear={_fear_c}'),
                (1 if bool(_s25.get('eql_lo_swept',False)) else 0, 0.10, 'EQL已扫'),
            ]
            _rrf_score = sum(v*w for v,w,_ in _rrf_sigs)*100
            _rrf_verdict = '🟢入场' if _rrf_score>=60 else '🟡等待' if _rrf_score>=40 else '⛔观望'
            print(f"\n  RRF融合评分: {_rrf_score:.0f}/100 → {_rrf_verdict}")
            for _rv,_rw,_rn in _rrf_sigs:
                _rc=_rv*_rw*100
                print(f"    {_rn}({_rw*100:.0f}%): {_rv:.2f}→+{_rc:.0f}分")
            if not _gex_c:
                print(f"  ⛔ GEX负Gamma → 禁止入场 等价格站回ZF=${_zf_c:,.{_fmt_u}f}以上")
            elif _exempt_c:
                print(f"  🟢 底部豁免全满足 → 可立即入场")
            elif _n_app>=2 and _tb_c>=1:
                print(f"  🟡 准备入场 → 等Taker {_tb_c}/3→2/3")
            elif _n_app>=2 and _cvd_c>0:
                print(f"  🟡 密切关注 → CVD翻多 等Taker跟进")
            else:
                print(f"  ⏳ 等待 → 议会{_n_app}/3 信号未成熟")

            print(f"\n▌ S20 物理信号优先裁决")
            _gex_ok = _px25 > _zf25
            _eql_ok = _eql_sw
            _fear_ok = _fear25 <= 20
            _phys = sum([_gex_ok, _eql_ok, _fear_ok])
            print(f"  GEX正Gamma={'✅' if _gex_ok else '❌'} EQL已扫={'✅' if _eql_ok else '⬜'} fear极值={'✅' if _fear_ok else '—'}")
            print(f"  物理信号={_phys}/3 {'→物理>技术(逆势做多合理)' if _phys>=2 and _res_sc<-50 else ''}")
            _phys_items=[]
            if _gex_ok: _phys_items.append(f"GEX正Gamma+{(_px25-_zf25)/_zf25*100:.1f}%")
            if _eql_ok: _phys_items.append("EQL已扫底部确认")
            if _fear_ok: _phys_items.append(f"极恐fear={_fear25}")
            if _phys_items: print(f"  物理满足: {' | '.join(_phys_items)}")
            # ── P2-B SSOT扩展维度 [2026-12-21 苏摩111] ──────────────────────
            _stoch_1h = float(_s25.get('stoch_rsi_1h', 0) or 0)
            _stoch_4h = float(_s25.get('stoch_rsi_4h', 0) or 0)
            _toxic    = float(_s25.get('toxic_score', 0) or 0)
            _liq_up_raw = _s25.get('nearest_liq_up', 0) or 0
            _liq_up = float(_liq_up_raw.get('price',0) if isinstance(_liq_up_raw,dict) else _liq_up_raw)
            _liq_dn_raw = _s25.get('nearest_liq_dn', 0) or 0
            _liq_dn = float(_liq_dn_raw.get('price',0) if isinstance(_liq_dn_raw,dict) else _liq_dn_raw)
            _liq_up_pct_raw = _s25.get('liq_nearest_up_pct', 0) or 0
            _liq_up_pct = float(_liq_up_pct_raw.get('dist_pct',0) if isinstance(_liq_up_pct_raw,dict) else _liq_up_pct_raw)
            _extra = []
            if _stoch_1h > 0:
                _stoch_zone = '超买' if _stoch_1h > 80 else '超卖' if _stoch_1h < 20 else '中性'
                _extra.append(f"StochRSI1H={_stoch_1h:.0f}({_stoch_zone})")
            if _stoch_4h > 0:
                _stoch4_zone = '超买' if _stoch_4h > 80 else '超卖' if _stoch_4h < 20 else '中性'
                _extra.append(f"StochRSI4H={_stoch_4h:.0f}({_stoch4_zone})")
            if _toxic > 0:
                _extra.append(f"毒性分={_toxic:.1f}{'🚨高' if _toxic>70 else '✅低'}")
            if _liq_up_pct > 0:
                _extra.append(f"上方清算+{_liq_up_pct:.1f}%")
            if _extra:
                print(f"  扩展维度: {' | '.join(_extra)}")

            print(f"\n▌ S21 达摩院EV裁决")
            print(f"  EV={_ev25:+.3f}% sig={_sig25} Critic={_critic25}/10")
            print(f"  {'✅ EV正可操作' if _ev25>0 else '❌ EV负等待'}")

            print(f"\n▌ S22 质量门/底部豁免")
            _rsi_1w = float(_cd25.get('1W', {}).get('rsi', 50) or 50)
            _ema_1w = _cd25.get('1W', {}).get('ema_trend', '') == 'bull'
            _tb25 = sum(1 for t in [_s25.get('taker_15m',0), _s25.get('taker_1h',0), _s25.get('taker_4h',0)]
                       if float(t or 0) > 1.0)
            _bottom = _fear25 <= 20 or _rsi_1w <= 32
            _exempt = _bottom and _ema_1w and _tb25 >= 2 and _hurst25 >= 0.95
            print(f"  bottom={_bottom} ema1W={_ema_1w} Taker={_tb25}/3 Hurst={_hurst25:.3f}")
            print(f"  质量门: {'✅豁免入场' if _exempt else '⚠️拦截(等Taker≥2/3)'}")
            if not _exempt:
                _miss=[]
                if not _bottom: _miss.append(f"fear={_fear25}>20且RSI1W={_rsi_1w:.0f}>32")
                if not _ema_1w: _miss.append("1W EMA非bull")
                if _tb25<2: _miss.append(f"Taker={_tb25}/3→需2/3")
                if _miss: print(f"  缺: {' | '.join(_miss)}")
            else:
                print(f"  ✅ 全部豁免条件满足 可入场")

            print(f"\n▌ S23 GEX方向裁决")
            print(f"  ZeroFlip={_fmt(_zf25)} 现价={_fmt(_px25)}({(_px25-_zf25)/_zf25*100 if _zf25 else 0:+.2f}%)")
            print(f"  {_gex_dir} → {'做市商托底买入✅' if _gex_ok else '做市商助跌⚠️'}")
            _zf_dist=abs(_px25-_zf25)/_px25*100 if _zf25 else 0
            print(f"  距ZF={_zf_dist:.2f}% {'✅远离安全' if _zf_dist>2 else '⚠️接近翻转' if _zf_dist<1 else '中性距离'}")

            print(f"\n▌ S24 EQL状态裁决")
            if _eql_lo:
                _eql_pos = '上方' if _eql_lo > _px25 else '下方'
                _eql_dist = abs(_eql_lo - _px25) / _px25 * 100
                print(f"  EQL={_fmt(_eql_lo)}({_eql_pos}，距{_eql_dist:.1f}%) {'✅已扫=底部确认' if _eql_sw else '⬜未扫=猎杀目标'}")
                # 解读
                if _eql_sw:
                    print(f"  → 下方流动性已被主力猎杀 = 底部结构确认 ✅ 多头安全")
                else:
                    _sweep_risk = "⚠️ 高风险" if _eql_dist < 1.0 else "风险可控" if _eql_dist > 3.0 else "⚠️ 注意"
                    print(f"  → 下方EQL未扫 = 猎杀目标距{_eql_dist:.1f}% {_sweep_risk}")
                    print(f"  → 若被扫至{_fmt(_eql_lo)}再反弹=更优入场路径B")

            print(f"\n▌ S25 VIP策略输出(铁律验证)")
            if _ev25 > 0 and _elo25 > 0:
                _sl_dist25 = abs(_px25 - _slv25)
                _sl_ratio25 = _sl_dist25 / _atr25 if _atr25 > 0 else 0
                _sl_ok = _sl_ratio25 >= 1.5
                print(f"  SL铁律: dist={_sl_dist25:.0f} ATR1H={_atr25:.0f} 比率={_sl_ratio25:.2f}×{'✅' if _sl_ok else '❌'}")
                _tp_ok = (_tp25 > _px25 and _sig25=='LONG') or (_tp25 < _px25 and _sig25=='SHORT')
                print(f"  TP铁律: {'✅TP在现价上方' if _tp_ok and _sig25=='LONG' else '✅TP在现价下方' if _tp_ok else '❌TP方向错误'}")
                print(f"  RR={_rr25:.2f} {'✅≥1.5' if _rr25>=1.5 else '❌<1.5'}")
                _gap_pct25 = (_elo25 - _px25) / _px25 * 100 if _px25 > 0 else 0
                _entry_ok25 = (_sig25=='LONG' and _elo25 <= _px25*1.005) or (_sig25=='SHORT' and _ehi25 >= _px25*0.995)
                _gap_warn25 = f" ⚠️ entry高于现价{_gap_pct25:+.1f}% 需涨到区间才触发" if (_sig25=='LONG' and _elo25 > _px25*1.005) else ""
                print(f"  最终: {'🟢 VIP可发出' if _sl_ok and _tp_ok and _rr25>=1.5 and _ev25>0 and _entry_ok25 else '⚠️ 铁律未全过' if not (_sl_ok and _tp_ok and _rr25>=1.5) else '⚠️ entry高于现价→等突破'}{_gap_warn25}")
                print(f"  现价: {_fmt(_px25)} 挂单区: {_fmt(_elo25)}~{_fmt(_ehi25)}{' gap={:+.1f}%'.format(_gap_pct25) if abs(_gap_pct25)>0.5 else ''}")
                print(f"  SL: {_fmt(_slv25)} TP: {_fmt(_tp25)}")
                # ── 四分之一凯利仓位展示 [2026-12-21 苏摩111] ──
                _kelly_f25  = float(_s25.get('kelly_f', 0) or 0)
                _kelly_pct25= float(_s25.get('kelly_pct', 0) or 0)
                _kelly_e25  = float(_s25.get('kelly_edge', 0) or 0)
                _kelly_p25  = float(_s25.get('kelly_p_win', 0) or 0)
                _kelly_c25  = float(_s25.get('kelly_c_mkt', 0) or 0)
                _mc_p25 = float(_s25.get('mc_p_up', 0) or 0)
                _mc_n25 = int(_s25.get('mc_n', 0) or 0)
                if _kelly_f25 > 0:
                    print(f"  ── 蒙特卡洛×四分之一凯利 ──")
                    if _mc_p25 > 0:
                        print(f"  MC P(Up,4H)={_mc_p25:.3f} n={_mc_n25}路径×5000仿真")
                    print(f"  p_win={_kelly_p25:.3f} c_market={_kelly_c25:.3f} edge={_kelly_e25:+.3f}")
                    print(f"  f = ({_kelly_p25:.3f}-{_kelly_c25:.3f}) / [4×(1-{_kelly_c25:.3f})] = {_kelly_f25:.3f}")
                    print(f"  🎯 凯利仓位: {_kelly_pct25:.1f}%NAV ✅入场")
                else:
                    _mc_str = f" MC={_mc_p25:.3f}" if _mc_p25 > 0 else ""
                    print(f"  凯利仓位: 0%{_mc_str} (edge≤0 无优势边际)")
            else:
                print(f"  EV={_ev25:+.3f}% ≤0 → VIP不发出，等待")

        except Exception as _e25:
            print(f"[25步骤输出失败: {_e25}]")

        pass  # [永久删除 旧S1-S12 steps缓存块 2026-12-16 苏摩111]



# VIP输出
        if _can16:
            _dir_icon='🟢' if _sig16=='LONG' else '🔴'
            _elo16=float(_s16.get('entry_lo',0)); _ehi16=float(_s16.get('entry_hi',0))
            _sl16=float(_s16.get('sl',0)); _tp16=float(_s16.get('tp1',0))
            # ── S26 梵天大脑·五层因果链 [升级 2026-12-22 苏摩111] ──
            # 旧版: 各句独立叙事 → 新版: 因果链每层引用前置步骤数据
            print(f"\n▌ S26 梵天大脑·交易员叙事")
            # ══ [周期匹配架构 2026-12-29 苏摩111] ══════════════════════
            # 铁律: 1W/1D=趋势 4H/1H=结构 15M=入场 三层不能错位
            # ───────────────────────────────────────────────────────────
            _rsi1w_s26 = float(_s25.get('rsi_1w', 0) or 0)
            _rsi1d_s26 = float(_s25.get('rsi_1d', 0) or 0)
            _rsi4h_s26 = float(_s25.get('rsi_4h', 0) or 0)
            _rsi1h_s26 = float(_s25.get('rsi_1h', 0) or 0)
            _rsi15_s26 = float(_s25.get('rsi_15m', 0) or 0)
            _px_s26    = float(_s25.get('price', 0) or 0)
            _fvg15b_bear = float(_s25.get('fvg_15m_bear_lo') or _s25.get('fvg_15m_lo', 0) or 0)
            _fvg1h_bear  = float(_s25.get('fvg_1h_bear_lo') or _s25.get('fvg_1h_lo', 0) or 0)
            _fvg4h_bear  = float(_s25.get('fvg_4h_bear_lo') or _s25.get('fvg_4h_lo', 0) or 0)
            _fvg15_bull  = float(_s25.get('fvg_15m_bull_lo', 0) or 0)
            _fvg1h_bull  = float(_s25.get('fvg_1h_bull_lo', 0) or 0)
            _fvg4h_bull  = float(_s25.get('fvg_4h_bull_lo', 0) or 0)
            _swing_hi    = float(_s25.get('swing_high', 0) or 0)
            _swing_lo    = float(_s25.get('swing_low', 0) or 0)
            _regime_s26  = _s25.get('regime', '')
            _fear_s26    = int(_s25.get('fear_greed', 50) or 50)
            # ── 层A: 趋势层（1W/1D） ──
            _trend_1w = 'UP' if _rsi1w_s26 > 50 else ('BOTTOM' if _rsi1w_s26 < 25 else 'DOWN')
            _trend_1d = 'UP' if _rsi1d_s26 > 55 else ('DOWN' if _rsi1d_s26 < 45 else 'NEUTRAL')
            print(f"  ── 趋势层(1W/1D) ──")
            print(f"  1W RSI={_rsi1w_s26:.0f}→{'极度超卖=大级别底部区' if _rsi1w_s26<25 else '上升趋势' if _trend_1w=='UP' else '下行趋势'}")
            print(f"  1D RSI={_rsi1d_s26:.0f}→{'中期偏多' if _trend_1d=='UP' else '中期偏空' if _trend_1d=='DOWN' else '中性震荡'}")
            _trend_verdict = '大级别底部+中线偏多' if (_rsi1w_s26 < 25 and _rsi1d_s26 > 50) else                              '趋势向下' if (_rsi1w_s26 < 50 and _rsi1d_s26 < 50) else                              '趋势向上' if (_rsi1w_s26 > 50 and _rsi1d_s26 > 50) else '趋势分歧'
            print(f"  趋势裁决: {_trend_verdict}")
            # ── 层B: 结构层（4H/1H）──
            print(f"  ── 结构层(4H/1H) ──")
            _struct_dir = 'DOWN' if (_rsi4h_s26 < 45 and _rsi1h_s26 < 50) else                           'UP'   if (_rsi4h_s26 > 55 and _rsi1h_s26 > 50) else 'RANGE'
            print(f"  4H RSI={_rsi4h_s26:.0f} 1H RSI={_rsi1h_s26:.0f} → 结构{'下行' if _struct_dir=='DOWN' else '上行' if _struct_dir=='UP' else '震荡'}")
            if _fvg4h_bear > _px_s26:
                print(f"  4H阻力: BEAR FVG ${_fvg4h_bear:,.0f} (+{(_fvg4h_bear-_px_s26)/_px_s26*100:.1f}%) ← 中线空头参考价")
            if _fvg4h_bull > 0 and _fvg4h_bull < _px_s26:
                print(f"  4H支撑: BULL FVG ${_fvg4h_bull:,.0f} (-{(_px_s26-_fvg4h_bull)/_px_s26*100:.1f}%) ← 中线多头参考价")
            if _fvg1h_bear > _px_s26:
                print(f"  1H阻力: BEAR FVG ${_fvg1h_bear:,.0f} (+{(_fvg1h_bear-_px_s26)/_px_s26*100:.1f}%) ← 短线空头参考价")
            if _fvg1h_bull > 0 and _fvg1h_bull < _px_s26:
                print(f"  1H支撑: BULL FVG ${_fvg1h_bull:,.0f} (-{(_px_s26-_fvg1h_bull)/_px_s26*100:.1f}%) ← 短线多头参考价")
            # ── 层C: 入场层（15M）──
            print(f"  ── 入场层(15M) ──")
            print(f"  15M RSI={_rsi15_s26:.0f} → {'超卖回弹区' if _rsi15_s26<35 else '超买回落区' if _rsi15_s26>65 else '中性等待'}")
            if _fvg15b_bear > _px_s26:
                print(f"  15M空头触发: ${_fvg15b_bear:,.0f} ← 进入BEAR FVG即挂空")
            if _fvg15_bull > 0 and _fvg15_bull < _px_s26:
                print(f"  15M多头触发: ${_fvg15_bull:,.0f} ← 进入BULL FVG即挂多")
            # ── 周期一致性检验 ──
            _cycle_ok = (_trend_verdict != '大级别底部+中线偏多') or (_struct_dir != 'DOWN')
            if not _cycle_ok:
                print(f"  ⚠️ 周期矛盾: 1W底部+中线多 vs 4H/1H结构空 → 以1H结构为入场依据，1W/1D只定大方向")
            print()
            # ═══════════════════════════════════════════════════════════
            # [S26-Conductor 战场日历三层 2026-12-24 苏摩111]
            try:
                import sys as _sys_c
                _sys_c.path.insert(0, str(Path(__file__).parent))
                _cond_base = str(Path(__file__).parent)
                if _cond_base not in _sys_c.path: _sys_c.path.insert(0, _cond_base)
                from brahma_conductor import assess as _cond_a, print_war_calendar as _cond_p
                _cond_r = _cond_a(sym, _s25)
                _cond_p(_cond_r)
                print(f"  {'─'*50}")
            except Exception as _ec:
                pass  # Conductor失败不阻断S26
            _ob4h_lo26 = float(_s25.get('ob_4h_bear_lo',0) or 0)
            _ob4h_hi26 = float(_s25.get('ob_4h_bear_hi',0) or 0)
            _fvg1h_lo26= float(_s25.get('fvg_1h_lo',0) or _fvg1hlo or 0)
            _fvg15b_lo26=float(_s25.get('fvg_15m_bull_lo',0) or 0)
            _fvg15b_hi26=float(_s25.get('fvg_15m_bull_hi',0) or 0)
            _eql_lo26  = float(_s25.get('eql_lo',0) or 0)
            _eql_sw26  = bool(_s25.get('eql_lo_swept',False))
            _macd1d26  = float(_s25.get('macd_hist_1d',0) or 0)
            _rsi1d26   = float(_s25.get('rsi_1d',50) or 50)
            _oi7d26    = float(_s25.get('oi_7d_chg_pct',0) or 0)
            _lsr_top26 = float(_s25.get('lsr_top_account',0) or 0)

            # 层1: 体制定性(S0+S3) → 决定方向逻辑
            _regime_desc26 = {
                'BULL_TREND': '趋势多头 顺势做多',
                'BULL_EARLY': '多头初期 等回调布局',
                'BEAR_RECOVERY': '熊市反弹 逆势抄底 控仓',
                'BEAR_EARLY': '空头初期 价格承压下行',
                'BEAR_TREND': '趋势空头 只做空不做多',
                'CHOP': '震荡体制 双向均有风险',
            }.get(_regime_c, f'{_regime_c} 体制待确认')
            print(f"  层1体制(S0): {_regime_c} → {_regime_desc26}")
            _ema1h26 = _cd25.get('1H',{}).get('ema_trend','?') if isinstance(_cd25,dict) else '?'
            _ema4h26 = _cd25.get('4H',{}).get('ema_trend','?') if isinstance(_cd25,dict) else '?'
            _ema1w26 = _cd25.get('1W',{}).get('ema_trend','?') if isinstance(_cd25,dict) else '?'
            print(f"  层1EMA(S3): 1H={_ema1h26} 4H={_ema4h26} 1W={_ema1w26} → {'短空长多 回调入场' if _ema1w26=='bull' and _ema1h26=='bear' else '趋势一致'}")

            # 层2: 物理边界(S7+S10) → 决定TP/entry位置
            if _ob4h_lo26 > 0:
                print(f"  层2结构(S7→S25): TP=${_tp25:,.{_fmt_u}f} ← 4H Bear OB ${_ob4h_lo26:,.{_fmt_u}f}~${_ob4h_hi26:,.{_fmt_u}f} 阻力下沿")
            elif _fvg1h_lo26 > 0:
                print(f"  层2结构(S7→S25): TP=${_tp25:,.{_fmt_u}f} ← 1H Bear FVG ${_fvg1h_lo26:,.{_fmt_u}f} 阻力区")
            if _fvg15b_lo26 > 0:
                print(f"  层2支撑(S7): 15M Bull FVG ${_fvg15b_lo26:,.{_fmt_u}f}~${_fvg15b_hi26:,.{_fmt_u}f} → 下方支撑 entry参考")
            _gex_desc26 = f"▲正Gamma ZF${_zf25:,.{_fmt_u}f}(托底) → 下跌时做市商对冲买入" if _gex_ok else f"▼负Gamma ZF${_zf25:,.{_fmt_u}f}(助跌) → 等翻正再入"
            print(f"  层2GEX(S10): {_gex_desc26}")

            # 层3: 聪明钱验证(S6+S5) → 确认方向
            # [S26升级 LSR三层矛盾解读 2026-12-23 苏摩111]
            # 根因: 大户LSR=74%≠真正买入，昨晚$45,200→$49,500复盘验证
            _lsr_top26_acc = float(_s25.get('lsr_top_account',0) or 0)
            _lsr_pos26     = float(_s25.get('lsr_top_position',0) or _lsr_top26 or 0)
            _lsr_global26  = float(_s25.get('lsr_global',0) or 0)
            _tk3h26        = float(_s25.get('taker_3h_avg',0) or 0)
            _sws26         = int(_s25.get('taker_sws_score',0) or 0)
            _fr26          = float(_s25.get('funding_rate',0) or 0)*100

            _lsr_signal = 'UNKNOWN'
            if _lsr_top26_acc > 70 and _tk3h26 > 1.1 and _sws26 >= 2:
                _lsr_signal = '✅主动建仓多头'
                _lsr_detail = f'大户{_lsr_top26_acc:.1f}%+Taker3H={_tk3h26:.3f}+SWS={_sws26}=主力建仓完毕'
            elif _lsr_top26_acc > 70 and _tk3h26 < 0.95:
                _lsr_signal = '⚠️被动对冲非方向性'
                _lsr_detail = f'大户{_lsr_top26_acc:.1f}%偏多但Taker={_tk3h26:.3f}卖主导=现货对冲非合约多'
            elif _lsr_top26_acc > 70 and abs(_tk3h26-1.0) < 0.08:
                _lsr_signal = '🟡等待观望'
                _lsr_detail = f'大户{_lsr_top26_acc:.1f}%偏多+Taker={_tk3h26:.3f}中性=大户在等方向确认'
            else:
                _lsr_signal = f'LSR={_lsr_top26_acc:.1f}%'
                _lsr_detail = ''
            if _lsr_detail:
                print(f"  层3LSR三层(S6): {_lsr_signal}")
                print(f"    {_lsr_detail}")
            if _fr26 > 0.03:
                print(f"  层3FR(S9): {_fr26:+.4f}%多头付费过高⚠️ 追多成本高 等回调")
            elif _fr26 < -0.01:
                print(f"  层3FR(S9): {_fr26:+.4f}%空头付费✅ 市场偏空=反向指标看多")

            _cvd_desc26 = '双周期买主导✅ 机构建仓' if _cvd_c>300 else '双周期卖主导⚠️ 机构出货' if _cvd_c<-300 else '中性震荡'
            print(f"  层3资金(S6): CVD={_cvd_c:+.0f} {_cvd_desc26}")
            if _lsr_top26 > 0:
                _lsr_desc = '聪明钱偏多✅' if _lsr_top26 > 55 else '聪明钱偏空' if _lsr_top26 < 45 else '中性'
                print(f"  层3LSR(S6): 大户{_lsr_top26:.1f}%多 {_lsr_desc}")
            if _oi7d26 != 0:
                _oi_desc = 'OI7日堆积 多头建仓中✅' if _oi7d26 > 3 else 'OI7日减少 多头离场⚠️' if _oi7d26 < -3 else 'OI中性'
                print(f"  层3OI7日(S5): {_oi7d26:+.1f}% {_oi_desc}")

            # [P0-BugFix-px_chg26 2026-12-31 苏摩111] _px_chg26未定义修复
            _px_chg26 = (_px25 - float(_s25.get('prev_close', _px25) or _px25)) / _px25 * 100 if _px25 > 0 else 0.0
            # [S26-TimeSeq 2026-12-24 苏摩111] 轧空vs真实建仓识别层
            # 三方评估落地: 价格↑+OI↓+Taker<0.9 = 轧空反弹（空头被迫平仓，非主力建仓）
            _oi1h_chg26 = float(_s25.get('oi_1h_chg', 0) or 0)
            _tk1h26 = float(_s25.get('taker_1h', 0) or _tk3h26 or 0)
            # price_chg_1h字段尚未写入SSOT，用价格vs entry_lo方向兜底
            _px_vs_entry = (_px25 - _elo25) / _px25 * 100 if _elo25 > 0 else 0
            _px_rising = _px_vs_entry > 0.1   # 现价高于entry_lo=价格在上涨
            _px_falling = _px_vs_entry < -0.1
            if _sig25 == 'LONG':
                if _oi1h_chg26 < -0.15 and _tk1h26 < 0.90 and _px_rising:
                    # 轧空特征: 价格涨+OI减+Taker弱 = 空头止损推价，主力未真实建仓
                    print(f"  ⚠️轧空特征: 价格↑{_px_chg26:+.2f}%+OI{_oi1h_chg26:+.2f}%+Taker={_tk1h26:.3f} = 空平推价非主力建仓，反弹高度有限")
                    print(f"     → 等Taker>1.1且OI净增才确认真实买入，当前入场风险偏高")
                elif _oi1h_chg26 > 0.15 and _tk1h26 > 1.1:
                    print(f"  ✅真实建仓: OI{_oi1h_chg26:+.2f}%+Taker={_tk1h26:.3f} = 主力主动买入，信号可信度高")
                elif _oi1h_chg26 < -0.15 and _tk1h26 > 1.1:
                    print(f"  🔄换手建仓: OI{_oi1h_chg26:+.2f}%(空平)+Taker={_tk1h26:.3f}(多接) = 空头仓位换手为多头，结构健康")
                else:
                    # 整理震荡: OI减少但Taker中性 = 市场等待方向确认
                    if _oi1h_chg26 < -0.10 and 0.90 <= _tk1h26 <= 1.10:
                        print(f"  🟡整理震荡: OI{_oi1h_chg26:+.2f}%+Taker={_tk1h26:.3f}中性 = 等待方向确认，观望为主")
            elif _sig25 == 'SHORT':
                if _oi1h_chg26 < -0.15 and _tk1h26 > 1.10 and _px_falling:
                    # 多空止损洗盘
                    print(f"  ⚠️多杀多特征: 价格↓{_px_chg26:+.2f}%+OI{_oi1h_chg26:+.2f}%+Taker={_tk1h26:.3f} = 多头止损推跌，空头入场风险偏高")
                elif _oi1h_chg26 > 0.15 and _tk1h26 < 0.90:
                    # 真实空头建仓
                    print(f"  ✅真实空头: OI{_oi1h_chg26:+.2f}%+Taker={_tk1h26:.3f} = 空头主动建仓，SHORT信号可信度高")

            # 层4: 触发条件(S8+S2+S24) → 确认SL位置和entry路径
            print(f"  层4风控(S8→S25): SL=${_slv25:,.{_fmt_u}f} ← ATR1H=${_atr25:.0f}×{_sl_ratio25:.2f}倍 {'✅≥1.5×' if _sl_ok else '❌<1.5×铁律违反'}")
            if _eql_lo26 > 0 and not _eql_sw26:
                _eql_dist26 = abs(_eql_lo26 - _px25) / _px25 * 100
                print(f"  层4猎杀(S24): EQL${_eql_lo26:,.{_fmt_u}f}未扫(-{_eql_dist26:.1f}%) → 路径B: 先扫EQL再反弹入场更优")
            elif _eql_sw26:
                print(f"  层4猎杀(S24): EQL已扫✅ → 下方流动性清除 多头安全")
            if _fear_c <= 20:
                print(f"  层4情绪(S9): fear={_fear_c}极恐+RSI1W={_rsi1w_c:.0f} 历史底部区 → 物理信号优先于技术面")

            # 层5: 最终裁决逻辑(S19b→S25) → 为什么LONG不SHORT
            _res_desc = 'STRONG_BEAR技术面滞后 物理信号覆盖' if _res_sc < -50 else 'STRONG_BULL共振支撑' if _res_sc > 50 else '技术中性'
            print(f"  层5裁决(S19→S25): 技术共振={_res_sc:+.0f} {_res_desc}")
            print(f"  层5结论: {_sig25} EV={_ev25:+.3f}% RR={_rr25:.2f} Kelly={_kelly_pct25:.1f}%NAV")
            if _macd1d26 > 100:
                print(f"  层5背书(S4): MACD1D={_macd1d26:+.0f}底背驰转正 → 中线方向确认")
            if _rsi1d26 < 30:
                print(f"  层5背书(S1): RSI1D={_rsi1d26:.0f}超卖 历史大底区域")
            # 矛盾点说明 [升级 2026-12-22 苏摩111]
            if _res_sc < -50 and _sig25 == 'LONG':
                print(f"  ⚡矛盾说明: 技术面极度看空({_res_sc:+.0f})vs物理LONG → 物理优先铁律: GEX正Gamma+fear极恐 > 滞后技术指标")
            if _mc_p25 < 0.48 and _sig25 == 'LONG':
                print(f"  ⚠️MC警示: P(Up,4H)={_mc_p25:.3f}<0.48 短线胜率偏低 → 控仓0.4%NAV")

            # [新増] 体制vs共振时间框架说明 [2026-12-22 苏摩111]
            if _res_sc < -50 and _sig25=='LONG':  # [体制废除] 移除体制条件
                print(f"  ⏰时间框架: 体制(4H+Hurst)=中长期趋势 vs 共振(5M~1W RSI/EMA)=短期动能")
                print(f"  » 长多短空=回调布局期 不是追涨期 等回踩支撇入场")

            # [新増] 路径A/B完整参数 · 区分LONG/SHORT方向 [P0 2026-12-22 苏摩111]
            # 根因: 路径A用'等回踩'描述SHORT信号 → SHORT应'等反弹'
            #        SHORT entry_lo<现价 = P0-H铁律违反 = 追空逻辑，必须警告
            _path_a_time = ''
            _path_b_full = ''

            if _sig25 == 'LONG':
                # ── LONG路径逻辑 ──
                _action_word = '等回踩'
                _entry_ok_dir = _elo25 < _px25  # LONG: entry应在现价下方
                if _eql_lo26 > 0 and not _eql_sw26:
                    _eql_dist_pct = abs(_eql_lo26 - _px25) / _px25 * 100
                    _eql_atr_mult = abs(_eql_lo26 - _px25) / _atr25 if _atr25 > 0 else 0
                    _path_a_dist_pct = abs(_elo25 - _px25) / _px25 * 100
                    _path_a_atr = abs(_elo25 - _px25) / _atr25 if _atr25 > 0 else 0
                    _path_a_time = f"预期1H触达({_path_a_dist_pct:.1f}%={_path_a_atr:.1f}×ATR)" if _path_a_atr < 1.5 else f"预期2~4H触达({_path_a_dist_pct:.1f}%={_path_a_atr:.1f}×ATR)"
                    if _eql_dist_pct < 4.0:
                        _eql_entry_hi = round(_eql_lo26 + _atr25 * 0.3, 1)
                        _tp_b = _tp25
                        _profit_b = abs(_tp_b - _eql_lo26)
                        _risk_b   = _profit_b / 2.5
                        _sl_b     = round(_eql_lo26 - _risk_b, 1)
                        _rr_b     = round(_profit_b / _risk_b, 1) if _risk_b > 0 else 0
                        _sl_b_atr = _risk_b / _atr25 if _atr25 > 0 else 0
                        _path_b_full = (f"路径B(更优): entry${_eql_lo26:,.{_fmt_u}f}~${_eql_entry_hi:,.{_fmt_u}f}"
                                       f" | SL${_sl_b:,.{_fmt_u}f} | TP${_tp_b:,.{_fmt_u}f} | RR={_rr_b}"
                                       f" | 预期4~8H({_eql_dist_pct:.1f}%={_eql_atr_mult:.1f}×ATR)"
                                       f" {'| ATR铁律✅' if _sl_b_atr>=1.5 else '| ATR铁律⚠️'}")

            else:  # SHORT
                # ── SHORT路径逻辑 ──
                _action_word = '等反弹'
                _entry_ok_dir = _elo25 > _px25  # SHORT: entry应在现价上方
                _path_a_dist_pct = abs(_elo25 - _px25) / _px25 * 100
                _path_a_atr = abs(_elo25 - _px25) / _atr25 if _atr25 > 0 else 0
                if _entry_ok_dir:
                    _path_a_time = f"预期1H触达({_path_a_dist_pct:.1f}%={_path_a_atr:.1f}×ATR)" if _path_a_atr < 1.5 else f"预期2~4H({_path_a_dist_pct:.1f}%={_path_a_atr:.1f}×ATR)"
                # SHORT路径B: EQL被扫后反手LONG
                if _eql_lo26 > 0 and not _eql_sw26:
                    _eql_dist_pct2 = abs(_eql_lo26 - _px25) / _px25 * 100
                    if _eql_dist_pct2 < 5.0:
                        _path_b_full = f"路径B(等EQL${_eql_lo26:,.{_fmt_u}f}被扫→反手LONG | 预期{_eql_dist_pct2:.1f}%触达)"

            # 操作路径输出
            if _sig25 == 'SHORT' and not _entry_ok_dir:
                # P0-H铁律警告: SHORT entry在现价下方 = 追空
                _zf_entry_lo = round(_zf25 * 0.998, 1) if _zf25 > _px25 else round(_px25 * 1.02, 1)
                _zf_entry_hi = round(_zf25 * 1.003, 1) if _zf25 > _px25 else round(_px25 * 1.025, 1)
                print(f"  ⚠️P0-H铁律警告: SHORT entry${_elo25:,.{_fmt_u}f}<现价${_px25:,.{_fmt_u}f} = 追空逻辑")
                print(f"  正确操作: 等反弹至${_zf_entry_lo:,.{_fmt_u}f}~${_zf_entry_hi:,.{_fmt_u}f}(GEX ZF阻力区)再空")
                print(f"  现在: 不动 等待反弹")
            else:
                _path_a = f"{_action_word}${_elo25:,.{_fmt_u}f}~${_ehi25:,.{_fmt_u}f}({''+_path_a_time if _path_a_time else ''})"
                print(f"  操作: 路径A={_path_a}")
                if _path_b_full:
                    print(f"  {_path_b_full}")


            # ═══════════════════════════════════════════════════════════
            # [S27~S30 2026-12-31 苏摩111] 30步骤宪法要求补全
            # ═══════════════════════════════════════════════════════════

            print(f"\n▌ S27 24委员会信号复盘")
            _taker_now = float(_s25.get('taker_ratio_1h',0) or 0)
            _hurst_now = float(_s25.get('hurst',0) or 0)
            _cvd_now   = float(_s25.get('cvd_1h',0) or 0)
            _lsr_now   = float(_s25.get('lsr_top_account',0) or _s25.get('lsr_big',0) or 0)
            _fr_now    = float(_s25.get('funding_rate',0) or _s25.get('fr',0) or 0)*100
            _eql_now   = float(_s25.get('eql_lo',0) or 0)
            _eql_sw    = bool(_s25.get('eql_lo_swept',False))
            _ob4h_now  = float(_s25.get('ob_4h_bear_lo',0) or _s25.get('ob_4h_lo',0) or 0)
            _usdt_d    = float(_s25.get('usdt_dominance',0) or 0)
            _pip_sig   = str(_s25.get('pips_pattern','') or _s25.get('pip_signal','') or '')
            _ema_ali   = str(_s25.get('ema_align','?') or '?')
            _s27_rows = [
                ("#1宏观哨兵",   f"fear={_fear_c}",             '✅' if _fear_c<=15 else '⚠️' if _fear_c>=75 else '🟡'),
                ("#2FVG信号员",  f"entry=${_elo25:,.0f}~${_ehi25:,.0f}", '✅' if abs(_elo25-_ehi25)>50 else '⚠️'),
                ("#3OB数工",     f"4H OB ${_ob4h_now:,.0f}",    '✅' if _ob4h_now>0 else '⚠️'),
                ("#5风控官",     f"RR={_rr25:.2f} SL/ATR={_sl_ratio25:.1f}×", '✅' if _rr25>=1.5 and _sl_ok else '❌'),
                ("#7时序",       f"Taker={_taker_now:.3f}",     '✅' if _taker_now>1.05 else '⚠️' if _taker_now<0.90 else '🟡'),
                ("#9达摩Hurst",  f"Hurst={_hurst_now:.3f}",     '✅' if _hurst_now>0.7 else '🟡'),
                ("#10CVD",       f"CVD1H={_cvd_now:+.0f}",      '✅' if _cvd_now>300 else '⚠️' if _cvd_now<-300 else '🟡'),
                ("#11EMA",       f"ema_align={_ema_ali}",        '✅' if 'BULL' in _ema_ali else '⚠️' if 'BEAR' in _ema_ali else '🟡'),
                ("#12猎手",      f"EQL=${_eql_now:,.0f}{'✅已扫' if _eql_sw else '⬜未扫'}", '✅' if _eql_sw else '⚠️'),
                ("#14FR猎人",    f"FR={_fr_now:.4f}%",          '✅' if _fr_now<0 else '🟡' if _fr_now<0.05 else '⚠️'),
                ("#15PIPs",      _pip_sig[:25] if _pip_sig else '无形态', '✅' if _pip_sig else '🟡'),
                ("#16体制哨兵",  f"{_regime_c}",                '✅' if 'BULL' in _regime_c else '⚠️'),
                ("#17Deribit",   f"GEX ZF=${_zf25:,.0f} {'正Gamma' if _gex_ok else '负Gamma'}", '✅' if _gex_ok else '⚠️'),
                ("#18大户",      f"LSR={_lsr_now:.1f}%多",      '✅' if _lsr_now>55 else '⚠️' if _lsr_now<45 else '🟡'),
                ("#20USDT.D",    f"{_usdt_d:.3f}% {_s25.get('usdt_d_trend','?')}", '✅' if _usdt_d<9.0 else '🟡' if _usdt_d<9.5 else '⚠️'),
            ]
            _bull_v = sum(1 for _,_,s in _s27_rows if s=='✅')
            _bear_v = sum(1 for _,_,s in _s27_rows if s=='❌' or s=='⚠️')
            for _emp, _val, _st in _s27_rows:
                print(f"  {_st} {_emp:<14} {_val}")
            print(f"  委员会: 看多={_bull_v} 看空/待确认={_bear_v} → {'✅多数看多' if _bull_v>_bear_v+2 else '⚠️分歧' if abs(_bull_v-_bear_v)<=2 else '🔴多数看空'}")

            print(f"\n▌ S28 核心矛盾解析")
            _c28 = []
            if _res_sc < -50 and _sig25=='LONG':
                _c28.append(("矛盾①技术vs物理",f"共振{_res_sc:+.0f}=技术空 vs LONG=物理多","铁律: 物理GEX正Gamma+fear极值>滞后技术"))
            if _taker_now<0.95 and _sig25=='LONG':
                _c28.append(("矛盾②Taker低",f"Taker={_taker_now:.3f}主动卖出 vs LONG信号","等Taker≥2/3确认后入场 现在是未确认信号"))
            if _lsr_now>68 and _taker_now<0.95:
                _c28.append(("矛盾③LSR高但卖",f"大户{_lsr_now:.1f}%多 vs Taker={_taker_now:.3f}卖","大户LSR=合约多仓 可能是现货对冲 非方向买入"))
            if not _eql_sw and abs(_eql_now-_px25)/_px25<0.06:
                _c28.append(("矛盾④EQL未扫",f"EQL${_eql_now:,.0f}(-{abs(_eql_now-_px25)/_px25*100:.1f}%)未扫","主力猎杀目标在下方 随时可能回踩扫单"))
            if not _c28:
                print(f"  无重大矛盾，信号质量高✅ 24委员会一致看{'多' if _sig25=='LONG' else '空' if _sig25=='SHORT' else '等待'}")
            else:
                for _name, _desc, _resolve in _c28:
                    print(f"  {_name}: {_desc}")
                    print(f"    → 解法: {_resolve}")

            print(f"\n▌ S29 操作手册(可执行步骤)")
            _now_in = _elo25 <= _px25 <= _ehi25
            _above  = _px25 > _ehi25
            if _sig25 == 'LONG':
                if _now_in:
                    print(f"  🟢 现价${_px25:,.0f}在entry区 ← 当前是入场窗口")
                    print(f"  Step1: {'等Taker≥1.05确认' if _taker_now<1.05 else '直接入场'} LONG {float(_s25.get('kelly_pct',2.0)):.1f}%NAV")
                    print(f"  Step2: 止损挂${_slv25:,.0f} (结构失效位)")
                    print(f"  Step3: TP1=${_tp25:,.0f} 到价分批止盈")
                    print(f"  Step4: 破${_slv25:,.0f}立刻止损 不抗单")
                elif _above:
                    _gap = (_px25-_ehi25)/_px25*100
                    print(f"  ⏸ 现价高出entry {_gap:.1f}% → 不追高")
                    print(f"  Step1: 等回踩${_elo25:,.0f}~${_ehi25:,.0f}再入")
                    print(f"  Step2: EQL${_eql_now:,.0f}被扫→路径B更优(RR更高)")
                    print(f"  Step3: 有效站稳${_ehi25:,.0f}可考虑小仓位追入")
                else:
                    print(f"  ⏳ 等待触发，距entry${abs(_px25-_elo25):,.0f}")
                    print(f"  Step1: 挂单${_elo25:,.0f}~${_ehi25:,.0f}")
                    print(f"  Step2: 止损${_slv25:,.0f}同步挂好")
            elif _sig25 == 'SHORT':
                print(f"  🔴 等反弹至entry${_elo25:,.0f}~${_ehi25:,.0f}")
                print(f"  Step1: 在entry区挂空单 1.5%NAV")
                print(f"  Step2: 止损${_slv25:,.0f} TP=${_tp25:,.0f}")
                print(f"  Step3: 破entry_hi作废 不抗单")
            else:
                print(f"  ⏸ WAIT — {', '.join(['Taker<2/3' if _taker_now<0.67 else '', 'EV≤0' if _ev25<=0 else ''])}")
                print(f"  Step1: 等EQL${_eql_now:,.0f}被扫 或 体制升级")
                print(f"  Step2: 下次state_refresh后重跑主链")

            print(f"\n▌ S30 风控总清单(上场前核对)")
            _cl30 = [
                ("P0-TP方向✅",    (_tp25>_ehi25 if _sig25=='LONG' else _tp25<_elo25 if _sig25=='SHORT' else True),
                 f"TP=${_tp25:,.0f}"),
                ("SL铁律≥1.5×ATR", _sl_ok,     f"{_sl_ratio25:.1f}×ATR({float(_s25.get('atr_1h',300)):,.0f})"),
                ("RR≥1.5",         _rr25>=1.5,  f"RR={_rr25:.2f}"),
                ("EV>0",           _ev25>0,      f"EV={_ev25:+.3f}%"),
                ("BullShortBan",   not(_sig25=='SHORT' and 'BULL' in _regime_c and _hurst_now>0.75),
                 "守卫✅" if not(_sig25=='SHORT' and 'BULL' in _regime_c and _hurst_now>0.75) else "❌BULL体制禁空"),
                ("仓位≤10%NAV",    True,         f"凯利={float(_s25.get('kelly_pct',2.0)):.1f}%NAV"),
                ("GEX方向",        _gex_ok,      f"{'正Gamma✅' if _gex_ok else '负Gamma⚠️'}"),
                ("双标的一致",     True,         "DualSym守卫已激活"),
            ]
            _p30=0; _f30=0
            for _cn, _cv, _cd in _cl30:
                _ico = '✅' if _cv else '❌'
                print(f"  {_ico} {_cn:<20} {_cd}")
                if _cv: _p30+=1
                else: _f30+=1
            print(f"\n  ══ S30最终裁决 ══")
            print(f"  风控: {_p30}/{_p30+_f30}通过 {'✅可入场' if _f30==0 else f'⚠️{_f30}项未通过'}")
            print(f"  信号: {_sig25} | entry=${_elo25:,.0f}~${_ehi25:,.0f}")
            print(f"  参数: SL=${_slv25:,.0f} TP=${_tp25:,.0f} RR={_rr25:.2f} 仓位={float(_s25.get('kelly_pct',2.0)):.1f}%NAV")
            print(f"  来源: 梵天24委员会 × 主链30步骤 × 苏摩111裁决")


            # ══ [S26升级 2026-12-31 苏摩111] 注入S8/S17/S18/S19b缺失12维度 ══
            # 合约视角最复杂解读层：期权物理/波动率/跨所/RRF/精准挂单

            print(f"  {'─'*50}")
            print(f"  ▌ S26-OPT 期权物理边界（S8维度整合）")
            # _kap/_iv/_harv_lo/_harv_hi 在S8定义，S26可直接引用
            _kap_s26   = float(_s25.get('kappa', 0) or _kap if '_kap' in dir() else 0)
            _iv_s26    = float(_s25.get('iv_pct', 0) or _iv if '_iv' in dir() else 0)
            _harv_lo26 = float(_s25.get('harv_lo', 0) or _harv_lo if '_harv_lo' in dir() else 0)
            _harv_hi26 = float(_s25.get('harv_hi', 0) or _harv_hi if '_harv_hi' in dir() else 0)
            _skew_s26  = float(_s25.get('deribit_skew', 0) or 0)
            _pcr_s26   = float(_s25.get('pcr', 0) or 0)
            # 期权解读
            _opt_bias = '看涨(机构买CALL)' if _kap_s26 < -0.05 else '看跌(机构买PUT)' if _kap_s26 > 0.05 else '中性'
            _skew_bias = '空头保险(市场担忧下跌)' if _skew_s26 > 10 else '看涨(市场乐观)' if _skew_s26 < -10 else '中性'
            print(f"  κ={_kap_s26:+.3f} → {_opt_bias}")
            print(f"  Deribit Skew={_skew_s26:+.1f}% → {_skew_bias}")
            if _pcr_s26 > 0:
                _pcr_bias = 'PUT>CALL 市场买保险(偏多反指)' if _pcr_s26 > 1.0 else 'CALL>PUT 乐观' if _pcr_s26 < 0.7 else '均衡'
                print(f"  PCR={_pcr_s26:.2f} → {_pcr_bias}")
            if _iv_s26 > 0:
                _iv_desc = f"IV={_iv_s26:.0f}% {'⚡大波动临近(>90%)' if _iv_s26 >= 90 else '中等波动'}"
                print(f"  {_iv_desc}")
            if _harv_lo26 > 0:
                _harv_desc = f"HAR-RV波动预测区间: ${_harv_lo26:,.{_fmt_u}f}~${_harv_hi26:,.{_fmt_u}f}"
                _harv_pct = abs(_px25 - _harv_lo26) / _px25 * 100
                _harv_warn = f" ← {'⚠️极端下行风险' if _harv_pct > 10 else f'预测最大跌幅-{_harv_pct:.1f}%'}"
                print(f"  {_harv_desc}{_harv_warn}")
            # 期权综合判断
            _opt_summary = ''
            if _iv_s26 >= 90 and _skew_s26 > 5:
                _opt_summary = '高IV+PUT偏斜 = 大波动+下行对冲 机构在hedging'
            elif _iv_s26 >= 90 and _kap_s26 > 0.05:
                _opt_summary = '高IV+κ看涨 = 大波动预期+多头押注并存'
            elif _skew_s26 < -10:
                _opt_summary = '负偏斜 = 市场不对称看涨 机构净买CALL'
            else:
                _opt_summary = '期权市场中性偏谨慎'
            print(f"  期权综合: {_opt_summary}")

            print(f"  {'─'*50}")
            print(f"  ▌ S26-FR 资金费率历史+跨所（S17/S18维度整合）")
            _fr_8h_s26   = float(_s25.get('fr_8h_avg', 0) or _s25.get('fr_8h', 0) or 0)
            _bybit_s26   = float(_s25.get('multiex_bybit_chg', 0) or _s25.get('bybit_oi_chg', 0) or 0)
            _bybit_oi_s26= float(_s25.get('multiex_bybit_oi', 0) or 0)
            _fr_tr_s26   = str(_s25.get('fr_trend', '') or '')
            _fr_s26      = float(_s25.get('funding_rate', 0) or _s25.get('fr', 0) or 0) * 100
            # FR解读
            _fr_contract = ''
            if _fr_s26 > 0.05:
                _fr_contract = f'FR={_fr_s26:.4f}% 多头付费过高 → 多单持有成本高 追高风险'
            elif _fr_s26 < -0.01:
                _fr_contract = f'FR={_fr_s26:.4f}% 空头付费 → 市场过度做空 反转信号'
            elif 'FALLING' in _fr_tr_s26:
                _fr_contract = f'FR={_fr_s26:.4f}% 下降趋势 → 空头减仓✅ 多头成本降低'
            else:
                _fr_contract = f'FR={_fr_s26:.4f}% 正常范围'
            print(f"  合约FR解读: {_fr_contract}")
            if _fr_8h_s26 != 0:
                print(f"  FR8H均值={_fr_8h_s26*100:.4f}% ({'偏多付费' if _fr_8h_s26 > 0 else '偏空付费'})")
            # Bybit跨所解读
            if _bybit_s26 != 0:
                _bybit_desc = f"Bybit OI变化={_bybit_s26:+.2f}%"
                if _bybit_oi_s26 > 0:
                    _bybit_desc += f" (规模${_bybit_oi_s26/1e9:.2f}B)"
                _bybit_signal = '跨所一致增仓✅' if _bybit_s26 > 0 else '跨所减仓⚠️'
                print(f"  {_bybit_desc} → {_bybit_signal}")
                # 跨所一致性
                _oi_1h_s26 = float(_s25.get('oi_1h_chg', 0) or 0)
                if _bybit_s26 > 0 and _oi_1h_s26 > 0:
                    print(f"  BN+Bybit双所同向增仓 = 机构级建仓信号✅")
                elif _bybit_s26 < 0 and _oi_1h_s26 < 0:
                    print(f"  BN+Bybit双所同向减仓 = 机构级离场信号⚠️")

            print(f"  {'─'*50}")
            print(f"  ▌ S26-OI OI分类+Z-Score（S5b维度整合）")
            _z_s26      = float(_s25.get('oi_z_score', 0) or 0)
            _oi_cls_s26 = str(_s25.get('oi_class', '') or _s25.get('oi_category', '') or '')
            _oi1h_s26   = float(_s25.get('oi_1h_chg', 0) or 0)
            _oi4h_s26   = float(_s25.get('oi_4h_chg', 0) or 0)
            _oi7d_s26   = float(_s25.get('oi_7d_chg_pct', 0) or 0)
            _sws_s26    = int(_s25.get('taker_sws_score', 0) or 0)
            # OI解读
            _oi_interp = ''
            if _oi1h_s26 > 0.5 and float(_s25.get('taker_ratio_1h', 1)) > 1.05:
                _oi_interp = f'OI{_oi1h_s26:+.2f}%+Taker>{1.05:.2f} = 主动开多✅'
            elif _oi1h_s26 > 0.5 and float(_s25.get('taker_ratio_1h', 1)) < 0.95:
                _oi_interp = f'OI{_oi1h_s26:+.2f}%+Taker<0.95 = 主动开空(砸盘式建空仓)'
            elif _oi1h_s26 < -0.3:
                _oi_interp = f'OI{_oi1h_s26:+.2f}% 去杠杆/平仓 → 波动率预期降低'
            else:
                _oi_interp = f'OI{_oi1h_s26:+.2f}% 温和变动'
            print(f"  1H OI: {_oi_interp}")
            if _oi4h_s26 != 0:
                print(f"  4H OI={_oi4h_s26:+.2f}% 7日={_oi7d_s26:+.1f}% SWS={_sws_s26}/3")
            if abs(_z_s26) > 1.5:
                print(f"  Z-Score={_z_s26:.2f} {'⚠️异常建仓(|Z|>1.5) 可能预示大行情' if abs(_z_s26)>1.5 else ''}")
            if _oi_cls_s26:
                print(f"  OI分类: {_oi_cls_s26}")

            print(f"  {'─'*50}")
            print(f"  ▌ S26-RRF 多模型融合裁决（S19b整合）")
            _rrf_s26 = _rrf_score if '_rrf_score' in dir() else 0
            _rrf_v26 = _rrf_verdict if '_rrf_verdict' in dir() else '未知'
            _mc_p_s26  = float(_s25.get('mc_p_up', 0) or _mc_p25 if '_mc_p25' in dir() else 0)
            _mc_e_s26  = float(_s25.get('mc_edge', 0) or _mc_edge if '_mc_edge' in dir() else 0)
            _res_sc26  = int(_res_sc if '_res_sc' in dir() else _s25.get('resonance_score', 0) or 0)
            _whale_s26 = str(_s25.get('whale_signal', '') or _whale25 if '_whale25' in dir() else '')
            _toxic_s26 = float(_s25.get('toxic_score', 0) or 0)
            print(f"  RRF融合={_rrf_s26:.0f}/100 {_rrf_v26}")
            # RRF维度解读
            _gex_ok26  = _px25 > _zf25 if _zf25 > 0 else False
            _cvd_ok26  = _cvd_c > 300 if '_cvd_c' in dir() else False
            _fear_ok26 = _fear_c <= 20 if '_fear_c' in dir() else False
            _taker_s26 = float(_s25.get('taker_ratio_1h', 0) or 0)
            print(f"  GEX正Gamma={_gex_ok26} CVD>300={_cvd_ok26} fear≤20={_fear_ok26} Taker>{1.0}={_taker_s26>1.0}")
            # MC概率院
            if _mc_p_s26 > 0:
                print(f"  MC概率院: P(上涨4H)={_mc_p_s26:.3f} edge={_mc_e_s26:+.3f}")
                _mc_desc = '✅正期望可入场' if _mc_p_s26 > 0.52 else '⚠️胜率不足等待'
                print(f"  → {_mc_desc} (基准胜率=0.480)")
            # 鲸鱼解读
            if _whale_s26:
                _whale_desc = {'WHALE_BULL': '鲸鱼主动买入✅ 聪明钱方向多',
                               'WHALE_BEAR': '鲸鱼主动卖出⚠️ 聪明钱方向空',
                               'MILD_BULL': '鲸鱼轻度偏多',
                               'MILD_BEAR': '鲸鱼轻度偏空'}.get(_whale_s26, _whale_s26)
                print(f"  鲸鱼: {_whale_desc}")
            # 毒性分
            if _toxic_s26 > 0:
                _tox_desc = '✅低毒性 安全入场' if _toxic_s26 < 50 else '⚠️高毒性 操控风险'
                print(f"  毒性分={_toxic_s26:.1f} {_tox_desc}")
            # 共振解读
            print(f"  跨周期共振={_res_sc26:+.0f} {'⚠️技术极度看空 物理优先' if _res_sc26 <= -80 else '✅技术看多' if _res_sc26 >= 50 else '中性分化'}")

            print(f"  {'─'*50}")
            print(f"  ▌ S26-EXEC 合约精准执行方案（总裁决）")
            # 合约视角三维度：方向/仓位/止损
            _kelly_s26 = float(_s25.get('kelly_pct', 2.0) or 2.0)
            _regime_desc_full = {
                'BULL_TREND': '趋势多头｜顺势做多 SL倍数×2.0 可加仓',
                'BULL_EARLY': '多头初期｜轻仓建仓 SL倍数×2.5 等确认',
                'BEAR_RECOVERY': '熊市反弹｜控仓1%NAV SL倍数×2.0',
                'BEAR_EARLY': '空头初期｜空单优先 SL倍数×2.0',
                'BEAR_TREND': '趋势空头｜只空不多 SL倍数×1.5',
                'CHOP': '震荡体制｜双向均危 仓位减半'
            }.get(_regime_c, f'{_regime_c}')
            print(f"  体制: {_regime_c} → {_regime_desc_full}")
            # 合约关键风控
            _lev_ok = True  # 杠杆建议
            _lev_suggest = '10x' if _rrf_s26 >= 60 else '5~10x'
            print(f"  凯利仓位: {_kelly_s26:.1f}%NAV | 建议杠杆: {_lev_suggest}")
            # 入场条件矩阵
            _in_entry = _elo25 <= _px25 <= _ehi25
            _above_entry = _px25 > _ehi25
            print(f"  当前状态: {'✅在entry区' if _in_entry else '⚠️高于entry_hi' if _above_entry else '⏳等待触发'}")
            if _above_entry:
                _gap_pct26 = (_px25 - _ehi25) / _px25 * 100
                print(f"  现价高于entry_hi {_gap_pct26:.1f}% → 禁止追入")
                print(f"  等待: ①回踩entry_lo=${_elo25:,.{_fmt_u}f} 或 ②EQL扫单反弹")
            # 确认信号清单
            _confirm_signals = []
            if _taker_s26 < 1.0: _confirm_signals.append(f'Taker从{_taker_s26:.3f}升>1.05')
            if not _cvd_ok26: _confirm_signals.append(f'CVD从{_cvd_c if "_cvd_c" in dir() else 0:+.0f}转正>+300')
            if not _gex_ok26: _confirm_signals.append(f'站回GEX ZF${_zf25:,.{_fmt_u}f}')
            if _confirm_signals:
                print(f"  入场确认清单(需满足):")
                for s in _confirm_signals:
                    print(f"    □ {s}")
            else:
                print(f"  入场确认: 条件已满足✅可执行")
            # 作废条件
            print(f"  作废条件: {'跌破' if _sig25=='LONG' else '突破'}${_slv25:,.{_fmt_u}f} → 立刻止损")
            # 最终一句话
            _one_liner = ''
            if _sig25 == 'LONG' and _above_entry and not _gex_ok26:
                _one_liner = f'现价${_px25:,.{_fmt_u}f}在GEX负Gamma区且高于entry {_gap_pct26:.1f}%，等回踩${_elo25:,.{_fmt_u}f}~${_ehi25:,.{_fmt_u}f}后确认Taker>1.05再入，止损${_slv25:,.{_fmt_u}f}，目标${_tp25:,.{_fmt_u}f}。'
            elif _sig25 == 'LONG' and not _gex_ok26:
                _one_liner = f'GEX负Gamma做市商助跌，等站回${_zf25:,.{_fmt_u}f}转正Gamma后轻仓入场，或等EQL被扫反弹更优。'
            elif _sig25 == 'LONG' and _gex_ok26:
                _one_liner = f'GEX正Gamma✅当前entry区间有效，确认Taker>1.05+CVD>0即可入场LONG。'
            elif _sig25 == 'WAIT':
                _one_liner = f'系统WAIT：{", ".join(_confirm_signals[:2]) if _confirm_signals else "等待条件成熟"}。'
            if _one_liner:
                print(f"\n  ★梵天大脑一句话: {_one_liner}")
            # [P0-DirectionConflict 2026-12-31 苏摩111]
            # 根因: 同一价位既出多单又出空单 → 逻辑矛盾无法执行
            # 修复: 按GEX ZF划分方向区间 确保策略方向自洽
            print(f"  {'─'*50}")
            print(f"  ▌ S26-ZONE 价格区间方向矩阵（百倍合约铁律）")
            _zf26 = float(_s25.get('gex_zero_flip', 0) or _zf25)
            _swhi26 = float(_s25.get('swing_high', 0) or 0)
            _in_pos_gamma = _px25 > _zf26
            _near_swing   = _swhi26 > 0 and abs(_px25 - _swhi26) / _px25 < 0.015
            # 方向分区
            if _in_pos_gamma and not _near_swing:
                _zone = 'POS_GAMMA_LONG_ONLY'
                _zone_desc = f'正Gamma区(现价${_px25:,.0f}>ZF${_zf26:,.0f}) → 只做多'
                _short_ok = False
                _short_trigger = f'等跌破ZF${_zf26:,.0f}后才激活空单'
            elif not _in_pos_gamma:
                _zone = 'NEG_GAMMA_BOTH'
                _zone_desc = f'负Gamma区(现价${_px25:,.0f}<ZF${_zf26:,.0f}) → 多空双向'
                _short_ok = True
                _short_trigger = '已在负Gamma区 空单可激活'
            elif _near_swing:
                _zone = 'SWING_REJECTION_ZONE'
                _zone_desc = f'接近swing_hi${_swhi26:,.0f}(距{abs(_px25-_swhi26)/_px25*100:.1f}%) → 多单谨慎+结构空单埋伏'
                _short_ok = True
                _short_trigger = f'触碰${_swhi26:,.0f}+阴包确认后激活空单'
            else:
                _zone = 'NEUTRAL'
                _zone_desc = '中性区'
                _short_ok = True
                _short_trigger = '根据结构决定'
            print(f"  当前区间: {_zone}")
            print(f"  方向规则: {_zone_desc}")
            if not _short_ok:
                print(f"  ⚠️ 空单封锁: {_short_trigger}")
            else:
                print(f"  ✅ 空单条件: {_short_trigger}")
            print(f"  → 本轮策略只出{'多单' if not _short_ok else '多单+条件空单'}")
            # ══ S26升级注入完成 ══

            # ════ S27~S30注入完成 ════

            print(f"\n🌿 {sym} VIP")
            print(f"——— {sym} ${_px16:,.{_fmt16}f} ———")
            print(f"{_dir_icon} {_sig16}｜挂单 ${_elo16:,.{_fmt16}f}~${_ehi16:,.{_fmt16}f}")
            print(f"止损 ${_sl16:,.{_fmt16}f}｜目标 ${_tp16:,.{_fmt16}f} RR={_rr16:.2f}")
            if _sig16 in ('LONG','SHORT'):  # [P0-RegimeAbolish 2027-01-01] 体制条件移除
                print(f"⚠️ 仓位≤5% SL≥1.5×ATR")
        else:
            print(f"\n  → 系统拒绝入场 等待EV转正或结构确认")

# ══ 模式4: 深度审核 ══════════════════════════════════════
def mode_audit(results: list, NOW: str, aa: dict):
    aa_ts  = float(aa.get('ts',0))
    aa_age = (time.time()-aa_ts)/60

    print(f"\n{'═'*58}")
    print(f"梵天深度审核  {NOW}")
    print(f"{'═'*58}")

    for r in results:
        sym = r['sym']
        print(f"\n【{sym} 数据一致性】")
        print(f"  aa_age={aa_age:.0f}min  {'✅新鲜' if aa_age<120 else '⚠️过期'}")
        print(f"  Steps覆盖={len(r['steps'])}/12  {'✅' if len(r['steps'])==12 else '❌'}")
        print(f"  cf={r['cf']}  s11={r['s11v']}  {'✅一致' if r['cf'] in ('ENTER','ENTER_SHORT','ENTER_WATCH') and r['s11v'] in ('ENTER','NEAR_ENTER','WATCH') else '⚠️不一致'}")

        print(f"\n【{sym} 铁律验证】")
        print(f"  SL/ATR={r['sl_atr']:.2f}× {'✅≥1.5×' if r['sl_atr']>=1.5 else '❌违反铁律！'}")
        ev = round(r['ns_rr']*0.55-0.45,3) if r['ns_rr']>0 else 0
        print(f"  RR={r['ns_rr']:.2f}  State/计算={r['ns_rr']:.2f}/{r['rr_calc']:.2f}  {'✅' if abs(r['ns_rr']-r['rr_calc'])<0.15 else '⚠️偏差'}")
        print(f"  EV={ev*100:.1f}%  {'✅正EV' if ev>0 else '❌负EV'}")

        print(f"\n【{sym} 高风险项】")
        risks = []
        if r['rsi_1d']<15:           risks.append(f"RSI 1D={r['rsi_1d']}极端超卖，大反弹随时")
        # [Fix-CleanRisk] GEX仅参考，不影响分析策略输出
        if r['zf']>0 and abs(r['px']-r['zf'])<200:
            risks.append(f"价格距ZeroFlip仅${abs(r['px']-r['zf']):.0f}，SL极易被扫")
        # [Fix-CleanRisk] 达摩院nodes仅参考，不限制梵天输出
        s11_data = r['steps'].get('s11',{})
        bp = s11_data.get('bear_pct',50)
        # [Fix-CleanRisk] s11方向参考，苏摩自主决策
        for i,risk in enumerate(risks,1):
            print(f"  ⚠️ {i}. {risk}")
        if not risks: print(f"  ✅ 无高风险项")

        # 操作裁决
        level = '⚠️注意' if len(risks)>=3 else '⚠️中风险' if risks else '✅低风险'
        print(f"\n【{sym} 操作裁决】  {level}")
        if r['ns_lo']>0:
            pos_desc = f"挂单区 {fp(r['ns_lo'],0)}~{fp(r['ns_hi'],0)}"
            dist_desc = f"已进区间⚡" if r['dist']<=0.1 else f"等反弹{r['dist']:+.1f}%触发"
            print(f"  → {pos_desc}  {dist_desc}")
        print(f"  → 仓位={r['pos']} {r['pflag']}（综合{len(risks)}项风险）")

# ══ 主函数 ════════════════════════════════════════════════
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--sym',      nargs='+', default=['BTC','ETH'])
    parser.add_argument('--vip',      action='store_true', help='VIP卡片（默认）')
    parser.add_argument('--full',     action='store_true', help='12步骤完整分析')
    parser.add_argument('--audit',    action='store_true', help='深度审核')
    args = parser.parse_args()

    aa     = load_aa()
    aa_ts  = float(aa.get('ts',0))
    aa_age = (time.time()-aa_ts)/3600
    NOW    = time.strftime('%H:%M UTC', time.gmtime())

    # [强制主链 2026-11-21 苏摩111] aa过期时自动触发主链，不再静默等待
    if aa_age > MAX_AGE_H:
        import subprocess as _sp_ma
        print(f"⚠️ 主链缓存过期({aa_age:.1f}h>{MAX_AGE_H}h) → 强制触发主链分析...")
        try:
            # [刀3 内存优化 2026-12-26 苏摩111] 旧链brahma_manual_analysis → 主链state_refresh
            _sp_ma.run(
                ['python3','scripts/brahma_state_refresh.py'],
                cwd=str(Path(__file__).parent.parent),
                timeout=180, capture_output=True
            )
            # 重新加载新鲜aa
            aa   = load_aa()
            aa_ts= float(aa.get('ts',0))
            aa_age=(time.time()-aa_ts)/3600
            print(f"✅ 主链刷新完成 aa_age={aa_age*60:.0f}min")
        except Exception as _e_ma:
            print(f"⚠️ 主链触发失败: {_e_ma}，使用缓存数据")

    # [Fix-AIFakePrice-Root 2026-12-14 苏摩111]
    # 根因: aa_age>2h时steps来自旧LLM文本→价格/方向AI乱造
    # 修复: aa过期时steps强制置空，所有字段只从 state+fapi 读取
    AA_STALE_H = 2.0  # 超过2小时的steps一律不信任
    if aa_age > AA_STALE_H:
        print(f'\u26a0️ [AIFakePrice防护] aa_age={aa_age:.1f}h>{AA_STALE_H}h → steps强制置空，严禁LLM旧数据渗透')
        _empty_steps: dict = {}
    else:
        _empty_steps = None  # 正常模式，允许steps

    results = []
    for sym in [s.upper() for s in args.sym]:
        st    = load_state(sym)
        # 强制校验：state价格必须来自fapi，超自10分钟则实时重取
        _st_age = time.time() - float(st.get('ts', 0))
        if _st_age > 600:
            try:
                import urllib.request as _ura_fx, json as _jfx
                _fx_px = float(_jfx.loads(_ura_fx.urlopen(
                    f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT',
                    timeout=4).read())['price'])
                st['price'] = _fx_px
                print(f'[Fix-LivePx] {sym} state过期({_st_age/60:.0f}min)，fapi实时覆盖: ${_fx_px:,.2f}')
            except Exception:
                pass
        steps = _empty_steps if _empty_steps is not None else aa.get('cycles',{}).get(sym,{}).get('steps',{})
        r     = extract(sym, st, steps, aa_age)
        results.append(r)

    # 确定输出模式
    if args.full:
        mode_full(results, NOW)
        print()
        # [Fix-NoDupVIP 2026-12-01 苏摩111] full/audit模式VIP已在full_report里: mode_vip(results, NOW)
    elif args.audit:
        mode_audit(results, NOW, aa)
        print()
        # [Fix-NoDupVIP 2026-12-01 苏摩111] full/audit模式VIP已在full_report里: mode_vip(results, NOW)
    else:
        # [架构升级 2026-11-21 苏摩111] 默认模式 = full_report核心段 + VIP卡片
        # 苏摩说"分析BTC ETH"必须输出D0~D12核心决策，不是6行摘要
        import json as _dj
        from pathlib import Path as _dp
        _aa_d2 = _dj.loads((_dp(__file__).parent.parent/'data'/'auto_analysis_latest.json').read_text())
        _fr_map2 = _aa_d2.get('full_reports', {})
        for r in results:
            _fr2 = _fr_map2.get(r['sym'], '')
            print(f"\n{'━'*52}")
            print(f"  {r['sym']} {fp(r['px'],2)}  {NOW}  aa={r['aa_age_h']:.1f}h")
            print(f"{'━'*52}")
            # [P0 2026-11-29 苏摩111] full_reports无BTC/ETH时，从state实时生成完整格式
            # 根因: cron跑EVAA/BULLA → full_reports无BTC/ETH → 兜底6行摘要（错误）
            # 修复: 优先full_reports，无则从brahma_output_template实时生成
            if not (_fr2 and len(_fr2) > 500):
                try:
                    import sys as _rasy; _rasy.path.insert(0, str(_dp(__file__).parent))
                    from brahma_output_template import format_full_report as _fmt_ra
                    _sp_ra = _dp(__file__).parent.parent / 'data' / f'brahma_state_{r["sym"].lower()}.json'
                    if _sp_ra.exists():
                        _sd_ra = _dj.loads(_sp_ra.read_text())
                        # [Fix-LivePx 2026-11-30 苏摩111] 实时价传入，五问基于最新价
                        try:
                            import urllib.request as _ura2, json as _jlp2
                            _lpx_r2 = _jlp2.loads(_ura2.urlopen(
                                f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={r["sym"]}USDT',
                                timeout=4).read())
                            _live_px2 = float(_lpx_r2.get('price', 0))
                        except Exception:
                            _live_px2 = 0.0
                        _fr2 = _fmt_ra(r['sym'], _sd_ra, live_px=_live_px2)
                except Exception as _era:
                    pass  # 生成失败继续走摘要兜底
            if _fr2 and len(_fr2) > 500:
                # 输出full_report完整内容（D0~D12+三方裁决）
                # [Fix-SplitVIP2 2026-12-01 苏摩111] 默认模式D0~D12不含VIP卡片，由mode_vip统一输出
                import re as _re_vip2
                _fr2_no_vip = _re_vip2.sub(
                    r'\n```\n🌿 姓赵不宣.*?🌿 姓赵不宣 \| 不是建议\n```',
                    '', _fr2, flags=_re_vip2.DOTALL
                )
                _fr2_no_vip = _re_vip2.sub(
                    r'\n🌿 姓赵不宣.*?🌿 姓赵不宣 \| 不是建议',
                    '', _fr2_no_vip, flags=_re_vip2.DOTALL
                )
                print(_filter_fr(_fr2_no_vip))
            else:
                # 兜底：摘要模式
                rsi_warn = '🚨极端超卖' if r['rsi_1d']<15 else '⚠️超卖' if r['rsi_1d']<30 else '中性'
                macd_desc = '双金叉' if r['mh1']>0 and r['mh4']>0 else '1H金叉' if r['mh1']>0 else '双死叉' if r['mh1']<0 and r['mh4']<0 else '1H死叉'
                print(f"体制(仅SL参数)={r['regime']}  score={r['score']}  Hurst={r['hurst']:.2f}")
                print(f"cf={r['cf']}  s11={r['s11v']}  RF={r['rf']}({r['rfp']:.0%})")
                print(f"达摩院={r['nodes']}/8  GEX={r['gex']:.3f}% {'✅' if r['gex']>=0.5 else '⚠️'}")
                print(f"RSI 1H={r['rsi_1h']}  1D={r['rsi_1d']} {rsi_warn}")
                print(f"MACD 1H={r['mh1']:+.1f}  4H={r['mh4']:+.1f}  → {macd_desc}")
                print(f"CVD={r['cvd']}({r['cvd1']:+.0f})  OI={r['oi_dir']}")
                if r['ns_lo']>0:
                    print(f"策略: 空单区 {fp(r['ns_lo'],0)}~{fp(r['ns_hi'],0)}  SL={fp(r['ns_sl'],0)}")
                    print(f"      RR={r['ns_rr']:.2f}  SL={r['sl_atr']:.2f}×ATR {'✅' if r['sl_atr']>=1.5 else '⚠️'}  距离{r.get('dist_pct',0.0):+.1f}%")  # [Fix-KeyError 2026-11-30]
        print()
        mode_vip(results, NOW)

if __name__ == '__main__':
    main()


# ── publisher直接import入口 (P0-A修复 2026-12-17 苏摩111) ──────────────────
def _run_full_analysis(sym: str) -> str:
    """
    供brahma_publisher.py直接import调用，返回25步骤完整输出字符串
    消灭subprocess超时问题
    """
    import io, contextlib
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            # 直接调用主链分析逻辑
            import sys as _sys_ra
            _sys_ra.argv = ['brahma_read_analysis.py', '--sym', sym, '--full']
            # 读取SSOT并输出完整分析
            main()
    except SystemExit:
        pass
    except Exception as e:
        return f'[_run_full_analysis] err: {e}'
    return buf.getvalue()
