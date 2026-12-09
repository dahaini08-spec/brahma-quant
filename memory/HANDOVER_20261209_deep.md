# 梵天系统深度排查交接文档
时间：2026-12-09 09:20 UTC（北京 17:20）

## 当前状态
- smoke 17/17 ✅
- 最新封印: 8dc840f4 Fix-SignalDirSync
- BTC $48,338 LONG score=56 EV=-0.166% → WAIT
- ETH $1,441 LONG score=70 EV=0.0% → 待确认
- 主链: 09:15 UTC (正常)

## 今日封印链（12/09，共5次）
- 8dc840f4 Fix-SignalDirSync signal_dir同步提前到_fmt_report调用前
- 35529c18 Fix-TemplateP1 SSOT-Writeback+GEX文案+EV一致性表
- a40a4db4 Fix-TemplateAudit VIPGuard-v2+审核7项缺陷
- cd9b8c32 三方联合复盘12-08系统化修复
- f5e565be Fix-EntrySSO entry_lo SSOT铁律

## 任务一：24H未推VIP策略根因

### 已确认根因
**P0: brahma-event-trigger cron job指向废弃脚本**
- brahma_event_trigger.py已被标记DECOMMISSIONED，exit(0)
- 每5min运行 → 永远HEARTBEAT_OK → 主链信号永远不推送
- 已修复：删除旧job，新建job(id=e26b894d)指向brahma_read_analysis.py

**P0-2: BRAHMA_NO_LLM=1路径BTC VIP卡片仍用swing_low**
- brahma_read_analysis.py --sym BTC ETH输出BTC entry=$43,183（swing_low×0.995）
- state.entry_lo=$47,545是正确SSOT
- SignalDirSync只修了brahma_manual_analysis.py，brahma_read_analysis走另一条路径

**P1: vip-fallback-push 8%距离门控**
- 24H内3次HEARTBEAT_OK，2次delivered（ETH空单）
- BTC entry距离>8%时正确跳过
- ETH当前LONG信号EV=0% → 待下次vip-fallback确认拦截

## 任务二：gateway频繁重启根因

### 已确认根因（12/08日志分析）
- session-resource-loader加载主session历史超时：7392ms/6963ms/6347ms
- liveness warning 69次，重启42次
- 本质：主session对话历史过长 → event_loop_delay → gateway判死重启
- cron任务是受害者，不是重启原因

### 重启链路
```
主session历史过长 → session-resource-loader超时(>3s) 
→ event_loop_delay P99>50ms → liveness死亡 → gateway重启
→ supercronic cron任务被强杀 → brahma-event-trigger失败
```

### 修复方案（已知）
- 主session >50条消息 → 新开session（Matt Pocock铁律）
- 当前session消息已超阈值，这正是重启原因

## 子任务清单（请subagent执行）

### 高优先级
1. **验证新brahma-event-trigger(e26b894d)正常工作**
   - 等下次触发（~5min）确认不再HEARTBEAT_OK
   - 或手动测试：BRAHMA_NO_LLM=1 python3 scripts/brahma_read_analysis.py --sym BTC ETH

2. **修复BRAHMA_NO_LLM路径的VIP卡片SSOT问题**
   - 文件：scripts/brahma_read_analysis.py
   - 问题：BTC VIP卡片entry_lo仍用swing_low而非state.entry_lo
   - 修复思路：在brahma_read_analysis.py里调用format_full_report前，
     先从brahma_state_{sym}.json读取entry_lo/signal_dir并覆盖到_fmt_dict

3. **全流程VIP推送链路测试**
   - 测试brahma_read_analysis.py输出格式
   - 验证EV<0时VIPGuard正确拦截
   - 验证EV>0时正确输出VIP卡片

### 中优先级
4. **gateway重启防护**
   - 检查maxActiveTranscriptBytes配置
   - 检查session-resource-loader的TTL/缓存设置
   - 添加liveness warning告警推送（P0级事故预警）

5. **score降权过激问题**
   - BTC state=70 → 报告=40（丢失43%）
   - 找IC降权系数，调整min(0.5, ic_coef)

## 关键文件路径
- 工作目录: /root/.openclaw/workspace/trading-system/
- 核心分析: scripts/brahma_manual_analysis.py
- VIP推送: scripts/brahma_read_analysis.py
- 输出模版: scripts/brahma_output_template.py
- BTC状态: data/brahma_state_btc.json
- ETH状态: data/brahma_state_eth.json
- 主链结果: data/auto_analysis_latest.json
- 新cron ID: e26b894d-3682-44bc-8d11-04abaa21ade1（brahma-event-trigger）
- 推送目标: 73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab

## smoke test
python3 brahma_brain/brahma_smoke_test.py → 必须17/17 ✅
