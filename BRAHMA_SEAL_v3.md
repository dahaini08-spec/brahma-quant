# 梵天主链 顶层封印文档
# [设计院封印 2026-11-19 05:06 UTC 苏摩111]
# 梵天360 — 主链维护宪法

## S1 本次工程日封印成果（2026-11-18~19）

### 封印链
- c6979ec3: 主分析链深度排查整治（cf_action根治 覆盖率34.6%→88.5%）
- bde16a5c→b2f993f3: P3技术指标层全量补全（EMA/BB/MACD/StochRSI/OB/宏观）
- d3c4484f: P0级7项字段全修（oi_direction/verdict/gex/CVD/entry/sl/rr 14/14）
- 832121f1: 全方位主链审核+P1修复（rsi_1h/atr_4h/align_count BTC=183字段）
- 72069f8f: 三代架构融合清理五刀（静态import/WARN_LEDGER/冻结声明/arch_index）
- db4afac2: 深度融合清理（scripts/112→71 归档41个 100次测试100/100满分）

## S2 梵天360主链维护宪法

### 冻结区（不可修改）
- brahma_core.py → 只提供 regime/hurst/方仓锚点
- brahma_stubs.py → 统一存根，新增存根只改此文件
- brahma_arch_index.py → 架构SSOT文档，每次封印后更新

### 封印标准（缺一不可）
1. 代码完成
2. ast.parse() 语法通过
3. smoke 17/17 全绿
4. state_refresh 运行 score= 可见
5. git commit 封印描述
6. MEMORY.md 更新索引

### P层修改规范
- P0: 基础字段 score/regime/cf_action
- P1: GEX/FVG/OI增强
- P2: RF预判（NanoRF）
- P3: 技术指标 EMA/BB/RSI/MACD
- P4: near_short预判信号
- 修改后必须 ast.parse() + smoke 17/17

## S3 梵天360自动维护任务

- 每10min: state_refresh Fast层（待添加cron P0）
- 每 2H:   brahma_manual_analysis 深度分析（当前3H→改2H）
- 每24H:   brahma_dream 方仓蒸馏
- 每12H:   square_trade_loop 广场运营

## S4 当前系统状态

- BTC state: 183字段 score=133 BEAR RF=100%
- ETH state: 181字段 score=101 BEAR RF=100%
- smoke: 17/17
- 100x测试: 100/100 满分
- scripts/: 71个文件
- brahma_brain/: 121个文件
- archive/: 41个归档脚本（可恢复）

## S5 下次工程日P0（待执行）

- P0①: state_refresh 独立10min cron
- P0②: auto_analysis 3H→2H
- P1①: 94d_engine score直写state（消除双引擎分叉）
- P1②: HAR-RV预测字段接入state
- P2①: position_size_pct实时计算

[顶层封印 2026-11-19 05:06 UTC 苏摩111 梵天360]