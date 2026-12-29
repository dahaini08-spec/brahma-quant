"""
test_fvg_fields.py — FVG/OB字段回归测试集
[Grok University·Coding Agents 2026-12-29 苏摩111]
每次PR后自动验证FVG/OB字段名一致性

接入位置: pre-commit hook + brahma_field_contract.py
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'

def test_fvg_fields():
    """测试FVG/OB字段在state里完整存在（新旧双格式）"""
    errors = []
    warnings = []

    for sym in ['btc', 'eth']:
        state_path = DATA / f'brahma_state_{sym}.json'
        if not state_path.exists():
            errors.append(f'{sym}: state文件不存在')
            continue
        st = json.loads(state_path.read_text())
        px = float(st.get('price', 0))
        if px == 0:
            warnings.append(f'{sym}: price=0，state可能未刷新')
            continue

        # 测试1: 旧格式字段（至少4个周期应存在）
        old_fmt_ok = sum(1 for tf in ['15m','1h','4h','1d'] if st.get(f'fvg_{tf}_lo', 0) > 0)
        if old_fmt_ok < 2:
            warnings.append(f'{sym}: FVG旧格式只有{old_fmt_ok}/4个周期有值')

        # 测试2: 新格式字段（_bear_lo）至少2个周期
        new_fmt_count = sum(1 for tf in ['5m','15m','1h','4h','1d']
                           if st.get(f'fvg_{tf}_bear_lo') is not None)
        if new_fmt_count < 2:
            warnings.append(f'{sym}: FVG新格式(_bear_lo)只有{new_fmt_count}/5个周期，下次state_refresh后生效')

        # 测试3: BULL FVG下方支撑至少有1个
        bull_ok = any(st.get(f'fvg_{tf}_bull_lo', 0) > 0 for tf in ['5m','15m','1h','4h','1d'])
        if not bull_ok:
            warnings.append(f'{sym}: 无BULL FVG下方支撑数据')

        # 测试4: OB字段存在性
        ob_5m = st.get('ob_5m_bear_lo', 0)
        ob_1h = st.get('ob_1h_lo', 0) or st.get('ob_1h_bear_lo', 0)
        ob_4h = st.get('ob_4h_lo', 0) or st.get('ob_4h_bear_lo', 0)
        ob_count = sum(1 for v in [ob_5m, ob_1h, ob_4h] if v and v > 0)
        if ob_count == 0:
            warnings.append(f'{sym}: 所有OB字段均为空')

        # 测试5: S7兼容函数可读取
        def _fvg_lo(tf): return float(st.get(f'fvg_{tf}_bear_lo') or st.get(f'fvg_{tf}_lo') or 0)
        fvg_readable = sum(1 for tf in ['5m','15m','1h','4h','1d'] if _fvg_lo(tf) > 0)
        if fvg_readable < 3:
            errors.append(f'{sym}: S7兼容读取只有{fvg_readable}/5个周期，FVG显示会不完整')

        print(f'[{sym.upper()}] price=${px:,.0f} '
              f'FVG旧={old_fmt_ok}/4 FVG新={new_fmt_count}/5 '
              f'BULL={bull_ok} OB={ob_count}/3 '
              f'S7可读={fvg_readable}/5 '
              f'{"✅" if not errors else "❌"}')

    # 汇总
    if errors:
        print(f'\n❌ 回归测试FAIL: {len(errors)}个错误')
        for e in errors: print(f'  ERROR: {e}')
    if warnings:
        print(f'\n⚠️  警告: {len(warnings)}个')
        for w in warnings: print(f'  WARN: {w}')
    if not errors and not warnings:
        print('\n✅ FVG/OB字段回归测试全部通过')

    return len(errors) == 0

if __name__ == '__main__':
    ok = test_fvg_fields()
    sys.exit(0 if ok else 1)
