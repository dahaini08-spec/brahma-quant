# 梵天400 · 顶层全局系统化设计文档
> 封印日期: 2026-12-14 | 苏摩111 | 基于梵天300全量复盘+AlphaLab深度剖析

---

## 一、梵天300终态评估（客观量化）

### 技术债精确量化

| 债项 | 现状 | 影响 | 优先级 |
|------|------|------|--------|
| 议会三院同质化 | 3院同一模型=0差异 | 确认偏差无法消除 | P0 |
| 无Critic Agent | 逆势信号无独立审查 | 四空信号仍推LONG | P0 |
| LLM调用分散 | 6个文件各自调用 | 切换模型=改6个文件 | P1 |
| event_runner bash | 8步骤无标准化接口 | 失败无自动重试 | P1 |
| 无Playbook机制 | MEMORY.md人工更新 | 不能自动进化 | P1(n≥50解锁) |
| signal_tracker n=0 | WR机制未激活 | Balyasny模式无数据 | P2(时间解锁) |

### 梵天300成就量化

```
332 commits · 41个核心模块 · 90维SSOT
一个月从工具→预判型量化系统

数据层:  fapi实时 → cycle_data五周期 → 90维SSOT ✅
分析层:  SMC+OI+Taker+LSR+L2+鲸鱼 → P2融合 ✅
信号层:  EV门控+gap门控+去重+SL铁律 ✅
推送层:  renderer 80维输出 → 15min cron ✅
对外层:  API Gateway V1 + ngrok HTTPS ✅
```

---

## 二、梵天 × AlphaLab 顶层对比（终版）

```
维度          梵天300        AlphaLab       结论
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
实时数据       ★★★★★         ★★☆           梵天领先 · 不可逆优势
执行安全       ★★★★★         ★☆☆           梵天领先 · 核心竞争力
对抗审查       ★★☆           ★★★★★        AlphaLab领先 · 借鉴P0
自动学习       ★★★☆          ★★★★★        AlphaLab领先 · 借鉴P1
LLM抽象        ★★☆           ★★★★★        AlphaLab领先 · 借鉴P1
任务编排       ★★★☆          ★★★★★        AlphaLab领先 · 借鉴P1
对外接口       ★★★★☆         ★★★★★        基本持平(今日追上)
人工门控       ★★★★★         ☆☆☆           梵天独有 · 不可替代
```

**最终裁决：梵天在「实盘安全+数据真实性」领先，AlphaLab在「自动进化+架构工程化」领先。**

---

## 三、梵天400 · 三阶段升级路线图

### Phase 400-A：对抗式审查（P0 · 2~4小时落地）

**灵感来源：** AlphaLab Phase 2 Builder→Critic→Tester

**问题根因：** 现有三方在同一对话上下文 → 确认偏差 → 四空信号仍推LONG

**实现方案：**
```python
# brahma_critic_agent.py
# 接入位置: brahma_publisher._should_push()之后，推送之前

def run_critic(sym: str, ssot: dict) -> tuple[bool, str]:
    """
    启动独立subagent审查VIP策略
    - 无对话上下文（隔离）
    - 只给SSOT精简快照（<500 token）
    - 返回: (通过/拒绝, 空头论据)
    """
    # 构建精简prompt（不含历史对话）
    snapshot = {
        'price':    ssot.get('price'),
        'entry':    f"{ssot.get('entry_lo')}~{ssot.get('entry_hi')}",
        'signal':   ssot.get('signal_dir'),
        'regime':   ssot.get('regime'),
        'smc_bias': ssot.get('smc_bias_4h'),
        'toxic':    ssot.get('toxic_score'),
        'whale':    ssot.get('whale_signal'),
        'oi':       ssot.get('oi_consensus'),
        'rsi_1h':   ssot.get('cycle_data',{}).get('1H',{}).get('rsi'),
        'rsi_1w':   ssot.get('cycle_data',{}).get('1W',{}).get('rsi'),
    }
    critic_prompt = f"""
    你是独立的量化策略审查官。
    以下是梵天当前BTC/ETH策略快照:
    {json.dumps(snapshot, ensure_ascii=False)}

    任务: 找出3个「不应该入场」的理由。
    输出格式:
    CRITIC_SCORE: X/10  (10=强烈反对入场)
    理由1: ...
    理由2: ...
    理由3: ...
    """
    # 调用隔离LLM（不含对话历史）
    response = _llm_call_isolated(critic_prompt)
    score = _parse_score(response)
    return (score <= 6, response, score)
```

**触发规则：**
```python
# 在brahma_publisher._should_push()中加入:
critic_ok, critic_msg, critic_score = run_critic(sym, ssot)
if not critic_ok:  # score > 6
    # 不阻断推送，但提升EV门槛
    if ev < 1.0:
        return False, f'Critic拒绝(score={critic_score}/10): {critic_msg[:100]}'
```

**接入位置：** `brahma_publisher.py` → `_should_push()` 函数，gap门控之后

---

### Phase 400-B：Playbook自动积累（P1 · n≥50解锁）

**灵感来源：** AlphaLab Playbook在线学习

**触发条件：** signal_tracker.json任意标的n≥10条

**实现方案：**
```python
# brahma_playbook.py
# 每日cron触发，分析signal_tracker生成playbook

def generate_playbook() -> dict:
    tracker = json.loads(Path('data/signal_tracker.json').read_text())
    playbook = {}
    for sym, data in tracker.items():
        signals = data.get('signals', [])
        if len(signals) < 5:
            continue
        # 体制×WR矩阵
        regime_wr = {}
        for s in signals:
            r = s.get('regime', 'UNKNOWN')
            win = s.get('win', False)
            regime_wr.setdefault(r, []).append(1 if win else 0)
        playbook[sym] = {
            'regime_wr': {r: sum(v)/len(v) for r,v in regime_wr.items()},
            'best_regime': max(regime_wr, key=lambda r: sum(regime_wr[r])/len(regime_wr[r])),
            'sample_size': len(signals),
            'updated': time.time()
        }
    return playbook
```

**注入位置：** `brahma_publisher.py` → `push_vip()` 函数，渲染前附加playbook摘要

---

### Phase 400-C：LLM Provider抽象（P1 · 议会三院异构）

**灵感来源：** AlphaLab provider.py协议

**问题：** 议会三院同一模型 = 3个yes-man

**实现方案：**
```python
# brahma_llm_provider.py
class BrahmaLLMProvider:
    PROVIDERS = {
        'council_1': {'model': 'openai/gpt-4o',          'role': '量化工程师'},
        'council_2': {'model': 'anthropic/claude-3-5-sonnet', 'role': '策略审判官'},
        'council_3': {'model': 'google/gemini-2.0-flash', 'role': '宏观分析师'},
        'critic':    {'model': 'anthropic/claude-opus-4', 'role': '独立Critic'},
    }
    def complete(self, role: str, prompt: str) -> str:
        cfg = self.PROVIDERS[role]
        # 统一接口: OpenRouter代理所有模型
        return _openrouter_call(cfg['model'], prompt)
```

**接入位置：** `brahma_council.py` → 三院各使用不同provider

---

## 四、高效化优化铁律（防止系统性退化）

### 六条不可违反铁律

```
①  不重复造轮子
    AlphaLab已验证的设计 → 直接移植接口
    梵天独有的优势 → 保持并强化

②  新模块必须声明接入位置
    声明: 「接入brahma_publisher.py _should_push()之后」
    禁止: 新建孤立模块无调用方

③  一次只做一个P0
    当前P0: Critic Agent
    P1等Critic封印后再启动

④  smoke test 17/17 是封印前提
    任何修改不退化已有功能

⑤  SSOT是唯一数据源
    Critic Agent只读SSOT snapshot
    不建数据副本 不调外部API

⑥  Token效率优先
    Critic prompt < 500 token
    Playbook摘要 < 200 token注入
```

### 质量门控体系

```
代码完成 → smoke 17/17 → Critic自测 → 封印 → push
   ↑                                          ↓
   └──────────── MEMORY.md更新 ←─────────────┘
```

---

## 五、梵天300→400能力跃迁图

```
梵天300 (今日终态)
  数据层:  90维SSOT · 五周期 · L2+鲸鱼  ✅
  分析层:  SMC+P2融合                    ✅
  信号层:  EV+gap门控+SL铁律            ✅
  推送层:  gap门控80维输出               ✅
  对外层:  API Gateway V1               ✅
  缺失:    Critic · Playbook · LLM抽象   ❌

梵天400 (目标终态)
  +Critic:   自动空头攻防 → 推送质量+30分
  +Playbook: 自动进化 → 越运行越精准
  +LLM异构:  三院独立模型 → 真正三方对立
  +Executor: Python标准化 → 任务失败自动重试
```

---

## 六、实施节奏建议

```
今日完成(梵天300封印):
  ✅ API Gateway V1 (d6752a98)
  ✅ BRAHMA_SYSTEM_BRIEFING.md
  ✅ Fix-NoiseGate (95d674c2)
  ✅ Fix-80D · Fix-FullCycle (今日系列)

梵天400-A (下一session · 等苏摩111):
  P0: brahma_critic_agent.py
      接入: publisher._should_push()
      工时: 2~4小时

梵天400-B (n≥10条信号后):
  P1: brahma_playbook.py
      接入: publisher.push_vip()

梵天400-C (400-A封印后):
  P1: brahma_llm_provider.py
      接入: brahma_council.py三院
```

---

*梵天400设计院 · 苏摩111 · 2026-12-14*
*「不追价，不幻觉，不确认偏差。系统说了算。」*
