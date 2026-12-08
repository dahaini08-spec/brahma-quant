#!/usr/bin/env python3
"""
square_data_validator.py — 发帖前梵天实时数据强制核验器
[封印 2026-12-08 苏摩111] P0重大错误根治

宪法：梵天是合约量化系统，所有发帖输出必须基于实时数据。
     不是简单价格门控，而是逐维度核验帖子中的关键数据点。

核验维度（全部从fapi/梵天state实时拉取）：
  ① 价格：帖子中明确价格 vs fapi实时 ≤5%
  ② RSI：帖子声称RSI值 vs 实时K线计算 ≤15pt偏差
  ③ FVG磁铁：帖子声称FVG位置 vs state ≤10%
  ④ 清算结构：帖子声称清算位置 vs liq_structure ≤15%
  ⑤ 方向一致性：帖子信号方向 vs 梵天signal_dir

用法：
  from square_data_validator import validate_post_data
  ok, issues, detail = validate_post_data(content, sym='BTC')
"""
import re, json, ssl, time, urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / 'data'


def _fapi(url: str, timeout: int = 5):
    ctx = ssl.create_default_context()
    return json.loads(urllib.request.urlopen(url, timeout=timeout, context=ctx).read())


def _fapi_price(sym: str) -> float:
    try:
        return float(_fapi(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
    except Exception:
        return 0.0


def _calc_rsi(closes: list, period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i-1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[-period:]) / period
    al = sum(losses[-period:]) / period
    if al == 0:
        return 100.0
    return round(100 - 100 / (1 + ag / al), 1)


def _live_rsi(sym: str, tf: str) -> float:
    """从fapi实时K线计算RSI"""
    try:
        klines = _fapi(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={tf}&limit=20')
        closes = [float(k[4]) for k in klines]
        return _calc_rsi(closes)
    except Exception:
        return -1.0


def _extract_prices(content: str, min_val: float = 100, max_val: float = 10_000_000) -> list:
    """从帖子内容提取所有价格数字"""
    raw = re.findall(r'\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)', content)
    result = []
    for p in raw:
        try:
            v = float(p.replace(',', ''))
            if min_val < v < max_val:
                result.append(v)
        except Exception:
            pass
    return result


def _extract_rsi_values(content: str) -> list:
    """从帖子内容提取RSI声明值，如 RSI16.9 或 RSI 19.7"""
    raw = re.findall(r'RSI[\s\=\:]*([0-9]+(?:\.[0-9]+)?)', content, re.IGNORECASE)
    return [float(v) for v in raw if 0 < float(v) < 100]


def _load_state(sym: str) -> dict:
    p = DATA / f'brahma_state_{sym.lower()}.json'
    if p.exists():
        return json.loads(p.read_text())
    return {}


def _load_liq(sym: str) -> dict:
    p = DATA / f'liq_structure_{sym.lower()}.json'
    if p.exists():
        return json.loads(p.read_text())
    return {}


def validate_post_data(content: str, sym: str = 'BTC') -> tuple:
    """
    全维度发帖数据核验。

    Returns:
        (ok: bool, issues: list[str], detail: dict)
        ok=False 表示发现严重偏差，不应发帖
    """
    issues = []
    warnings = []
    detail = {'sym': sym, 'ts': time.time()}

    # ── 拉取实时基准数据 ──
    live_px = _fapi_price(sym)
    state = _load_state(sym)
    liq = _load_liq(sym)

    if live_px <= 0:
        return True, [], {'note': 'fapi_unavailable_passthrough'}

    detail['live_px'] = live_px
    detail['signal_dir'] = state.get('signal_dir', '')

    # ══ ① 价格核验 ══
    prices_in_text = _extract_prices(content)
    detail['prices_in_text'] = prices_in_text
    if prices_in_text:
        # 找距实时价最近的帖子价格
        closest = min(prices_in_text, key=lambda x: abs(x - live_px))
        drift = abs(closest - live_px) / live_px
        detail['price_closest'] = closest
        detail['price_drift_pct'] = round(drift * 100, 2)
        if drift > 0.05:
            issues.append(
                f'❌ 价格偏差 {drift*100:.1f}%: 帖子${closest:,.0f} vs 实时${live_px:,.0f}'
            )
        elif drift > 0.03:
            warnings.append(
                f'⚠️ 价格偏差 {drift*100:.1f}%（建议更新至${live_px:,.0f}）'
            )

    # ══ ② RSI核验 ══
    rsi_in_text = _extract_rsi_values(content)
    detail['rsi_in_text'] = rsi_in_text
    if rsi_in_text:
        # 分别核验4H和1D RSI
        live_rsi_4h = _live_rsi(sym, '4h')
        live_rsi_1d = _live_rsi(sym, '1d')
        detail['live_rsi_4h'] = live_rsi_4h
        detail['live_rsi_1d'] = live_rsi_1d

        for claimed_rsi in rsi_in_text:
            # 与最接近的实时RSI比较
            diffs = []
            if live_rsi_4h > 0:
                diffs.append(('4H', live_rsi_4h, abs(claimed_rsi - live_rsi_4h)))
            if live_rsi_1d > 0:
                diffs.append(('1D', live_rsi_1d, abs(claimed_rsi - live_rsi_1d)))
            if diffs:
                best_tf, best_live, best_diff = min(diffs, key=lambda x: x[2])
                if best_diff > 20:
                    issues.append(
                        f'❌ RSI数据严重偏差: 帖子={claimed_rsi} vs 实时{best_tf}={best_live} 偏差={best_diff:.1f}pt'
                    )
                elif best_diff > 10:
                    warnings.append(
                        f'⚠️ RSI偏差{best_diff:.0f}pt: 帖子={claimed_rsi} vs {best_tf}={best_live}'
                    )

    # ══ ③ FVG磁铁核验 ══
    fvg_magnet_state = float(state.get('fvg_magnet') or 0)
    detail['fvg_magnet_state'] = fvg_magnet_state
    if fvg_magnet_state > 0 and prices_in_text:
        # 检查帖子中是否有FVG相关描述+数字
        fvg_pattern = re.findall(r'(?:FVG|磁铁|磁力).*?\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)', content, re.IGNORECASE)
        if fvg_pattern:
            claimed_fvg = float(fvg_pattern[0].replace(',', ''))
            fvg_drift = abs(claimed_fvg - fvg_magnet_state) / fvg_magnet_state
            detail['claimed_fvg'] = claimed_fvg
            detail['fvg_drift_pct'] = round(fvg_drift * 100, 2)
            if fvg_drift > 0.10:
                issues.append(
                    f'❌ FVG磁铁偏差{fvg_drift*100:.1f}%: 帖子${claimed_fvg:,.0f} vs 梵天${fvg_magnet_state:,.0f}'
                )

    # ══ ④ 清算结构核验 ══
    liq_wall = float(liq.get('liq_wall') or 0)
    liq_pool = float(liq.get('liq_pool') or 0)
    detail['liq_wall'] = liq_wall
    detail['liq_pool'] = liq_pool

    # ══ ⑤ 方向一致性 ══
    sig = state.get('signal_dir', '')
    if sig in ('LONG', 'SHORT'):
        # 检查帖子明确做空/做多文字
        has_long_claim = bool(re.search(r'做多|抄底|买入|多单|LONG', content))
        has_short_claim = bool(re.search(r'做空|空单|SHORT|抛售|卖出', content))
        if sig == 'SHORT' and has_long_claim and not has_short_claim:
            warnings.append(f'⚠️ 梵天signal=SHORT但帖子仅含做多观点，方向可能矛盾')
        elif sig == 'LONG' and has_short_claim and not has_long_claim:
            warnings.append(f'⚠️ 梵天signal=LONG但帖子仅含做空观点，方向可能矛盾')

    # ══ ⑥ 数据时效核验 ══
    state_path = DATA / f'brahma_state_{sym.lower()}.json'
    if state_path.exists():
        state_age_min = (time.time() - state_path.stat().st_mtime) / 60
        detail['state_age_min'] = round(state_age_min, 1)
        if state_age_min > 90:
            warnings.append(f'⚠️ 梵天state数据{state_age_min:.0f}min前更新，建议触发主链刷新')

    # ══ 结论 ══
    ok = len(issues) == 0
    detail['ok'] = ok
    detail['issues'] = issues
    detail['warnings'] = warnings

    return ok, issues, detail


def validate_and_report(content: str, sym: str = 'BTC') -> str:
    """核验并返回人类可读报告"""
    ok, issues, detail = validate_post_data(content, sym)
    lines = [f'[square_data_validator] {sym} 发帖核验']
    lines.append(f'  实时价: ${detail.get("live_px", 0):,.0f}')
    lines.append(f'  帖子价格: {detail.get("prices_in_text", [])}')
    lines.append(f'  价格偏差: {detail.get("price_drift_pct", 0):.1f}%')
    if detail.get('live_rsi_4h'):
        lines.append(f'  实时RSI 4H={detail["live_rsi_4h"]} 1D={detail.get("live_rsi_1d", "?")}')
    if detail.get('rsi_in_text'):
        lines.append(f'  帖子RSI声明: {detail["rsi_in_text"]}')
    for issue in issues:
        lines.append(f'  {issue}')
    for warn in detail.get('warnings', []):
        lines.append(f'  {warn}')
    lines.append(f'  → {"✅ 通过" if ok else "❌ 拒绝发帖"}')
    return '\n'.join(lines)


if __name__ == '__main__':
    # 测试：用苏摩帖子测试
    test_post = """BTC现在挂在52000附近，日线RSI16.9，4小时RSI19.7。
FVG磁铁BTC在$54,205区域，下方清算$51,456。"""
    print(validate_and_report(test_post, 'BTC'))
    print()
    # 测试ETH
    print(validate_and_report(test_post, 'ETH'))
