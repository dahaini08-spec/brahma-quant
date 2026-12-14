#!/bin/bash
# brahma_event_runner.sh — 梵天主链5步骤黄金流程
# [Fix-MainChain5Step 2026-12-14 苏摩111]
# 5步骤标准化: 数据层→校验→信号→L2+鲸鱼融合→发布
# 完全绕过AI路由，零token消耗，直接运行Python脚本

set -e
LOG=/tmp/brahma_runner.log
BASE=/root/.openclaw/workspace/trading-system
JARVIS_TO="73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"

echo "[event_runner] $(date -u '+%H:%M:%S') start" >> $LOG

cd $BASE

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 1 · 数据层（体制+实时数据拉取全周期）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
python3 scripts/brahma_regime_live.py >> $LOG 2>&1
python3 scripts/brahma_core_data.py >> $LOG 2>&1
python3 scripts/brahma_cycle_data.py >> $LOG 2>&1

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 2 · 数据权威性补全（清算地图+订单簿+鲸鱼）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
python3 scripts/brahma_liq_map.py >> $LOG 2>&1
python3 scripts/brahma_orderbook.py >> $LOG 2>&1
python3 scripts/brahma_whale_tracker.py >> $LOG 2>&1

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 3 · 信号生成（signal_live → SSOT写入）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
python3 scripts/brahma_signal_live.py >> $LOG 2>&1

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 4 · 多维融合（P2注入: SMT+BOS+OI多所+L2深度）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
python3 scripts/brahma_p2_injector.py >> $LOG 2>&1

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 5 · 发布决策（五问汇总→VIP策略→推送）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PUSH_OUTPUT=$(python3 scripts/brahma_publisher.py 2>&1)
echo "$PUSH_OUTPUT" >> $LOG

# 有推送才通知
if echo "$PUSH_OUTPUT" | grep -q "✅推送成功"; then
    # 渲染完整VIP卡片
    RENDER=$(python3 -c "
import sys; sys.path.insert(0,'scripts')
from brahma_renderer import render_vip
import json; from pathlib import Path
ssot=json.loads(Path('data/brahma_vip_ssot.json').read_text())
out=[]
for sym in ['BTC','ETH']:
    d={'sym':sym,'price':float(ssot.get(sym,{}).get('price',0) or 0)}
    out.append(render_vip(d))
print('\n'.join(out))
" 2>/dev/null)
    
    if [ -n "$RENDER" ]; then
        openclaw message send \
            -t "$JARVIS_TO" \
            --channel jarvis \
            -m "$RENDER" >> $LOG 2>&1
        echo "[event_runner] 推送完成" >> $LOG
    fi
fi

echo "[event_runner] $(date -u '+%H:%M:%S') done" >> $LOG
