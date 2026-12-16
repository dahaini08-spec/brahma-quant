#!/usr/bin/env python3
"""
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
import json, time, sys, argparse
from pathlib import Path

WORKDIR  = Path(__file__).parent.parent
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

            print(f"\n{'╔'+'═'*54+'╗'}")
            print(f"║  SSOT唯一裁决 · {sym} ${_px_u:,.{_fmt_u}f}  ║")
            print(f"{'╚'+'═'*54+'╝'}")
            print(f"  体制={_regime_u} Hurst={_hurst_u:.3f} fear={_fear_u}")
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

            # S2 清算地图
            print(f"\n▌ S2 清算地图·主力猎杀坐标")
            _liq_up16=float(_s16.get('liq_nearest_up',0) or 0)
            _liq_dn16=float(_s16.get('liq_nearest_dn',0) or 0)
            if _liq_up16: print(f"  上方止损墙: ${_liq_up16:,.{_fmt16}f}({(_liq_up16-_px16)/_px16*100:+.1f}%)")
            if _liq_dn16: print(f"  下方支撑池: ${_liq_dn16:,.{_fmt16}f}({(_liq_dn16-_px16)/_px16*100:+.1f}%)")
            if _liq_up16 and _liq_dn16:
                _up_dist=abs(_liq_up16-_px16)/_px16*100; _dn_dist=abs(_liq_dn16-_px16)/_px16*100
                _bias = '偏多(上方更近)' if _up_dist<_dn_dist else '偏空(下方更近)'
                print(f"  主力路径: {_bias} → 先拉${_liq_up16:,.{_fmt16}f}轧空")

            # S3 EMA结构
            print(f"\n▌ S3 EMA趋势骨架")
            _ema_bear = sum(1 for tf in ['1H','4H','1D'] if (_cd16.get(tf,{}) or {}).get('ema_trend')=='bear')
            _ema1w = (_cd16.get('1W',{}) or {}).get('ema_trend','')
            print(f"  短周期EMA: {_ema_bear}/3周期bear | 1W EMA={'bull✅' if _ema1w=='bull' else 'bear'}")
            print(f"  体制: {'短空长多(回调机会)' if _ema1w=='bull' and _ema_bear>=2 else '全面空头' if _ema1w=='bear' else '结构分化'}")

            # S4 MACD实时
            print(f"\n▌ S4 MACD实时动能")
            _mc1h=float(_s16.get('macd_hist_1h',0) or 0); _mc4h=float(_s16.get('macd_hist_4h',0) or 0)
            _mc1d=float(_s16.get('macd_hist_1d',0) or 0)
            _mcc1h=_s16.get('macd_cross_1h',''); _mcc4h=_s16.get('macd_cross_4h','')
            print(f"  1H={_mc1h:+.1f}({_mcc1h}) 4H={_mc4h:+.1f}({_mcc4h}) 1D={_mc1d:+.1f}{'🟢背驰转正' if _mc1d>0 else ''}")

            # S5 OI主力资金
            print(f"\n▌ S5 OI持仓·主力资金意图")
            _oi15=float(_s16.get('oi_15m_chg',0)); _oi1h=float(_s16.get('oi_1h_chg',0)); _oi4h=float(_s16.get('oi_4h_chg',0))
            _oisq=_s16.get('oi_squeeze','')
            print(f"  15M={_oi15:+.2f}% 1H={_oi1h:+.2f}% 4H={_oi4h:+.2f}%")
            if _oisq and _oisq!='NORMAL': print(f"  OI状态: {_oisq}🔥 能量蓄势")

            # S6 CVD/LSR/Taker聪明钱
            print(f"\n▌ S6 CVD/LSR/Taker聪明钱三维")
            _cvd=float(_s16.get('cvd_1h',0) or 0); _cvdsig=_s16.get('cvd_signal','')
            _t15=float(_s16.get('taker_15m',0)); _t1h=float(_s16.get('taker_1h',0)); _t4h=float(_s16.get('taker_4h',0))
            _tb=sum(1 for t in [_t15,_t1h,_t4h] if t>1.0)
            _lsr=float(_s16.get('lsr_divergence',0)); _whale=_s16.get('whale_signal','')
            _fear=int(_s16.get('fear_greed',50) or 50)
            print(f"  CVD={_cvd:+.0f}({_cvdsig}) | Taker:{_t15:.2f}/{_t1h:.2f}/{_t4h:.2f}({'🟢' if _tb>=2 else '🔴'}{_tb}/3)")
            print(f"  LSR={_lsr:+.1f}pt | whale={_whale} | fear={_fear}({'极恐=底部机会' if _fear<=10 else ''})")

            # S7 FVG/OB/EQL结构锚点
            print(f"\n▌ S7 FVG/OB/EQL结构锚点")
            _fvg5=float(_s16.get('fvg_5m_lo',0)); _fvg15=float(_s16.get('fvg_15m_lo',0)); _fvg1h=float(_s16.get('fvg_1h_lo',0))
            _fvg1w_lo=float(_s16.get('fvg_1w_lo',0)); _fvg1w_hi=float(_s16.get('fvg_1w_hi',0))
            _bl15lo=float(_s16.get('fvg_15m_bull_lo',0)); _bl15hi=float(_s16.get('fvg_15m_bull_hi',0))
            _ob5bl=float(_s16.get('ob_5m_bull_lo',0)); _ob5el=float(_s16.get('ob_5m_bear_lo',0)); _ob5bh=float(_s16.get('ob_5m_bear_hi',0))
            _eql_lo=float(_s16.get('eql_lo',0)); _eql_hi=float(_s16.get('eql_hi',0))
            _eql_lo_sw=bool(_s16.get('eql_lo_swept',False)); _eql_hi_sw=bool(_s16.get('eql_hi_swept',False))
            if _fvg5: print(f"  FVG磁铁: 5M=${_fvg5:,.{_fmt16}f} 15M=${_fvg15:,.{_fmt16}f} 1H=${_fvg1h:,.{_fmt16}f}")
            if _fvg1w_lo: print(f"  FVG1W: ${_fvg1w_lo:,.{_fmt16}f}~${_fvg1w_hi:,.{_fmt16}f}")
            if _bl15lo: print(f"  BULL_FVG15M: ${_bl15lo:,.{_fmt16}f}~${_bl15hi:,.{_fmt16}f} ← 当前支撑区")
            if _ob5el: print(f"  OB5M BEAR: ${_ob5el:,.{_fmt16}f}~${_ob5bh:,.{_fmt16}f} ← 阻力")
            if _ob5bl: print(f"  OB5M BULL: ${_ob5bl:,.{_fmt16}f} ← 支撑")
            _pos_lo='上方' if _eql_lo>_px16 else '下方'
            _pos_hi='上方' if _eql_hi>_px16 else '下方'
            print(f"  EQL={_pos_lo}${_eql_lo:,.{_fmt16}f}({'✅已扫=底部确认' if _eql_lo_sw else '⬜未扫=猎杀目标'})")
            print(f"  EQH={_pos_hi}${_eql_hi:,.{_fmt16}f}({'✅已扫' if _eql_hi_sw else '⬜未扫'})")

            # S8 波动率/期权物理边界
            print(f"\n▌ S8 波动率/期权物理边界")
            _hurst=float(_s16.get('hurst',0)); _kap=float(_s16.get('kappa',0)); _iv=float(_s16.get('iv_pct',0))
            _harv_lo=float(_s16.get('harv_lo',0)); _harv_hi=float(_s16.get('harv_hi',0))
            _atr1h=float(_s16.get('atr_1h',0) or 0); _atr4h=float(_s16.get('atr_4h',0) or 0)
            print(f"  Hurst={_hurst:.3f}{'🌟极值=反转信号' if _hurst>=0.95 else '(随机游走)' if _hurst==0.5 else ''}")
            print(f"  κ={_kap:+.3f}({'PUT偏斜=期权看涨' if _kap>0.05 else 'CALL偏斜'}) IV={_iv:.0f}%{'⚡大波动临近' if _iv>=90 else ''}")
            if _harv_lo: print(f"  HAR-RV预测: ${_harv_lo:,.{_fmt16}f}~${_harv_hi:,.{_fmt16}f}")
            if _atr1h: print(f"  ATR1H=${_atr1h:.0f} → SL铁律≥${_atr1h*1.5:.0f}(1.5×)")

            # S9 FR/宏观
            print(f"\n▌ S9 FR/宏观资金成本")
            _fr=float(_s16.get('fr',0) or 0); _fr8h=float(_s16.get('fr_8h_avg',0)); _fr_tr=_s16.get('fr_trend','')
            print(f"  FR={_fr:.4%} FR8H={_fr8h*100:.4f}% {_fr_tr}{'🟢空头减仓' if _fr_tr=='FALLING' else '⚠️多头付费增加' if _fr_tr=='RISING' else ''}")
            print(f"  恐贪={_fear} {'极恐=历史底部机会' if _fear<=10 else ''}")

            # S10 GEX做市商结构
            print(f"\n▌ S10 GEX做市商结构")
            _zf=float(_s16.get('zero_flip',0))
            _gex_dir='▲正Gamma' if _px16>_zf else '▼负Gamma'
            _gex_pct=(_px16-_zf)/_px16*100
            print(f"  ZF=${_zf:,.{_fmt16}f} 现价{'上方' if _px16>_zf else '下方'}{abs(_gex_pct):.3f}%")
            print(f"  {_gex_dir} → {'做市商买入模式✅' if _px16>_zf else '做市商卖出模式⚠️'}")

            # S11 达摩院/系统裁决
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
            print(f"  体制={_regime16} Critic={_crit16}/10")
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

            # VIP输出
            if _can16:
                _dir_icon='🟢' if _sig16=='LONG' else '🔴'
                _elo16=float(_s16.get('entry_lo',0)); _ehi16=float(_s16.get('entry_hi',0))
                _sl16=float(_s16.get('sl',0)); _tp16=float(_s16.get('tp1',0))
                print(f"\n🌿 {sym} VIP")
                print(f"——— {sym} ${_px16:,.{_fmt16}f} ———")
                print(f"{_dir_icon} {_sig16}｜挂单 ${_elo16:,.{_fmt16}f}~${_ehi16:,.{_fmt16}f}")
                print(f"止损 ${_sl16:,.{_fmt16}f}｜目标 ${_tp16:,.{_fmt16}f} RR={_rr16:.2f}")
                if _regime16 in ('BEAR_EARLY','BEAR_TREND') and _sig16=='LONG':
                    print(f"⚠️ 逆势抄底 仓位≤5%")
            else:
                print(f"\n  → 系统拒绝入场 等待EV转正或结构确认")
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

        # S1
        s1 = steps.get('s1',{})
        print(f"\n▌ S1 RSI全周期")
        rsi_vals = []
        for tf in ['15m','1h','4h','1d','1w']:
            v = s1.get(tf,{})
            rv = v.get('rsi',v.get('value',v)) if isinstance(v,dict) else v
            rsi_vals.append(f"{tf}={rv}")
        print(f"  {' | '.join(rsi_vals)}")
        rsi1d = float(s1.get('1d',{}).get('rsi',r['rsi_1d']) if isinstance(s1.get('1d'),dict) else r['rsi_1d'])
        if rsi1d<15:   print(f"  🚨 1D极端超卖({rsi1d})，大反弹随时，不追空市价")
        elif rsi1d<30: print(f"  ⚠️ 1D超卖({rsi1d})，谨慎")

        # S2 清算地图
        s2 = steps.get('s2',{})
        print(f"\n▌ S2 清算地图/主力路径")
        wall = gf(s2,'wall','liq_wall'); pool = gf(s2,'pool','liq_pool')
        path = gf(s2,'path','direction','story')
        if wall: print(f"  清算墙: {fp(wall,0) if isinstance(wall,(int,float)) else wall}")
        if pool: print(f"  清算池: {fp(pool,0) if isinstance(pool,(int,float)) else pool}")
        if path: print(f"  主力路径: {str(path)[:80]}")
        # 从state补充
        lsr = float(s2.get('lsr_retail',0) or 0)
        if lsr>0: print(f"  散户LSR={lsr:.2f}  {'极拥挤多头=做空燃料' if lsr>2 else ''}")

        # S3 OB/EMA
        s3 = steps.get('s3',{})
        print(f"\n▌ S3 EMA结构/OB")
        for ek in ['e7_1h','e20_1h','e50_4h','e200_1d']:
            v = s3.get(ek)
            if v: print(f"  {ek}: {fp(v,0)}")
        ob_bear = s3.get('bear',0); ob_bull = s3.get('bull',0)
        if ob_bear or ob_bull: print(f"  OB: Bear={ob_bear}个 Bull={ob_bull}个")

        # S4 MACD
        s4 = steps.get('s4',{})
        print(f"\n▌ S4 MACD多周期")
        for tf in ['1h','4h','1d']:
            v = s4.get(tf,{})
            if isinstance(v,dict):
                h = v.get('h',v.get('hist',v.get('histogram','?')))
                print(f"  {tf}: hist={h:+.1f}" if isinstance(h,(int,float)) else f"  {tf}: hist={h}")
        mh1=r['mh1']; mh4=r['mh4']
        desc = '双金叉反弹' if mh1>0 and mh4>0 else '1H金叉启动' if mh1>0 else '1H接近零轴' if mh1>-20 else '双死叉下行'
        print(f"  → {desc}")

        # S5 OI
        s5 = steps.get('s5',{})
        print(f"\n▌ S5 OI持仓量")
        for k in ['direction','rate','oi_1h','oi_4h','signal','trend']:
            v = s5.get(k)
            if v not in (None,'',0): print(f"  {k}={v}")
        if not any(s5.get(k) for k in ['direction','rate','oi_1h']):
            print(f"  OI方向={r['oi_dir']} (来自state)")

        # S6 筹码/LSR
        s6 = steps.get('s6',{})
        print(f"\n▌ S6 筹码/聪明钱")
        for k in ['lsr_retail','lsr_top','taker_ratio','taker_1h','cvd','signal']:
            v = s6.get(k)
            if v not in (None,'',0): print(f"  {k}={v}")
        if not any(s6.get(k) for k in ['lsr_retail','cvd']):
            print(f"  CVD={r['cvd']}({r['cvd1']:+.0f})  (来自state)")

        # S7 FVG
        s7 = steps.get('s7',{})
        print(f"\n▌ S7 FVG/OB/EQL")
        fvg_d = s7.get('fvg',{})
        if isinstance(fvg_d, dict):
            for k,v in fvg_d.items():
                if v: print(f"  FVG {k}: {str(v)[:70]}")
        eql1 = s7.get('eql_1h',{})
        eql4 = s7.get('eql_4h',{})
        if isinstance(eql1,dict) and eql1:
            print(f"  EQL 1H: EQH={fp(eql1.get('eqh_level',0),0)} swept={eql1.get('eqh_swept')} | EQL={fp(eql1.get('eql_level',0),0)} swept={eql1.get('eql_swept')}")
        choch1 = s7.get('choch_1h',{})
        if isinstance(choch1,dict) and choch1.get('choch'):
            print(f"  CHoCH 1H: {choch1.get('choch_type')} @ {fp(choch1.get('choch_level',0),0)}")
        print(f"  FVG 1H={r['fvg1']}  4H={r['fvg4']}  磁铁={fp(r['fvgm'],0)}")

        # S8 波动率
        s8 = steps.get('s8',{})
        print(f"\n▌ S8 波动率/HAR-RV")
        for k in ['har_rv','rv_1h','rv_4h','hurst','regime_vol','signal']:
            v = s8.get(k)
            if v not in (None,'',0): print(f"  {k}={v}")
        if not any(s8.get(k) for k in ['har_rv','hurst']):
            print(f"  Hurst={r['hurst']:.2f}  ATR 1H={fp(r['atr1h'],0)}  (来自state)")

        # ── [P0-B 2026-12-16 苏摩111] 新SSOT52字段读取 ──
        try:
            from brahma_vip_ssot import read_ssot as _rss_ra
            _sv_ra = _rss_ra(sym)
            _fmt_ra = 0 if sym=='BTC' else 2
            # S3扩展: EQL状态
            _eql_lo_ra = float(_sv_ra.get('eql_lo',0) or 0)
            _eql_hi_ra = float(_sv_ra.get('eql_hi',0) or 0)
            _eql_lo_sw_ra = bool(_sv_ra.get('eql_lo_swept',False))
            _eql_hi_sw_ra = bool(_sv_ra.get('eql_hi_swept',False))
            if _eql_lo_ra > 0 or _eql_hi_ra > 0:
                print(f"  EQL[SSOT] EQH={_eql_hi_ra:,.{_fmt_ra}f}({'✅已扫' if _eql_hi_sw_ra else '⬜未扫'}) | EQL={_eql_lo_ra:,.{_fmt_ra}f}({'✅已扫' if _eql_lo_sw_ra else '⬜未扫'})")
            # S7扩展: OB短周期+1W FVG
            _ob5m_bl = float(_sv_ra.get('ob_5m_bull_lo',0) or 0)
            _ob5m_bh = float(_sv_ra.get('ob_5m_bull_hi',0) or 0)
            _ob5m_el = float(_sv_ra.get('ob_5m_bear_lo',0) or 0)
            _ob5m_eh = float(_sv_ra.get('ob_5m_bear_hi',0) or 0)
            if _ob5m_bl: print(f"  OB5M BULL: ${_ob5m_bl:,.{_fmt_ra}f}~${_ob5m_bh:,.{_fmt_ra}f}")
            if _ob5m_el: print(f"  OB5M BEAR: ${_ob5m_el:,.{_fmt_ra}f}~${_ob5m_eh:,.{_fmt_ra}f}")
            _fvg1w_lo = float(_sv_ra.get('fvg_1w_lo',0) or 0)
            _fvg1w_hi = float(_sv_ra.get('fvg_1w_hi',0) or 0)
            if _fvg1w_lo: print(f"  FVG 1W {_sv_ra.get('fvg_1w_dir','?')}: ${_fvg1w_lo:,.{_fmt_ra}f}~${_fvg1w_hi:,.{_fmt_ra}f} age={_sv_ra.get('fvg_1w_age','?')}")
            # S8扩展: Kappa/IV/HAR-RV
            _kappa_ra = float(_sv_ra.get('kappa',0) or 0)
            _iv_ra = float(_sv_ra.get('iv_pct',0) or 0)
            _harv_lo_ra = float(_sv_ra.get('harv_lo',0) or 0)
            _harv_hi_ra = float(_sv_ra.get('harv_hi',0) or 0)
            if _kappa_ra: print(f"  κ={_kappa_ra:+.3f}({'PUT_DOM' if _kappa_ra>0.05 else 'CALL_DOM' if _kappa_ra<-0.05 else '中性'}) IV={_iv_ra:.0f}%")
            if _harv_lo_ra: print(f"  HAR-RV预测: ${_harv_lo_ra:,.{_fmt_ra}f}~${_harv_hi_ra:,.{_fmt_ra}f}")
            # S8扩展: MACD实时金叉/死叉
            _mc1h = _sv_ra.get('macd_cross_1h','')
            _mc4h = _sv_ra.get('macd_cross_4h','')
            _mh1h = float(_sv_ra.get('macd_hist_1h',0) or 0)
            _mh4h = float(_sv_ra.get('macd_hist_4h',0) or 0)
            _mh1d = float(_sv_ra.get('macd_hist_1d',0) or 0)
            if _mc1h or _mc4h:
                print(f"  MACD实时: 1H={_mh1h:+.1f}({_mc1h}) 4H={_mh4h:+.1f}({_mc4h}) 1D={_mh1d:+.1f}")
            # S9扩展: FR历史+恐贪
            _fr8h = float(_sv_ra.get('fr_8h_avg',0) or 0)
            _fr_tr = _sv_ra.get('fr_trend','')
            _fear_ra = int(_sv_ra.get('fear_greed',50) or 50)
            _fear_z = _sv_ra.get('fear_greed_zone','')
            if _fr8h: print(f"  FR 8H均值={_fr8h*100:.4f}% 趋势={_fr_tr}")
            if _fear_ra: print(f"  恐贪={_fear_ra} {_fear_z}")
            # S15新增: 跨周期共振
            _res_bull_ra = int(_sv_ra.get('resonance_bull',0) or 0)
            _res_bear_ra = int(_sv_ra.get('resonance_bear',0) or 0)
            _res_sig_ra = _sv_ra.get('resonance_signal','')
            _res_sc_ra = float(_sv_ra.get('resonance_score',0) or 0)
            if _res_sig_ra:
                _res_det = _sv_ra.get('resonance_detail',{}) or {}
                _det_str = '/'.join([_res_det.get(tf,{}).get('dir','?')[0].upper()
                                     for tf in ['5M','15M','1H','4H','1D','1W'] if _res_det.get(tf)])
                print(f"  共振[S15]: {_res_sig_ra}({_res_sc_ra:+.0f}) [{_det_str}] 多{_res_bull_ra}/空{_res_bear_ra}/6")
            # OI squeeze
            _oi_sq = _sv_ra.get('oi_squeeze','')
            _oi_vel = float(_sv_ra.get('oi_velocity',0) or 0)
            if _oi_sq and _oi_sq != 'NORMAL':
                print(f"  OI状态: {_oi_sq} velocity={_oi_vel:+.3f}")
        except Exception as _e_pob:
            pass  # P0-B失败不阻断主链

        # ════════════════════════════════════════════════════
        # [永久固化 2026-12-16 苏摩111] SSOT未接入字段全量接入
        # 将SSOT中已有但S1-S16未读取的关键字段全部展示
        # 接入: SMC结构/L2订单簿/OB成交量/跨交易所OI/FR历史
        # ════════════════════════════════════════════════════
        try:
            from brahma_vip_ssot import read_ssot as _rss_new
            _sn = _rss_new(sym)
            _fn = 0 if sym == 'BTC' else 2
            _px_n = float(_sn.get('price', 0) or 0)

            # ── 补充S3: SMC结构 (BOS/CHOCH/Swing) ──────────
            _bos_1h  = _sn.get('smc_bos_1h', '')
            _choch_1h = _sn.get('smc_choch_1h', '')
            _bias_1h = _sn.get('smc_bias_1h', '')
            _bos_4h  = _sn.get('smc_bos_4h', '')
            _choch_4h = _sn.get('smc_choch_4h', '')
            _bias_4h = _sn.get('smc_bias_4h', '')
            _sh = float(_sn.get('swing_high', 0) or 0)
            _sl_n = float(_sn.get('swing_low', 0) or 0)
            if _choch_1h or _choch_4h:
                print(f"\n▌ S4-SMC 结构层(BOS/CHOCH/Swing)")
                print(f"  1H: BOS={_bos_1h or 'NONE'} CHOCH={_choch_1h or 'NONE'} bias={_bias_1h}")
                print(f"  4H: BOS={_bos_4h or 'NONE'} CHOCH={_choch_4h or 'NONE'} bias={_bias_4h}")
                if _sh and _sl_n:
                    _sh_dist = (_sh - _px_n) / _px_n * 100
                    _sl_dist = (_sl_n - _px_n) / _px_n * 100
                    print(f"  Swing: H=${_sh:,.{_fn}f}({_sh_dist:+.1f}%) L=${_sl_n:,.{_fn}f}({_sl_dist:+.1f}%)")
                # 解读
                if _choch_1h == 'BEAR_REVERSAL' and _choch_4h == 'BEAR_REVERSAL':
                    print(f"  ⚔️ 1H+4H双周期CHOCH=BEAR → 熊市结构双确认，逆势做多需高SL保护")
                elif _choch_1h == 'BULL_REVERSAL':
                    print(f"  ⚔️ 1H CHOCH=BULL → 1H结构转多，关注4H确认")

            # ── 补充S6: L2订单簿 OBI ────────────────────────
            _l2_obi = float(_sn.get('l2_obi', 0) or 0)
            _bid_w = float(_sn.get('l2_bid_wall', 0) or 0)
            _ask_w = float(_sn.get('l2_ask_wall', 0) or 0)
            _bid_q = float(_sn.get('l2_bid_wall_qty', 0) or 0)
            _ask_q = float(_sn.get('l2_ask_wall_qty', 0) or 0)
            _l2_sig = _sn.get('l2_ob_signal', '')
            _l2_age = float(_sn.get('l2_age_min', 0) or 0)
            if _bid_w or _ask_w:
                print(f"\n▌ S6-L2 订单簿深度(OBI)")
                _obi_desc = '🟢买盘主导' if _l2_obi > 10 else '🔴卖盘主导' if _l2_obi < -10 else '⚪均衡'
                print(f"  OBI={_l2_obi:+.1f}({_obi_desc}) age={_l2_age:.0f}min")
                if _bid_w:
                    _bw_dist = (_bid_w - _px_n) / _px_n * 100
                    print(f"  bid_wall=${_bid_w:,.{_fn}f}({_bw_dist:+.2f}%) qty={_bid_q:.1f}")
                if _ask_w:
                    _aw_dist = (_ask_w - _px_n) / _px_n * 100
                    print(f"  ask_wall=${_ask_w:,.{_fn}f}({_aw_dist:+.2f}%) qty={_ask_q:.1f}")
                if _bid_q > 0 and _ask_q > 0:
                    _wall_ratio = _ask_q / _bid_q
                    print(f"  ask/bid墙比={_wall_ratio:.2f}x {'🔴卖压更大' if _wall_ratio>1.5 else '🟢买盘更厚' if _wall_ratio<0.7 else '⚪均衡'}")
                print(f"  L2信号={_l2_sig}")

            # ── 补充S10: 成交量OB强度 ───────────────────────
            _ob_vs = _sn.get('ob_vol_strong', []) or []
            _ob_cnt = int(_sn.get('ob_vol_count', 0) or 0)
            if _ob_vs and isinstance(_ob_vs, list) and len(_ob_vs) > 0:
                print(f"\n▌ S10-OBvol 成交量OB强度")
                print(f"  共{_ob_cnt}个有效OB")
                for _ob in _ob_vs[:3]:
                    if isinstance(_ob, dict):
                        _ot = _ob.get('type','?'); _oint = _ob.get('interval','?')
                        _olo = float(_ob.get('lo', 0)); _ohi = float(_ob.get('hi', 0))
                        _ostr = float(_ob.get('strength', 0))
                        _oq = _ob.get('quality','?')
                        _odist = (_olo - _px_n) / _px_n * 100
                        print(f"  {_ot}@{_oint} ${_olo:,.{_fn}f}~${_ohi:,.{_fn}f} str={_ostr:.2f} {_oq} ({_odist:+.1f}%)")

            # ── 补充S17: FR历史序列 ──────────────────────────
            _fr_now = float(_sn.get('fr_now', 0) or 0)
            _fr_24h = float(_sn.get('fr_24h_avg', 0) or 0)
            _fr_8h  = float(_sn.get('fr_8h_avg', 0) or 0)
            _fr_tr2 = _sn.get('fr_trend', '')
            _w_fr   = float(_sn.get('whale_fr_now', 0) or 0)
            if _fr_now:
                print(f"\n▌ S17-FR 资金费率历史序列")
                print(f"  FR当前={_fr_now*100:.4f}% 8H均={_fr_8h*100:.4f}% 24H均={_fr_24h*100:.4f}% 趋势={_fr_tr2}")
                if _w_fr:
                    _fr_div = _w_fr - _fr_now
                    print(f"  鲸鱼FR={_w_fr*100:.4f}% 分歧={_fr_div*100:+.4f}%{'🔴鲸鱼付更多多头费=看空' if _fr_div>0.0001 else ''}")

            # ── 补充S18: 跨交易所OI ─────────────────────────
            _mx_bybit = float(_sn.get('multiex_bybit_chg', 0) or 0)
            _mx_bybit_oi = float(_sn.get('multiex_bybit_oi', 0) or 0)
            _mx_cons = _sn.get('multiex_consensus', '')
            if _mx_bybit_oi:
                print(f"\n▌ S18-MultiEx 跨交易所OI")
                _bybit_b = _mx_bybit_oi / 1e9
                print(f"  Bybit OI=${_bybit_b:.2f}B 变化={_mx_bybit:+.2f}%")
                print(f"  跨所共识={_mx_cons} {'🔴多头减仓共识' if _mx_cons=='UNWIND' else '🟢多头建仓共识' if _mx_cons=='BUILD' else ''}")
                # Binance vs Bybit 一致性
                _oi_1h = float(_sn.get('oi_1h_chg', 0) or 0)
                if _oi_1h * _mx_bybit < 0:
                    print(f"  ⚠️ Binance({_oi_1h:+.2f}%) vs Bybit({_mx_bybit:+.2f}%) 方向背离!")
                elif _oi_1h * _mx_bybit > 0:
                    print(f"  ✅ Binance({_oi_1h:+.2f}%) + Bybit({_mx_bybit:+.2f}%) 方向一致")

        except Exception as _e_new:
            print(f"[永久固化字段输出失败: {_e_new}]")

        # S9 宏观
        s9 = steps.get('s9',{})
        print(f"\n▌ S9 宏观/资金费率")
        for k in ['fr','fr_signal','macro_bias','btc_dom','signal','fear_greed']:
            v = s9.get(k)
            if v not in (None,'',0): print(f"  {k}={v}")
        if not any(s9.get(k) for k in ['fr','macro_bias']):
            print(f"  (宏观数据在state中)")

        # S10 GEX
        s10 = steps.get('s10',{})
        print(f"\n▌ S10 GEX/期权结构")
        for k in ['gex_dist','zero_flip','gex_signal','regime','wall','put_wall','call_wall']:
            v = s10.get(k)
            if v not in (None,'',0): print(f"  {k}={v}")
        print(f"  GEX dist={r['gex']:.3f}%  {'✅可入' if r['gex']>=0.5 else '⚠️近ZF'}  ZeroFlip={fp(r['zf'],0)}")

        # S11 裁判
        print(f"\n▌ S11 达摩院多维裁判")
        bear=s11_data.get('bear',0); bull=s11_data.get('bull',0)
        total=s11_data.get('total',36); bp=s11_data.get('bear_pct',0)
        bias=s11_data.get('bias','?')
        print(f"  bear={bear}  bull={bull}  total={total}  bear_pct={bp}%  bias={bias}")
        if bp>=60:   print(f"  → 强空头共识({bp}%)  ✅可做空")
        elif bp>=50: print(f"  → 偏空({bp}%)  ⚠️信号偏弱")
        else:        print(f"  → 多头更强({100-bp}%)  ⚠️不宜做空！")
        print(f"  cf={r['cf']}  s11={r['s11v']}  score={r['score']}")

        # S12 策略
        s12 = steps.get('s12',{})
        print(f"\n▌ S12 VIP策略输出")
        for k in ['short_dir','short_trigger','short_logic','mid_dir','mid_logic','long_dir','long_logic']:
            v = s12.get(k)
            if v and v not in ('WAIT','?',''): print(f"  {k}: {str(v)[:80]}")
        print(f"\n  ┌ 挂单区 {fp(r['ns_lo'],0)}~{fp(r['ns_hi'],0)}")
        print(f"  │ SL     {fp(r['ns_sl'],0)}  ({r['sl_atr']:.2f}×ATR {'✅' if r['sl_atr']>=1.5 else '⚠️'})")
        print(f"  │ TP     {fp(r['ns_tp'],0)}{'→'+fp(r['ns_tp2'],0) if r['ns_tp2']>0 else ''}")
        print(f"  └ RR={r['ns_rr']:.2f}  仓位={r['pos']} {r['pflag']}  ready={r['ready']}")

# ══ 模式3: 儿童画 ════════════════════════════════════════
# [已删除 2026-11-21 苏摩111] mode_children(儿童画) 已废除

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
            _sp_ma.run(
                ['python3','scripts/brahma_manual_analysis.py','--symbols','BTC','ETH','--no-push'],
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
                print(f"体制={r['regime']}  score={r['score']}  Hurst={r['hurst']:.2f}")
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
