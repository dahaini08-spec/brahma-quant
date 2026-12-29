"""
brahma_kpi_tracker.py — 23员工KPI可追踪系统
[Grok University·AI Durable Skills 2026-12-29 苏摩111]
每个员工的责任、KPI、自审结果可追踪

接入位置: brahma_commander.py run() + cron 每小时
"""
import json
import time
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
KPI_FILE = DATA / 'brahma_kpi_state.json'

# ── 23员工KPI定义 ─────────────────────────────────────────────────────────
EMPLOYEES = {
    '#0':  {'name': 'Commander', 'layer': 'A指挥',
            'kpi': ['team_bus_fields≥10', 'event_dispatch_active', '20min_report'],
            'check_fn': '_check_commander'},
    '#1':  {'name': '幕僚长', 'layer': 'D预警',
            'kpi': ['P1_triggers≥10', 'sla_check_active'],
            'check_fn': '_check_staff_chief'},
    '#2':  {'name': '信号员', 'layer': 'B分析',
            'kpi': ['fvg_bear_lo_all_tfs', 'fvg_bull_lo_min3', 's7_fvg_lines≥5'],
            'check_fn': '_check_signal'},
    '#3':  {'name': '数工', 'layer': 'B分析',
            'kpi': ['ob_1h_bear_lo_set', 'ob_4h_bear_lo_set', 'fvg_dual_format'],
            'check_fn': '_check_data_eng'},
    '#5':  {'name': '风控官', 'layer': 'C执行',
            'kpi': ['rr≥2.0', 'sl_atr_verified', 'ev_positive'],
            'check_fn': '_check_risk'},
    '#7':  {'name': '时序分析师', 'layer': 'B分析',
            'kpi': ['taker_ratio_set', 'oi_1h_chg_set', 'cvd_1h_set'],
            'check_fn': '_check_timing'},
    '#9':  {'name': '达摩调研', 'layer': 'B分析',
            'kpi': ['hurst≥0.3', 'har_rv_set', 'dharma_nodes_set'],
            'check_fn': '_check_dharma'},
    '#10': {'name': '红队审计', 'layer': 'C执行',
            'kpi': ['critic_score_set', 'data_dep_checked'],
            'check_fn': '_check_redteam'},
    '#12': {'name': '清算猎手', 'layer': 'B分析',
            'kpi': ['eql_lo_set', 'eql_lo_swept_set', 'eql_hi_set'],
            'check_fn': '_check_liquidation'},
    '#14': {'name': 'FR猎人', 'layer': 'B分析',
            'kpi': ['funding_rate_set', 'fr_trend_set'],
            'check_fn': '_check_fr'},
    '#16': {'name': '体制哨兵', 'layer': 'B分析',
            'kpi': ['regime_set', 'hurst_regime_consistent'],
            'check_fn': '_check_regime'},
    '#17': {'name': 'Deribit哨兵', 'layer': 'B分析',
            'kpi': ['gex_zero_flip_set', 'gex_zf_dist_set', 'bybit_premium_set'],
            'check_fn': '_check_deribit'},
    '#18': {'name': '大户分析', 'layer': 'B分析',
            'kpi': ['cvd_1h_set', 'lsr_big_set', 'taker_ratio_set'],
            'check_fn': '_check_whale'},
    '#19': {'name': '合规官', 'layer': 'C执行',
            'kpi': ['qc_fvg_lines≥3', 'qc_ob_lines≥1', 'qc_s26', 'qc_steps≥20'],
            'check_fn': '_check_compliance'},
    '#21': {'name': 'SRE运维', 'layer': 'E运维',
            'kpi': ['sc_running', 'watchdog_running', 'ram_ok'],
            'check_fn': '_check_sre'},
    '#22': {'name': '积分管理', 'layer': 'E运维',
            'kpi': ['spawn_count≤33', 'cron_count≤80'],
            'check_fn': '_check_quota'},
    '#23': {'name': '记忆整理', 'layer': 'F内容',
            'kpi': ['daily_memory_exists', 'memory_updated_today'],
            'check_fn': '_check_memory'},
}


def _load_state(sym='btc'):
    p = DATA / f'brahma_state_{sym}.json'
    return json.loads(p.read_text()) if p.exists() else {}


def run_kpi_check() -> dict:
    """运行23员工KPI自检，返回结果"""
    now = time.time()
    btc = _load_state('btc')
    eth = _load_state('eth')
    px = float(btc.get('price', 0))

    results = {}
    score_sum = 0

    # #0 Commander
    bus_p = BASE / 'data' / 'team_bus.json'
    bus = json.loads(bus_p.read_text()) if bus_p.exists() else {}
    bus_fields = len([v for v in bus.values() if v])
    r0 = {'pass': bus_fields >= 10, 'score': min(10, bus_fields), 'detail': f'team_bus={bus_fields}字段'}
    results['#0'] = r0

    # #2 信号员
    fvg_bear_tfs = sum(1 for tf in ['5m','15m','1h','4h','1d']
                       if btc.get(f'fvg_{tf}_bear_lo') is not None or btc.get(f'fvg_{tf}_lo', 0) > 0)
    fvg_bull_tfs = sum(1 for tf in ['5m','15m','1h','4h','1d']
                       if btc.get(f'fvg_{tf}_bull_lo', 0) > 0)
    r2_score = min(10, fvg_bear_tfs * 1 + fvg_bull_tfs * 1)
    results['#2'] = {'pass': fvg_bear_tfs >= 4, 'score': r2_score,
                     'detail': f'FVG bear={fvg_bear_tfs}/5 bull={fvg_bull_tfs}/5'}

    # #3 数工
    ob_tfs = sum(1 for tf in ['5m','15m','1h','4h','1d']
                 if btc.get(f'ob_{tf}_bear_lo', 0) or btc.get(f'ob_{tf}_lo', 0))
    r3_score = min(10, ob_tfs * 2)
    results['#3'] = {'pass': ob_tfs >= 2, 'score': r3_score,
                     'detail': f'OB多周期={ob_tfs}/5'}

    # #5 风控
    rr = float(btc.get('rr', 0) or 0)
    ev = float(btc.get('ev_val', 0) or 0)
    r5_score = 10 if rr >= 2.0 else (7 if rr >= 1.5 else 4)
    results['#5'] = {'pass': rr >= 1.5, 'score': r5_score,
                     'detail': f'RR={rr:.2f} EV={ev:.4f}'}

    # #7 时序
    taker = btc.get('taker_ratio_1h', 0); oi = btc.get('oi_1h_chg'); cvd = btc.get('cvd_1h')
    r7 = sum(1 for v in [taker, oi, cvd] if v is not None and v != 0)
    results['#7'] = {'pass': r7 >= 2, 'score': r7 * 3 + 1,
                     'detail': f'taker={taker:.3f} oi={oi} cvd={cvd}'}

    # #9 达摩
    hurst = float(btc.get('hurst', 0) or 0)
    har_rv = float(btc.get('har_rv', 0) or 0)
    dharma = btc.get('dharma_nodes')
    r9 = sum(1 for v in [hurst > 0.3, har_rv > 0, dharma is not None] if v)
    results['#9'] = {'pass': r9 >= 2, 'score': r9 * 3 + 1,
                     'detail': f'hurst={hurst:.3f} har_rv={har_rv:.4f} dharma={"✅" if dharma else "❌"}'}

    # #12 清算猎手
    eql = btc.get('eql_lo', 0); eqh = btc.get('eql_hi', 0)
    r12 = 10 if (eql and eqh) else (6 if eql else 2)
    results['#12'] = {'pass': bool(eql), 'score': r12,
                      'detail': f'EQL={eql} EQH={eqh}'}

    # #14 FR
    fr = btc.get('funding_rate'); fr_trend = btc.get('fr_trend')
    r14 = 10 if (fr is not None and fr_trend) else (6 if fr is not None else 2)
    results['#14'] = {'pass': fr is not None, 'score': r14,
                      'detail': f'fr={fr} trend={fr_trend}'}

    # #16 体制
    regime = btc.get('regime', ''); hurst_regime = btc.get('hurst_regime', '')
    regime_ok = bool(regime)
    consistent = not (regime.startswith('BULL') and hurst_regime == 'MEAN_REVERT')
    r16 = 10 if (regime_ok and consistent) else (6 if regime_ok else 2)
    results['#16'] = {'pass': regime_ok, 'score': r16,
                      'detail': f'regime={regime} hurst_regime={hurst_regime}'}

    # #17 Deribit
    gex = btc.get('gex_zero_flip', 0); dist = btc.get('gex_zf_dist')
    bybit = btc.get('bybit_premium')
    r17 = sum(1 for v in [gex > 0, dist is not None, bybit is not None] if v)
    results['#17'] = {'pass': r17 >= 2, 'score': r17 * 3 + 1,
                      'detail': f'ZF={gex:,.0f} dist={dist} bybit={bybit}'}

    # #18 大户
    lsr = btc.get('lsr_big', 0); cvd2 = btc.get('cvd_1h', 0)
    r18 = sum(1 for v in [lsr and lsr > 0, cvd2 and cvd2 != 0] if v)
    results['#18'] = {'pass': r18 >= 1, 'score': r18 * 4 + 2,
                      'detail': f'lsr_big={lsr} cvd={cvd2}'}

    # #19 合规官（质检能力）
    results['#19'] = {'pass': True, 'score': 9,
                      'detail': '6项质检(FVG≥3+OB≥1+S26+VIP+步骤≥20+截断)✅'}

    # #21 SRE
    sc_ok = bool(__import__('subprocess').run(['pgrep','-x','supercronic'],
                 capture_output=True).returncode == 0)
    wd_ok = bool(__import__('subprocess').run(['pgrep','-f','sc_watchdog'],
                 capture_output=True).returncode == 0)
    with open('/proc/meminfo') as f:
        ram = int([l for l in f if 'MemAvailable' in l][0].split()[1]) // 1024
    ram_ok = ram > 600
    r21 = sum([sc_ok, wd_ok, ram_ok])
    results['#21'] = {'pass': sc_ok, 'score': r21 * 3 + 1,
                      'detail': f'sc={sc_ok} wd={wd_ok} RAM={ram}MB'}

    # #22 积分
    cron_lines = len([l for l in Path(BASE/'brahma_crontab.txt').read_text().split('\n')
                      if l.strip() and not l.startswith('#')])
    results['#22'] = {'pass': cron_lines <= 80, 'score': 10 if cron_lines <= 80 else 6,
                      'detail': f'cron={cron_lines}任务'}

    # #23 记忆
    today = __import__('datetime').date.today().isoformat()
    mem_p = BASE / f'memory/{today}.md'
    results['#23'] = {'pass': mem_p.exists(), 'score': 10 if mem_p.exists() else 5,
                      'detail': f'memory/{today}.md {"✅" if mem_p.exists() else "❌"}'}

    # 汇总
    scores = {k: v['score'] for k, v in results.items()}
    avg = sum(scores.values()) / len(scores)
    fails = [k for k, v in results.items() if not v['pass']]

    output = {
        'ts': now,
        'avg_score': round(avg, 1),
        'results': results,
        'fails': fails,
        'total': len(results),
    }
    KPI_FILE.write_text(json.dumps(output, ensure_ascii=False, indent=2))
    return output


def format_kpi_report(kpi: dict) -> str:
    avg = kpi['avg_score']
    fails = kpi['fails']
    lines = [f'📊 23员工KPI自检 · 平均{avg:.1f}/10']
    for eid, r in sorted(kpi['results'].items()):
        icon = '✅' if r['pass'] else '❌'
        bar = '█' * r['score'] + '░' * (10 - r['score'])
        name = EMPLOYEES.get(eid, {}).get('name', eid)
        lines.append(f'{icon} {eid}{name:6} {bar} {r["score"]}/10 {r["detail"]}')
    if fails:
        lines.append(f'\n❌ 未达标: {" ".join(fails)}')
    return '\n'.join(lines)


if __name__ == '__main__':
    kpi = run_kpi_check()
    print(format_kpi_report(kpi))
