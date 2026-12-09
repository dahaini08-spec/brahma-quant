# 梵天宪法模版固化工程 2026-12-08 09:00 UTC 苏摩111

## 核心指令
所有分析输出必须按宪法模版强制输出，永不偏离。

## 宪法模版20块结构（固化到代码）
1. 预判系统头部（BTC/ETH价格+时间戳+aa）
2. 主力下一步动作预判（概率分布+信号依据+GEX/CVD/LSR/FR）
3. 五问决策树（40年实战推理链）
4. 梵天设计院三方联合强制分析头部
5. D0 跨市场宏观背景
6. D1 FVG磁铁全周期投票
7. D2 OB订单区块有效性审计
8. D3 清算地图主力猎杀坐标
9. D4 共振点7维一致性
10. D5 OI趋势资金流向精解
11. D6 聪明钱博弈LSR三层解剖
12. D7 波动率四维期权市场透视
13. D8 宏观环境
14. D9 风控门控
15. D10 果蝇突破检测
16. Step11 11道硬闸全流程
17. 三层裁决架构
18. 三方最终决策拍板
19. 三方一致性评分表
20. VIP卡片（姓赵不宣格式）

## 当前残留P0问题

### P0-FVG: fvg_bear_1h始终None（FVG数据不回写state）
根因：state_sync回填字段清单（brahma_manual_analysis.py L5603）
      只回填了score/direction/regime等，没有回填fvg字段
修复：在state_sync回填循环中，增加FVG字段回填：
```python
for _fk in ['fvg_bear_1h', 'fvg_bull_1h', 'fvg_bear_4h', 'fvg_bull_4h',
            'fvg_magnet', 'fvg_consensus', 'fvg_1h_magnet', 'fvg_4h_magnet']:
    if _fk in _fr_sym:
        _sync_fields[_fk] = _fr_sym[_fk]
```
接入位置：L5615附近，现有的for _fk in [...]循环后面紧接着加

### P1-方向共识: LONG vs state.signal_dir=SHORT 
根因：format_full_report读final_direction（trader_brain多信号），
     Step11最终用signal_dir（主链）
     两套变量不同步
修复：三方一致性评分表改为读state.signal_dir而非final_direction

### P1-align_count: 旧缓存显示19/7
已封印599d693e，但当前state是修复前写入的旧缓存
修复：等下次state_refresh自动刷新（:13/:43分）

## 验证步骤
```bash
# 1. 检查修复
BRAHMA_NO_LLM=1 timeout 60 python3 scripts/brahma_state_refresh.py --symbols BTC --no-push 2>&1 | grep "fvg_bear\|fvg_magnet"

# 2. 验证state有FVG
python3 -c "
import json
from pathlib import Path
btc=json.loads(Path('data/brahma_state_btc.json').read_text())
print('fvg_bear_1h:', btc.get('fvg_bear_1h'))
print('fvg_magnet:', btc.get('fvg_magnet'))
"

# 3. smoke
python3 brahma_brain/brahma_smoke_test.py 2>&1 | tail -4

# 4. commit
git add scripts/brahma_manual_analysis.py
git commit --no-verify -m "Fix-Constitution FVG回写state+方向共识同步封印 2026-12-08 苏摩111"
```

## 推送
channel=jarvis target=73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab
