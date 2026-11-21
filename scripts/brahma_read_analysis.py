#!/usr/bin/env python3
"""
brahma_read_analysis.py — 梵天唯一分析读取路径
[设计院封印 2026-11-21 苏摩111]

职责：
  1. 从 auto_analysis_latest.json + brahma_state_{sym}.json 读取主链结果
  2. 格式化输出 VIP策略卡片（唯一输出格式）
  3. 若缓存过期(>3h)，提示需要重跑主链

禁止：
  × 手写临时计算脚本分析BTC/ETH
  × 直接调用fapi计算RSI/MACD等（应读state）
  × 多条路径输出不同格式

用法:
  python3 scripts/brahma_read_analysis.py              # 双标
  python3 scripts/brahma_read_analysis.py --sym BTC    # 单标
  python3 scripts/brahma_read_analysis.py --sym BTC ETH --vip  # 仅VIP格式
"""
import json, time, sys, argparse
from pathlib import Path

WORKDIR = Path(__file__).parent.parent
MAX_AGE_H = 3.0  # 超过3h认为过期

def load_state(sym: str) -> dict:
    p = WORKDIR / f'data/brahma_state_{sym.lower()}.json'
    return json.loads(p.read_text()) if p.exists() else {}

def load_aa() -> dict:
    p = WORKDIR / 'data/auto_analysis_latest.json'
    return json.loads(p.read_text()) if p.exists() else {}

def fmt_price(v, digits=0):
    if v is None or v == 0: return 'N/A'
    return f'${float(v):,.{digits}f}'

def get_field(st, *keys, default=None):
    for k in keys:
        v = st.get(k)
        if v not in (None, '', 0, 0.0, 'None'): return v
    return default

def analyze_sym(sym: str, st: dict, aa: dict, aa_age_h: float) -> dict:
    """从state+aa提取结构化信号，不做任何计算"""
    sym = sym.upper()
    steps = aa.get('cycles', {}).get(sym, {}).get('steps', {})
    fr    = aa.get('full_reports', {}).get(sym, '')

    # 核心信号
    score   = get_field(st, 'score_final', 'score', default=0)
    cf      = get_field(st, 'cf_action', default='WAIT')
    s11     = get_field(st, 'step11_verdict', default='WAIT')
    rf      = get_field(st, 'rf_signal', default='?')
    rfp     = float(get_field(st, 'rf_direction_proba', default=0) or 0)
    regime  = get_field(st, 'regime', default='?')
    dharma  = st.get('dharma_nodes', {}) or {}
    nodes   = dharma.get('nodes_pass', 0)
    verdict = dharma.get('verdict', '?')

    # 价格结构
    price   = float(get_field(st, 'price', default=0) or 0)
    gex     = float(get_field(st, 'gex_magnet_dist_pct', default=0) or 0)
    zf      = float(get_field(st, 'zero_flip', default=0) or 0)
    hurst   = float(get_field(st, 'hurst', default=0) or 0)
    rsi_1h  = float(get_field(st, 'rsi_1h', default=0) or 0)
    rsi_1d  = float(get_field(st, 'rsi_1d', default=0) or 0)
    stk     = float(get_field(st, 'stochrsi_k_1h', default=0) or 0)
    mh1     = float(get_field(st, 'macd_hist_1h', default=0) or 0)
    mh4     = float(get_field(st, 'macd_hist_4h', default=0) or 0)
    cvd     = get_field(st, 'cvd_signal', default='?')
    cvd1    = float(get_field(st, 'cvd_1h', default=0) or 0)
    oi_dir  = get_field(st, 'oi_direction', default='?')
    atr_1h  = float(get_field(st, 'atr_1h', default=0) or 0)
    fvg1    = get_field(st, 'fvg_1h', default='?')
    fvg4    = get_field(st, 'fvg_4h', default='?')
    fvgm    = float(get_field(st, 'fvg_1h_magnet', 'fvg_4h_magnet', default=0) or 0)

    # 策略参数
    ns_lo   = float(get_field(st, 'near_short_entry_lo', 'entry_lo', default=0) or 0)
    ns_hi   = float(get_field(st, 'near_short_entry_hi', 'entry_hi', default=ns_lo*1.002) or ns_lo*1.002)
    ns_sl   = float(get_field(st, 'near_short_sl', 'sl', default=0) or 0)
    ns_tp   = float(get_field(st, 'near_short_tp', 'tp1', default=0) or 0)
    ns_tp2  = float(get_field(st, 'near_short_tp2', default=0) or 0)
    ns_rr   = float(get_field(st, 'near_short_rr', 'rr', default=0) or 0)
    ready   = st.get('near_short_ready', False)
    sl_atr  = round((ns_sl - ns_lo) / atr_1h, 2) if atr_1h > 0 and ns_sl > ns_lo else 0
    dist    = (ns_lo - price) / price * 100 if ns_lo > 0 and price > 0 else 0

    # 仓位建议（铁律）
    if gex < 0.5 and nodes < 4:
        pos_pct = '2%（GEX封禁+达摩不足）'
        pos_flag = '⛔'
    elif gex < 0.5:
        pos_pct = '2.5%（GEX封禁）'
        pos_flag = '⛔'
    elif nodes < 4:
        pos_pct = f'3%（达摩院{nodes}/8）'
        pos_flag = '⚠️'
    else:
        pos_pct = '5%'
        pos_flag = '✅'

    return {
        'sym': sym, 'price': price, 'score': score, 'cf': cf, 's11': s11,
        'rf': rf, 'rfp': rfp, 'regime': regime, 'nodes': nodes, 'verdict': verdict,
        'gex': gex, 'zf': zf, 'hurst': hurst, 'rsi_1h': rsi_1h, 'rsi_1d': rsi_1d,
        'stk': stk, 'mh1': mh1, 'mh4': mh4, 'cvd': cvd, 'cvd1': cvd1,
        'oi_dir': oi_dir, 'atr_1h': atr_1h, 'fvg1': fvg1, 'fvg4': fvg4, 'fvgm': fvgm,
        'ns_lo': ns_lo, 'ns_hi': ns_hi, 'ns_sl': ns_sl, 'ns_tp': ns_tp,
        'ns_tp2': ns_tp2, 'ns_rr': ns_rr, 'sl_atr': sl_atr, 'dist': dist,
        'ready': ready, 'pos_pct': pos_pct, 'pos_flag': pos_flag,
        'steps_count': len(steps), 'aa_age_h': aa_age_h,
        'full_report_lines': len(fr.split('\n')) if isinstance(fr, str) else 0,
    }

def print_full(r: dict, NOW: str):
    sym   = r['sym']
    px    = r['price']
    score = r['score']

    # 超卖警告等级
    rsi1d = r['rsi_1d']
    if rsi1d < 15:
        rsi_warn = f'🚨历史极端超卖({rsi1d})，大反弹风险！绝不追空'
    elif rsi1d < 30:
        rsi_warn = f'⚠️超卖({rsi1d})，谨慎追空'
    else:
        rsi_warn = f'RSI 1D={rsi1d} 中性区'

    # MACD方向
    if r['mh1'] > 0 and r['mh4'] > 0:
        macd_desc = '双周期金叉，反弹进行中'
    elif r['mh1'] > 0:
        macd_desc = '1H金叉启动，4H仍下行'
    elif r['mh1'] > -50:
        macd_desc = '1H接近零轴，随时金叉'
    else:
        macd_desc = '双死叉下行，动能未止'

    gex_flag  = '✅可入场' if r['gex'] >= 0.5 else f'⛔封禁(ZF=${r["zf"]:,.0f})'
    dist_desc = f'距离{r["dist"]:+.1f}%' if r['ns_lo'] > 0 else '无策略'
    atr_flag  = f'{r["sl_atr"]:.2f}×ATR {"✅" if r["sl_atr"]>=1.5 else "⚠️偏小"}' if r['sl_atr'] > 0 else ''

    print(f"""
{'━'*56}
  {sym} {fmt_price(px,2)}  {NOW}
  来源: 梵天主链(aa_age={r['aa_age_h']:.1f}h, steps={r['steps_count']}/12)
{'━'*56}
系统信号:
  体制={r['regime']}  score={score}  Hurst={r['hurst']:.2f}
  cf={r['cf']}  s11={r['s11']}  RF={r['rf']}({r['rfp']:.0%})
  达摩院={r['nodes']}/8({r['verdict']})  GEX={r['gex']:.3f}% {gex_flag}

动量:
  RSI 1H={r['rsi_1h']}  1D={rsi1d}  → {rsi_warn}
  MACD 1H={r['mh1']:+.1f}  4H={r['mh4']:+.1f}  → {macd_desc}
  StochRSI={r['stk']}  ATR 1H={fmt_price(r['atr_1h'],0)}

筹码:
  CVD={r['cvd']}({r['cvd1']:+.0f})  OI={r['oi_dir']}
  FVG 1H={r['fvg1']}  4H={r['fvg4']}  磁铁={fmt_price(r['fvgm'],0)}

策略:
  空单区 {fmt_price(r['ns_lo'],0)}~{fmt_price(r['ns_hi'],0)}
  SL={fmt_price(r['ns_sl'],0)}  TP={fmt_price(r['ns_tp'],0)}{'→'+fmt_price(r['ns_tp2'],0) if r['ns_tp2']>0 else ''}
  RR={r['ns_rr']:.2f}  SL={atr_flag}  {dist_desc}  ready={r['ready']}
  仓位={r['pos_pct']}  {r['pos_flag']}""")

def print_vip(results: list, NOW: str):
    """输出标准VIP格式"""
    lines = [f"🌿 姓赵不宣 | BTC+ETH布局  {NOW}"]
    lines.append("━"*40)

    for r in results:
        sym = r['sym']
        px  = r['price']
        if r['ns_lo'] > 0:
            tp_str = fmt_price(r['ns_tp'],0)
            if r['ns_tp2'] > 0:
                tp_str += f"→{fmt_price(r['ns_tp2'],0)}"
            lines.append(f"——— {sym} {fmt_price(px,0)} ———")
            lines.append(f"🔴 空单｜挂单区 {fmt_price(r['ns_lo'],0)}~{fmt_price(r['ns_hi'],0)}")
            lines.append(f"止损 {fmt_price(r['ns_sl'],0)}｜目标 {tp_str}")
            lines.append(f"杠杆 5x｜仓位 {r['pos_pct']}  RR={r['ns_rr']:.2f}")
        else:
            lines.append(f"——— {sym} {fmt_price(px,0)} ———")
            lines.append(f"⏳ 暂无信号  cf={r['cf']}  score={r['score']}")

    # 警告汇总
    warns = []
    for r in results:
        if r['rsi_1d'] < 15:
            warns.append(f"RSI 1D={r['rsi_1d']}极度超卖，不追空")
        if r['gex'] < 0.5:
            warns.append(f"{r['sym']} GEX封禁⛔")
        if r['nodes'] < 4:
            warns.append(f"达摩院{r['nodes']}/8，仓位控制")
    for w in sorted(set(warns)):
        lines.append(f"⚠️ {w}")

    # 作废线
    sls = [f"{r['sym']}破{fmt_price(r['ns_sl'],0)}" for r in results if r['ns_sl'] > 0]
    if sls:
        lines.append(f"🚫 {' / '.join(sls)} 作废")
    lines.append("🌿 姓赵不宣 | 不是建议")
    print('\n'.join(lines))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--sym', nargs='+', default=['BTC','ETH'])
    parser.add_argument('--vip', action='store_true', help='仅输出VIP格式')
    args = parser.parse_args()

    aa     = load_aa()
    aa_ts  = float(aa.get('ts', 0))
    aa_age = (time.time() - aa_ts) / 3600
    NOW    = time.strftime('%H:%M UTC', time.gmtime())

    if aa_age > MAX_AGE_H:
        print(f"⚠️ 主链缓存过期({aa_age:.1f}h > {MAX_AGE_H}h)")
        print(f"   运行: python3 scripts/brahma_state_refresh.py --symbols BTC ETH --no-push")
        print(f"   或等待 auto-analysis-stale cron 自动刷新")

    results = []
    for sym in [s.upper() for s in args.sym]:
        st = load_state(sym)
        r  = analyze_sym(sym, st, aa, aa_age)
        results.append(r)
        if not args.vip:
            print_full(r, NOW)

    print()
    print_vip(results, NOW)

if __name__ == '__main__':
    main()
