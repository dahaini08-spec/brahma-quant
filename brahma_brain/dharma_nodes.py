#!/usr/bin/env python3
"""
dharma_nodes.py — 达摩院6节点预测验证引擎 v2.1
设计院重建 · 2026-07-09

6节点验证体系（每节点 pass/fail）:
  N1: 体制一致性 (regime alignment)
  N2: 资金费率方向 (funding_rate direction)
  N3: 多空比支撑 (LSR support)
  N4: OI方向 (open interest momentum)
  N5: 恐慌贪婪 (fear & greed)
  N6: 动量共振 (momentum consensus)

返回:
  nodes_pass: int (0-6)
  verdict: 'HIGH_CONF'(>=5) | 'PASS'(>=3) | 'WEAK'(2) | 'FAIL'(0-1)
  score_mult: float (1.05/1.0/0.85/0.0)
  detail: str
"""

def evaluate_nodes(ms: dict, signal_dir: str, fg: int = 50) -> dict:
    """
    ms: market_state dict (from ms_analyze)
    signal_dir: 'LONG' or 'SHORT'
    fg: fear & greed index (0-100, default 50)
    """
    nodes_pass = 0
    details = []
    is_long = signal_dir.upper() == 'LONG'

    try:
        # ── N1: 体制一致性 ──────────────────────────────────────────
        regime = ms.get('regime', 'CHOP_MID')
        n1 = False
        if is_long and regime in ('BULL_TREND', 'BEAR_RECOVERY', 'CHOP_MID'):
            # [P1 2026-11-27 苏摩111] 刀6: CHOP体制多单门控
            # 根因: CHOP_MID:LONG WR=0.26(n=85) 远低于随机50%，N1是系统正式认证WR=26%的低概率开仓
            # 修复: CHOP体制做多需RSI_1H<35(超卖反弹)或RSI_1H<45(宽松模式)才允许N1通过
            if regime == 'CHOP_MID':
                _rsi_1h_n1 = float((ms.get('momentum') or {}).get('rsi_1h', 50) or 50)
                # CHOP体制多单：只有RSI_1H<45才通过（超卖区/中位偏低）
                if _rsi_1h_n1 < 45:
                    n1 = True
                    details.append(f'N1_CHOP_RSI过关({_rsi_1h_n1:.0f}<45)')
                else:
                    details.append(f'N1✗_CHOP_RSI拦截({_rsi_1h_n1:.0f}≥45禁止做多 WR=26%)')
            else:
                n1 = True
        elif not is_long and regime in ('BEAR_TREND', 'BEAR_EARLY', 'CHOP_MID'):
            if regime == 'CHOP_MID':
                _rsi_1h_n1 = float((ms.get('momentum') or {}).get('rsi_1h', 50) or 50)
                # [P1 2026-11-28 苏摩111] 刀6优化: CHOP空单三档
                # 超卖(<35)禁 / 中性(35~55)条件通(需score≥120) / 超买(>55)直通
                if _rsi_1h_n1 > 55:
                    n1 = True
                    details.append(f'N1_CHOP_RSI过关({_rsi_1h_n1:.0f}>55 超买直通)')
                elif _rsi_1h_n1 >= 35:
                    n1 = True  # 允许，外部score≥120保护
                    details.append(f'N1_CHOP_SHORT_中性({_rsi_1h_n1:.0f}=35~55 需score≥120)')
                else:
                    details.append(f'N1✗_CHOP_超卖禁空({_rsi_1h_n1:.0f}<35)')
            else:
                n1 = True
        if n1 and not any('N1' in d for d in details):
            nodes_pass += 1
            details.append('N1\u2713')
        elif n1 and any('N1_CHOP_RSI\u8fc7\u5173' in d for d in details):
            nodes_pass += 1
        elif not n1 and not any('N1' in d for d in details):
            details.append('N1\u2717')

        # ── N2: 资金费率方向 ────────────────────────────────────────
        try:
            # [P0 2026-11-28 苏摩111] Fix2: funding_rate字段名适配
            # 根因: state写fr字段，N2读funding_rate=不存在→永远中性
            fr = (ms['sentiment'].get('funding_rate')
                  or ms.get('fr') or ms.get('funding')
                  or ms['sentiment'].get('fr') or 0.0)
            # 正费率 → 多头付空头，空头有利；负费率 → 空头付多头，多头有利
            n2 = (is_long and fr < 0.0005) or (not is_long and fr > -0.0005)
            if n2:
                nodes_pass += 1
                details.append('N2✓')
            else:
                details.append('N2✗')
        except Exception:
            details.append('N2?')

        # ── N3: 多空比 ──────────────────────────────────────────────
        try:
            # [P0 2026-11-28 苏摩111] Fix1: LSR字段名适配
            # 根因: state写lsr/lsr_retail，N3读long_short_ratio=不存在→永远用默认值
            lsr = (ms['sentiment'].get('long_short_ratio')
                   or ms.get('lsr_retail') or ms.get('lsr')
                   or ms['sentiment'].get('lsr') or 1.5)
            # LSR>1 → 多头偏多；做多时 LSR 不能过高（拥挤）
            if is_long:
                n3 = 0.8 <= lsr <= 2.0
            else:
                n3 = lsr > 1.2  # 多头拥挤 → 空头机会
            if n3:
                nodes_pass += 1
                details.append('N3✓')
            else:
                details.append('N3✗')
        except Exception:
            details.append('N3?')

        # ── N4: OI方向 ──────────────────────────────────────────────
        try:
            oi_mom = ms['sentiment'].get('oi_momentum', 'NEUTRAL')
            oi_chg = ms['sentiment'].get('oi_change_pct', 0.0)
            # [P0 2026-11-27 苏摩111] 刀2: N4 OI字符串扩充
            # 根因: 'LONG_BUILD'/'LONG_UNWIND'永远不在('UP','RISING')→N4系统性FAIL
            _oi_long_set  = ('UP','RISING','LONG_BUILD','INCREASING','LONG_SQUEEZE')
            _oi_short_set = ('DOWN','FALLING','LONG_UNWIND','SHORT_BUILD','DECREASING','SHORT_SQUEEZE')
            if is_long:
                n4 = oi_mom in _oi_long_set or oi_chg > 0.5
            else:
                n4 = oi_mom in _oi_short_set or oi_chg < -0.5
            if n4:
                nodes_pass += 1
                details.append('N4✓')
            else:
                details.append('N4✗')
        except Exception:
            details.append('N4?')

        # ── N5: 恐慌贪婪 ────────────────────────────────────────────
        # 极度恐慌(<25)→多头机会；极度贪婪(>75)→空头机会
        n5 = False
        if is_long and fg < 45:
            n5 = True
        elif not is_long and fg > 55:
            n5 = True
        elif 35 <= fg <= 65:
            n5 = True  # 中性区域不惩罚
        if n5:
            nodes_pass += 1
            details.append('N5✓')
        else:
            details.append('N5✗')

        # ── N6: 动量共振 ────────────────────────────────────────────
        try:
            consensus = ms['trend']['consensus']['consensus']
            if is_long:
                n6 = consensus in ('BULLISH', 'MILD_BULLISH')
            else:
                n6 = consensus in ('BEARISH', 'MILD_BEARISH')
            if n6:
                nodes_pass += 1
                details.append('N6✓')
            else:
                details.append('N6✗')
        except Exception:
            details.append('N6?')

    except Exception as e:
        return {
            'nodes_pass': 0,
            'verdict': 'ERROR',
            'score_mult': 1.0,
            'detail': f'node_err:{str(e)[:40]}'
        }

    # ── 判定 ────────────────────────────────────────────────────────
    detail_str = ' '.join(details)
    if nodes_pass >= 5:
        verdict = 'HIGH_CONF'
        score_mult = 1.0  # 主流程会额外×1.05
    elif nodes_pass >= 3:
        verdict = 'PASS'
        score_mult = 1.0
    elif nodes_pass == 2:
        verdict = 'WEAK'
        score_mult = 0.92  # [9.21苏摩设计院] 0.85→0.92 过重，42维评分已充分评估
    else:
        verdict = 'FAIL'
        score_mult = 0.0  # 主流程会-30分

    return {
        'nodes_pass': nodes_pass,
        'verdict': verdict,
        'score_mult': score_mult,
        'detail': detail_str,
    }


if __name__ == '__main__':
    # 单元测试
    ms_mock = {
        'regime': 'BEAR_TREND',
        'sentiment': {
            'funding_rate': -0.0002,
            'long_short_ratio': 1.5,
            'oi_momentum': 'DOWN',
            'oi_change_pct': -1.2,
        },
        'trend': {
            'consensus': {'consensus': 'BEARISH'},
        },
    }
    result = evaluate_nodes(ms_mock, 'SHORT', fg=68)
    print(f"节点: {result['nodes_pass']}/6  verdict={result['verdict']}  mult={result['score_mult']}")
    print(f"detail: {result['detail']}")
