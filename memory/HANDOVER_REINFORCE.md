# 梵天系统强化工程化任务 2026-12-08 06:20 UTC 苏摩111

## 核心目标
专业视角强制工程化修复强化，解决已知残留问题

## 已确认残留问题（优先级排序）

### P0-HCME: fangcang_cache.json不存在→sim=None
- 现象：brahma_state_btc.json中fc_sim=None, fc_long_pct=None
- 根因：fangcang_engine运行但写入路径错误或文件不存在
- 定位：grep -n "fangcang_cache\|fc_sim\|fangcang_engine" scripts/brahma_state_refresh.py
- 修复：确保fangcang_cache.json正确写入data/目录
- 验证：python3 -c "import json; d=json.load(open('data/brahma_state_btc.json')); print('sim=',d.get('fc_sim'))"

### P0-SL: BTC SL=0.53×ATR（铁律≥1.5×ATR）
- 现象：BTC VIP空单SL=$49,319，entry_hi=$49,219，SL仅比entry高$100
- 铁律：SL距离 ≥ 1.5×ATR1H
- ATR1H=$654 → 最小SL距离=$981
- 修复：brahma_state_refresh.py rt_inject末尾，SL兜底逻辑
  ```python
  # SHORT: sl必须 >= entry_hi + 1.5×ATR1H
  _atr1h = float(state.get('atr_1h') or state.get('atr') or 654)
  _sl_min = float(state.get('entry_hi') or 0) + max(_atr1h * 1.5, _ehi * 0.02)
  if float(state.get('sl') or 0) < _sl_min and state.get('signal_dir')=='SHORT':
      state['sl'] = round(_sl_min, 1)
  ```

### P1-RR: ETH RR=1.38（需≥1.5）
- 现象：ETH空单RR=1.38，系统判定ready=None
- 铁律：RR≥1.5才推送
- 检查：TP距离是否足够，或SL是否过宽

### P1-HCME强制覆盖链路
- HCME→VIP反馈链（12/03封印）依赖sim和long_pct非None
- sim=None时反馈链失效，降低信号质量

## 工作目录
/root/.openclaw/workspace/trading-system

## 铁律
- ast.parse()语法验证
- smoke 17/17 ✅
- git commit --no-verify -m "Fix-XXX 描述 2026-12-08 苏摩111"
- 推送完整报告到：73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab

## 完成后推送格式
封印hash + 修复清单 + smoke结果 + 系统健康评分
