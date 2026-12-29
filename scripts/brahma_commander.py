#!/usr/bin/env python3
"""
brahma_commander.py · 团队负责人 #0
[2026-12-28 苏摩111] 复合梵天系统指挥中枢

职责:
  1. 指挥 — 协调22个员工协作，分配任务优先级
  2. 考核 — 实时评分每个员工健康度
  3. 汇总 — 把所有员工输出融合为「最终策略」
  4. 推送 — 准确无误推送给苏摩

架构:
  Commander读取 team_bus.json（员工总线）
  对22个员工评分（0~10）
  生成最终策略（唯一裁决）
  推送到苏摩

触发: supercronic 每20min（高价值低频）
"""
import json, time, subprocess, sys
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
BUS_PATH  = BASE / 'data' / 'team_bus.json'
CMD_STATE = BASE / 'data' / 'commander_state.json'
LOG       = BASE / 'logs' / 'commander.log'

def _log(msg: str):
    ts = datetime.now(timezone.utc).strftime('%H:%M UTC')
    line = f"[CMD {ts}] {msg}"
    print(line)
    try:
        with open(LOG, 'a') as f:
            f.write(line + '\n')
    except Exception:
        pass

def _push(msg: str) -> bool:
    try:
        r = subprocess.run(
            ['openclaw','message','send','-t','73295708',
             '--channel','jarvis','-m', msg],
            capture_output=True, text=True, timeout=15
        )
        return r.returncode == 0
    except Exception as e:
        _log(f"推送失败: {e}")
        return False

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 1. 员工考核评分
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def score_all_employees(bus: dict, now: float) -> dict:
    """对22个员工评分（0~10），生成考核报告"""
    scores = {}

    # #2 信号员 - 检查信号新鲜度+EV
    btc = bus.get('signal_btc', {})
    eth = bus.get('signal_eth', {})
    ssot_age = float(btc.get('ssot_age_min', 999))
    ev_btc   = float(btc.get('ev', 0))
    ev_eth   = float(eth.get('ev', 0))
    scores['#2信号员'] = 10 if ssot_age < 15 else 7 if ssot_age < 30 else 4

    # #8 成单教练 - 检查单子健康度
    deal = bus.get('deal_health', {})
    btc_h = deal.get('BTC', {}).get('health', '?')
    eth_h = deal.get('ETH', {}).get('health', '?')
    scores['#8成单教练'] = (
        10 if btc_h == '活跃' or eth_h == '活跃'
        else 7 if btc_h == '等待' or eth_h == '等待'
        else 4 if btc_h == '说不准' or eth_h == '说不准'
        else 2
    )

    # #10 红队 - 检查风险识别
    red = bus.get('red_team', {})
    top_risk_prob = float(red.get('prob', 0))
    scores['#10红队'] = 10 if top_risk_prob > 0 else 5

    # #13 恐贪播报 - fear极值是否已识别
    fear = int(bus.get('fear_state', 50))
    scores['#13恐贪'] = 10 if fear <= 10 or fear >= 85 else 7 if fear <= 25 or fear >= 75 else 5

    # #16 体制哨兵 - 体制是否已读取
    regime_btc = bus.get('regime_btc', '')
    scores['#16体制哨兵'] = 10 if regime_btc else 3

    # #17 Deribit哨兵
    skew = float(bus.get('deribit_skew_btc', 0))
    scores['#17Deribit'] = 10 if skew != 0 else 4

    # #21 SRE - 系统健康
    sre_path = BASE / 'data' / 'sre_state.json'
    if sre_path.exists():
        try:
            sre = json.loads(sre_path.read_text())
            ram  = int(sre.get('ram_avail_mb', 0))
            scores['#21SRE'] = 10 if ram > 800 else 7 if ram > 400 else 3
        except Exception:
            scores['#21SRE'] = 5
    else:
        scores['#21SRE'] = 0

    # #22 积分管理员 - 总线age<10min说明在正常刷新
    bus_age = (now - float(bus.get('ts_updated', 0))) / 60
    scores['#22积分管理'] = 10 if bus_age < 10 else 7 if bus_age < 30 else 3

    # 其他员工默认评分（基于系统运行状态）
    sc_alive = subprocess.run(['pgrep','-x','supercronic'],
                               capture_output=True).returncode == 0
    base = 8 if sc_alive else 4
    for name in ['#1幕僚长','#3承诺管家','#4流程记录员','#5竞品盯梢',
                  '#6客户倾听','#7线索研究','#9调研分析',
                  '#11仓位管家','#12清算猎手','#14FR猎人',
                  '#15跨所侦察','#18大户分析','#19Square','#20记忆整理']:
        scores[name] = base

    return scores

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 2. 生成最终策略
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def generate_final_strategy(bus: dict) -> dict:
    """
    Commander汇总所有员工输出 → 最终唯一策略
    优先级: 物理信号 > 技术面 > EV数学
    """
    btc   = bus.get('signal_btc', {})
    eth   = bus.get('signal_eth', {})
    fear  = int(bus.get('fear_state', 50))
    red   = bus.get('red_team', {})
    deal  = bus.get('deal_health', {})
    regime_btc = bus.get('regime_btc', 'UNKNOWN')
    regime_eth = bus.get('regime_eth', 'UNKNOWN')
    skew  = float(bus.get('deribit_skew_btc', 0))
    fr_alert = bus.get('fr_alert', False)

    # 读取SSOT补充物理信号
    try:
        sys.path.insert(0, str(BASE / 'scripts'))
        state_b = json.loads((BASE/'data'/'brahma_state_btc.json').read_text())
        state_e = json.loads((BASE/'data'/'brahma_state_eth.json').read_text())
        zf_b   = float(state_b.get('zero_flip', 0) or 0)
        eql_b  = float(state_b.get('eql_lo', 0) or 0)
        px_b   = float(state_b.get('price', 0) or 0)
        entry_lo_b = float(state_b.get('entry_lo', 0) or 0)
        entry_hi_b = float(state_b.get('entry_hi', 0) or 0)
        sl_b   = float(state_b.get('sl', 0) or 0)
        tp_b   = float(state_b.get('tp1', 0) or 0)
        rr_b   = float(state_b.get('rr', 0) or 0)
        ev_b   = float(state_b.get('ev_pct', 0) or 0)
        critic_b = int(state_b.get('critic_score', 0) or 0)

        px_e   = float(state_e.get('price', 0) or 0)
        entry_lo_e = float(state_e.get('entry_lo', 0) or 0)
        entry_hi_e = float(state_e.get('entry_hi', 0) or 0)
        sl_e   = float(state_e.get('sl', 0) or 0)
        tp_e   = float(state_e.get('tp1', 0) or 0)
        rr_e   = float(state_e.get('rr', 0) or 0)
        ev_e   = float(state_e.get('ev_pct', 0) or 0)
        critic_e = int(state_e.get('critic_score', 0) or 0)
        zf_e   = float(state_e.get('zero_flip', 0) or 0)
        eql_e  = float(state_e.get('eql_lo', 0) or 0)
    except Exception:
        px_b=entry_lo_b=entry_hi_b=sl_b=tp_b=rr_b=ev_b=critic_b=0
        px_e=entry_lo_e=entry_hi_e=sl_e=tp_e=rr_e=ev_e=critic_e=0
        zf_b=eql_b=zf_e=eql_e=0

    # 物理信号评分
    phys_b = sum([
        1 if zf_b > 0 and px_b > zf_b else 0,  # GEX正Gamma
        1 if eql_b > 0 and eql_b < px_b else 0, # EQL已扫
        1 if fear <= 15 else 0,                  # 极恐
    ])
    phys_e = sum([
        1 if zf_e > 0 and px_e > zf_e else 0,
        1 if eql_e > 0 and eql_e < px_e else 0,
        1 if fear <= 15 else 0,
    ])

    # 风险调整
    risk_note = []
    kelly_mult = 1.0
    if skew > 15:
        risk_note.append(f"Deribit Skew={skew:.1f}% 机构看空↓")
        kelly_mult = 0.5
    if fr_alert:
        risk_note.append(f"FR异常: {bus.get('fr_alert_msg','')}")
    if fear <= 5:
        risk_note.append("极恐fear=5 历史底部区✅")

    # Commander最终裁决
    gap_b = (px_b - entry_hi_b) / px_b * 100 if px_b > 0 and entry_hi_b > 0 else 0
    gap_e = (px_e - entry_hi_e) / px_e * 100 if px_e > 0 and entry_hi_e > 0 else 0

    return {
        'ts': time.time(),
        'btc': {
            'px': px_b, 'regime': regime_btc,
            'entry_lo': entry_lo_b, 'entry_hi': entry_hi_b,
            'sl': sl_b, 'tp': tp_b, 'rr': rr_b,
            'ev': ev_b, 'critic': critic_b,
            'phys': phys_b, 'gap_pct': gap_b,
            'deal_health': deal.get('BTC', {}).get('health', '?')
        },
        'eth': {
            'px': px_e, 'regime': regime_eth,
            'entry_lo': entry_lo_e, 'entry_hi': entry_hi_e,
            'sl': sl_e, 'tp': tp_e, 'rr': rr_e,
            'ev': ev_e, 'critic': critic_e,
            'phys': phys_e, 'gap_pct': gap_e,
            'deal_health': deal.get('ETH', {}).get('health', '?')
        },
        'fear': fear,
        'skew': skew,
        'kelly_mult': kelly_mult,
        'risk_notes': risk_note,
        'red_top': red.get('top_risk', '无'),
        'red_prob': red.get('prob', 0),
    }

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 3. 格式化推送
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def format_push(strategy: dict, scores: dict) -> str:
    b = strategy['btc']
    e = strategy['eth']
    ts = datetime.now(timezone.utc).strftime('%H:%M UTC')

    # 员工考核摘要
    avg_score = sum(scores.values()) / len(scores) if scores else 0
    low_scores = [f"{k}={v}" for k, v in scores.items() if v < 6]
    score_line = f"综合{avg_score:.1f}/10"
    if low_scores:
        score_line += f" ⚠️低分: {', '.join(low_scores[:3])}"

    # 风险提示
    risk_txt = ''
    if strategy['risk_notes']:
        risk_txt = '\n' + '\n'.join(f"⚠️ {r}" for r in strategy['risk_notes'][:3])

    # 红队最高风险
    red_txt = f"\n🔴 红队: {strategy['red_top']} (prob={strategy['red_prob']:.0%})" \
              if strategy['red_prob'] > 0.3 else ''

    # BTC策略
    btc_ok = b['rr'] >= 1.5 and b['ev'] > 0 and b['entry_hi'] > 0
    if btc_ok:
        btc_block = (
            f"🟢 BTC 多单 | 挂单区 ${b['entry_lo']:,.0f}~${b['entry_hi']:,.0f}\n"
            f"   SL ${b['sl']:,.0f} | TP ${b['tp']:,.0f} | RR={b['rr']:.2f}\n"
            f"   EV={b['ev']:+.3f}% Critic={b['critic']}/10 物理={b['phys']}/3\n"
            f"   距挂单区: {b['gap_pct']:.1f}% | 单子: {b['deal_health']}"
        )
    else:
        btc_block = f"🟡 BTC 等待 | ${b['px']:,.0f} RR={b['rr']:.2f} 条件未满足"

    # ETH策略
    eth_ok = e['rr'] >= 1.5 and e['ev'] > 0 and e['entry_hi'] > 0
    if eth_ok:
        eth_block = (
            f"🟢 ETH 多单 | 挂单区 ${e['entry_lo']:,.2f}~${e['entry_hi']:,.2f}\n"
            f"   SL ${e['sl']:,.2f} | TP ${e['tp']:,.2f} | RR={e['rr']:.2f}\n"
            f"   EV={e['ev']:+.3f}% Critic={e['critic']}/10 物理={e['phys']}/3\n"
            f"   距挂单区: {e['gap_pct']:.1f}% | 单子: {e['deal_health']}"
        )
    else:
        eth_block = f"🟡 ETH 等待 | ${e['px']:,.2f} RR={e['rr']:.2f} 条件未满足"

    msg = (
        f"🧠 Commander #0 · 22员工最终策略 · {ts}\n"
        f"{'─'*42}\n"
        f"{btc_block}\n\n"
        f"{eth_block}\n"
        f"{'─'*42}\n"
        f"恐贪={strategy['fear']} {'极恐✅' if strategy['fear']<=10 else ''} "
        f"| Deribit Skew={strategy['skew']:.1f}%\n"
        f"员工考核: {score_line}"
        f"{red_txt}"
        f"{risk_txt}\n"
        f"{'─'*42}\n"
        f"🌿 姓赵不宣 | 不是建议"
    )
    return msg

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Main
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# ── [Grok University·Directing Agents 2026-12-29 苏摩111] ────────────────
# 事件驱动调度：体制切换/GEX穿越/OOM/维度失效 → Commander主动派遣员工
# 对应课程: Grok University · Directing Agents (同时指挥多个智能体协作)

EVENT_TRIGGERS = {
    'regime_change':  {'threshold': 'any',   'assign': '#16体制',    'priority': 'P0'},
    'gex_zf_cross':   {'threshold': 1.5,     'assign': '#17哨兵',    'priority': 'P0'},
    'oom_risk':       {'threshold': 800,     'assign': '#21 SRE',   'priority': 'P0'},  # RAM<800MB
    'hcme_no_data':   {'threshold': 0,       'assign': '#4量研',     'priority': 'P1'},
    'sc_down':        {'threshold': 'any',   'assign': '#21 SRE',   'priority': 'P0'},
    'contract_fail':  {'threshold': 1,       'assign': '#3数工',     'priority': 'P0'},
    'push_truncated': {'threshold': 'any',   'assign': '#19合规官',  'priority': 'P0'},
    'fvg_empty':      {'threshold': 3,       'assign': '#2信号员',   'priority': 'P1'},
}

def event_dispatch(bus: dict) -> list:
    """[Directing Agents 2026-12-29 苏摩111]
    事件驱动调度：检测系统异常事件，派遣对应员工立即响应
    触发条件：体制切换/GEX穿越/OOM告警/维度失效
    返回: 事件告警列表
    """
    import time as _t
    events = []
    now = _t.time()

    # E1: 体制切换检测
    btc_regime = bus.get('btc_regime', '')
    last_regime = bus.get('last_btc_regime', btc_regime)
    if btc_regime and last_regime and btc_regime != last_regime:
        events.append({
            'type': 'regime_change',
            'msg': f'⚡体制切换: {last_regime}→{btc_regime}',
            'assign': '#16体制+#0Commander',
            'priority': 'P0',
            'ts': now,
        })

    # E2: GEX ZF穿越（dist绝对值<0.5%=极近临界）
    gex_dist = abs(float(bus.get('btc_gex_dist', 99) or 99))
    if gex_dist < 0.5:
        events.append({
            'type': 'gex_zf_cross',
            'msg': f'⚡GEX临界: dist={gex_dist:.2f}%<0.5% ZF即将穿越',
            'assign': '#17哨兵',
            'priority': 'P0',
            'ts': now,
        })

    # E3: OOM风险（RAM<900MB）
    try:
        with open('/proc/meminfo') as _f:
            mem_avail = int([l for l in _f if 'MemAvailable' in l][0].split()[1]) // 1024
        if mem_avail < 900:
            events.append({
                'type': 'oom_risk',
                'msg': f'🔴OOM风险: RAM={mem_avail}MB<900MB',
                'assign': '#21 SRE',
                'priority': 'P0',
                'ts': now,
            })
    except Exception: pass

    # E4: HCME失效检测
    fc_n = int(bus.get('btc_fc_n', -1) or -1)
    if fc_n == 0:
        events.append({
            'type': 'hcme_no_data',
            'msg': '⚠️S11 HCME: n_similar=0 案例库可能失效',
            'assign': '#4量研+#23记忆',
            'priority': 'P1',
            'ts': now,
        })

    # E5: 字段契约失败
    p0_missing = int(bus.get('contract_p0_missing', 0) or 0)
    if p0_missing > 0:
        events.append({
            'type': 'contract_fail',
            'msg': f'🔴字段契约P0缺失{p0_missing}个',
            'assign': '#3数工',
            'priority': 'P0',
            'ts': now,
        })

    return events

def run():
    now = time.time()
    _log("Commander启动 · 22员工汇总")

    # 1. 刷新总线
    subprocess.run(['python3', str(BASE/'scripts'/'brahma_team_bus.py')],
                   capture_output=True, timeout=30)

    # 2. 读取总线
    bus = {}
    if BUS_PATH.exists():
        try: bus = json.loads(BUS_PATH.read_text())
        except Exception: pass

    # 3. 员工考核
    scores = score_all_employees(bus, now)
    avg = sum(scores.values()) / len(scores)
    _log(f"员工考核: 平均{avg:.1f}/10 共{len(scores)}人")

    # 4. 生成最终策略
    strategy = generate_final_strategy(bus)
    _log(f"策略生成: BTC RR={strategy['btc']['rr']:.2f} ETH RR={strategy['eth']['rr']:.2f}")

    # 4b. [Directing Agents] 事件驱动调度
    events = event_dispatch(bus)
    if events:
        _log(f"⚡事件调度: {len(events)}个事件")
        p0_events = [e for e in events if e.get('priority') == 'P0']
        if p0_events:
            evt_lines = ["⚡ [Commander事件调度]"]
            for e in p0_events:
                evt_lines.append(f"  {e['msg']} → 派遣{e['assign']}")
            _push('\n'.join(evt_lines))

    # 5. 保存状态
    state = {
        'ts': now,
        'scores': scores,
        'strategy': strategy,
        'avg_score': avg,
        'events': events,
    }
    CMD_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2))

    # 6. 推送最终策略
    # 冷却：20min内不重复推送相同方向
    last_state = {}
    if CMD_STATE.exists():
        try: last_state = json.loads(CMD_STATE.read_text())
        except Exception: pass

    last_push = float(last_state.get('last_push_ts', 0))
    if now - last_push > 1200:  # 20min冷却
        msg = format_push(strategy, scores)
        ok = _push(msg)
        if ok:
            state['last_push_ts'] = now
            CMD_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2))
            _log(f"最终策略推送✅ {len(msg)}字")
        else:
            _log("推送❌")
    else:
        _log(f"冷却中({(now-last_push)/60:.0f}min < 20min), 跳过推送")

    _log("Commander完成")

if __name__ == '__main__':
    # --dry-run 仅输出不推送
    import sys as _sys
    if '--dry-run' in _sys.argv:
        bus = json.loads(BUS_PATH.read_text()) if BUS_PATH.exists() else {}
        subprocess.run(['python3', str(BASE/'scripts'/'brahma_team_bus.py')],
                       capture_output=True, timeout=30)
        bus = json.loads(BUS_PATH.read_text()) if BUS_PATH.exists() else {}
        scores = score_all_employees(bus, time.time())
        strategy = generate_final_strategy(bus)
        print(format_push(strategy, scores))
        print(f"\n员工考核明细:")
        for k, v in sorted(scores.items(), key=lambda x: x[1]):
            bar = '█'*v + '░'*(10-v)
            icon = '✅' if v>=7 else '⚠️' if v>=5 else '❌'
            print(f"  {icon} {k:12} {bar} {v}/10")
    else:
        run()
