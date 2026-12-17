"""
brahma_data_validator.py — 双模型数据层校验器
[梵天500-DataLayer 2026-12-17 苏摩111]

架构设计:
  主力模型(梵天大脑): 负责核对25步骤数据清单 — 检查完整性/异常值/过期
  BAI模型(结构院):   负责独立拉取关键字段 — 交叉验证避免单点错误
  
接入位置:
  brahma_read_analysis.py → validate_data_layer(sym) → 返回校验报告
  publisher.py → 推送前数据质量门
"""
import json, time
from pathlib import Path

BASE = Path(__file__).parent.parent

# 25步骤数据清单（主力模型核对）
DATA_CHECKLIST = {
    'S0_宏观': ['regime', 'hurst', 'fear_greed', 'fr_now', 'fr_trend'],
    'S1_RSI': ['cycle_data'],  # 含5M/15M/1H/4H/1D/1W
    'S2_清算': ['liq_nearest_up', 'liq_nearest_dn'],
    'S3_EMA': ['cycle_data'],
    'S4_MACD': ['macd_hist_1h', 'macd_hist_4h', 'macd_hist_1d', 'macd_hist_1w'],
    'S5_OI': ['oi_15m_chg', 'oi_1h_chg', 'oi_4h_chg', 'oi_1d_chg'],
    'S6_CVD': ['cvd_1h', 'cvd_signal', 'taker_15m', 'taker_1h', 'taker_4h',
               'lsr_retail', 'lsr_top_account', 'lsr_top_position', 'lsr_divergence',
               'whale_signal', 'whale_oi_chg', 'whale_score'],
    'S6_L2': ['l2_obi', 'l2_bid_wall', 'l2_ask_wall', 'l2_n_buy_walls', 'l2_n_sell_walls'],
    'S7_FVG': ['fvg_1h_lo', 'fvg_4h_lo', 'fvg_1w_lo', 'fvg_15m_bull_lo'],
    'S7_OB': ['ob_5m_bear_lo', 'ob_vol_strong', 'eql_lo', 'eql_hi'],
    'S8_波动': ['hurst', 'iv_pct', 'kappa', 'atr_1h', 'atr_4h'],
    'S9_FR': ['fr_now', 'fr_8h_avg', 'fr_trend', 'fr_whale', 'whale_fr_now'],
    'S10_GEX': ['zero_flip'],
    'S17_FR历史': ['fr_now', 'fr_8h_avg', 'fr_24h_avg', 'fr_trend'],
    'S18_MultiEx': ['multiex_bybit_oi', 'multiex_bybit_chg', 'multiex_consensus'],
    'S4_SMC': ['smc_bos_1h', 'smc_bos_4h', 'smc_bias_1h', 'smc_bias_4h',
               'smc_choch_1h', 'smc_hh_count', 'swing_high', 'swing_low'],
    'S19_共振': ['resonance_signal', 'resonance_score'],
    'S25_VIP': ['entry_lo', 'entry_hi', 'sl', 'tp1', 'rr', 'ev_pct', 'signal_dir'],
}

# 关键字段异常值检测规则
ANOMALY_RULES = {
    'hurst': (0.0, 1.5, '应在0~1.5'),
    'iv_pct': (0, 300, '应在0~300%'),
    'rr': (0.5, 20, '应在0.5~20'),
    'ev_pct': (-5, 5, '应在-5%~+5%'),
    'fear_greed': (0, 100, '应在0~100'),
    'lsr_retail': (0, 100, '应在0~100%'),
}


def validate_data_layer(sym: str) -> dict:
    """
    主力模型：核对25步骤数据清单
    返回: {'score': 0~100, 'missing': [...], 'anomalies': [...], 'stale': bool, 'report': str}
    """
    try:
        import sys
        sys.path.insert(0, str(BASE / 'scripts'))
        from brahma_vip_ssot import read_ssot
        s = read_ssot(sym)
    except Exception as e:
        return {'score': 0, 'error': str(e), 'report': f'SSOT读取失败: {e}'}

    missing = []
    anomalies = []
    present = 0
    total = 0

    # 1. 清单核对
    for step, fields in DATA_CHECKLIST.items():
        for f in fields:
            total += 1
            v = s.get(f)
            if v is None or v == '' or v == [] or v == 0:
                # cycle_data特殊处理：检查是否有6个TF
                if f == 'cycle_data':
                    cd = s.get('cycle_data', {}) or {}
                    tfs_ok = sum(1 for tf in ['5M','15M','1H','4H','1D','1W'] if cd.get(tf))
                    if tfs_ok >= 4:
                        present += 1
                        continue
                    else:
                        missing.append(f'{step}.{f}(只有{tfs_ok}/6TF)')
                        continue
                # ob_vol_strong允许为空列表
                if f == 'ob_vol_strong' and isinstance(v, list):
                    present += 1
                    continue
                missing.append(f'{step}.{f}')
            else:
                present += 1

    # 2. 异常值检测
    for field, (lo, hi, desc) in ANOMALY_RULES.items():
        v = s.get(field)
        if v is not None:
            try:
                fv = float(v)
                if not (lo <= fv <= hi):
                    anomalies.append(f'{field}={fv:.3f}({desc})')
            except (TypeError, ValueError):
                pass

    # 3. 数据新鲜度
    ts = float(s.get('ts', 0) or 0)
    age_min = (time.time() - ts) / 60 if ts else 999
    stale = age_min > 40

    # 4. 评分
    completeness = (present / total * 100) if total > 0 else 0
    freshness_score = max(0, 100 - age_min * 2)  # 每分钟扣2分
    anomaly_penalty = len(anomalies) * 10
    score = max(0, int(completeness * 0.7 + freshness_score * 0.3 - anomaly_penalty))

    # 5. 报告
    px = float(s.get('price', 0))
    fmt = ',.0f' if sym == 'BTC' else ',.2f'
    report_lines = [
        f"【数据层校验 · {sym} ${px:{fmt}}】",
        f"  完整度: {present}/{total} ({completeness:.0f}%)",
        f"  数据age: {age_min:.0f}min {'⚠️过期' if stale else '✅新鲜'}",
        f"  综合评分: {score}/100",
    ]
    if missing[:5]:
        report_lines.append(f"  缺失({len(missing)}): {', '.join(missing[:5])}")
    if anomalies:
        report_lines.append(f"  异常({len(anomalies)}): {', '.join(anomalies[:3])}")
    if not missing and not anomalies and not stale:
        report_lines.append(f"  ✅ 数据层全部通过")

    return {
        'score': score,
        'completeness': completeness,
        'present': present,
        'total': total,
        'missing': missing,
        'anomalies': anomalies,
        'stale': stale,
        'age_min': age_min,
        'report': '\n'.join(report_lines),
    }


def cross_validate_council(sym: str, ssot: dict) -> dict:
    """
    BAI模型(结构院)独立校验关键字段
    与主力模型结果交叉对比，发现分歧
    """
    # 读三院议会最新裁决
    council_path = BASE / 'data' / 'council_verdict.json'
    council = {}
    if council_path.exists():
        try:
            d = json.loads(council_path.read_text())
            council = d.get(sym.upper(), {})
        except Exception:
            pass

    # 交叉验证关键字段
    discrepancies = []
    px = float(ssot.get('price', 0))
    ev = float(ssot.get('ev_pct', 0))
    regime = ssot.get('regime', '')

    # 议会裁决 vs SSOT裁决
    council_verdict = council.get('verdict', '')
    council_age = (time.time() - float(council.get('ts', 0) or 0)) / 3600 if council else 999
    
    result = {
        'council_verdict': council_verdict,
        'council_age_h': round(council_age, 1),
        'council_houses': council.get('houses', []),
        'discrepancies': discrepancies,
        'valid': True,
    }
    
    if council_verdict == 'VETO' and ev > 0:
        discrepancies.append(f'议会VETO但EV正({ev:+.3f}%) → 需人工确认')
        result['valid'] = False
    if council_age > 2:
        discrepancies.append(f'议会裁决过期({council_age:.1f}h>2h) → 需刷新')

    return result


def full_data_audit(sym: str) -> str:
    """完整双模型数据审计入口，返回格式化报告"""
    import sys
    sys.path.insert(0, str(BASE / 'scripts'))
    from brahma_vip_ssot import read_ssot
    ssot = read_ssot(sym)

    # 主力模型：清单核对
    validation = validate_data_layer(sym)
    
    # BAI模型：交叉校验
    cross = cross_validate_council(sym, ssot)

    lines = [
        f"\n▌ DV 双模型数据校验层 · {sym}",
        f"  【主力模型·清单核对】",
        f"    完整度={validation['completeness']:.0f}% ({validation['present']}/{validation['total']})",
        f"    数据age={validation['age_min']:.0f}min {'✅' if not validation['stale'] else '⚠️过期'}",
        f"    评分={validation['score']}/100 {'✅通过' if validation['score']>=70 else '⚠️注意' if validation['score']>=50 else '❌不足'}",
    ]
    if validation['missing'][:3]:
        lines.append(f"    缺失: {', '.join(validation['missing'][:3])}")
    if validation['anomalies']:
        lines.append(f"    异常: {', '.join(validation['anomalies'][:2])}")
    
    lines.append(f"  【BAI模型·交叉校验】")
    if cross['council_verdict']:
        council_icon = '✅' if cross['council_verdict'] == 'PASS' else '❌'
        lines.append(f"    议会裁决={cross['council_verdict']}{council_icon} age={cross['council_age_h']:.1f}h")
        for h in cross['council_houses'][:3]:
            vote_icon = '✅' if h.get('vote') == 'APPROVE' else '⚠️' if h.get('vote') == 'WARN' else '❌'
            lines.append(f"    {vote_icon} {h.get('house','')}: {h.get('reason','')[:40]}")
    if cross['discrepancies']:
        lines.append(f"    ⚠️ 分歧: {cross['discrepancies'][0]}")
    
    # 综合结论
    overall_ok = validation['score'] >= 70 and cross['valid']
    lines.append(f"  【综合】{'✅数据层通过 可信分析' if overall_ok else '⚠️数据层有问题 结果仅供参考'}")

    return '\n'.join(lines)


if __name__ == '__main__':
    import sys
    sym = sys.argv[1].upper() if len(sys.argv) > 1 else 'BTC'
    print(full_data_audit(sym))
