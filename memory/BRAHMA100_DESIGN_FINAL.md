# 梵天100 最终设计方案 v3.0
时间：2026-12-09 12:15 UTC
版本：三方联合评审+多模型深度推理+压力测试10/10 ✅

---

## 一、根因诊断（量化数据）

| 文件 | 行数 | 嵌套 | 补丁处 | EV相关 |
|------|------|------|--------|--------|
| brahma_manual_analysis.py | 6168 | 12层 | 290处 | 13行 |
| brahma_state_refresh.py   | 3425 | 12层 | 166处 | 14行 |
| brahma_output_template.py | 1655 |  9层 |  97处 | 36行 |
| brahma_read_analysis.py   |  971 |  8层 | 118处 |  7行 |

**5大死结：**
1. 单文件巨石（334KB）：所有逻辑混在一个文件，补丁叠加无穷尽
2. VIP卡片8分支：output_template里8个独立分支，修一处漏另一处
3. EV守卫v1→v4散落4处：每次修复都产生新绕过路径
4. 状态文件282字段：87%是冗余/None，读写混乱
5. 重启146次/天：session历史过长→gateway超时→cron中断→推送丢失

---

## 二、梵天100 核心架构（单一数据流）

```
DataBus层 → 计算层 → 渲染层 → 验证层 → 推送层
  (数据)     (逻辑)   (格式)   (检验)   (IO)
```

### 文件结构（新建5个，不动主链）

```
scripts/
├── brahma_data_bus.py      # Layer A: 数据接口（38核心字段）
├── brahma_12steps.py       # Layer B: D0~D10计算引擎
├── brahma_renderer.py      # Layer C: 唯一宪法格式渲染出口
├── brahma_validator.py     # Layer D: 推送前验证门控
└── brahma_push.py          # Layer E: 统一推送（已有，整合）

data/
└── brahma_constitution.yaml  # 宪法模版（唯一，不在Python里）
```

### 核心设计原则

**原则1：单一EV守卫出口**
```python
# brahma_renderer.py 第1行
def render(result: AnalysisResult) -> str:
    if result.ev_final < 0:
        return _render_wait(result)   # 唯一WAIT出口
    if result.signal == 'SHORT':
        return _render_short(result)  # 唯一SHORT出口
    if result.signal == 'LONG':
        return _render_long(result)   # 唯一LONG出口
    return _render_wait(result)
```

**原则2：DataBus不可变对象（38字段）**
```python
@dataclass(frozen=True)
class DataBus:
    sym: str; price: float
    signal: str; regime: str; score: float; align: int
    ev_pct: float; ev_val: float
    entry_lo: float; entry_hi: float; sl: float; tp1: float; rr: float
    fvg_consensus: str; fvg_magnet: float
    liq_wall: float; liq_pool: float
    gex: float; gex_zf: float
    cvd_1h: float; oi_signal: str; lsr_retail: float
    atr_1h: float; atr_4h: float; hurst: float
    rsi_1h: float; rsi_4h: float; rsi_1d: float
    # ... 共38字段，无None，有默认值
```

**原则3：宪法模版YAML化**
```yaml
# brahma_constitution.yaml
vip_wait:  "🟡 暂无布局｜EV={ev:.3f}%，等EV转正"
vip_long:  "🟢 多单｜挂单区 ${entry_lo}~${entry_hi}"
vip_short: "🔴 空单｜挂单区 ${entry_lo}~${entry_hi}"
header:    "━━━ {sym} ${price} {ts} ━━━"
d0_title:  "【D0】跨市场宏观背景"
# D0~D10全部模版化，Python零字符串拼接
```

**原则4：验证层强制门控**
```python
# brahma_validator.py
def validate(text: str, data: DataBus, live_px: float) -> bool:
    checks = [
        abs(live_px - data.price) / live_px < 0.05,  # 价格偏差<5%
        all(f'【{s}】' in text for s in REQUIRED_SECTIONS), # D0~Step11全存在
        ('🟡' in text) == (data.ev_final < 0),  # EV符号一致
    ]
    return all(checks)
```

---

## 三、压力测试结果（10/10 ✅）

| 场景 | EV | 信号 | 预期 | 结果 |
|------|----|------|------|------|
| BTC EV负LONG | -0.268% | LONG | 🟡 | ✅ |
| ETH EV正SHORT | +2.222% | SHORT | 🔴 | ✅ |
| EV=0反算SHORT | +2.230% | SHORT | 🔴 | ✅ |
| EV=0反算LONG负 | -1.474% | LONG | 🟡 | ✅ |
| 距离>15% LONG | +0.500% | LONG | 🟢 | ✅ |
| EV微正SHORT | +0.001% | SHORT | 🔴 | ✅ |
| WAIT体制 | 0% | WAIT | 🟡 | ✅ |
| entry_lo=0兜底 | +1.0% | LONG | 🟢 | ✅ |
| 价格偏差>5% | +1.0% | LONG | BLOCK | ✅ |
| BTC LONG EV正 | +0.500% | LONG | 🟢 | ✅ |

---

## 四、实施计划（3阶段，不停机）

### 阶段1：防御性封装 [本周，苏摩111批准立即执行]
- [auto] 新建brahma_renderer.py（150行，唯一VIP出口）
- [auto] 新建brahma_data_bus.py（38字段标准接口）
- [auto] 新建brahma_validator.py（3项强制检查）
- [verify] smoke 17/17 + 模拟输出验证
- [gate] 切换read_analysis.py使用新renderer

### 阶段2：主链瘦身 [下周，苏摩111批准]
- brahma_manual_analysis.py 6168行→拆4个文件各<500行
- brahma_state_refresh.py 3425行→核心逻辑提取
- 状态字段 282→38（精简87%）
- supercronic cron全部走新架构

### 阶段3：老代码清退 [第3周]
- 废弃output_template.py中8个VIP分支
- 废弃read_analysis.py中兜底分支
- smoke 17/17 + 7天无重启封印
- MEMORY.md记录梵天100版本

---

## 五、关键风险与防护

| 风险 | 防护 |
|------|------|
| 新renderer引入新bug | 阶段1只做新文件，不改主链 |
| DataBus字段遗漏 | 新旧并行运行，以旧为主fallback |
| 切换期间cron中断 | 切换在维护窗口执行（凌晨UTC）|
| gateway重启打断 | 每阶段独立subagent执行 |

---

## 六、梵天100 vs 当前版本对比

| 维度 | 当前 | 梵天100 |
|------|------|---------|
| VIP卡片分支 | 8个 | 1个 |
| EV守卫位置 | 4处散落 | 1处统一 |
| 状态字段 | 282个 | 38个 |
| 单文件最大行数 | 6168行 | <500行 |
| 宪法模版位置 | 3个文件散落 | 1个yaml |
| 重启根因 | session历史过长 | 新session+subagent |
| 可测试性 | 无法单独测试 | 每层独立可测 |

---

苏摩批准「111」→ 立即执行阶段1（新建3个文件，smoke验证）
