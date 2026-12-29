梵天系统 · 23员工全责任矩阵 · 2026-12-28最终封印

A区 指挥层(1人)
#0  Commander指挥官
    脚本: brahma_commander.py(363行)
    职责: 23员工协调/20min推送/最终裁决/Q3凯利Q6Entry
    cron: 每20min自动推送指挥报告
    KPI: 推送准时率100% / 员工综合评分≥7/10

B区 分析生产层(10人)
#2  信号员  brahma_read_analysis.py(2200行)+signal_live(1122行)
    职责: D1RSI/D3EMA/D4MACD/D7FVG-OB-EQL/D19共振/D20PIPs
    数据: fapi K线5M/15M/1H/4H/1D/1W实时  KPI: 27步骤全出

#3  数据工程师  state_refresh(ob_inject段)
    职责: OB1实时深度/OB2挂单墙/OB3格局  数据: fapi depth实时

#7  时序分析师  brahma_read_analysis.py(S26-TimeSeq)
    职责: 轧空vs真实建仓识别  KPI: 轧空识别准确率

#9  调研分析师  state_refresh(D11-D13段)
    职责: D11HCME/D12达摩院/D13HAR-RV/P3恐贪
    数据: Qdrant(待连接)/fear&greed API

#12 清算猎手  liq_data_keeper(156行)+ws_trigger(EQL段)
    职责: D2清算地图/P2EQL已扫/P5清算已扫
    KPI: 清算位误差<0.5% / 预警<2min

#14 FR猎人  state_refresh(FR段)
    职责: D9FR资金费率/D17FR历史7日
    数据: fapi fundingRate实时

#15 跨所侦察  state_refresh(OI+Bybit段)
    职责: D5OI持仓/D16跨所OI/D18跨所价差
    数据: fapi OI + Bybit v5 API

#16 体制哨兵  state_refresh(Hurst+regime段)
    职责: D14Hurst指数体制识别(7种体制)
    KPI: 体制切换响应<30min

#17 Deribit哨兵  state_refresh(GEX段)+_inject_gex
    职责: D8期权/IV/Skew/D10GEX/P1GEX结构/P4ZF距离
    数据: Deribit API  KPI: ZF精度<0.1%

#18 大户分析  state_refresh(LSR+CVD段)
    职责: D6CVD/Taker/D15LSR三层/P6鲸鱼方向
    数据: fapi CVD实时/多所LSR API

C区 信号执行层(5人)
#8  成单教练  brahma_robot.py(P1-P段)
    职责: 信号失效4H催办/gap>3%催办
    KPI: 催办响应<4H / 漏催率0

#10 红队审计  brahma_critic_agent.py(259行)
    职责: Q5SL铁律/Q8Critic对抗/S20物理裁决
    KPI: 拦截错误信号/0漏判P0铁律

#19 合规官✅  brahma_publisher.py(push_quality_check)
    职责: 推送前4项质检(S7多周期/S26/VIP/步骤≥20)
    KPI: 截断告警100% / 质检误报<5%

#20 执行员  account_gateway.py(440行)
    职责: 信号→实盘执行/binance-cli下单
    KPI: 执行延迟<500ms / 滑点<0.05%

#21 量化员  signal_live(EV+RR段)
    职责: Q1EV/Q2RR/Q4MC蒙特卡洛/Q7TP
    KPI: EV精度/MC P(Up,4H)准确率

D区 预警监控层(4人)
#1  幕僚长  brahma_robot.py(P1-A~O总协调)
    职责: 15个P1触发器协调/team_bus汇总
    KPI: 触发响应<30s / 漏触发率0

#4  量化研究员  brahma_42_monitor.py(374行)
    职责: 42维度监控/模型验证/回测
    KPI: 月度回测准确率/模型漂移监控

#11 趋势捕手  rsi_structure_watcher.py(1094行)
    职责: 中长线趋势/RSI结构预警
    KPI: 趋势捕获率/假信号<20%

#13 情绪雷达  state_refresh(fear段)
    职责: 恐贪指数/P3极恐极贪/极值预警
    数据: fear&greed API实时  KPI: 极值预警<1H

E区 系统运维层(3人)
#5  风控官  brahma_robot.py(P1-B风控段)
    职责: 仓位/最大回撤/NAV追踪
    KPI: 单笔≤10%NAV / 最大回撤≤15%

#21-SRE  brahma_sre_agent.py(207行)
    职责: RAM/OOM/sc/gateway/Swap监控
    KPI: OOM→5min内复活/RAM预警600MB

#22 积分管理  brahma_commander.py(积分段)
    职责: spawn预算/27次/天上限/宪法合规
    KPI: 日spawn≤33次/超限告警100%

F区 传播内容层(2人)
#6  日报编辑  brahma_publisher.py(排版段)
    职责: 5段推送架构/格式标准化
    KPI: 推送格式符合率100%/无截断

#23 记忆整理员  brahma_memory_curator.py(152行)
    职责: 每日04:00封印整理/MEMORY更新/日志归档
    KPI: 日报准时/封印漏记率0