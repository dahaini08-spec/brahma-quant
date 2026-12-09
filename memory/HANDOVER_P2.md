# 梵天P2升级交接 2026-12-04 09:27 UTC 苏摩111

## 已确认执行方案
- 顺序：② → ③ → ①
- 标的：SOL / BNB / XRP / DOGE

## ② FR信号强化（D4共振+1票）
接入位置：scripts/brahma_state_refresh.py
搜索锚点：`bear +=` 或 `bull +=` 的D4共振计分区域
逻辑：
  - FR > 0.05% → bear += 1（偏空信号，多头付费）
  - FR < -0.05% → bull += 1（偏多信号，空头付费）
  - 条件：从state读取 funding_rate 字段
  - 注释：# [P2-FR 2026-12-04 苏摩111] FR套利信号接入D4

## ③ 果蝇阈值 ×3→×1.5
接入位置：scripts/brahma_manual_analysis.py
搜索锚点：`C1` 或 `breakout_watch` 或 `volume` 乘以 `3`
逻辑：将 `vol_ratio > 3.0` 改为 `vol_ratio > 1.5`
注释：# [P2-Fly 2026-12-04 苏摩111] 果蝇C1阈值×3→×1.5

## ① 多标的扫描脚本
新建：scripts/brahma_altcoin_scanner.py
标的：SOL / BNB / XRP / DOGE
逻辑：
  1. 拉取各标的实时价格+RSI1H+FR+OI变化+LSR
  2. 触发条件（满足任一）：
     - RSI1H < 20 或 RSI1H > 80（超卖/超买）
     - FR > 0.08%（极高资金费率）
     - OI 1H变化 > ±3%（OI异动）
     - 成交量 > 1.5×均量（量能突破，配合③）
  3. 推送格式：
     🔍 山寨异动｜[标的] $价格
     RSI1H=XX FR=XX% OI变化=XX%
     信号：[触发条件]
     → 苏摩自主判断
  4. 推送目标：73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab
  5. 冷却：每标的1H内不重复推送（data/altcoin_alert_state.json）

## crontab接入
每15分钟扫描：
  */15 * * * * cd /root/.openclaw/workspace/trading-system && timeout 30 python3 scripts/brahma_altcoin_scanner.py >> logs/altcoin_scanner.log 2>&1

## 铁律
- ast.parse()语法验证
- smoke 17/17 ✅
- git commit --no-verify -m "P2-FRFlyAlt FR套利+果蝇升级+多标的扫描封印 2026-12-04 苏摩111"
- 推送完成报告到：73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab

## 工作目录
/root/.openclaw/workspace/trading-system
