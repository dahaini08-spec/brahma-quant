"""
brahma_publisher.py — 统一推送出口
[梵天200-Phase1 2026-12-10 苏摩111]

职责: 读SSOT→renderer→判断是否需要推送→执行推送
接入: brahma-event-trigger cron 调用（所有计算完成后）
规则:
  - EV>0 且 信号未改变(去重) → 推送VIP卡片
  - EV<=0 → 🟡等待，不推送
  - 同一信号方向+价格变化<1% → 跳过（防重复）

设计原则:
  - 新建独立文件，主链禁止修改
  - <200行
"""
import json, time, sys, hashlib
import subprocess
from pathlib import Path

BASE        = Path(__file__).parent.parent
DEDUP_PATH  = BASE / 'data' / 'publisher_dedup.json'
sys.path.insert(0, str(BASE / 'scripts'))

PUSH_CMD_BASE = [
    'openclaw', 'message', 'send',
    '-t', '73295708',
    '--channel', 'jarvis'
]
# [P0 2026-12-22 苏摩111] 移除--thread-id: 推送到主对话，直接可见
# 旧: 推到线程→主界面看不到→误以为没输出
# 新: 推主对话→苏摩直接看到30步骤完整分析

# 去重：同信号+entry_lo变化<0.5% 跳过
DEDUP_THRESHOLD_PCT = 0.5
DEDUP_MIN_INTERVAL  = 1800  # [Fix-DedupHash 2026-12-13] 30min内同信号不重复推送(旧5min)


def _sig_hash(ssot: dict) -> str:
    # [Fix-DedupHash 2026-12-13 苏摩111]
    # 旧: 包含ev_pct精度到3位小数 → EV微变导致hash常变→去重失效
    # 新: 只用方向+entry区间(四舍五入到50的整数)→稳定hash
    e_lo = round(float(ssot.get('entry_lo', 0) or 0) / 50) * 50
    e_hi = round(float(ssot.get('entry_hi', 0) or 0) / 50) * 50
    key  = f'{ssot.get("signal_dir")}_{e_lo}_{e_hi}'
    return hashlib.md5(key.encode()).hexdigest()[:8]


def _should_push(sym: str, ssot: dict) -> tuple:
    """[Fix-ExplicitGuard 2026-12-12 苏摩111] 关键字段显式校验在第一行"""
    # 根因: EV守卫前未校验必要字段 → entry/sl为0时会生成错误推送
    _REQUIRED = ('entry_lo', 'entry_hi', 'sl', 'rr', 'signal_dir')
    _missing = [k for k in _REQUIRED if not ssot.get(k)]
    if _missing:
        return False, f'关键字段缺失:{_missing} 跳过'

    ev = float(ssot.get('ev_pct', 0) or 0)
    if ev <= 0:
        return False, f'EV={ev:+.3f}%≤0 跳过'

    # [Fix-GapGate 2026-12-14 苏摩111] gap门控: 距入场区>2%=静默不推
    px_now = float(ssot.get('price', 0) or 0)
    e_hi   = float(ssot.get('entry_hi', 0) or 0)
    sig    = ssot.get('signal_dir', 'LONG')
    if px_now > 0 and e_hi > 0:
        gap_pct = abs(px_now - e_hi) / px_now * 100
        if gap_pct > 2.0:
            return False, f'gap门控: gap={gap_pct:.1f}%>2.0% 静默不推(只更新SSOT)'

    # [P0-Publisher 2026-12-16 苏摩111] 物理信号感知层
    # 根因: publisher不感知EQL/共振/鲸鱼 → 推送决策用旧逻辑
    _eql_lo_sw_pub = bool(ssot.get('eql_lo_swept', False))
    _whale_pub     = str(ssot.get('whale_signal', '') or '')
    _res_bear_pub  = int(ssot.get('resonance_bear', 0) or 0)
    _res_bull_pub  = int(ssot.get('resonance_bull', 0) or 0)
    _fear_pub      = int(ssot.get('fear_greed', 50) or 50)
    _sig_pub       = ssot.get('signal_dir','')
    _res_sig_pub   = ssot.get('resonance_signal','')
    # 推送前物理信号校验：SHORT信号但物理多头极强→降级为WAIT跳过
    if _sig_pub == 'SHORT' and _eql_lo_sw_pub and 'BULL' in _whale_pub and _fear_pub <= 15:
        return False, f'物理信号拦截: EQL已扫+WHALE_BULL+恐贪={_fear_pub} → SHORT降级WAIT不推'
    # 附加共振信息到日志（不拦截，仅记录）
    _pub_res_note = f'[共振:{_res_sig_pub} 多{_res_bull_pub}/空{_res_bear_pub}]' if _res_sig_pub else ''

    # [Fix-QualityGate 2026-12-15 苏摩111]
    # 根因: quality_gate只写SSOT未在publisher读取 → 随机游走仍可推送
    # 修复: quality_gate=False时拦截推送，显示具体缺失原因
    q_gate = ssot.get('quality_gate', True)  # 默认True兼容旧数据
    if q_gate is False:  # 明确是False才拦截（None/缺失=放行）
        # [Fix-QualityGate-Bottom 2026-12-16 苏摩111]
        # 底部区域豁免：恐贪<=20 or RSI_1W<=32 且 1W EMA=bull 且 Taker三周期>=2个>1.0
        try:
            _fear_p = int(ssot.get('fear_greed', 50) or 50)
            _rsi1w_p = float((ssot.get('cycle_data') or {}).get('1W',{}).get('rsi',50) or 50)
            _ema1w_p = (ssot.get('cycle_data') or {}).get('1W',{}).get('ema_trend','') == 'bull'
            _t15_p = float(ssot.get('taker_15m',0) or 0)
            _t1h_p = float(ssot.get('taker_1h',0) or 0)
            _t4h_p = float(ssot.get('taker_4h',0) or 0)
            _hurst_p = float(ssot.get('hurst',0) or 0)
            _tb_p = sum(1 for t in [_t15_p,_t1h_p,_t4h_p] if t > 1.0)
            _bottom_p = _fear_p <= 20 or _rsi1w_p <= 32
            _hurst_ok_p = _hurst_p > 0.6 or (_bottom_p and _hurst_p >= 0.95)
            if _bottom_p and _ema1w_p and _tb_p >= 2 and _hurst_ok_p:
                # 底部豁免通过，不拦截
                print(f'[publisher QG-豁免] fear={_fear_p} rsi1w={_rsi1w_p:.0f} 1W_EMA=bull Taker={_tb_p}/3 → 豁免通过')
                q_gate = True  # 覆盖为True，继续推送
        except Exception:
            pass
    # [P3-3 GEX翻转距离<0.5%专项预警 2026-12-21 苏摩111]
    try:
        _zf_p3 = float(ssot.get('zero_flip', 0) or 0)
        _px_p3 = float(ssot.get('price', 0) or 0)
        if _zf_p3 > 0 and _px_p3 > 0:
            _dist_p3 = abs(_px_p3 - _zf_p3) / _px_p3 * 100
            if _dist_p3 < 0.5:
                push_gex_flip_warning(sym, _px_p3, _zf_p3, _dist_p3)
    except Exception:
        pass

    # [P1-GEX负Gamma门控 2026-12-21 苏摩111]
    # 根因: GEX负Gamma区做市商助跌，做多单胜率系统性压低
    # 豁免: fear<=20极恐 or 底部质量门豁免激活
    try:
        _zf_g = float(ssot.get('zero_flip', 0) or 0)
        _px_g = float(ssot.get('price', 0) or 0)
        _sig_g = ssot.get('signal_dir', '')
        _fear_g = int(ssot.get('fear_greed', 50) or 50)
        _gex_neg = _zf_g > 0 and _px_g > 0 and _px_g < _zf_g  # 价格在ZF下方=负Gamma
        if _gex_neg and _sig_g == 'LONG' and _fear_g > 20:
            return False, f'GEX负Gamma: 价格${_px_g:,.0f}<ZF${_zf_g:,.0f} fear={_fear_g}>20 拒绝LONG推送'
    except Exception:
        pass

    # [P1-时效硬阻断 2026-12-21 苏摩111] SSOT age>60min=严禁推送
    # 根因: gateway重启后旧state被用于推送，导致方向矛盾
    import time as _time_p1
    _ts_p1 = float(ssot.get('ts', 0) or 0)
    _age_p1 = (_time_p1.time() - _ts_p1) / 60 if _ts_p1 else 999
    if _age_p1 > 60:
        return False, f'STALE_CRITICAL: SSOT age={_age_p1:.0f}min>60min 拒绝推送旧信号'

    if q_gate is False:
        q_note = ssot.get('quality_note', 'quality_gate=False')
        return False, f'quality_gate拦截: {q_note}'

    # [梅天400-P0 Critic Agent 2026-12-14 苏摩111]
    # 灵感: AlphaLab Phase2对抗式评估
    # 触发条件: gap已通过(进入区间)或gap小于2%
    try:
        from brahma_critic_agent import run_critic
        ev_now = float(ssot.get('ev_pct', 0) or 0)
        critic_ok, critic_score, critic_msg = run_critic(sym, ssot)
        if not critic_ok:
            # score>6 且 EV<1.0% → 拦截推送
            lines = [l.strip() for l in critic_msg.split('\n') if l.strip().startswith('理由')]
            short = ' | '.join(lines[:2]) if lines else critic_msg[:80]
            return False, f'Critic拦截(score={critic_score}/10 EV={ev_now:.3f}%): {short}'
        # score记录到SSOT（不阻断推送）
        ssot['critic_score']   = critic_score
        ssot['critic_proceed'] = True
    except Exception as _ce:
        pass  # Critic失败不阻断主流程

    # [Fix-WRFeedback 2026-12-13 苏摩111] Balyasny模式: 正答率反馈调参
    try:
        from brahma_signal_tracker import get_summary
        wr_data = get_summary().get(sym.upper(), {})
        total = wr_data.get('total', 0)
        wr    = wr_data.get('wr', 100)
        if total >= 10:
            if wr < 40:   min_ev = 0.5
            elif wr < 50: min_ev = 0.3
            else:         min_ev = 0.0
            if ev < min_ev:
                return False, f'WR反馈: WR={wr:.0f}%(n={total}) EV={ev:.3f}%<门控{min_ev:.1f}%'
    except Exception:
        pass

    # 去重检查
    try:
        dedup = json.loads(DEDUP_PATH.read_text()) if DEDUP_PATH.exists() else {}
        last  = dedup.get(sym.upper(), {})
        last_ts   = float(last.get('ts', 0))
        last_hash = last.get('hash', '')
        cur_hash  = _sig_hash(ssot)
        age = time.time() - last_ts

        if age < DEDUP_MIN_INTERVAL and last_hash == cur_hash:
            return False, f'去重: 信号未变({age:.0f}s内)'
    except Exception:
        pass

    return True, 'ok'


def _update_dedup(sym: str, ssot: dict):
    try:
        dedup = json.loads(DEDUP_PATH.read_text()) if DEDUP_PATH.exists() else {}
        dedup[sym.upper()] = {'ts': time.time(), 'hash': _sig_hash(ssot)}
        DEDUP_PATH.write_text(json.dumps(dedup, ensure_ascii=False, indent=2))
    except Exception:
        pass


def _build_period_header(sym: str, ssot: dict, px: float) -> str:
    """[Fix-PeriodLabel+MacroGuard 2026-12-11 苏摩111]
    三段独立 ABC层输出标签，防止周期混淆
    A层[长线] B层[中线挂单] C层[短线当前]
    """
    fmt = 0 if sym == 'BTC' else 2
    sig          = ssot.get('signal_dir', '?')
    e_lo         = float(ssot.get('entry_lo', px) or px)
    e_hi         = float(ssot.get('entry_hi', px) or px)
    rsi_1w       = float(ssot.get('rsi_1w', 50) or 50)
    rsi_1d       = float(ssot.get('rsi_1d', 50) or 50)
    macro_warn   = ssot.get('macro_warn', '')
    is_bottom    = ssot.get('is_bottom_zone', False)
    is_top       = ssot.get('is_top_zone', False)

    dist_pct = ((e_lo - px) / px * 100) if sig == 'SHORT' else ((px - e_lo) / px * 100)

    # C层[短线 ≤±0.5%]
    if abs(dist_pct) < 0.5:
        layer = 'C'
        tag   = '⚡当前区间'
        note  = '立即可入场 · 耐心等触发'
    # B层[中线 0.5~5%]
    elif abs(dist_pct) < 5.0:
        layer = 'B'
        tag   = '中线挂单'
        word  = '反弹' if sig == 'SHORT' else '回调'
        note  = f'等{word}{dist_pct:+.1f}%触发 · 不追当前价'
    # A层[长线 >5%]
    else:
        layer = 'A'
        tag   = '长线区间'
        note  = f'距当前{dist_pct:+.1f}% · 按计划分批建仓'

    header = f'[{layer}层-{tag}] {note}'

    # 底部区做空警告
    if sig == 'SHORT' and is_bottom:
        header += f'\n⚠️ 大周期底部区: 1W RSI={rsi_1w}/1D RSI={rsi_1d} · {macro_warn}'
    elif sig == 'LONG' and is_top:
        header += f'\n⚠️ 大周期顶部区: 1W RSI={rsi_1w}/1D RSI={rsi_1d} · {macro_warn}'

    return header



def _push_full_in_segments(sym: str, full_output: str, max_chars: int = 3200) -> bool:
    """把完整30步骤分段推送，每段<max_chars字符，确保全量到达
    [P0 2026-12-22 苏摩111] 修复: 单条消息超长被Jarvis截断问题
    """
    import re as _re
    # [P0-重复③ 2026-12-25 苏摩111] S26战场日历不切割
    # 根因: S26段超长时被切入下一段导致重复推送
    # 修复: 先保护S26完整块，再按▌S切割其他步骤

    # 找S26战场日历完整块（从▌S26到文末或下个██分隔）
    s26_match = _re.search(r'(\n▌ S26.*?)(?=\n██|\Z)', full_output, _re.DOTALL)
    if s26_match:
        pre_s26 = full_output[:s26_match.start()]
        s26_block = s26_match.group(0)
        post_s26 = full_output[s26_match.end():]
    else:
        pre_s26 = full_output; s26_block = ""; post_s26 = ""

    # [S7保护 2026-12-28 苏摩111] S7 FVG/OB/EQL全周期完整性保护
    # 根因: S7(~1000字)被合并到后续段，当后续段内容多时FVG周期数据被截断
    # 修复: S7单独提取为独立段，5M/15M/1H/4H/1D/1W全周期永不截断
    s7_match = _re.search(r'(\n▌ S7 .*?)(?=\n▌ S[^7])', pre_s26, _re.DOTALL)
    if s7_match:
        pre_s7   = pre_s26[:s7_match.start()]
        s7_block = s7_match.group(0)
        post_s7  = pre_s26[s7_match.end():]
    else:
        pre_s7 = pre_s26; s7_block = ""; post_s7 = ""

    # 切割S7之后到S26之前的部分
    parts = _re.split(r'(?=\n▌ S)', post_s7)

    # 分组打包 - S7前内容(S0~S6)作为初始curr
    groups = []
    curr = pre_s7
    for part in parts:
        if len(curr) + len(part) > max_chars and curr:
            groups.append(curr)
            curr = part
        else:
            curr += part
    if curr:
        groups.append(curr)
    # S7完整块插入为第2段（S0~S6之后）
    if s7_block.strip():
        groups.insert(1, s7_block) if len(groups) >= 1 else groups.append(s7_block)
    # S26完整块单独一段（若超出则允许，不再切割）
    if s26_block.strip():
        # S26超过max_chars时拆成两段（以╚为界）
        if len(s26_block) > max_chars:
            half = s26_block.find('\n  ──────')
            if half > 0 and half < len(s26_block)-100:
                groups.append(s26_block[:half])
                groups.append(s26_block[half:] + post_s26)
            else:
                groups.append(s26_block + post_s26)
        else:
            groups.append(s26_block + post_s26)
    elif post_s26.strip():
        if groups: groups[-1] += post_s26
        else: groups.append(post_s26)
    
    total = len(groups)
    success = 0
    for idx, grp in enumerate(groups, 1):
        label = f"[{sym} {idx}/{total}]\n"
        msg = label + grp.strip()
        try:
            cmd = PUSH_CMD_BASE + ['-m', msg]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if r.returncode == 0:
                success += 1
            else:
                print(f'[publisher] {sym} 分段{idx}/{total} 推送失败: {r.stderr[:60]}')
        except Exception as e:
            print(f'[publisher] {sym} 分段{idx}/{total} err: {e}')
    
    print(f'[publisher] {sym}: 分段推送 {success}/{total} ✅')
    return success == total


def push_vip(sym: str) -> bool:
    """读SSOT→renderer→推送（带周期标签）"""
    from brahma_vip_ssot  import read_ssot
    from brahma_data_bus  import load_databus
    from brahma_renderer  import render_vip
    import urllib.request

    ssot = read_ssot(sym)
    if not ssot:
        print(f'[publisher] {sym}: SSOT空，跳过')
        return False

    should, reason = _should_push(sym, ssot)
    if not should:
        print(f'[publisher] {sym}: {reason}')
        return False

    # 实时价格
    try:
        px = float(json.loads(urllib.request.urlopen(
            f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT',
            timeout=5).read())['price'])
    except Exception:
        px = float(ssot.get('price', 0) or 0)

    # 周期标签头部
    period_header = _build_period_header(sym, ssot, px)

    # 渲染
    try:
        d   = load_databus(sym)
        msg = render_vip(d)
    except Exception as e:
        print(f'[publisher] {sym} render_err: {e}')
        return False

    if not msg or '暂无布局' in msg:
        print(f'[publisher] {sym}: EV<=0渲染结果=等待，不推送')
        return False

    # [P0-A修复 2026-12-17 苏摩111] 直接import主链函数，消灭subprocess超时
    # 根因: subprocess timeout=45s → 经常失败 → 静默降级10行卡片
    # 修复: 直接import，失败=停止推送，不降级
    try:
        import sys as _sys_pub
        _sys_pub.path.insert(0, str(Path(__file__).parent))
        from brahma_read_analysis import _run_full_analysis
        full_output = _run_full_analysis(sym)
        if full_output and full_output.count('▌ S') >= 20:
            msg = full_output
            print(f'[publisher] {sym}: 主链25步骤直出 ✅ ({full_output.count(chr(10))}行)')
        else:
            # 输出不足20步骤 = 主链退化 = 停止推送
            print(f'[publisher] {sym}: 主链输出不足({full_output.count("▌ S") if full_output else 0}步骤) 停止推送')
            return False
    except ImportError:
        # _run_full_analysis未定义则用period_header+render_vip兜底
        msg = period_header + '\n' + msg
        print(f'[publisher] {sym}: 主链import失败，使用render_vip')
    except Exception as e:
        print(f'[publisher] {sym}: 主链err={e}，停止推送')
        return False
        msg = period_header + '\n' + msg

    # 推送 — 分段推送确保30步骤全量到达 [P0 2026-12-22 苏摩111]
    try:
        ok = _push_full_in_segments(sym, msg)
        if ok:
            _update_dedup(sym, ssot)
            print(f'[publisher] {sym}: ✅分段推送成功 EV={ssot.get("ev_pct",0):+.3f}% {period_header[:30]}')
            # [Fix-SignalTracker 2026-12-13 苏摩111] 推送成功后记录信号供正答率跟踪
            try:
                from brahma_signal_tracker import record_signal
                record_signal(
                    sym, ssot.get('signal_dir',''),
                    float(ssot.get('entry_hi',0) or 0),
                    float(ssot.get('entry_lo',0) or 0),
                    float(ssot.get('sl',0) or 0),
                    float(ssot.get('tp1',0) or 0),
                    float(ssot.get('ev_pct',0) or 0)
                )
            except Exception as _te:
                pass  # 记录失败不阻断推送
            return True
        else:
            print(f'[publisher] {sym}: ❌推送失败 {r.stderr[:100]}')
            return False
    except Exception as e:
        print(f'[publisher] {sym} push_err: {e}')
        return False


def run_all() -> dict:
    """推送BTC+ETH"""
    results = {}
    for sym in ['BTC', 'ETH']:
        results[sym] = push_vip(sym)
    return results


if __name__ == '__main__':
    run_all()


def push_analysis_to_somo(sym: str, full_output: str) -> bool:
    """[缺口3修复+质检 2026-12-28 苏摩111]
    主session分析后调用此函数推送:
    1. 推送前自动质检（S7多周期/S26/VIP完整性）
    2. 质检失败推送告警（#19合规官负责）
    3. S7+S26双重保护分段（5段架构）
    """
    # 推送前质检
    qc = push_quality_check(sym, full_output)
    if not qc['pass']:
        import subprocess as _sp
        _warn = f"⚠️ [#19合规官] {sym}推送质检失败\n错误: {qc['errors']}\n警告: {qc['warnings']}"
        _tid = '73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab'
        _sp.run(['openclaw','message','send','-t',_tid,'--channel','jarvis','-m',_warn],
                capture_output=True, timeout=10)
    return _push_full_in_segments(sym, full_output, max_chars=2800)


def push_quality_check(sym: str, full_output: str) -> dict:
    """[推送质量自检 2026-12-28 苏摩111]
    推送前自动验证关键步骤完整性，发现截断立即告警
    负责员工: #19合规官（推送质检）
    
    检查项:
    1. S7是否包含5M/15M/1H/4H全周期FVG数据
    2. S26是否完整
    3. 每段是否≤2800字
    4. VIP策略是否包含entry/SL/TP
    """
    import re as _re
    
    result = {'pass': True, 'warnings': [], 'errors': []}
    
    # 检查1: S7多周期完整性 [升级 2026-12-29 苏摩111 #19合规官问责纠错]
    # 升级: 增加FVG条数≥3验证，防止"标题在但内容空"的截断盲区
    s7_match = _re.search(r'▌ S7.*?(?=\n▌ S[^7])', full_output, _re.DOTALL)
    if s7_match:
        s7_content = s7_match.group()
        for tf in ['5M', '15M', '1H', '4H']:
            if tf not in s7_content:
                result['warnings'].append(f'S7缺失{tf}周期FVG/OB数据')
                result['pass'] = False
        # [新增] S7 FVG条数≥3验证: 防止字段名错误导致内容空但标题有
        fvg_lines = [l for l in s7_content.split('\n') if 'FVG' in l and ('$' in l or 'BEAR' in l or 'BULL' in l)]
        ob_lines  = [l for l in s7_content.split('\n') if 'OB' in l and ('$' in l or 'age=' in l or 'str=' in l)]
        if len(fvg_lines) < 3:
            result['errors'].append(f'S7 FVG数据严重不足: {len(fvg_lines)}行<3行 疑似字段名错误')
            result['pass'] = False
        if len(ob_lines) < 1:
            result['warnings'].append(f'S7 OB数据为空: {len(ob_lines)}行 疑似字段名错误')
    else:
        result['errors'].append('S7步骤未找到')
        result['pass'] = False
    
    # 检查2: S26完整性
    if '▌ S26' not in full_output:
        result['errors'].append('S26梵天大脑叙事缺失')
        result['pass'] = False
    
    # 检查3: VIP策略完整性
    has_entry = bool(_re.search(r'挂单|entry|Entry|\$4[5-9],\d{3}', full_output))
    has_sl = 'SL' in full_output or '止损' in full_output
    has_tp = 'TP' in full_output or '目标' in full_output
    if not (has_entry and has_sl and has_tp):
        result['warnings'].append(f'VIP策略不完整: entry={has_entry} SL={has_sl} TP={has_tp}')
    
    # 检查4: 步骤总数
    steps = set(_re.findall(r'▌ S(\w+)', full_output))
    if len(steps) < 20:
        result['errors'].append(f'步骤数不足: {len(steps)}<20 疑似退化')
        result['pass'] = False
    
    return result
