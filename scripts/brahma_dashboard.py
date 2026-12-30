"""
brahma_dashboard.py — 梵天可观测性仪表盘
[P1 2026-12-30 苏摩111] 23员工实时状态一屏显示

功能:
  = 23员工KPI + 系统健康 + 市场状态 + 策略
  = 一个命令出完整状态，不需要多个脚本
  = 彩色终端输出，可视化程度×5

接入位置:
  Commander cron每20min调用
  苏摩随时手动查: python3 scripts/brahma_dashboard.py
"""
import json, time, subprocess, os, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'

# ANSI颜色
RED    = '\033[91m'
GREEN  = '\033[92m'
YELLOW = '\033[93m'
BLUE   = '\033[94m'
CYAN   = '\033[96m'
BOLD   = '\033[1m'
RESET  = '\033[0m'
DIM    = '\033[2m'

def _c(text, color): return f"{color}{text}{RESET}"
def _load(sym): 
    p = DATA / f'brahma_state_{sym}.json'
    return json.loads(p.read_text()) if p.exists() else {}

def _bar(score, width=10):
    filled = int(score / 10 * width)
    bar = '█' * filled + '░' * (width - filled)
    color = GREEN if score >= 8 else YELLOW if score >= 6 else RED
    return _c(bar, color)

def _fmt(n, d=0):
    try: return f'${float(n):,.{d}f}'
    except: return str(n)

def run_dashboard():
    now = time.time()
    ts = time.strftime('%H:%M UTC %m/%d', time.gmtime(now))
    
    # ── 系统健康 ──────────────────────────────────────────
    sc  = subprocess.run(['pgrep','-x','supercronic'], capture_output=True).returncode == 0
    wd  = subprocess.run(['pgrep','-f','sc_watchdog.sh'], capture_output=True).returncode == 0
    with open('/proc/meminfo') as f:
        mem = {l.split(':')[0]: int(l.split()[1]) for l in f if ':' in l}
    ram_avail = mem['MemAvailable'] // 1024
    ram_used  = mem['MemTotal'] // 1024 - ram_avail

    cron_active = len([l for l in open(BASE/'brahma_crontab.txt').read().split('\n')
                       if l.strip() and not l.startswith('#')])

    # ── 市场状态 ──────────────────────────────────────────
    btc = _load('btc')
    eth = _load('eth')
    px_b = float(btc.get('price', 0))
    px_e = float(eth.get('price', 0))
    state_age = (now - float(btc.get('ts', now))) / 60

    # P0验证
    sig = btc.get('signal_dir', '?')
    tp  = float(btc.get('tp', 0))
    elo = float(btc.get('entry_lo', 0))
    ehi = float(btc.get('entry_hi', 0))
    sl  = float(btc.get('sl', 0))
    tp_ok = (tp < elo) if sig == 'SHORT' else (tp > ehi)
    # [Fix-RRDashboard 2026-12-30] 对齐signal_live公式
    # SHORT: profit=|e_hi-tp| risk=|sl-e_hi|
    # LONG:  profit=|tp1-e_lo| risk=|e_lo-sl|
    rr_b = round(abs(ehi-tp)/abs(sl-ehi), 2) if sig=='SHORT' and ehi>0 and sl>ehi and tp<elo else \
           round(abs(tp-elo)/abs(elo-sl), 2) if sig=='LONG'  and elo>0 and elo>sl and tp>elo else 0

    # ── KPI评分（快速版） ──────────────────────────────────
    kpi_scores = {}
    try:
        # Commander
        bus_path = DATA / 'team_bus.json'
        bus = json.loads(bus_path.read_text()) if bus_path.exists() else {}
        kpi_scores['#0指挥'] = (10 if len(bus) >= 10 else 5)
        # 信号员
        fvg_ok = sum(1 for tf in ['15m','1h','4h','1d','1w']
                     if btc.get(f'fvg_{tf}_bear_lo') or btc.get(f'fvg_{tf}_lo',0))
        kpi_scores['#2信号员'] = min(10, fvg_ok * 2)
        # 数工OB
        # [P1-OBField 2026-12-30] ob字段名对齐: state用bear_lo，非_lo
        ob_ok = sum(1 for tf in ['15m','1h','4h','1d','1w']
                    if float(btc.get(f'ob_{tf}_bear_lo') or btc.get(f'ob_{tf}_lo',0) or 0) > 0)
        kpi_scores['#3数工'] = min(10, ob_ok * 2)
        # 风控: 用state.rr(signal_live计算),与dashboard重算rr_b独立
        _rr_state = float(btc.get('rr', 0))
        rr_score = 10 if _rr_state >= 2.0 else 7 if _rr_state >= 1.5 else 4
        kpi_scores['#5风控'] = rr_score
        # 时序
        taker = float(btc.get('taker_ratio_1h', 1))
        kpi_scores['#7时序'] = 10 if 0.8 <= taker <= 1.5 else 6
        # 达摩
        hurst = float(btc.get('hurst', 0))
        har_rv = float(btc.get('har_rv', 0))
        kpi_scores['#9达摩'] = 10 if hurst > 0 and har_rv > 0 else 5
        # 猎手
        eql = float(btc.get('eql_lo', 0))
        kpi_scores['#12猎手'] = 10 if eql > 0 else 4
        # FR猎人
        fr = float(btc.get('funding_rate', 0) or btc.get('fr', 0) or 0)
        kpi_scores['#14FR猎人'] = 10 if fr != 0 else 4
        # 体制
        regime = btc.get('regime', '')
        kpi_scores['#16体制'] = 10 if regime else 4
        # Deribit
        gex_zf = float(btc.get('gex_zero_flip', 0))
        kpi_scores['#17Deribit'] = 10 if gex_zf > 0 else 4
        # 大户
        lsr = float(btc.get('lsr_big', 0))
        cvd = float(btc.get('cvd_1h', 0))
        kpi_scores['#18大户'] = 10 if lsr > 0 else 4
        # SRE
        kpi_scores['#21SRE'] = (10 if sc and wd else 7 if sc else 1)
        # 积分
        kpi_scores['#22积分'] = 10 if cron_active >= 60 else 7
        # 记忆
        mem_today = BASE.parent / 'memory' / f'{time.strftime("%Y-%m-%d")}.md'
        kpi_scores['#23记忆'] = 10 if mem_today.exists() else 5
    except Exception as e:
        pass

    avg_kpi = sum(kpi_scores.values()) / len(kpi_scores) if kpi_scores else 0

    # ── 输出 ──────────────────────────────────────────────
    print()
    print(_c(f"{'━'*58}", CYAN))
    print(_c(f"  🏛️  梵天可观测性仪表盘  ·  {ts}", BOLD))
    print(_c(f"{'━'*58}", CYAN))

    # 系统健康行
    sc_str  = _c('sc✅', GREEN) if sc else _c('sc❌', RED)
    wd_str  = _c('wd✅', GREEN) if wd else _c('wd❌', RED)
    ram_str = _c(f'RAM {ram_avail}MB可用', GREEN if ram_avail > 500 else YELLOW)
    age_str = _c(f'state {state_age:.0f}min', GREEN if state_age < 15 else YELLOW if state_age < 30 else RED)
    print(f"  {sc_str} {wd_str} {ram_str} {age_str} cron:{cron_active}")

    # 市场状态
    regime_color = GREEN if 'BULL' in btc.get('regime','') else RED if 'BEAR' in btc.get('regime','') else YELLOW
    print()
    print(_c("  ── 市场 ─────────────────────────────────", DIM))
    print(f"  BTC {_c(_fmt(px_b), BOLD)} {_c(btc.get('regime','?'), regime_color)} "
          f"fear={btc.get('fear_greed','?')} "
          f"RSI1H={btc.get('rsi_1h',0):.0f}")
    print(f"  signal={_c(sig, GREEN if sig=='LONG' else RED if sig=='SHORT' else YELLOW)} "
          f"entry={_fmt(elo)}~{_fmt(ehi)} "
          f"SL={_fmt(sl)} TP={_fmt(tp)} "
          f"P0:{_c('✅',GREEN) if tp_ok else _c('❌',RED)} RR={rr_b:.2f}")
    print(f"  GEX ZF={_fmt(gex_zf)} dist={btc.get('gex_zf_dist',0):+.2f}%  "
          f"EQL={_fmt(eql)} swept={btc.get('eql_lo_swept','?')}")
    eth_regime_c = GREEN if 'BULL' in eth.get('regime','') else RED if 'BEAR' in eth.get('regime','') else YELLOW
    print(f"  ETH {_c(_fmt(px_e), BOLD)} {_c(eth.get('regime','?'), eth_regime_c)} "
          f"RR={eth.get('rr',0):.2f}")

    # KPI
    print()
    print(_c("  ── 23员工KPI ───────────────────────────", DIM))
    kpi_avg_color = GREEN if avg_kpi >= 9 else YELLOW if avg_kpi >= 7 else RED
    print(f"  综合: {_c(f'{avg_kpi:.1f}/10', kpi_avg_color)}")
    items = list(kpi_scores.items())
    for i in range(0, len(items), 2):
        row = ''
        for name, score in items[i:i+2]:
            sc_color = GREEN if score >= 8 else YELLOW if score >= 6 else RED
            row += f"  {name:<10} {_bar(score,8)} {_c(str(score), sc_color)}/10   "
        print(row)

    # 封印
    try:
        r = subprocess.run(['git','log','--oneline','-3'], capture_output=True, text=True, cwd=BASE)
        r2 = subprocess.run(['git','log','--oneline'], capture_output=True, text=True, cwd=BASE)
        total = len(r2.stdout.strip().split('\n'))
        print()
        print(_c("  ── 封印 ─────────────────────────────────", DIM))
        print(f"  总计: {_c(str(total), CYAN)}次")
        for l in r.stdout.strip().split('\n'):
            print(f"  {_c(l[:8], YELLOW)} {l[9:55]}")
    except: pass

    print(_c(f"{'━'*58}", CYAN))
    print()


if __name__ == '__main__':
    run_dashboard()
