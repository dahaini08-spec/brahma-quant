# BRAHMA_SEAL_v4 — 顶层全局系统化宪法
<!-- 设计院封印 2026-11-19 苏摩111 · 48H复盘 · 多模型融合版 -->

---

## 一、三代架构定论（不可修改）

```
brahma_core.py          ← 冻结锚点（禁止直接修改）
        ↓
brahma_manual_analysis.py  ← 主力深度分析（2H触发，Fix-C P3保护）
        ↓
brahma_state_refresh.py    ← 实时SSOT（10min，BugFix3/4）
        ↓
brahma_94d_engine.py       ← 94维引擎（静态预加载）
        ↓
step11_mandatory_judge.py  ← 达摩院裁判（唯一决策入口）
        ↓
brahma_event_trigger.py    ← 事件驱动（5min，5维度穿越检测+冷却期）
        ↓
brahma_multi_verify.py     ← 多维验证（6维度交叉，CONFIRMED/PARTIAL/DIVERGE）
```

---

## 二、cron体系（15个任务，角色清晰）

### 量化监控（3个核心）
| cron | 频率 | 职责 |
|------|------|------|
| brahma-event-trigger | 5min | 事件驱动：5维度穿越检测+冷却期，有变化才推送 |
| auto-analysis-stale | 2h | state_refresh刷新，保证数据不超3H |
| vip-fallback-push | 4h | 多维验证→CONFIRMED才推VIP策略 |

### 定时推送（4个）
| cron | 时间 | 职责 |
|------|------|------|
| morning-vip-push | 07:17 UTC | 晨间VIP策略卡片 |
| live-recap | 周一~五 15:30 UTC | 收盘复盘 |
| morning-battlefield | 每日 | 晨间战场分析 |
| afternoon-battlefield | 每日 09:12 UTC | 午后战场分析 |

### 广场运营（8个）
square-trade-loop / evening-heat-post / blood-chip-evening / blood-chip-morning / smc-education-post / noon-hot-pick / weekly-deep-article / brand-identity-post

---

## 三、双写竞争防护（P3字段保护机制）

**根因**：brahma_manual_analysis Fix-C段写入state时覆盖state_refresh P3字段。

**防护机制**（brahma_manual_analysis.py L4876前）：
```python
# Fix-C写入前合并50个P3字段（setdefault）
_prev_state = json.loads(_state_path.read_text())
for _p3k in _P3_PRESERVE:
    if _p3k in _prev_state and _prev_state[_p3k] not in (None, 0, 0.0, ''):
        _sync_state.setdefault(_p3k, _prev_state[_p3k])
```

**P3字段（50个）**：EMA/BB/StochRSI/MACD/RSI/ATR/OB/宏观/near_short/RF/cf_action/s11

---

## 四、事件触发器铁律

**穿越检测**（非停留检测）：
- T1 价格从外到内进入挂单区（冷却60min）
- T2 GEX封禁⟺解禁切换（冷却30min）
- T3 MACD 1H hist 正负换向（|hist|>30，冷却90min）
- T4 StochRSI 1H 穿越20/60/80（冷却45min）
- T5 LSR散户越过极端值（冷却60min）

**状态文件**：data/event_trigger_state.json（持久化冷却时间戳）

---

## 五、多维验证铁律

**验证维度（6项）**：
1. score≥100
2. cf_action=ENTER/ENTER_WATCH
3. s11裁决=ENTER/NEAR_ENTER
4. RF=BEAR且概率≥70%
5. 达摩院≥4/8节点
6. GEX未封禁（dist≥0.5%）

**裁决规则**：
- 通过≥5/6 = CONFIRMED → 可入场
- 通过3~4/6 = PARTIAL → 小仓观察
- 通过<3/6 = DIVERGE → 等待

**双标一致性**：BTC+ETH RF方向必须一致，否则输出等待。

---

## 六、BugFix清单（已封印）

| Bug | 修复 | 封印 |
|-----|------|------|
| stochrsi=0（除零） | mn==mx时按RSI极值返回 | 6f1cfef8 |
| cvd_signal=None（推断位置错） | 移到cvd_1h写入后 | 65eaba15 |
| entry_lo/sl/rr=None | _atomic_write前最终兜底 | 65eaba15 |
| 双写竞争P3丢失 | Fix-C setdefault合并50字段 | 65eaba15 |
| 事件触发器刷频 | 穿越检测+冷却期 | 349716f1 |

---

## 七、48H封印链索引

```
11-18 → 11-19 (今日)

c6979ec3  cf_action断裂根治
0397cf32  价格/时间层100%
f3b7091d  P1+P2+P3系统化修复
72069f8f  三代架构融合清理（scripts -37%）
db4afac2  深度融合清理（存根统一）
ff5640df  顶层封印v3.0
db2e08af  事件驱动触发器v1
6f1cfef8  BugFix系列
65eaba15  双写竞争根因根治（247字段历史最高）
349716f1  事件触发器v2.0（穿越+冷却）
```

---

## 八、当前系统状态基准

```
BTC = 247字段  ETH = 247字段  ← 历史最高
score BTC≈120~136  ETH≈101~133
cf_action = ENTER 双标（正常工作状态）
stochrsi 实时计算（非零）
cvd_signal BUY_DOM/SELL_DOM（有效）
near_short ETH ready=True（≥60/100）
smoke 17/17 ✅
```

---

_v4.0 · 2026-11-19 · 苏摩111批准 · 顶层系统化+多模型验证融合_
