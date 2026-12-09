"""
brahma_validator.py — 推送前强制验证
梵天100 阶段1 · 2026-12-09

validate_output(text, d, live_px) -> (ok: bool, errors: list)
3项强制检查：价格偏差 / 宪法段完整性 / EV符号一致
"""


def validate_output(text: str, d: dict, live_px: float) -> tuple:
    """
    推送前3项强制检查。

    Args:
        text: 待推送的VIP卡片文本
        d:    来自 load_databus() 的38字段标准dict
        live_px: 当前实时价格（用于偏差检查）

    Returns:
        (ok: bool, errors: list[str])
        ok=True 表示所有检查通过，可以推送
        ok=False 时 errors 包含具体错误描述
    """
    errors = []

    # ══ 检查1：价格偏差 < 5% ══
    state_px = float(d.get('price', 0) or 0)
    if state_px > 0 and live_px > 0:
        pct_diff = abs(live_px - state_px) / live_px
        if pct_diff > 0.05:
            errors.append(
                f'价格偏差>{5}%: state={state_px:.1f} live={live_px:.1f} '
                f'diff={pct_diff*100:.1f}%'
            )

    # ══ 检查2：宪法段完整性（仅当文本包含宪法分析时才检查） ══
    # 如果文本是VIP卡片格式（含🌿），跳过宪法段检查
    # 如果文本是完整分析报告，则检查必要段落
    if '🌿 姓赵不宣' not in text:
        required_sections = [
            'D0', 'D1', 'D2', 'D3', 'D4', 'D5',
            'D6', 'D7', 'D8', 'D9', 'D10', 'Step11'
        ]
        missing = [s for s in required_sections if f'【{s}】' not in text]
        if missing:
            errors.append(f'缺失宪法段: {missing}')

    # ══ 检查3：EV符号一致 ══
    ev = float(d.get('ev_pct', 0) or 0)
    signal_dir = d.get('signal_dir', 'WAIT') or 'WAIT'
    has_wait = '🟡' in text
    has_signal = '🔴' in text or '🟢' in text

    if ev < 0 and not has_wait:
        errors.append(
            f'EV={ev:.3f}%负但无🟡暂无布局 — 疑似绕过EV守卫'
        )
    if signal_dir in ('WAIT', 'NONE', 'NEUTRAL', '') and has_signal and not has_wait:
        errors.append(
            f'signal_dir={signal_dir}但文本含有效信号图标 — 疑似无效信号渲染'
        )

    return len(errors) == 0, errors


def validate_databus(d: dict) -> tuple:
    """
    验证DataBus字段完整性。

    Args:
        d: 来自 load_databus() 的dict

    Returns:
        (ok: bool, errors: list[str])
    """
    errors = []
    required_fields = [
        'sym', 'price', 'signal_dir', 'ev_pct', 'ev_val',
        'entry_lo', 'entry_hi', 'sl', 'tp1', 'rr',
        'atr_1h', 'atr_4h', 'fvg_consensus', 'liq_wall', 'liq_pool',
        'gex', 'gex_zero_flip', 'cvd_1h', 'lsr_retail', 'fr',
        'hurst', 'rsi_1h', 'rsi_4h', 'rsi_1d', 'swing_high', 'swing_low',
        'ob_bull_1h_lo', 'ob_bull_1h_hi', 'ob_bull_4h_lo', 'ob_bull_4h_hi',
    ]

    # 检查字段存在
    missing = [f for f in required_fields if f not in d]
    if missing:
        errors.append(f'DataBus缺少字段: {missing}')

    # 检查无None值
    none_fields = [k for k, v in d.items() if v is None]
    if none_fields:
        errors.append(f'DataBus含None字段: {none_fields}')

    # 检查price > 0
    price = d.get('price', 0)
    if price is not None and float(price) <= 0:
        errors.append(f'price={price} 无效（需>0）')

    return len(errors) == 0, errors


if __name__ == '__main__':
    """自测：模拟各种场景"""
    print('=== brahma_validator 自测 ===\n')

    # 场景1：VIP卡片 EV负 → 🟡，价格正常
    text1 = (
        '🌿 姓赵不宣 | BTC 今日布局\n'
        '——— BTC $97000.0 ———\n'
        '🟡 暂无布局｜EV=-0.500%，等EV转正\n\n'
        '🌿 姓赵不宣 | 不是建议'
    )
    d1 = {'price': 97000.0, 'ev_pct': -0.5, 'signal_dir': 'WAIT'}
    ok1, errs1 = validate_output(text1, d1, 97200.0)
    assert ok1, f'场景1应通过: {errs1}'
    print(f'✅ 场景1 EV负+🟡: OK')

    # 场景2：EV负但无🟡 → 应报错
    text2 = (
        '🌿 姓赵不宣 | BTC 今日布局\n'
        '——— BTC $97000.0 ———\n'
        '🔴 空单｜挂单区 $97000.0~$97500.0\n'
        '🌿 姓赵不宣 | 不是建议'
    )
    d2 = {'price': 97000.0, 'ev_pct': -0.5, 'signal_dir': 'SHORT'}
    ok2, errs2 = validate_output(text2, d2, 97200.0)
    assert not ok2, '场景2应失败（EV负但无🟡）'
    print(f'✅ 场景2 EV负无🟡被拦截: {errs2}')

    # 场景3：价格偏差>5% → 应报错
    text3 = (
        '🌿 姓赵不宣 | BTC 今日布局\n'
        '——— BTC $97000.0 ———\n'
        '🟢 多单｜挂单区 $96500.0~$97000.0\n'
        '🌿 姓赵不宣 | 不是建议'
    )
    d3 = {'price': 90000.0, 'ev_pct': 1.2, 'signal_dir': 'LONG'}
    ok3, errs3 = validate_output(text3, d3, 97200.0)
    assert not ok3, '场景3应失败（价格偏差>5%）'
    print(f'✅ 场景3 价格偏差被拦截: {errs3}')

    # 场景4：DataBus完整性验证
    good_bus = {
        'sym': 'ETH', 'price': 3600.0, 'signal_dir': 'SHORT',
        'ev_pct': 1.2, 'ev_val': 43.2,
        'entry_lo': 3580.0, 'entry_hi': 3600.0,
        'sl': 3680.0, 'tp1': 3450.0, 'tp2': 3380.0, 'tp3': 0.0,
        'rr': 1.88, 'atr_1h': 50.0, 'atr_4h': 80.0,
        'fvg_consensus': 'BEAR', 'liq_wall': 3700.0, 'liq_pool': 3400.0,
        'gex': -1000.0, 'gex_zero_flip': 3650.0,
        'cvd_1h': -500.0, 'lsr_retail': 45.0, 'fr': 0.01,
        'hurst': 0.52, 'rsi_1h': 48.0, 'rsi_4h': 52.0, 'rsi_1d': 55.0,
        'swing_high': 3700.0, 'swing_low': 3400.0,
        'ob_bull_1h_lo': 3550.0, 'ob_bull_1h_hi': 3570.0,
        'ob_bull_4h_lo': 3500.0, 'ob_bull_4h_hi': 3520.0,
        'align_count': 5.0, 'score_final': 55.0, 'fvg_magnet': 3620.0,
        'oi_1h_signal': 'BEAR', 'lsr_smart_pos': 55.0, 'taker_1h': -200.0,
        'tp3': 3300.0, 'regime': 'TREND_DOWN',
    }
    ok4, errs4 = validate_databus(good_bus)
    assert ok4, f'场景4 DataBus应通过: {errs4}'
    print(f'✅ 场景4 DataBus完整性: OK')

    print('\n✅ brahma_validator 所有场景通过')
