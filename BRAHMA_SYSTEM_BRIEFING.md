# 梵天量化系统 · 第三方大模型完整简报
# BRAHMA QUANT SYSTEM — Full Briefing for External LLMs
> 版本: 2026-12-14 | 封印: 95d674c2 | 苏摩111

---

## 一、系统定位（30秒理解）

**梵天是什么：**
- 面向加密永续合约的**预判型量化分析系统**
- 在价格到达前锁定结构，不追价，等位置
- **分析输出系统，不是自动交易系统**
- 所有开仓执行必须苏摩111人工审批

**梵天不是什么：**
- 不是AI直接下单的机器人
- 不是简单的指标报警系统
- 不是单一模型主观判断

---

## 二、三方联合决策架构

```
🔬 量化工程师 (BAI模型)        — 数据拉取，80维度客观输出，零主观
📐 达摩院 (Strategy Judge)    — IC/WR/EV数学裁决，统计概率裁判
⚔️ 40年顶级合约交易员          — 博弈解读，主力意图，最终拍板
```

三方互相制约：
- 量化工程师不能因代码能运行就认定策略有效
- 策略审判官不能因逻辑符合市场直觉就认定统计优势
- 量化验证官不能因回测漂亮就忽略数据链路缺陷

---

## 三、5步骤黄金主链（每15分钟自动运行）

```
STEP1: brahma_regime_live.py + brahma_core_data.py + brahma_cycle_data.py
       → 体制识别 + 实时价格/OI/FR + 五周期K线全量
       → 写入: data/brahma_state_{btc|eth}.json

STEP2: brahma_liq_map.py + brahma_orderbook.py + brahma_whale_tracker.py
       → 清算热图5层 + L2订单簿实时 + 鲸鱼监控
       → 写入: data/liq_heatmap_*.json + data/orderbook_*.json

STEP3: brahma_signal_live.py
       → 信号计算(entry/SL/TP/EV/RR) → 写入SSOT

STEP4: brahma_p2_injector.py
       → 多维融合(SMC+OI+Taker+LSR+L2+鲸鱼) → 写入SSOT

STEP5: brahma_publisher.py
       → gap门控(>2%静默) → renderer → 推送Jarvis thread
```

---

## 四、SSOT单一数据源（核心架构）

**文件**: `data/brahma_vip_ssot.json`

**写入规则**: 深度合并（`{**prev, **data}`），新字段追加不覆盖旧字段

**BTC字段示例（80+维度）**:
```json
{
  "BTC": {
    "price": 46949.2,
    "entry_lo": 44601.7,
    "entry_hi": 44792.8,
    "sl": 43709.7,
    "tp1": 46831.7,
    "ev_pct": 0.575,
    "rr": 2.5,
    "signal_dir": "LONG",
    "regime": "BEAR_EARLY",
    "cycle_data": {
      "15M": {"rsi":32.5,"stoch":14.8,"macd_hist":-30.9,"atr":202.7,"ema_trend":"bear","candles":["bear","bear","bear"]},
      "1H":  {"rsi":36.3,"stoch":20.3,"macd_hist":-68.0,"atr":380.6,"ema_trend":"bear"},
      "4H":  {"rsi":43.2,"stoch":23.0,"macd_hist":-39.7,"atr":852.8,"ema_trend":"bear"},
      "1D":  {"rsi":31.0,"stoch":31.8,"macd_hist":290.1,"atr":3177.4,"ema_trend":"bear"},
      "1W":  {"rsi":27.1,"stoch":13.3,"macd_hist":0.0,"atr":7277.1,"ema_trend":"bull"},
      "deriv": {
        "taker_15m_seq": [0.878,0.889,0.967,1.052],
        "taker_1h_seq":  [1.133,1.01,0.82],
        "oi_15m_chg": 0.597,
        "oi_1h_chg":  -0.168,
        "oi_4h_chg":  0.518,
        "lsr_retail_15m_seq": [68.0,68.0,67.9,67.8],
        "fr_hist": [-0.0018,0.002,-0.0002,-0.0006]
      }
    },
    "l2_obi": -23.2,
    "l2_ob_signal": "SELL_WALL",
    "whale_signal": "WHALE_BEAR",
    "whale_score": -3,
    "oi_consensus": "UNWIND",
    "stoch_rsi_4h": 41.0,
    "toxic_score": 64.0,
    "smc_bias_4h": "BEAR",
    "smc_bos_4h": "DOWN",
    "smc_choch_4h": "BULL_REVERSAL",
    "nearest_liq_up": {"price": 51104, "dist_pct": "9.0%"},
    "nearest_liq_dn": {"price": 46622, "dist_pct": "0.6%"},
    "lock_src": "自动更新entry(entry偏离2.8%>2.5%)"
  }
}
```

---

## 五、80维度指标体系

### 价格基础 (D1-D2)
- 实时价格、24H高低、成交量

### RSI五周期 (D3-D7)
- 15M / 1H / 4H / 1D / 1W 独立计算

### Stoch五周期 (D8-D12)
- 15M / 1H / 4H / 1D / 1W 独立计算

### MACD五周期 (D13-D17)
- hist值，正=多头动能，负=空头动能

### ATR五周期 (D18-D22)
- SL铁律：≥1.5×ATR_1H

### BB布林带五周期 (D23-D27)
- 下轨=支撑，上轨=阻力，中轨=均衡

### EMA趋势五周期 (D28-D32)
- e8>e21=多头排列，e8<e21=空头排列

### Swing高低五周期 (D33-D37)
- 近20根蜡烛的结构高低点

### OI持仓量三周期 (D38-D42)
- 15M/1H/4H增减仓变化
- OI_consensus: ADD_LONG/UNWIND/MIXED（实时三周期计算）

### Taker主动成交三周期 (D43-D47)
- >1=买方主动，<1=卖方主动
- 趋势方向比单点更重要

### LSR多空比三层 (D48-D52)
- 散户/大户账户/大户仓位
- 分歧 = 大户% - 散户%，>5pt=聪明钱主导

### L2订单簿 (D53-D57)
- OBI = (买5%-卖5%) / 总量
- -60%以下=极端卖方压制
- 鲸鱼挂单（>5倍平均量）

### 鲸鱼+SMC结构 (D58-D67)
- whale_score: +3以上=WHALE_BULL，-3以下=WHALE_BEAR
- FVG(Fair Value Gap)磁铁位
- GEX ZeroFlip: 负Gamma=波动放大，正Gamma=波动收敛
- 清算层：多空止损密集区（主力猎杀目标）

### 附加维度 (D68-D80)
- ToxicFlow (有毒流动性)
- Hurst指数 (体制识别)
- FR资金费率历史
- 蜡烛序列（近3根）
- 成交量比率

---

## 六、信号铁律（不可违反）

```
SL铁律:
  LONG:  SL < entry_lo 且 距离 ≥ 1.5×ATR_1H
  SHORT: SL > entry_hi 且 距离 ≥ 1.5×ATR_1H

推送门控:
  EV ≤ 0%          → 不推送
  gap > 2.0%        → 静默（只更新SSOT）
  gap ≤ 2.0%        → 允许推送
  gap ≤ 0.5%        → 强制推送+加急

去重铁律:
  相同 signal_dir + entry区间 → 30min内不重复推送

体制标签（非门控）:
  BEAR_EARLY / CHOP_MID / BULL_TREND 等
  体制只作信息标签，不决定方向，不封锁信号
```

---

## 七、VIP策略宪法格式（唯一输出格式）

```
🌿 姓赵不宣 | BTC 今日布局
——— BTC $X ———
🟢 多单｜挂单区 $X~$X
触发条件: 价格进入区间 + 1H收阳确认
止损 $X｜目标 $X→$X→$X
⚠️ RR=X｜EV=+X%
────────────
大周期: 1W=X 1D=X LONG
Stoch4H=X⚪ | ToxicFlow=X🟢
SMC_4H=BULL🟢 BOS=NONE CHOCH=BULL_REVERSAL
OI共识=ADD_LONG🟢 4H=+X%
清算↑$X(+X%) ↓$X(-X%)
大户=X% 散户=X% 分歧+Xpt
────【全周期80维度】────
15M: RSI=X Stoch=X MACD=X ATR=X EMA=X 🟢🔴🟢
1H:  RSI=X Stoch=X MACD=X ATR=X EMA=X 🟢🔴🔴
4H:  RSI=X Stoch=X MACD=X ATR=X EMA=X 🔴🔴🟢
1D:  RSI=X Stoch=X MACD=X ATR=X EMA=X 🟢🔴🔴
1W:  RSI=X Stoch=X MACD=X ATR=X EMA=X 🔴🟢🔴
Taker 15M=[X,X,X] 1H=[X,X,X] 4H=[X,X,X]
OI: 15M=+X% 1H=-X% 4H=+X%
LSR散户15M: [X,X,X,X]
FR历史: [X,X,X,X]
Swing_1H: H=$X L=$X | Swing_4H: H=$X L=$X
L2 OBI=+X% SIGNAL | 鲸鱼=SIGNAL score=X
────────────────────────
🕐 短线(1~8H) · 跟Bai模型B
📅 中线(1~5D) · 主力模型A
📆 长线(1~4W) · 价值战略
────────────────────────
🌿 姓赵不宣 | 不是建议
```

---

## 八、Cron任务体系（17个）

| 任务 | 频率 | 职责 |
|------|------|------|
| brahma-event-runner | every 15m | 主链5步骤 |
| brahma-preempt-runner | every 10m | 快速publisher |
| brahma-whale-runner | every 15m | 鲸鱼监控 |
| supercronic-watchdog | every 10m | 进程守护 |
| vip-fallback-runner | every 4h | 保底推送 |
| morning-analysis-runner | every 1d | 晨间分析 |
| square-trade-loop | every 12h | 发帖循环 |
| evening-heat-post | cron 13:12 | 晚间热帖 |
| morning-battlefield / afternoon-battlefield | every 1d | 战场分析 |
| smc-education-post | every 1d | SMC教学 |
| blood-chip-morning/evening | every 1d | 筹码分析 |
| noon-hot-pick | cron 04:00 | 正午精选 |
| weekly-deep-article | every 7d | 深度文章 |
| brand-identity-post | every 7d | 品牌推文 |

---

## 九、关键数据文件

```
data/brahma_vip_ssot.json      — SSOT唯一数据源（BTC/ETH各80+字段）
data/brahma_state_btc.json     — BTC完整状态快照
data/brahma_state_eth.json     — ETH完整状态快照
data/orderbook_btcusdt.json    — L2订单簿（实时刷新）
data/orderbook_ethusdt.json    — L2订单簿（实时刷新）
data/whale_state.json          — 鲸鱼监控状态
data/liq_heatmap_btcusdt.json  — BTC清算热图
data/liq_heatmap_ethusdt.json  — ETH清算热图
data/publisher_dedup.json      — 推送去重状态
data/signal_tracker.json       — 实盘信号追踪（WR计算）
```

---

## 十、推送路由

```
目标: 苏摩 Jarvis thread
命令: openclaw message send -t 73295708
      --thread-id 01a1ed80-5524-7065-b797-de90aba136ab
      --channel jarvis

推送分级:
  P0 gap≤0.5% → 强制推送（⚡立即行动）
  P1 gap≤2.0% → 正常推送
  P2 gap>2.0%  → 静默（只更新SSOT）
```

---

## 十一、第三方大模型接入梵天的正确方式

### 方法A：读取SSOT（推荐）
```python
import json; from pathlib import Path
ssot = json.loads(Path('data/brahma_vip_ssot.json').read_text())
btc = ssot.get('BTC', {})
# 所有80+字段已计算完毕，直接读取使用
# 不要自行计算指标，不要使用记忆中的价格
```

### 方法B：运行分析脚本
```bash
# 触发完整主链分析
bash scripts/brahma_event_runner.sh

# 读取最新分析结果
python3 scripts/brahma_read_analysis.py --sym BTC ETH --full
```

### 方法C：通过renderer获取格式化输出
```python
import sys; sys.path.insert(0, 'scripts')
from brahma_renderer import render_vip
output = render_vip({'sym': 'BTC', 'price': 0})  # 自动从SSOT读取
print(output)  # 完整VIP卡片含80维度
```

### 铁律（违反=输出无效）
1. **所有价格必须来自fapi.binance.com实时API，AI记忆中的数值无效**
2. **分析必须调用brahma_read_analysis.py，禁止AI主观输出**
3. **SL铁律：≥1.5×ATR_1H，不可违反**
4. **体制只作标签，不封锁信号**

---

## 十二、今日系统状态（2026-12-14）

```
BTC: $46,949 | entry=$44,602~$44,793 | gap=4.6% | EV=0.575%
ETH: $1,473  | entry=$1,439~$1,453   | gap=1.4% | EV=0.611%
推送状态: gap>2%(BTC)=静默等待 | ETH接近入场区

今日封印链（6次）:
  c1436b53  Fix-MainChain5Step
  af694906  Fix-FullCycle
  ddd72e60  Fix-80D
  b677a897  Fix-FullCycleRenderer
  4e73c5fb  Fix-LiveData
  95d674c2  Fix-NoiseGate（最新）

仓库: https://github.com/dahaini08-spec/brahma-quant
```

---

*梵天设计院 · 苏摩111 · 2026-12-14*
*「系统说了算，等位置，不追价，不幻觉。」*
