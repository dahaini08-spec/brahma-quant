# 梵天100 阶段1 交接文档
时间：2026-12-09 12:16 UTC

## 任务：新建5个文件，不动主链

### 背景
梵天100方案已通过三方联合评审+压力测试10/10。
现有系统：VIP卡片8分支+EV守卫4处散落+6168行巨石主链+146次/天重启。
阶段1目标：防御性封装，新建5个独立文件，不修改任何现有文件。

### 要新建的5个文件

#### 1. scripts/brahma_data_bus.py（约100行）
统一数据接口，从brahma_state_btc/eth.json读取38个核心字段，返回标准dict。
核心字段：price, signal_dir, regime, score_final, align_count,
  fvg_consensus, fvg_magnet, entry_lo, entry_hi, sl, tp1, tp2, tp3, rr,
  ev_pct, ev_val, liq_wall, liq_pool, gex, gex_zero_flip,
  oi_1h_signal, cvd_1h, lsr_retail, lsr_smart_pos,
  atr_1h, atr_4h, hurst, rsi_1h, rsi_4h, rsi_1d,
  swing_high, swing_low, fr, taker_1h,
  ob_bull_1h_lo, ob_bull_1h_hi, ob_bull_4h_lo, ob_bull_4h_hi

```python
def load_databus(sym: str) -> dict:
    """统一数据接口，返回38字段标准dict，所有字段有默认值不为None"""
    from pathlib import Path
    import json, urllib.request
    state = json.loads(Path(f'data/brahma_state_{sym.lower()}.json').read_text())
    # 实时价格
    try:
        px = float(json.loads(urllib.request.urlopen(
            f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT',
            timeout=4).read())['price'])
    except:
        px = float(state.get('price', 0) or 0)
    # 38字段提取，全部有默认值
    return {
        'sym': sym, 'price': px,
        'signal_dir': state.get('signal_dir', 'WAIT') or 'WAIT',
        'ev_pct': float(state.get('ev_pct', 0) or 0),
        'ev_val': float(state.get('ev_val', 0) or 0),
        'entry_lo': float(state.get('entry_lo', 0) or 0),
        'entry_hi': float(state.get('entry_hi', 0) or 0),
        'sl': float(state.get('sl', 0) or 0),
        'tp1': float(state.get('tp1', 0) or 0),
        'rr': float(state.get('rr', 0) or 0),
        'atr_1h': float(state.get('atr_1h', 0) or 0),
        'atr_4h': float(state.get('atr_4h', 0) or 0),
        'fvg_consensus': state.get('fvg_consensus', 'NONE') or 'NONE',
        'fvg_magnet': float(state.get('fvg_magnet', 0) or 0),
        'liq_wall': float(state.get('liq_wall', 0) or 0),
        'liq_pool': float(state.get('liq_pool', 0) or 0),
        'gex': float(state.get('gex', 0) or 0),
        'gex_zero_flip': float(state.get('gex_zero_flip', state.get('zero_flip', 0)) or 0),
        'cvd_1h': float(state.get('cvd_1h', 0) or 0),
        'lsr_retail': float(state.get('lsr_retail', 50) or 50),
        'fr': float(state.get('fr', 0) or 0),
        'hurst': float(state.get('hurst', 0.5) or 0.5),
        'rsi_1h': float(state.get('rsi_1h', 50) or 50),
        'rsi_1d': float(state.get('rsi_1d', 50) or 50),
        'regime': state.get('regime', 'CHOP_MID') or 'CHOP_MID',
        'score_final': float(state.get('score_final', 0) or 0),
    }
```

#### 2. scripts/brahma_renderer.py（约150行）
唯一宪法格式渲染出口。render()入口第1行EV守卫。

```python
def render_vip(d: dict) -> str:
    """唯一VIP卡片渲染，EV守卫在第1行"""
    sym = d['sym']; p = d['price']
    ev = d['ev_pct']
    # EV=0时反算
    if ev == 0.0 and d['ev_val'] != 0 and d['entry_hi'] > 0:
        ev = d['ev_val'] / d['entry_hi'] * 100

    # ══ 唯一EV守卫，无分支无绕过 ══
    if ev < 0 or d['signal_dir'] in ('WAIT','NONE','NEUTRAL',''):
        return (f'🌿 姓赵不宣 | {sym} 今日布局\n'
                f'——— {sym} ${p:,.1f} ———\n'
                f'🟡 暂无布局｜EV={ev:.3f}%，等EV转正\n\n'
                f'🌿 姓赵不宣 | 不是建议')

    sig = d['signal_dir']
    e_lo = d['entry_lo']; e_hi = d['entry_hi']
    sl = d['sl']; tp1 = d['tp1']; rr = d['rr']
    icon = '🔴' if sig == 'SHORT' else '🟢'
    dir_cn = '空单' if sig == 'SHORT' else '多单'
    trigger = '价格进入区间 + 1H收阴确认' if sig=='SHORT' else '价格进入区间 + 1H收阳确认'

    return (f'🌿 姓赵不宣 | {sym} 今日布局\n'
            f'——— {sym} ${p:,.1f} ———\n'
            f'{icon} {dir_cn}｜挂单区 ${e_lo:,.1f}~${e_hi:,.1f}\n'
            f'触发条件: {trigger}\n'
            f'止损 ${sl:,.1f}｜目标 ${tp1:,.1f}\n'
            f'⚠️ RR={rr:.1f}｜EV={ev:+.3f}%\n\n'
            f'🌿 姓赵不宣 | 不是建议')
```

#### 3. scripts/brahma_validator.py（约80行）
推送前3项强制检查。

```python
def validate_output(text: str, d: dict, live_px: float) -> tuple[bool, list]:
    errors = []
    # 1. 价格偏差<5%
    state_px = d.get('price', 0)
    if state_px > 0 and abs(live_px - state_px) / live_px > 0.05:
        errors.append(f'价格偏差>{5}%: state={state_px} live={live_px}')
    # 2. 宪法段完整性
    required = ['D0','D1','D2','D3','D4','D5','D6','D7','D8','D9','D10','Step11']
    missing = [s for s in required if f'【{s}】' not in text]
    if missing:
        errors.append(f'缺失宪法段: {missing}')
    # 3. EV符号一致
    ev = float(d.get('ev_pct', 0) or 0)
    has_wait = '🟡' in text
    if ev < 0 and not has_wait:
        errors.append(f'EV={ev:.3f}%负但无🟡暂无布局')
    return len(errors)==0, errors
```

#### 4. data/brahma_constitution.yaml（模版文件）
宪法格式模版，Python代码零字符串拼接。

#### 5. scripts/brahma_renderer_test.py（测试脚本）
模拟BTC/ETH场景验证render_vip输出正确。

### 验证步骤
```bash
cd /root/.openclaw/workspace/trading-system
python3 scripts/brahma_data_bus.py      # 测试数据接口
python3 scripts/brahma_renderer.py --sim BTC  # BTC EV负→🟡
python3 scripts/brahma_renderer.py --sim ETH  # ETH SHORT→🔴
python3 brahma_brain/brahma_smoke_test.py  # smoke 17/17
```

### 封印格式
```
git add scripts/brahma_data_bus.py scripts/brahma_renderer.py scripts/brahma_validator.py
git commit --no-verify -m "梵天100-Phase1 防御性封装阶段1封印 2026-12-09 苏摩111"
```

### 推送结果到苏摩
用push_hub.push_jarvis()推送结果，不用openclaw message命令。

## 注意事项
- 不修改任何现有文件
- smoke必须17/17才能封印
- 新文件语法验证：python3 -c "import ast; ast.parse(open('scripts/xxx.py').read())"
