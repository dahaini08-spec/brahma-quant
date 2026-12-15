# 梵天资产模块·顶层全局系统化设计
# [2026-12-15 02:00 UTC · 苏摩111 · 三方联合封印]

---

## 一、系统架构总图（轻量高效版）

```
┌─────────────────────────────────────────────────────────────┐
│                    数据采集层 (Step1~6)                      │
│  regime(176) → core_data(159) → cycle_data(290/6TF)         │
│  liq_map(268) → orderbook(162) → whale_tracker(181)         │
│                                               ↓ 写SSOT       │
├─────────────────────────────────────────────────────────────┤
│                    结构分析层 (Step7~8)                      │
│  smc_structure(391/FVG精确) → council(284/三院异构)          │
│                                               ↓ 写SSOT       │
├─────────────────────────────────────────────────────────────┤
│                    信号决策层 (Step9~11)                     │
│  signal_live(477/+quality_gate) → p2_injector → critic(213) │
│                                               ↓ 写SSOT       │
├─────────────────────────────────────────────────────────────┤
│                    质量门控层 (NEW·封印)                     │
│  quality_gate三项: Hurst>0.6 + EMA≥2/4 + Taker≥1/3         │
│  publisher读取→False时拦截推送                               │
│                                               ↓ 通过         │
├─────────────────────────────────────────────────────────────┤
│                    输出层 (Step12~13)                        │
│  manual_analysis(--symbols刷新) → publisher → renderer       │
└─────────────────────────────────────────────────────────────┘
```

---

## 二、模块资产清单（精简目标）

### 🔵 主链核心（4个·不可动·1,164行）
| 模块 | 行数 | 职责 | 状态 |
|---|---|---|---|
| brahma_event_runner.sh | 133 | 14步骤调度 | ✅封印 |
| brahma_signal_live.py | 477 | 信号+quality_gate | ✅封印 |
| brahma_vip_ssot.py | 301 | SSOT单一数据源 | ✅封印 |
| brahma_publisher.py | 253 | 发布推送+质量门控 | ✅封印 |

### 🟢 数据采集层（6个·精简版·1,236行）
| 模块 | 行数 | 职责 | 状态 |
|---|---|---|---|
| brahma_regime_live.py | 176 | 体制识别 | ✅ |
| brahma_core_data.py | 159 | 核心数据+VWAP1H | ✅ |
| brahma_cycle_data.py | 290 | 全周期5M~1W | ✅ |
| brahma_liq_map.py | 268 | 清算地图 | ✅ |
| brahma_orderbook.py | 162 | L2订单簿 | ✅ |
| brahma_whale_tracker.py | 181 | 鲸鱼大单 | ✅ |
| ~~brahma_state_refresh.py~~ | 3520 | **P1精简** 80%已被替代 | ⚠️待精简 |

### 🟡 结构分析层（5个·1,364行）
| 模块 | 行数 | 职责 | 状态 |
|---|---|---|---|
| brahma_smc_structure.py | 391 | SMC+FVG+OB | ✅ |
| brahma_council.py | 284 | AI议会三院 | ✅ |
| brahma_critic_agent.py | 213 | Critic攻防 | ✅P0修复 |
| brahma_llm_provider.py | 215 | LLM路由 | ✅ |
| brahma_p2_injector.py | 261 | P2多维融合 | ✅ |

### 🟠 分析引擎（精简目标）
| 模块 | 现状 | 目标 | 优先级 |
|---|---|---|---|
| brahma_manual_analysis.py | 6168行巨无霸 | 保留，主链用--symbols快速路径 | P1优化 |
| brahma_read_analysis.py | 1013行 | 保留，12步骤输出 | ✅ |
| brahma_renderer.py | 453行 | 保留 | ✅ |
| brahma_deep_analysis.py | 1774行 | 保留，按需调用 | ✅ |
| brahma_94d_engine.py | 825行 | 保留 | ✅ |
| brahma_output_template.py | 1694行 | 保留 | ✅ |

---

## 三、高风险模块处置方案

### 🔴 P0·立即隔离
| 模块 | 风险 | 处置 |
|---|---|---|
| auto_executor.py | 2350行绕过Critic | 停止cron调度，标记archived |
| m7_vip_monitor.py | 607行独立推送 | 停止cron，改走主链publisher |

### ⚠️ P1·本周处置
| 模块 | 风险 | 处置 |
|---|---|---|
| rsi_structure_watcher.py | 独立信号源 | 结果写SSOT而非直接推送 |
| structure_sentinel.py | 独立推送 | 改为只读监控不推送 |
| brahma_robot.py | 推送机器人 | 检查是否重复推送 |
| step11_mandatory_judge.py | 旧版达摩院 | 确认是否被调用，废弃则归档 |

---

## 四、quality_gate三项铁律（今日封印）

```python
# 入场前三项硬条件（signal_live写入，publisher读取）
quality_gate = (
    hurst > 0.6        and  # 趋势性有效（非随机游走）
    bull_ema >= 2      and  # EMA多头排列≥2/4周期
    taker_bull >= 1         # Taker至少1/3周期买方
)
# quality_gate=False → publisher直接拦截，不进入Critic
# quality_gate=True  → 进入Critic审查
# 两道闸门串联：质量门控 → Critic → 推送
```

---

## 五、12步骤神经感知系统·标准流程

```
Step1  体制(regime) ← 信息标签，不决定方向
Step2  核心数据(core_data): 价格/ATR/VWAP/OI基础
Step3  全周期(cycle_data): 5M/15M/1H/4H/1D/1W
        → RSI/Stoch/MACD/BB/EMA/VWAP/ATR/vol
Step4  清算地图(liq_map): 5层清算坐标
Step5  L2订单簿(orderbook): 买卖盘深度OBI
Step6  鲸鱼大单(whale_tracker): 大单信号
Step7  SMC结构(smc_structure): BOS/CHOCH/FVG/OB精确坐标
Step8  AI议会(council): 三院异构投票
Step9  信号生成(signal_live): EV/SL/TP/entry + quality_gate
Step10 P2融合(p2_injector): 多维数据注入SSOT
Step11 Critic(critic_agent): LLM独立攻防审查
Step12 分析刷新(manual_analysis): auto_analysis_latest刷新
Step13 发布(publisher): quality_gate→Critic→推送
```

---

## 六、五问决策树·标准输出格式

```
❶ 主力在哪里？= 清算地图+OI+LSR→主力目标位
❷ 散户在哪里？= LSR散户%+分歧pt→跟随or逆向
❸ 最省力路径？= VWAP对比+清算最近点→主力下一步
❹ 我在哪里等？= entry区间+gap%+触发条件
❺ 错了怎么办？= SL铁律(≥1.5×ATR)+RR+结构失效点
```

---

## 七、VIP策略标准格式（宪法版）

```
🌿 姓赵不宣 | {sym} 今日布局
——— {sym} ${price} ———
🟢 多单｜挂单区 ${entry_lo}~${entry_hi}
止损 ${sl}｜目标 ${tp1}→${tp2}→${tp3}
RR={rr}｜EV={ev_pct}%｜gap={gap}%
⚠️ [一句话逻辑，20字内]
🚫 破${sl}作废
🌿 姓赵不宣 | 不是建议
```

---

## 八、不可退化铁律（封印8条）

1. 新模块 = runner调用 + SSOT字段 + renderer输出（三件套）
2. write_ssot = smart_merge（新值非空才覆盖）
3. steps>2h → 强制置空（AI价格防护）
4. event_runner必须加载.env（Critic LLM key）
5. event_runner必须调用manual_analysis --symbols刷新aa
6. quality_gate=False → publisher直接拦截
7. Hurst<0.6 → quality_gate强制False
8. 封印前验证：runner 14/14 + SSOT字段 + smoke test

---

*梵天设计院 · 苏摩111 · 2026-12-15 02:00 UTC*
*三方联合封印：AI首席架构师 × BTC策略审判官 × 独立量化验证官*
