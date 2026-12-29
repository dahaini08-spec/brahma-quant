"""
brahma_brain_core.py — 梵天大脑·24小时核心决策中枢
[苏摩111 2026-12-29] 23员工专业委员会最高指挥中枢

架构理念:
  梵天大脑 = 23员工委员会的统一决策入口
  核心职责 = 把94维度数据→苏摩可直接执行的精准策略
  运行模式 = 24×7自主运行，只在关键时刻打扰苏摩

决策三原则:
  1. 物理信号(GEX/EQL/WHALE) > 技术指标(RSI/MACD)
  2. 多维共振才出单，单一信号等待
  3. RR≥2.0 + EV>0 双重门槛才批准入场

接入位置: brahma_crontab.txt 每30min执行一次
"""
import json
import time
import subprocess
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
BRAIN_STATE = DATA / 'brahma_brain_state.json'

JARVIS_TARGET = "73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"


def _load(sym): 
    p = DATA / f'brahma_state_{sym}.json'
    return json.loads(p.read_text()) if p.exists() else {}


def _push(msg: str):
    subprocess.run(['openclaw','message','send','-t',JARVIS_TARGET,
                    '--channel','jarvis','-m', msg], capture_output=True)


def _fmt(n, d=0):
    try: return f'${float(n):,.{d}f}'
    except: return str(n)


# ── 核心决策引擎 ──────────────────────────────────────────────────────────

def evaluate_entry(sym: str, st: dict) -> dict:
    """
    梵天大脑核心入场评估
    返回: {'signal': 'LONG'|'SHORT'|'WAIT', 'score': 0-100,
           'reasons': [...], 'vip': {...}}
    """
    px   = float(st.get('price', 0) or 0)
    regime = st.get('regime', 'CHOP_MID')
    rr   = float(st.get('rr', 0) or 0)
    ev   = float(st.get('ev_val', 0) or 0)
    fear = int(st.get('fear_greed', 50) or 50)
    hurst = float(st.get('hurst', 0.5) or 0.5)
    taker = float(st.get('taker_ratio_1h', 1.0) or 1.0)
    gex_dist = float(st.get('gex_zf_dist', 0) or 0)
    gex_dir  = st.get('gex_zf_direction', '')
    eql_swept = bool(st.get('eql_lo_swept', False))
    cvd  = float(st.get('cvd_1h', 0) or 0)
    fr   = float(st.get('funding_rate', 0) or 0)
    bybit = float(st.get('bybit_premium', 0) or 0)
    fc_conf = st.get('fc_confidence', 'NONE')
    fc_sig  = st.get('fc_signal', '')
    
    score = 0
    reasons = []
    
    # ── 层1: 体制评分（最高30分）──
    regime_scores = {
        'BULL_TREND': 30, 'BULL_EARLY': 25, 'BULL_PEAK': 10,
        'BEAR_TREND': -30, 'BEAR_EARLY': -15, 'BEAR_RECOVERY': 5,
        'CHOP_MID': 0, 'CHOP_HIGH': -5, 'CHOP_LOW': 5,
    }
    rs = regime_scores.get(regime, 0)
    score += rs
    if abs(rs) >= 20: reasons.append(f'体制{regime}({rs:+}分)')

    # ── 层2: 物理信号（最高30分，优先级最高）──
    phys = 0
    if fear <= 10:   phys += 10; reasons.append(f'极恐fear={fear}✅')
    if fear >= 90:   phys -= 10; reasons.append(f'极贪fear={fear}⚠️')
    if eql_swept:    phys += 10; reasons.append('EQL已扫✅底部确认')
    if abs(gex_dist) < 0.5: phys += 5; reasons.append(f'GEX临界dist={gex_dist:+.2f}%⚡')
    elif gex_dir == 'ABOVE': phys += 8; reasons.append('GEX正Gamma区✅')
    score += phys

    # ── 层3: 资金流向（最高20分）──
    money = 0
    if taker >= 1.1:   money += 8; reasons.append(f'Taker={taker:.2f}主动买入')
    elif taker <= 0.9: money -= 8; reasons.append(f'Taker={taker:.2f}主动卖出')
    if cvd > 200:  money += 6; reasons.append(f'CVD={cvd:+.0f}聪明钱建多')
    elif cvd < -200: money -= 6; reasons.append(f'CVD={cvd:+.0f}聪明钱做空')
    if fr < 0.0001 and fr >= 0: money += 3; reasons.append('FR极低托底')
    if abs(bybit) < 0.1: money += 3; reasons.append('跨所溢价正常')
    score += money

    # ── 层4: HCME历史情境（最高15分）──
    hcme = 0
    if fc_conf == 'HIGH':   hcme += 15; reasons.append(f'HCME HIGH历史共振')
    elif fc_conf == 'MED':  hcme += 8;  reasons.append('HCME MED参考')
    elif fc_conf == 'LOW':  hcme += 3
    if fc_sig == 'LONG':   hcme += 5
    elif fc_sig == 'SHORT': hcme -= 5
    score += hcme

    # ── 层5: 风控门槛（必须同时满足才出单）──
    can_trade = (rr >= 2.0 and ev > 0 and abs(score) >= 30)
    
    # 裁决
    if score >= 40 and can_trade:
        signal = 'LONG'
    elif score <= -40 and can_trade:
        signal = 'SHORT'
    else:
        signal = 'WAIT'

    # VIP策略
    entry_lo = float(st.get('entry_lo', 0) or 0)
    entry_hi = float(st.get('entry_hi', 0) or 0)
    sl = float(st.get('sl', 0) or 0)
    tp = float(st.get('tp', 0) or 0)
    
    return {
        'sym': sym, 'px': px, 'signal': signal,
        'score': score, 'regime': regime,
        'rr': rr, 'ev': ev,
        'reasons': reasons[:5],
        'can_trade': can_trade,
        'vip': {'entry_lo': entry_lo, 'entry_hi': entry_hi, 'sl': sl, 'tp': tp},
        'ts': time.time(),
    }


def format_strategy(btc_eval: dict, eth_eval: dict) -> str:
    """生成苏摩专属策略格式"""
    lines = ['🌿 姓赵不宣 | 梵天大脑·24H策略']
    lines.append(f'━━ {time.strftime("%H:%M UTC")} ━━')

    for ev in [btc_eval, eth_eval]:
        sym = ev['sym'].upper()
        px  = ev['px']
        sig = ev['signal']
        sc  = ev['score']
        regime = ev['regime']
        rr  = ev['rr']
        vip = ev['vip']

        icon = '🟢' if sig=='LONG' else '🔴' if sig=='SHORT' else '🟡'
        lines.append(f'\n{icon} {sym} {_fmt(px)} | {regime} | score={sc:+}')

        if sig in ('LONG','SHORT') and ev['can_trade']:
            lines.append(f'挂单区: {_fmt(vip["entry_lo"])}~{_fmt(vip["entry_hi"])}')
            lines.append(f'SL: {_fmt(vip["sl"])} | TP: {_fmt(vip["tp"])} | RR={rr:.2f}')
            lines.append(f'原因: {" / ".join(ev["reasons"][:3])}')
        elif sig == 'WAIT':
            lines.append(f'等待: score={sc}未达门槛(需±40) RR={rr:.2f}')
            if ev['reasons']:
                lines.append(f'现状: {ev["reasons"][0]}')

    lines.append('\n🌿 姓赵不宣 | 不是建议')
    return '\n'.join(lines)


def run_brain():
    """梵天大脑主循环 · 24H核心决策"""
    now = time.time()
    
    # 读取所有员工数据
    btc = _load('btc')
    eth = _load('eth')
    
    if not btc.get('price') or not eth.get('price'):
        print('[brain] state数据未就绪，跳过')
        return

    # 核心评估
    btc_eval = evaluate_entry('BTC', btc)
    eth_eval = evaluate_entry('ETH', eth)

    # KPI自检
    kpi_result = None
    try:
        import sys as _sys
        _sys.path.insert(0, str(BASE/'scripts'))
        from brahma_kpi_tracker import run_kpi_check
        kpi_result = run_kpi_check()
    except Exception as e:
        print(f'[brain] KPI检查失败: {e}')

    # 保存状态
    brain_state = {
        'ts': now,
        'btc': btc_eval,
        'eth': eth_eval,
        'kpi_avg': kpi_result['avg_score'] if kpi_result else 0,
        'kpi_fails': kpi_result['fails'] if kpi_result else [],
    }
    BRAIN_STATE.write_text(json.dumps(brain_state, ensure_ascii=False, indent=2))

    # 决策推送条件
    # 1. 有明确信号(非WAIT)
    # 2. KPI有员工<6分(系统告警)
    # 3. 体制切换
    
    last_state = {}
    if BRAIN_STATE.exists():
        try: last_state = json.loads(BRAIN_STATE.read_text())
        except: pass
    
    last_btc_sig = last_state.get('btc', {}).get('signal', 'WAIT')
    last_eth_sig = last_state.get('eth', {}).get('signal', 'WAIT')
    sig_changed = (btc_eval['signal'] != last_btc_sig or 
                   eth_eval['signal'] != last_eth_sig)

    # 推送决策
    should_push = (
        btc_eval['signal'] != 'WAIT' or
        eth_eval['signal'] != 'WAIT' or
        sig_changed or
        (kpi_result and len(kpi_result.get('fails',[])) > 0)
    )

    if should_push:
        msg = format_strategy(btc_eval, eth_eval)
        
        # 附加KPI告警
        if kpi_result and kpi_result.get('fails'):
            fails = kpi_result['fails']
            msg += f'\n\n⚠️ KPI告警: {" ".join(fails)} 未达标→Commander派遣'
        
        _push(msg)
        print(f'[brain] 策略推送✅ BTC={btc_eval["signal"]} ETH={eth_eval["signal"]}')
    else:
        print(f'[brain] 等待 BTC={btc_eval["signal"]}(score={btc_eval["score"]}) '
              f'ETH={eth_eval["signal"]}(score={eth_eval["score"]})')

    print(f'[brain] KPI={kpi_result["avg_score"] if kpi_result else "?"}')


if __name__ == '__main__':
    run_brain()
