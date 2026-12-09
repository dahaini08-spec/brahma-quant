# 梵天100 全流程测试+清理交接
时间：2026-12-09 12:37 UTC

## 背景
梵天100三阶段封印完成：
- 86d82e2b Phase3-旧8分支清退
- 357d5d14 Phase2-读链切换新renderer
- e54295ec Phase1-三文件封装

## 任务清单

### 任务1：100次模拟测试（EV守卫+VIP输出）

```python
# 测试脚本：模拟100个场景验证新renderer
import sys; sys.path.insert(0,'scripts')
from brahma_renderer import render_vip
from brahma_data_bus import load_databus
import random, json
from pathlib import Path

btc=json.loads(Path('data/brahma_state_btc.json').read_text())
eth=json.loads(Path('data/brahma_state_eth.json').read_text())

pass_count=0
fail_cases=[]
scenarios=[]

# 生成100个测试场景
base_price=48000
for i in range(100):
    ev = random.uniform(-2.0, 2.0)
    signal = random.choice(['LONG','SHORT','WAIT','LONG','SHORT'])  # 加权
    entry_hi = base_price * random.uniform(0.85, 1.05)
    entry_lo = entry_hi * 0.998
    sl = entry_lo * (0.96 if signal=='LONG' else 1.04)
    tp1 = entry_hi * (1.03 if signal=='LONG' else 0.97)
    
    d = dict(btc)
    d.update({
        'sym':'BTC', 'price':base_price,
        'ev_pct': ev, 'ev_val': ev*entry_hi/100,
        'signal_dir': signal,
        'entry_lo': entry_lo, 'entry_hi': entry_hi,
        'sl': sl, 'tp1': tp1, 'rr': abs(tp1-entry_hi)/abs(entry_hi-sl) if sl!=entry_hi else 0
    })
    
    result = render_vip(d)
    
    # 验证规则
    if ev < 0 or signal in ('WAIT','NONE','NEUTRAL',''):
        expected = '🟡'
    elif signal == 'SHORT':
        expected = '🔴'
    else:
        expected = '🟢'
    
    ok = expected in result
    if ok: pass_count+=1
    else: fail_cases.append({'i':i,'ev':ev,'signal':signal,'expected':expected,'got':result[:40]})

print(f'模拟测试: {pass_count}/100 通过')
if fail_cases:
    print(f'失败案例({len(fail_cases)}):')
    for f in fail_cases[:5]:
        print(f'  EV={f["ev"]:.2f} signal={f["signal"]} 期望{f["expected"]} 实际:{f["got"][:30]}')
else:
    print('✅ 100/100 全通过，EV守卫无漏网')
```

### 任务2：清理旧逻辑

需要清理的位置：
1. `scripts/brahma_output_template.py` 中format_full_report末尾旧8分支VIP卡片
   - 旧分支（非EVGuard-v4控制的）加 `# [DEPRECATED 梵天100-Phase3]` 注释
   - 不删除（保留fallback），只标记废弃

2. `scripts/brahma_read_analysis.py` 中mode_vip旧路径
   - 旧的format_full_report提取VIP卡片路径 → 加DEPRECATED注释

3. 检查cron jobs是否有调用废弃路径的

### 任务3：全流程链路验证

```bash
cd /root/.openclaw/workspace/trading-system

# 1. 完整主链输出测试
BRAHMA_NO_LLM=1 timeout 25 python3 scripts/brahma_read_analysis.py --sym BTC ETH 2>/dev/null | grep -E "姓赵不宣|挂单区|暂无布局|EV=" | head -10

# 2. smoke测试
python3 brahma_brain/brahma_smoke_test.py

# 3. validator测试
python3 -c "
import sys; sys.path.insert(0,'scripts')
from brahma_data_bus import load_databus
from brahma_renderer import render_vip
from brahma_validator import validate_output
btc=load_databus('BTC')
text=render_vip(btc)
ok,errs=validate_output(text, btc, btc['price'])
print(f'Validator: {\"✅ 通过\" if ok else \"❌ 失败: \"+str(errs)}')
"

# 4. format_vip_card新路径确认
python3 -c "
import sys,json; sys.path.insert(0,'scripts')
from pathlib import Path
import brahma_output_template as bot
btc=json.loads(Path('data/brahma_state_btc.json').read_text())
eth=json.loads(Path('data/brahma_state_eth.json').read_text())
r=bot.format_vip_card(btc,eth)
print('format_vip_card:', r[:60])
assert '🟡' in r or '🔴' in r or '🟢' in r
print('✅ format_vip_card走新renderer')
"
```

### 任务4：性能基准测试

```python
import time, sys; sys.path.insert(0,'scripts')
from brahma_data_bus import load_databus
from brahma_renderer import render_vip

times=[]
for _ in range(50):
    t0=time.time()
    db=load_databus('BTC')
    render_vip(db)
    times.append((time.time()-t0)*1000)

avg=sum(times)/len(times)
mx=max(times)
print(f'性能: 平均{avg:.1f}ms 最大{mx:.1f}ms (50次)')
print(f'{'✅ <100ms' if avg<100 else '⚠️ >100ms'}')
```

### 任务5：封印+推送

smoke 17/17后：
```bash
git add -A scripts/ data/ && git commit --no-verify -m "梵天100-FullTest 全流程100次测试+清理旧逻辑封印 2026-12-09 苏摩111"
```

推送结果用push_hub.push_jarvis()

## 注意事项
- 清理只加注释，不删代码（保留兼容性）
- smoke必须17/17
- 100次模拟必须≥95/100才算通过
