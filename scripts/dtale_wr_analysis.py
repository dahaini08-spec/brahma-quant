#!/usr/bin/env python3
"""
[三仓库落地 P1 2026-11-05 苏摩111] D-Tale WR矩阵交互式分析
Man Group开源工具 → 梵天WR矩阵/信号日志 → 浏览器交互式数据分析

启动后访问: http://james-bond:8050
用途：
  1. 找WR矩阵中无效维度组合（n<10的无效样本）
  2. 分析live_signal_log.jsonl的胜率分布
  3. 识别regime×direction组合的真实EV
"""
import json, sys
from pathlib import Path

BASE = Path(__file__).parent.parent

def load_wr_matrix() -> "pd.DataFrame":
    """加载WR矩阵为DataFrame"""
    import pandas as pd
    wr_f = BASE / 'data/wr_matrix_live.json'
    if not wr_f.exists():
        wr_f = BASE / 'data/wr_matrix.json'
    data = json.loads(wr_f.read_text())
    rows = []
    for key, v in data.items():
        if isinstance(v, dict):
            parts = key.split(':')
            row = {
                'regime':    parts[0] if len(parts) > 0 else key,
                'direction': parts[1] if len(parts) > 1 else '',
                'key':       key,
                'win':       int(v.get('win', 0)),
                'loss':      int(v.get('loss', 0)),
                'total':     int(v.get('total', 0)),
                'wr_pct':    round(float(v.get('wr', 0)) * 100, 2),
                'avg_rr':    round(float(v.get('avg_rr', 0)), 3),
                'ev_pct':    round(float(v.get('ev', 0)) * 100, 3),
            }
            rows.append(row)
    return pd.DataFrame(rows).sort_values('total', ascending=False)

def load_signal_log(n=500) -> "pd.DataFrame":
    """加载信号日志为DataFrame"""
    import pandas as pd
    log_f = BASE / 'data/live_signal_log.jsonl'
    if not log_f.exists():
        return pd.DataFrame()
    rows = []
    lines = log_f.read_text().strip().split('\n')
    for line in lines[-n:]:
        try:
            rows.append(json.loads(line))
        except: pass
    return pd.DataFrame(rows)

def main():
    try:
        import dtale
        import pandas as pd
    except ImportError:
        print('[dtale] 需要安装: pip install dtale pandas')
        print('[dtale] 安装后重新运行')
        sys.exit(1)

    print('[dtale] 加载WR矩阵...')
    df_wr = load_wr_matrix()
    print(f'[dtale] WR矩阵: {len(df_wr)} 行')

    print('[dtale] 加载信号日志...')
    df_sig = load_signal_log()
    print(f'[dtale] 信号日志: {len(df_sig)} 条')

    # 启动D-Tale（多数据集）
    d1 = dtale.show(df_wr, name='WR矩阵', open_browser=False)
    d2 = dtale.show(df_sig, name='信号日志', open_browser=False) if not df_sig.empty else None

    print(f'[dtale] WR矩阵看板: {d1._url}')
    if d2: print(f'[dtale] 信号日志看板: {d2._url}')
    print('[dtale] 按 Ctrl+C 退出')

    # 关键分析提示
    print()
    print('=== 分析重点 ===')
    print('1. 筛选 total < 10 的行 → 样本不足，EV不可信')
    print('2. 筛选 ev_pct < 0 的行 → 负EV维度，考虑封禁')
    print('3. 按 wr_pct 排序 → 找高WR但低total的维度')
    print('4. CHOP_MID:LONG WR应<50% → 确认当前值')

    import time
    while True:
        time.sleep(60)

if __name__ == '__main__':
    main()
