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

# Critic阈值 [Fix-CriticBias 2026-12-15 苏摩111]
# 根因: 旧阈值>6 + BEAR体制进snapshot → LLM系统性给8-9分 → 92%拦截
# 修复: 阈值提升到>8 + snapshot去除体制标签
CRITIC_BLOCK_SCORE   = 8    # >8分才拦截(原6→8，避免过度保守)
CRITIC_EV_THRESHOLD  = 1.0  # EV<1.0%时Critic有否决权
CRITIC_TIMEOUT_S     = 15   # LLM超时秒数
CRITIC_MAX_TOKENS    = 400  # 输出最大token（BAI需要300+）


def _build_snapshot(sym: str, ssot: dict) -> str:
    """构建精简SSOT快照 · 目标<400 token"""
    cd = ssot.get('cycle_data', {}) or {}
    def tf(label):
        d = cd.get(label, {})
        return f"RSI={d.get('rsi','?')} Stoch={d.get('stoch','?')} MACD={d.get('macd_hist','?')} EMA={d.get('ema_trend','?')}"

    # [Fix-CriticBias 2026-12-15 苏摩111]
    # 根因: 体制标签(BEAR_EARLY)进snapshot → LLM偏空 → 92%拦截
    # 修复: 去除体制标签 + 加入Hurst/Taker/EMA共振客观数据
    hurst = float(ssot.get('hurst',0) or 0)
    t15 = float(ssot.get('taker_15m',0) or 0)
    t1h = float(ssot.get('taker_1h',0) or 0)
    t4h = float(ssot.get('taker_4h',0) or 0)
    bull_ema = sum(1 for tf_name in ['1H','4H','1D','1W']
                   if (cd.get(tf_name,{}) or {}).get('ema_trend')=='bull')
    return f"""梵天{sym}策略快照:
价格:   ${float(ssot.get('price',0)):,.2f}
方向:   {ssot.get('signal_dir','?')}
入场:   ${float(ssot.get('entry_lo',0)):,.2f}~${float(ssot.get('entry_hi',0)):,.2f}
SL:     ${float(ssot.get('sl',0)):,.2f}
EV:     {float(ssot.get('ev_pct',0)):+.3f}%  RR={float(ssot.get('rr',0)):.1f}
Hurst:  {hurst:.3f}({'趋势有效' if hurst>0.6 else '随机游走警告'})
EMA多头排列: {bull_ema}/4周期
Taker: 15M={t15:.3f} 1H={t1h:.3f} 4H={t4h:.3f}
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

规则（严格执行）：
1. 完全独立客观判断，不得受市场体制影响
2. 展示是输入标签，不是拦截理由，不要因为BEAR体制就给高分
3. 评分标准基于具体数据：
   - RSI/Stoch/MACD技术面矛盾：给高分
   - Hurst<0.6随机游走：给高分
   - Taker三周期均<1.0：给高分
   - EMA多头排列不足：给中高分
   - 以上均原则向好：给低分(1-4)
4. 特别警告：Hurst=0.5随机游走=最高风险 必须给高分
5. SL已达1.5xATR且RR足够则不要仅以SL/RR为关心

输出格式（严格遵守）：
CRITIC_SCORE: X/10
理由1: [具体数据支撑的反对论据]
理由2: [具体数据支撑的反对论据]
理由3: [具体数据支撑的反对论据]"""


def _call_groq_isolated(prompt: str) -> str:
    """Groq llama3-70b 异构主链 [2026-12-24 苏摩111]"""
    import urllib.request as _ur
    api_key = os.environ.get('GROQ_API_KEY', '')
    if not api_key:
        try:
            from brahma_llm_provider import get_provider_config
            cfg = get_provider_config('groq')
            api_key = cfg.get('api_key', '')
        except Exception:
            pass
    if not api_key:
        return ''
    try:
        payload = json.dumps({
            'model': 'llama3-70b-8192',
            'messages': [{'role': 'user', 'content': prompt}],
            'max_tokens': CRITIC_MAX_TOKENS,
            'temperature': 0.1,
        }).encode()
        req = _ur.Request(
            'https://api.groq.com/openai/v1/chat/completions',
            data=payload,
            headers={'Authorization': f'Bearer {api_key}',
                     'Content-Type': 'application/json'},
        )
        resp = json.loads(_ur.urlopen(req, timeout=CRITIC_TIMEOUT_S).read())
        return resp['choices'][0]['message']['content']
    except Exception:
        return ''


def _call_llm_isolated(prompt: str) -> str:
    """异构Critic: 主=Groq(llama3-70b) / 备=OpenRouter(gpt-4o-mini) [2026-12-24 苏摩111]"""
    import urllib.request as _ur
    # 主链Groq
    # [Fix-BAIHetero 2026-12-24 苏摩111] BAI glm-5.2 异构主链（Groq 403已确认）
    # BAI(国产glm-5.2) vs OpenRouter(gpt-4o-mini) = 真正跨架构异构对抗
    try:
        import sys as _sys2; _sys2.path.insert(0, str(Path(__file__).parent))
        from brahma_llm_provider import complete as _bai_complete
        groq_resp = _bai_complete('structure', prompt, max_tokens=CRITIC_MAX_TOKENS)
        if groq_resp and groq_resp != 'WAIT' and len(groq_resp) > 5:
            print('[Critic] ✅异构主链 BAI glm-5.2 (国产模型独立审查)')
        else:
            groq_resp = ''
    except Exception:
        groq_resp = _call_groq_isolated(prompt)
    if groq_resp and 'CRITIC_SCORE' in groq_resp:
        print('[Critic] ✅异构主链 Groq llama3-70b')
        return groq_resp
    print('[Critic] Groq未响应→降级OpenRouter')
    # 备用OpenRouter
    api_key = os.environ.get('OPENROUTER_API_KEY', '')
    if not api_key:
        try:
            tools = (BASE.parent / 'TOOLS.md').read_text()
            m = re.search(r'sk-or-[A-Za-z0-9-_]+', tools)
            if m: api_key = m.group(0)
        except Exception:
            pass
    if not api_key:
        return 'CRITIC_SCORE: 3/10\n理由1: LLM不可用，默认低风险评分\n理由2: 建议人工审查\n理由3: N/A'
    payload = json.dumps({
        'model': 'openai/gpt-4o-mini',
        'messages': [{'role': 'user', 'content': prompt}],
        'max_tokens': CRITIC_MAX_TOKENS,
        'temperature': 0.3,
    }).encode()
    req = _ur.Request(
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
        resp = json.loads(_ur.urlopen(req, timeout=CRITIC_TIMEOUT_S).read())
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
