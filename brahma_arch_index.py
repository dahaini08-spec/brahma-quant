#!/usr/bin/env python3
"""
梵天量化系统 · 架构索引  brahma_arch_index.py
[创建 2026-11-19 苏摩111] 三方联合融合清理后的统一架构文档

════════════════════════════════════════════════════════
 §1  三层架构说明（代际融合后）
════════════════════════════════════════════════════════

代际1 brahma_brain/brahma_core.py                [冻结]
  职责: regime/confluence/hurst 基础字段提供者
  状态: 冻结不改 — score=8.8被P0 score_patch覆盖
  保留原因: analyze()提供regime/方仓HCME锚点，decide()转发到decision_engine
  规则: 不直接修改，新功能在94d_engine/state_refresh实现

代际2 scripts/brahma_manual_analysis.py         [主力深度分析]
  职责: 12步骤完整分析 (step0~step10 + Step11b + 94d_engine接入)
  触发: cron every 2H → auto_analysis_latest.json
  输出: auto_analysis_latest.json → cycles.BTC/ETH.steps.s1~s12
  关键: 94d_engine 顶部静态预加载，L5252降级到动态fallback

代际3 scripts/brahma_state_refresh.py           [实时状态层]
  职责: 实时技术指标 + P层增强字段写入 brahma_state_{sym}.json
  触发: cron every 10min（待添加）/ 随深度分析触发
  P层顺序（后层覆盖前层）:
    P0  基础字段 regime/score/cf_action (从brahma_core+_ma.json)
    P0-A near_short预判信号
    P1  FVG加权共识 / GEX封禁 / OI速率
    P2  RF NanoRF 预判 (BEAR/BULL 100%)
    P3  技术指标 EMA/BB/RSI/MACD/StochRSI/ATR/OB/宏观
  输出: brahma_state_{sym}.json [目标200+字段]

════════════════════════════════════════════════════════
 §2  数据流向图
════════════════════════════════════════════════════════

fapi.binance.com (唯一合约数据源，宪法封印)
    ↓
step0_fetch_all() [并行 ThreadPoolExecutor ~1.5s]
    ↓
brahma_94d_engine.analyze() [s1~s12, 12步骤]
    + brahma_core.analyze()  [regime/confluence锚点]
    + Step11b [RF预判注入]
    ↓
auto_analysis_latest.json  [每2H]
    ↓
brahma_state_refresh.py    [每10min]
    ↓
brahma_state_{sym}.json    [183字段 SSOT状态文件]
    ↓
push_hub.py → Jarvis [P0/P1信号实时推送]

════════════════════════════════════════════════════════
 §3  SSOT字段来源表（关键字段）
════════════════════════════════════════════════════════

字段              来源文件                更新频率
──────────────────────────────────────────────────
score_final       _ma.json score_patch    2H
regime            brahma_core.analyze()   2H
cf_action         step11_verdict推断      2H
step11_verdict    s11裁决推断             2H
near_short_*      state_refresh P0-A      10min
rsi_1h/atr_4h     state_refresh P3-①     10min
ema_*/bb_*        state_refresh P3-①②   10min
gex/zero_flip     gex_cvd_refresh        10min
cvd_1h            gex_cvd_refresh        10min
rf_signal         state_refresh P2        10min

════════════════════════════════════════════════════════
 §4  cron触发器（目标状态）
══════���═════════════════════════════════════════════════

每 10min: brahma_state_refresh.py --symbols BTC ETH --no-push
          + gex_cvd_refresh.py
每  2H  : brahma_manual_analysis.py (deep analysis)
每 24H  : brahma_dream.py (方仓蒸馏)

════════════════════════════════════════════════════════
 §5  smoke test
════════════════════════════════════════════════════════

验证命令: python3 brahma_brain/brahma_smoke_test.py
目标: 17/17 ✅ (封印标准)
最新封印: 832121f1 (2026-11-18)
"""

if __name__ == '__main__':
    print(__doc__)
