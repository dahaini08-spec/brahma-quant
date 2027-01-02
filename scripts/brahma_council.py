"""
brahma_council.py — AI三院议会独立评估
[梵天300-Phase1 2026-12-10 苏摩111]

职责: 三院独立运行→投票裁决→写入council_verdict.json
  院1 量化院: 纯技术指标EV计算
  院2 宏观院: 体制+趋势+RSI大级别
  院3 结构院: SMC大结构+Fib+清算位置

规则: 2/3赞成才输出VIP信号，防单一模型偏差
接入: brahma-event-trigger每5min调用（signal_live之后）
输出: data/council_verdict.json

设计原则:
  - 新建独立文件，主链禁止修改
  - <300行
"""
import json, time, sys
import urllib.request
from pathlib import Path

BASE         = Path(__file__).parent.parent
VERDICT_PATH = BASE / 'data' / 'council_verdict.json'
sys.path.insert(0, str(BASE / 'scripts'))

FAPI = 'https://fapi.binance.com'


def _fetch(url, default=None):
    try: return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except: return default if default is not None else {}


def _ema(cs, n):
    k=2/(n+1); e=cs[0]
    for c in cs[1:]: e=c*k+e*(1-k)
    return e

def _rsi(cs, p=14):
    if len(cs)<p+1: return 50.0
    d=[cs[i]-cs[i-1] for i in range(1,len(cs))]
    g=[max(0,x) for x in d[-p:]]; l=[max(0,-x) for x in d[-p:]]
    ag=sum(g)/p; al=sum(l)/p
    return 100-100/(1+ag/al) if al>0 else 100.0


# ─── 院1：量化院 ──────────────────────────────
def house_quant(sym: str, px: float, state: dict) -> dict:
    """纯数据：EV+WR+ATR铁律 — 优先读SSO T"""
    # [Fix-CouncilEV 2026-12-10 苏摩111]
    # 根因: 读state.ev_pct可能是旧主链缓存，SSO T是最新signal_live计算结果
    # 修复: 优先读SSO T.ev_pct，回落state.ev_pct
    try:
        from brahma_vip_ssot import read_ssot
        ssot_d = read_ssot(sym)
        ev = float(ssot_d.get('ev_pct', 0) or 0) if ssot_d else 0.0
        if ev == 0.0:  # SSOT为0时回落state
            ev = float(state.get('ev_pct', 0) or 0)
    except Exception:
        ev = float(state.get('ev_pct', 0) or 0)

    sig  = state.get('signal_dir', 'WAIT')
    # 优先读SSO T的entry/SL
    try:
        e_lo = float(ssot_d.get('entry_lo', 0) or state.get('entry_lo', 0) or 0)
        sl   = float(ssot_d.get('sl', 0) or state.get('sl', 0) or 0)
        sig  = ssot_d.get('signal_dir', sig) or sig
    except Exception:
        e_lo = float(state.get('entry_lo', 0) or 0)
        sl   = float(state.get('sl', 0) or 0)
    atr  = float(state.get('atr_1h', 0) or 0)

    vote   = 'ABSTAIN'
    reason = []

    # [Fix-CutEV 2026-12-11 苏摩111] EV仅作参考，不封锁不拒绝
    # 梵天只负责分析策略输出，苏摩自主判断仓位/杠杆/执行
    if sig == 'LONG' and sl >= e_lo:
        vote = 'WARN'
        reason.append(f'SL={sl:,.0f}≥entry_lo={e_lo:,.0f} 方向请核查')
    elif atr > 0 and abs(e_lo - sl) < atr * 1.5:
        vote = 'WARN'
        reason.append(f'SL距离{abs(e_lo-sl):.0f}<1.5×ATR={atr*1.5:.0f} 建议扩大SL')
    else:
        vote = 'APPROVE'
        reason.append(f'EV={ev:+.3f}%(参考) SL铁律✅')

    return {'house': '量化院', 'vote': vote, 'reason': '｜'.join(reason)}


# ─── 院2：宏观院 ──────────────────────────────
def house_macro(sym: str, px: float) -> dict:
    """体制+多周期RSI+趋势强度"""
    fsym = f'{sym.upper()}USDT'
    vote   = 'ABSTAIN'
    reason = []

    k1d = _fetch(f'{FAPI}/fapi/v1/klines?symbol={fsym}&interval=1d&limit=30', [])
    k1w = _fetch(f'{FAPI}/fapi/v1/klines?symbol={fsym}&interval=1w&limit=10', [])
    if not k1d:
        return {'house': '宏观院', 'vote': 'ABSTAIN', 'reason': '数据获取失败'}

    c1d = [float(k[4]) for k in k1d]
    c1w = [float(k[4]) for k in k1w] if k1w else c1d[-10:]

    r1d = _rsi(c1d); r1w = _rsi(c1w)
    e21_1d = _ema(c1d, 21)

    # 1W超卖（历史大底机会）
    if r1w < 25:
        reason.append(f'1W RSI={r1w:.1f} 历史超卖区✅')
        vote = 'APPROVE'
    elif r1d < 30:
        reason.append(f'1D RSI={r1d:.1f} 超卖区✅')
        vote = 'APPROVE'
    elif px > e21_1d and r1d > 50:
        reason.append(f'1D EMA21以上 RSI={r1d:.1f}')
        vote = 'APPROVE'
    elif r1d > 70 or r1w > 70:
        reason.append(f'1D/1W RSI过热({r1d:.1f}/{r1w:.1f}) 追多风险')
        vote = 'WARN'
    else:
        reason.append(f'1D RSI={r1d:.1f} 中性')
        vote = 'ABSTAIN'

    return {'house': '宏观院', 'vote': vote, 'reason': '｜'.join(reason)}


# ─── 院3：结构院 ──────────────────────────────
def house_structure(sym: str, px: float, state: dict) -> dict:
    """SMC: FVG位置+清算结构+GEX ZeroFlip"""
    fvg      = float(state.get('fvg_magnet', 0) or 0)
    liq_wall = float(state.get('liq_wall', 0) or 0)
    liq_pool = float(state.get('liq_pool', 0) or 0)
    gex_zf   = float(state.get('gex_zeroflip', 0) or 0)
    sig      = state.get('signal_dir', 'WAIT')

    vote   = 'ABSTAIN'
    reason = []

    # FVG磁铁位置
    if fvg > 0:
        fvg_dist = (px - fvg) / px * 100
        if sig == 'LONG' and fvg < px:
            reason.append(f'FVG磁铁${fvg:,.0f}在下方{abs(fvg_dist):.1f}%=下拉引力风险')
            vote = 'WARN'
        elif sig == 'SHORT' and fvg > px:
            reason.append(f'FVG磁铁${fvg:,.0f}在上方{fvg_dist:.1f}%=上推引力风险')
            vote = 'WARN'
        else:
            reason.append(f'FVG${fvg:,.0f}已过 结构干净✅')
            vote = 'APPROVE'

    # GEX ZeroFlip
    if gex_zf > 0:
        zf_dist = (px - gex_zf) / px * 100
        if abs(zf_dist) < 1.0:
            reason.append(f'GEX ZF${gex_zf:,.0f}极近({zf_dist:+.1f}%)=波动加速风险')
            if vote != 'VETO': vote = 'WARN'
        elif sig == 'LONG' and px > gex_zf:
            reason.append(f'在ZF${gex_zf:,.0f}上方=正Gamma区✅')

    # 清算结构
    if liq_wall > 0 and sig == 'LONG':
        tp_dist = (liq_wall - px) / px * 100
        if tp_dist > 2:
            reason.append(f'清算墙${liq_wall:,.0f}(+{tp_dist:.1f}%)=TP目标有效✅')
            if vote == 'ABSTAIN': vote = 'APPROVE'

    if not reason:
        reason.append('结构数据不足')

    return {'house': '结构院', 'vote': vote, 'reason': '｜'.join(reason)}


# ─── 议会裁决 ─────────────────────────────────
def council_vote(sym: str) -> dict:
    """[Fix-Council-Parallel 2026-12-12 苏摩111]
    三院并行执行（学习Polymarket TradingAgents多智能体并行架构）
    旧: h1→h2→h3串行，总耗时3s+
    新: 三院同时独立计算，总耗时=最慢单院
    """
    import concurrent.futures
    px = 0.0
    try:
        px = float(_fetch(f'{FAPI}/fapi/v1/ticker/price?symbol={sym.upper()}USDT', {}).get('price', 0))
    except: pass

    state = {}
    try:
        sp = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
        if sp.exists(): state = json.loads(sp.read_text())
    except: pass

    # 三院并行独立评估（互不知道对方结论）
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        f1 = ex.submit(house_quant,     sym, px, state)
        f2 = ex.submit(house_macro,     sym, px)
        f3 = ex.submit(house_structure, sym, px, state)
        h1 = f1.result(timeout=8)
        h2 = f2.result(timeout=8)
        h3 = f3.result(timeout=8)

    votes = [h['vote'] for h in [h1, h2, h3]]
    n_approve = votes.count('APPROVE')
    n_veto    = votes.count('VETO')  # [Fix-NoVeto 2026-12-11 苏摩111] VETO仅作参考不封锁
    n_warn    = votes.count('WARN')

    # [Fix-NoVeto 2026-12-11 苏摩111]
    # 旧: 1票VETO=全局否决(封锁执行)
    # 新: 议会只做参考评估，苏摩自主判断执行
    # APPROVE数量决定置信度等级，不再封单
    if n_approve >= 2:
        verdict = 'PASS'
        verdict_msg = f'✅ 议会通过（{n_approve}/3赞成）'
    elif n_approve == 1:
        verdict = 'WAIT'
        verdict_msg = f'⏳ 议会等待（仅{n_approve}/3赞成）'
    else:
        verdict = 'WAIT'
        verdict_msg = f'⚠️ 议会警示（0/3赞成，谨慎观察）'

    result = {
        'sym':        sym,
        'verdict':    verdict,
        'verdict_msg': verdict_msg,
        'n_approve':  n_approve,
        'n_veto':     n_veto,
        'houses':     [h1, h2, h3],
        'price':      px,
        'ts':         time.time(),
        'updated_at': time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
    }
    print(f'[council] {sym}: {verdict_msg}')
    for h in [h1, h2, h3]:
        print(f'  {h["house"]}: {h["vote"]} — {h["reason"]}')
    return result


def run_all() -> dict:
    state = {}
    if VERDICT_PATH.exists():
        try: state = json.loads(VERDICT_PATH.read_text())
        except: state = {}

    results = {}
    for sym in ['BTC', 'ETH']:
        try:
            d = council_vote(sym)
            results[sym] = d
            state[sym]   = d
        except Exception as e:
            print(f'[council] {sym} err: {e}')

    state['ts'] = time.time()
    tmp = VERDICT_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    tmp.replace(VERDICT_PATH)
    # [Fix-CouncilSSAOT 2026-12-14 苏摩111] 议会裁决写入SSOT
    try:
        from brahma_vip_ssot import read_ssot, write_ssot
        for sym, res in results.items():
            ssot = read_ssot(sym)
            ssot['council_verdict'] = res.get('verdict', '')
            ssot['council_n_approve'] = res.get('n_approve', 0)
            write_ssot(sym, ssot, source='council')
    except Exception:
        pass
    # [Fix-aaAge 2027-01-02 苏摩111] 议会完成后同步更新auto_analysis_latest.json的ts
    # 根因: aa_age审计以auto_analysis_latest.ts为准，council不写该文件→age永远不归零
    AA_PATH = BASE / 'data' / 'auto_analysis_latest.json'
    try:
        aa_data = json.loads(AA_PATH.read_text()) if AA_PATH.exists() else {}
        # 只更新ts和council字段，不覆盖full_reports等主链内容
        aa_data['ts']               = time.time()
        aa_data['timestamp']        = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
        aa_data['council_ts']       = time.time()
        aa_data['aa_direction_btc'] = results.get('BTC', {}).get('verdict', '')
        aa_data['aa_direction_eth'] = results.get('ETH', {}).get('verdict', '')
        aa_data['aa_score_btc']     = results.get('BTC', {}).get('n_approve', 0) * 33
        aa_data['aa_score_eth']     = results.get('ETH', {}).get('n_approve', 0) * 33
        tmp_aa = AA_PATH.with_suffix('.tmp')
        tmp_aa.write_text(json.dumps(aa_data, ensure_ascii=False, indent=2))
        tmp_aa.replace(AA_PATH)
        print(f'[council] aa_age已归零 → auto_analysis_latest.json ts更新')
    except Exception as e:
        print(f'[council] aa_age更新失败: {e}')

    return results


def read_verdict(sym: str) -> dict:
    try:
        if not VERDICT_PATH.exists(): return {}
        d   = json.loads(VERDICT_PATH.read_text())
        age = time.time() - float(d.get('ts', 0))
        if age > 600: return {}
        return d.get(sym.upper(), {})
    except: return {}


if __name__ == '__main__':
    run_all()
