#!/bin/bash
# brahma_event_runner.sh — 高频5min链路直执行脚本
# [Fix-CronMemory 2026-12-11 苏摩111]
# 绕过AI路由层，直接运行python链路
# 节省每次8~15MB AI上下文加载内存

set -e
cd /root/.openclaw/workspace/trading-system

# Step1: 体制识别
python3 scripts/brahma_regime_live.py >> /tmp/brahma_runner.log 2>&1

# Step2: 核心数据
python3 scripts/brahma_core_data.py >> /tmp/brahma_runner.log 2>&1

# Step3: 信号生成
python3 scripts/brahma_signal_live.py >> /tmp/brahma_runner.log 2>&1

# Step4: 清算地图
python3 scripts/brahma_liq_map.py >> /tmp/brahma_runner.log 2>&1

# Step5: P2维度注入
python3 scripts/brahma_p2_injector.py >> /tmp/brahma_runner.log 2>&1

# Step6: 推送（内部判断是否有新信号）
python3 scripts/brahma_publisher.py >> /tmp/brahma_runner.log 2>&1

echo "[runner] $(date -u '+%H:%M:%S UTC') 链路完成" >> /tmp/brahma_runner.log
