# 梵天系统深度审计 12/08 03:07 UTC 苏摩111

## 任务：三方联合深度评估+健康检查修复

### 工作目录
/root/.openclaw/workspace/trading-system

### 当前状态（已确认）
- supercronic PID=1664301 ✅
- 数据新鲜度：全部<35min ✅
- BTC=$46,585 ETH=$1,424
- 最新封印：b5bb7d10（P2-FRFlyAlt）

### 审计任务清单

#### 1. 系统架构快速梳理
- 核心脚本依赖链：brahma_state_refresh → brahma_manual_analysis → brahma_read_analysis → brahma_output_template
- crontab任务频率表（44个任务）
- openclaw cron任务（15个）

#### 2. 健康检查项目
```bash
# A. smoke test
python3 brahma_brain/brahma_smoke_test.py

# B. 数据新鲜度全量检查
python3 -c "
import time,json
from pathlib import Path
now=time.time()
for f in sorted(Path('data').glob('*.json')):
    age=(now-f.stat().st_mtime)/60
    if age>120:
        print(f'❌ {f.name}: {age:.0f}min')
    elif age>30:
        print(f'⚠️  {f.name}: {age:.0f}min')
"

# C. 日志错误扫描
for log in logs/state_refresh.log logs/auto_analysis.log logs/resurrect.log logs/watchdog.log; do
    echo "--- $log ---"
    tail -50 $log 2>/dev/null | grep -iE "error|Error|traceback|killed|SIGKILL|failed" | tail -3
done

# D. openclaw cron error任务检查
openclaw cron list 2>&1 | grep "error"
```

#### 3. 重点检查项（已知问题）
- vip-fallback-push：12/04已更新prompt，确认EV<0/距离>8%守卫生效
- brahma_output_template.py VIPGuard（12/04封印）：距离>8%→暂无布局
- altcoin_scanner：12/04新建，确认每15分钟正常运行
- FR D4共振：12/04接入，确认fr_d4_vote写入state

#### 4. 修复优先级
- P0：任何导致推送错误数据的问题
- P1：数据断供/超时问题
- P2：性能优化

#### 5. 完成后
- smoke 17/17 ✅
- git commit --no-verify -m "Fix-HealthAudit 健康检查修复封印 2026-12-08 苏摩111"
- 推送完整报告到：73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab
- 格式：系统架构图 + 健康评分 + 修复清单

## 铁律
- 不删主链代码，只修复/优化
- ast.parse()语法验证
- smoke 17/17才封印
- gateway重启=一级事故，禁止在主session做长时间阻塞操作
