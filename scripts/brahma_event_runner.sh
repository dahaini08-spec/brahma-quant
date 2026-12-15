#!/bin/bash
# brahma_event_runner.sh — 梵天主链7步骤黄金流程（强化版）
# [Fix-MainChain7Step 2026-12-14 苏摩111]
# 退化根因修复:
#   ① council议会三院：缺失→补入Step3
#   ② brahma_smc_structure.py：缺失→补入Step2
#   ③ brahma_critic_agent.py：缺失→补入Step5
#   ④ signal_tracker初始化：缺失→启动时检查
# 完整7步骤:
#   Step1 数据层（体制+实时+五周期）
#   Step2 结构分析（清算+L2+鲸鱼+SMC结构）
#   Step3 AI议会三院（异构三院投票）
#   Step4 信号生成（signal_live→SSOT）
#   Step5 多维融合+Critic审查（P2+独立空头攻防）
#   Step6 发布决策（publisher→VIP卡片→推送）
#   Step7 收尾（signal_tracker更新）

set -e
LOG=/tmp/brahma_runner.log
BASE=/root/.openclaw/workspace/trading-system

# [Fix-CriticEnv 2026-12-14 苏摩111] 加载.env，Critic/LLM需要OR key
[ -f "$BASE/.env" ] && set -a && source "$BASE/.env" && set +a || true
JARVIS_TO="73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"

echo "[event_runner] $(date -u '+%H:%M:%S') start 7-step" >> $LOG

cd $BASE

# ── 前置: signal_tracker初始化 ──────────────────────────────────────
if [ ! -f "data/signal_tracker.json" ]; then
    echo "[event_runner] signal_tracker缺失，初始化..." >> $LOG
    python3 -c "
import json; from pathlib import Path
Path('data/signal_tracker.json').write_text(json.dumps(
    {'BTC':{'total':0,'win':0,'wr':0.56,'signals':[]},'ETH':{'total':0,'win':0,'wr':0.56,'signals':[]}},
    indent=2
))
print('[signal_tracker] 初始化完成')
" >> $LOG 2>&1
fi

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 1 · 数据层（体制+实时数据拉取全周期）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
echo "[event_runner] Step1 数据层..." >> $LOG
python3 scripts/brahma_regime_live.py >> $LOG 2>&1
python3 scripts/brahma_core_data.py >> $LOG 2>&1
python3 scripts/brahma_cycle_data.py >> $LOG 2>&1

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 2 · 结构分析（清算+L2+鲸鱼+SMC结构）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
echo "[event_runner] Step2 结构分析..." >> $LOG
python3 scripts/brahma_liq_map.py >> $LOG 2>&1
python3 scripts/brahma_orderbook.py >> $LOG 2>&1
python3 scripts/brahma_whale_tracker.py >> $LOG 2>&1
# [Fix-MainChain7Step] SMC结构补入主链
python3 scripts/brahma_smc_structure.py >> $LOG 2>&1 || echo "[event_runner] smc_structure跳过(非致命)" >> $LOG

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 3 · AI议会三院（异构三院投票）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
echo "[event_runner] Step3 AI议会..." >> $LOG
# [Fix-MainChain7Step] council议会补入主链（每次运行刷新，不用60H前缓存）
python3 scripts/brahma_council.py >> $LOG 2>&1 || echo "[event_runner] council跳过(非致命)" >> $LOG

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 4 · 信号生成（signal_live → SSOT写入）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
echo "[event_runner] Step4 信号生成..." >> $LOG
python3 scripts/brahma_signal_live.py >> $LOG 2>&1

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 5 · 多维融合 + Critic独立审查
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
echo "[event_runner] Step5 P2融合+Critic..." >> $LOG
python3 scripts/brahma_p2_injector.py >> $LOG 2>&1
# [Fix-MainChain7Step] Critic审查补入主链（AlphaLab Phase2移植）
python3 scripts/brahma_critic_agent.py BTC ETH >> $LOG 2>&1 || echo "[event_runner] critic跳过(非致命)" >> $LOG
# [Fix-AutoAnalysis 2026-12-14 苏摩111]
# 根因: brahma_read_analysis.py读的是auto_analysis_latest.json
#   该文件只由brahma_manual_analysis.py写入
#   event_runner未调用它 → 分析缓存永远是旧的
# 修复: Step5中加入manual_analysis刷新(fast模式)
python3 scripts/brahma_manual_analysis.py --symbols BTC ETH >> $LOG 2>&1 || echo "[event_runner] manual_analysis跳过(非致命)" >> $LOG

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 6 · 发布决策（VIP卡片→推送）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
echo "[event_runner] Step6 发布..." >> $LOG
PUSH_OUTPUT=$(python3 scripts/brahma_publisher.py 2>&1)
echo "$PUSH_OUTPUT" >> $LOG

if echo "$PUSH_OUTPUT" | grep -q "✅推送成功"; then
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

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STEP 7 · 收尾（signal_tracker状态记录）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
echo "[event_runner] Step7 收尾..." >> $LOG
python3 -c "
import json,time; from pathlib import Path
# 记录本次运行时间戳到signal_tracker
p=Path('data/signal_tracker.json')
if p.exists():
    d=json.loads(p.read_text())
    d['last_run']=time.time()
    d['last_run_ts']=time.strftime('%Y-%m-%d %H:%M UTC',time.gmtime())
    p.write_text(json.dumps(d,indent=2))
" >> $LOG 2>&1

echo "[event_runner] $(date -u '+%H:%M:%S') done 7-step" >> $LOG
