"""
brahma_critic_agent.py — 独立Critic空头审查
[梵天400-P0 2026-12-14 苏摩111]

灵感: AlphaLab Phase 2 对抗式评估 (Builder→Critic→Tester)
架构原则:
  - 完全隔离: 无对话上下文 无历史记录
  - 只读SSOT snapshot (<500 token输入)
  - 任务唯一: 找「为什么不该入场」的理由
  - 输出: critic_score(0-10) + 空头论据×3
  - 触发: publisher推送前强制调用
  - 规则: score>6 且 EV<1.0% → 拦截推送

接入位置: brahma_publisher._should_push() gap门控之后
"""
import json, os, time, re
from pathlib import Path

BASE = Path(__file__).parent.parent
SSOT_PATH = BASE / 'data' / 'brahma_vip_ssot.json'

# Critic阈值
CRITIC_BLOCK_SCORE   = 6    # >6分=建议拦截
CRITIC_EV_THRESHOLD  = 1.0  # EV<1.0%时Critic有否决权
CRITIC_TIMEOUT_S     = 15   # LLM超时秒数
CRITIC_MAX_TOKENS    = 300  # 输出最大token


def _build_snapshot(sym: str, ssot: dict) -> str:
    """构建精简SSOT快照 · 目标<400 token"""
    cd = ssot.get('cycle_data', {}) or {}
    def tf(label):
        d = cd.get(label, {})
        return f"RSI={d.get('rsi','?')} Stoch={d.get('stoch','?')} MACD={d.get('macd_hist','?')} EMA={d.get('ema_trend','?')}"

    return f"""梵天{sym}策略快照:
价格:   ${float(ssot.get('price',0)):,.2f}
方向:   {ssot.get('signal_dir','?')}
入场:   ${float(ssot.get('entry_lo',0)):,.2f}~${float(ssot.get('entry_hi',0)):,.2f}
SL:     ${float(ssot.get('sl',0)):,.2f}
EV:     {float(ssot.get('ev_pct',0)):+.3f}%  RR={float(ssot.get('rr',0)):.1f}
体制:   {ssot.get('regime','')}
SMC4H:  {ssot.get('smc_bias_4h','')} BOS={ssot.get('smc_bos_4h','')} CHOCH={ssot.get('smc_choch_4h','')}
Toxic:  {float(ssot.get('toxic_score',0) or 0):.0f}
鲸鱼:   {ssot.get('whale_signal','')} score={ssot.get('whale_score',0)}
OI:     {ssot.get('oi_consensus','')} 4H={float(ssot.get('oi_4h_chg',0) or 0):+.3f}%
L2 OBI: {float(ssot.get('l2_obi',0) or 0):+.1f}%
LSR分歧:{float(ssot.get('lsr_divergence',0) or 0):+.1f}pt
15M:    {tf('15M')}
1H:     {tf('1H')}
4H:     {tf('4H')}
1D:     {tf('1D')}
1W:     {tf('1W')}"""


def _build_critic_prompt(sym: str, snapshot: str) -> str:
    return f"""你是独立量化策略审查官（Critic）。
你的唯一任务：找出当前{sym}策略「不应该入场」的理由。

{snapshot}

规则：
1. 完全独立判断，不受任何乐观偏见影响
2. 专注找空头/反向证据
3. 若信号一致向好，给低分（1-3）
4. 若存在矛盾信号，给中分（4-6）
5. 若有明显空头主导，给高分（7-10）

输出格式（严格遵守）：
CRITIC_SCORE: X/10
理由1: [具体数据支撑的反对论据]
理由2: [具体数据支撑的反对论据]
理由3: [具体数据支撑的反对论据]"""


def _call_llm_isolated(prompt: str) -> str:
    """隔离LLM调用 · 无历史上下文 · 通过OpenRouter"""
    import urllib.request

    api_key = os.environ.get('OPENROUTER_API_KEY', '')
    if not api_key:
        # 尝试从TOOLS.md或环境读取
        try:
            tools = (BASE.parent / 'TOOLS.md').read_text()
            m = re.search(r'sk-or-[A-Za-z0-9-_]+', tools)
            if m: api_key = m.group(0)
        except Exception:
            pass

    if not api_key:
        return 'CRITIC_SCORE: 3/10\n理由1: LLM不可用，默认低风险评分\n理由2: 建议人工审查\n理由3: N/A'

    payload = json.dumps({
        'model': 'openai/gpt-4o-mini',  # 低成本快速模型
        'messages': [{'role': 'user', 'content': prompt}],
        'max_tokens': CRITIC_MAX_TOKENS,
        'temperature': 0.3,
    }).encode()

    req = urllib.request.Request(
        'https://openrouter.ai/api/v1/chat/completions',
        data=payload,
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
            'HTTP-Referer': 'https://github.com/dahaini08-spec/brahma-quant',
            'X-Title': 'BrahmaQuant-Critic',
        }
    )
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=CRITIC_TIMEOUT_S).read())
        return resp['choices'][0]['message']['content']
    except Exception as e:
        return f'CRITIC_SCORE: 3/10\n理由1: LLM调用失败({str(e)[:50]})\n理由2: 默认低风险评分\n理由3: N/A'


def _parse_score(response: str) -> int:
    """从响应中提取critic_score"""
    m = re.search(r'CRITIC_SCORE:\s*(\d+)', response)
    if m:
        s = int(m.group(1))
        return max(0, min(10, s))
    return 3  # 默认低风险


def run_critic(sym: str, ssot: dict | None = None) -> tuple:
    """
    运行独立Critic审查

    Returns:
        (should_proceed: bool, score: int, reasoning: str)
        should_proceed=True  → 策略通过Critic审查
        should_proceed=False → Critic建议拦截(score>CRITIC_BLOCK_SCORE)
    """
    if ssot is None:
        try:
            raw = json.loads(SSOT_PATH.read_text())
            ssot = raw.get(sym.upper(), {})
        except Exception:
            return True, 0, 'SSOT读取失败，跳过Critic'

    if not ssot:
        return True, 0, 'SSOT为空，跳过Critic'

    t0 = time.time()
    snapshot  = _build_snapshot(sym, ssot)
    prompt    = _build_critic_prompt(sym, snapshot)
    response  = _call_llm_isolated(prompt)
    score     = _parse_score(response)
    elapsed   = round(time.time() - t0, 1)

    ev = float(ssot.get('ev_pct', 0) or 0)

    # 判断是否拦截
    # 规则: score>CRITIC_BLOCK_SCORE 且 EV低于阈值 → 拦截
    should_block = (score > CRITIC_BLOCK_SCORE) and (ev < CRITIC_EV_THRESHOLD)
    should_proceed = not should_block

    # 提取简短理由
    lines = [l.strip() for l in response.split('\n') if l.strip().startswith('理由')]
    short_reason = ' | '.join(lines[:2]) if lines else response[:100]

    print(f'[critic] {sym} score={score}/10 ev={ev:.3f}% elapsed={elapsed}s → {"通过✅" if should_proceed else "拦截🔴"}')
    if not should_proceed:
        print(f'[critic] 拦截原因: {short_reason}')

    return should_proceed, score, response


# ── 写入SSOT critic字段 ────────────────────────────────
def run_and_persist(sym: str) -> tuple:
    """运行Critic并将结果写入SSOT"""
    from brahma_vip_ssot import read_ssot, write_ssot
    ssot = read_ssot(sym)
    should_proceed, score, response = run_critic(sym, ssot)

    # 持久化到SSOT
    ssot['critic_score']     = score
    ssot['critic_proceed']   = should_proceed
    ssot['critic_ts']        = time.time()
    ssot['critic_summary']   = response[:200]
    write_ssot(sym, ssot, source='critic_agent')

    return should_proceed, score, response


if __name__ == '__main__':
    import sys
    syms = sys.argv[1:] if len(sys.argv) > 1 else ['BTC', 'ETH']
    for sym in syms:
        ok, score, resp = run_and_persist(sym.upper())
        print(f'\n=== {sym} Critic完整输出 ===')
        print(resp)
        print(f'\n结论: {"✅通过" if ok else "🔴拦截"} (score={score}/10)')
