# 梵天分析链 · 3日升级复盘融合文档
# [BRAHMA_3DAY_REVIEW.md 2026-12-14 15:30 UTC · 苏摩111]
# 三方联合深度评估 · 散落修复强制融合

---

## 一、3日封印总览（12/12-12/14）

**总计：47次封印（单日最高26次）**

### 按功能分类

| 类别 | 封印数 | 核心成就 |
|---|---|---|
| 数据层 | 8 | 五周期/清算/L2/鲸鱼/VWAP |
| SSOT架构 | 6 | 25→75字段/smart_merge/兜底 |
| 主链流程 | 7 | 5步→7步→14步调用链 |
| AI决策 | 5 | Critic LLM激活/三院异构 |
| 输出层 | 4 | renderer全维度/27字段补全 |
| 根因修复 | 10 | AI乱造×3/退化×6/VWAP |
| 对外接口 | 4 | API Gateway/ngrok退役 |
| 文档 | 3 | SYSTEM_BRIEFING/400_DESIGN/MAINCHAIN_SPEC |

---

## 二、分析链完整状态（实时验证）

### 调用链 14/14 全通过 ✅

```
Step1  brahma_regime_live.py   体制识别
Step2  brahma_core_data.py     核心数据+VWAP
Step3  brahma_cycle_data.py    五周期15M/1H/4H/1D/1W
Step4  brahma_liq_map.py       清算地图5层
Step5  brahma_orderbook.py     L2三档深度
Step6  brahma_whale_tracker.py 鲸鱼大单
Step7  brahma_smc_structure.py SMC+FVG+OB
Step8  brahma_council.py       AI议会三院
Step9  brahma_signal_live.py   信号生成
Step10 brahma_p2_injector.py   P2融合
Step11 brahma_critic_agent.py  LLM Critic攻防
Step12 brahma_manual_analysis.py 分析缓存刷新
Step13 brahma_publisher.py     发布推送
+      source .env             LLM key加载
```

### SSOT字段完整性

| 层 | 字段 | BTC状态 | ETH状态 |
|---|---|---|---|
| 数据基础 | price/ATR/VWAP | ✅ | ✅ |
| 五周期RSI | 15M~1W | ✅ | ✅ |
| 五周期BB | 15M~1W | ✅ | ✅ |
| 五周期MACD | 1H/4H/1D | ✅ | ✅ |
| SMC结构 | BOS/CHOCH/FVG/OB | ✅ | ✅ |
| 清算地图 | nearest/layers | ✅ | ✅ |
| OI三周期 | 15M/1H/4H | ✅ | ✅ |
| CVD | 1H/4H | ✅ | ✅ |
| Taker | 15M/1H/4H | ✅ | ✅ |
| LSR | 大户/散户/分歧 | ✅ | ✅ |
| GEX/Hurst | ZF/HAR-RV | ✅ | ✅ |
| AI决策 | 议会/Critic | ✅ | ✅ |
| 总字段 | | 139 | 135 |

---

## 三、6大退化模式根治清单

| # | 退化模式 | 根因 | 修复commit |
|---|---|---|---|
| ① | {**prev,**data}无脑覆盖 | 新值为空覆盖有效值 | cbd98aac |
| ② | 孤立模块不接runner | 建了但从未调用 | 7ea66678 |
| ③ | SSOT仅25字段 | 60%数据进不了分析 | c7ce4bd9 |
| ④ | renderer缺27字段 | 分析完但不输出 | 61f0c228 |
| ⑤ | AI乱造价格渗透 | steps>2h旧LLM数据 | 75ea8117 |
| ⑥ | auto_analysis不刷新 | manual_analysis未接runner | c411b749 |

---

## 四、苏摩规格 S1-S9 完整状态

| 规格 | 描述 | 状态 | 备注 |
|---|---|---|---|
| S1 | RSI全周期 5M~1W | ⚠️ | 5M未采集 |
| S2 | 布林带多周期+收窄检测 | ✅ | 15M BB=0.59%告警 |
| S3 | EMA阵列+VWAP | ✅ | 今日5b74b3e9补全 |
| S4 | MACD 1H/4H/1D | ✅ | |
| S5 | ATR+成交量 | ✅ | |
| S6 | SMC HH/HL/LH/LL | ✅ | |
| S7 | FVG+OB | ⚠️ | fvg_1h坐标待优化 |
| S8 | OI三周期+CVD+FR | ✅ | |
| S9 | LSR+Taker | ✅ | |
| + | GEX/清算/Hurst/HAR-RV | ✅ | |
| + | Critic LLM攻防 | ✅ | 今日b55991d3激活 |
| + | AI议会三院异构 | ✅ | |

---

## 五、待修复项（下阶段）

### P1 (本周)
- [ ] `fvg_1h`精确坐标：从read_analysis的S7 BEAR FVG 1H直接注入SSOT
- [ ] `5M`周期：brahma_cycle_data.py加入5M采集
- [ ] VWAP多周期：15M/4H/1D VWAP补全

### P2 (积累期)
- [ ] signal_tracker n≥10 → WR机制激活
- [ ] Playbook自动学习 (n≥50)
- [ ] auto_analysis刷新频率：从15min→10min

### P3 (后续)
- [ ] OKX清算聚合（需代理）
- [ ] BB收窄自动预警推送
- [ ] 5M超高频信号层

---

## 六、不可退化铁律（封印版本）

```
1. 新模块 = runner调用 + SSOT字段 + renderer输出（三件套）
2. write_ssot = smart_merge（新值非空才覆盖）
3. steps>2h = 强制置空（AIFakePrice防护）
4. taker/vwap/har = 从brahma_core_{sym}.json兜底
5. council_verdict = SSOT+json双路径写入
6. event_runner = 必须调用manual_analysis刷新aa
7. event_runner = 必须加载.env（Critic LLM）
8. 封印前必须验证：runner调用链14/14全通过
```

---

*梵天设计院 · 苏摩111 · 2026-12-14 15:30 UTC*
