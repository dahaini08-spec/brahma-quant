"""
brahma_llm_provider.py — 统一LLM Provider抽象层
[梵天400-P1 2026-12-14 苏摩111]

灵感: AlphaLab provider.py 协议
  所有LLM调用走统一接口，模型切换只改配置
  OpenAI格式统一 → 自动路由到正确后端

议会三院异构配置(消灭同质化):
  院1 量化院: Groq/qwen3.8-27b (速度优先，纯数据)
  院2 宏观院: OpenRouter/xing4.0-29b (宏观视角)
  院3 结构院: BAI/glm-5.2 (结构SMC视角)
  Critic:    OpenRouter/gpt-4o-mini (独立审查)
  Fallback:  规则兜底(任何LLM失败时)

接入位置:
  - free_llm_client.council_three_way() → 调用本模块
  - brahma_critic_agent._call_llm_isolated() → 调用本模块
"""
import json, os, time, re, ssl
import urllib.request
from pathlib import Path

BASE = Path(__file__).parent.parent

# ── Key加载 ────────────────────────────────────────────────────────────────

def _load_key(name: str) -> str:
    for ep in [BASE / '.env', BASE / 'alerts' / '.env']:
        if ep.exists():
            for line in ep.read_text().splitlines():
                if line.startswith(f'{name}='):
                    return line.split('=', 1)[1].strip()
    return os.environ.get(name, '')

GROQ_KEY    = _load_key('GROQ_API_KEY')
OR_KEY      = _load_key('OPENROUTER_API_KEY')
BAI_KEY     = _load_key('BAI_API_KEY')

# ── 议会三院模型路由表 ────────────────────────────────────────────────────

COUNCIL_PROVIDERS = {
    # 院1: 量化院 — Groq速度最快，纯数字数据分析
    'quant': {
        'url':     'https://api.groq.com/openai/v1/chat/completions',
        'model':   'qwen/qwen3.8-27b',
        'key_var': 'GROQ_KEY',
        'role':    '量化Bot(数据派)',
        'timeout': 10,
    },
    # 院2: 宏观院 — OpenRouter, 宏观/趋势视角
    'macro': {
        'url':     'https://openrouter.ai/api/v1/chat/completions',
        'model':   'xingchen-agi/xing4.0-29b-a4b:free',
        'key_var': 'OR_KEY',
        'role':    '宏观Bot(趋势派)',
        'timeout': 15,
        'extra_headers': {
            'HTTP-Referer': 'https://github.com/dahaini08-spec/brahma-quant',
            'X-Title': 'BrahmaQuant-Council',
        }
    },
    # 院3: 结构院 — BAI/glm-5.2, SMC结构视角
    'structure': {
        'url':     'https://api.b.ai/v1/chat/completions',
        'model':   'glm-5.2',
        'key_var': 'BAI_KEY',
        'role':    '结构Bot(SMC派)',
        'timeout': 15,
    },
    # Critic: 独立审查 — OpenRouter低成本快速
    'critic': {
        'url':     'https://openrouter.ai/api/v1/chat/completions',
        'model':   'openai/gpt-4o-mini',
        'key_var': 'OR_KEY',
        'role':    'Critic(独立审查)',
        'timeout': 15,
        'extra_headers': {
            'HTTP-Referer': 'https://github.com/dahaini08-spec/brahma-quant',
            'X-Title': 'BrahmaQuant-Critic',
        }
    },
}

# ── 核心调用接口 ────────────────────────────────────────────────────────────

def complete(
    role: str,
    prompt: str,
    max_tokens: int = 200,
    temperature: float = 0.3,
    fallback: str = 'WAIT',
) -> str:
    """
    统一LLM调用接口 — AlphaLab provider.complete()风格
    
    Args:
        role: 'quant' | 'macro' | 'structure' | 'critic'
        prompt: 用户prompt (system角色已内置在COUNCIL_PROVIDERS)
        max_tokens: 输出最大token
        temperature: 采样温度
        fallback: LLM不可用时的规则兜底值
    
    Returns:
        LLM输出文本，失败时返回fallback
    """
    cfg = COUNCIL_PROVIDERS.get(role)
    if not cfg:
        return fallback

    # 获取对应API Key
    key = globals().get(cfg['key_var'], '')
    if not key:
        return fallback

    payload = json.dumps({
        'model': cfg['model'],
        'messages': [{'role': 'user', 'content': prompt}],
        'max_tokens': max_tokens,
        'temperature': temperature,
    }).encode()

    headers = {
        'Authorization': f'Bearer {key}',
        'Content-Type': 'application/json',
    }
    headers.update(cfg.get('extra_headers', {}))

    req = urllib.request.Request(cfg['url'], data=payload, headers=headers)
    try:
        ctx = ssl.create_default_context()
        resp = json.loads(urllib.request.urlopen(req, timeout=cfg['timeout'], context=ctx).read())
        return resp['choices'][0]['message']['content'].strip()
    except Exception as e:
        print(f'[llm_provider] {role}({cfg["model"]}) 失败: {str(e)[:60]} → fallback={fallback}')
        return fallback


def complete_council_three(
    sym: str,
    quant_prompt: str,
    macro_prompt: str,
    structure_prompt: str,
) -> dict:
    """
    三院异构并发调用 — 消灭同质化
    
    Returns:
        {'quant': 'LONG'|'SHORT'|'WAIT',
         'macro': '...',
         'structure': '...',
         'verdict': '...',  # 2/3多数
         'heterogeneous': True}  # 标记为异构三院
    """
    import concurrent.futures as cf

    tasks = {
        'quant':     (quant_prompt,     'quant'),
        'macro':     (macro_prompt,     'macro'),
        'structure': (structure_prompt, 'structure'),
    }

    votes = {}
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            pool.submit(complete, role, prompt, 10, 0.2, 'WAIT'): name
            for name, (prompt, role) in tasks.items()
        }
        for fut in cf.as_completed(futures, timeout=20):
            name = futures[fut]
            try:
                raw = fut.result().strip().upper()
                v = 'LONG' if 'LONG' in raw else ('SHORT' if 'SHORT' in raw else 'WAIT')
                votes[name] = v
            except Exception:
                votes[name] = 'WAIT'

    # 2/3多数裁决
    from collections import Counter
    cnt = Counter(votes.values())
    verdict = cnt.most_common(1)[0][0]
    
    # 一致性分析
    unique = len(set(votes.values()))
    consensus = 'UNANIMOUS' if unique == 1 else ('SPLIT' if unique == 3 else 'MAJORITY')
    
    return {
        'quant':        votes.get('quant', 'WAIT'),
        'macro':        votes.get('macro', 'WAIT'),
        'structure':    votes.get('structure', 'WAIT'),
        'verdict':      verdict,
        'consensus':    consensus,
        'heterogeneous': True,
        'models': {
            'quant':     COUNCIL_PROVIDERS['quant']['model'],
            'macro':     COUNCIL_PROVIDERS['macro']['model'],
            'structure': COUNCIL_PROVIDERS['structure']['model'],
        }
    }


def available_providers() -> dict:
    """返回当前可用provider状态"""
    return {
        role: bool(globals().get(cfg['key_var'], ''))
        for role, cfg in COUNCIL_PROVIDERS.items()
    }


if __name__ == '__main__':
    print('=== brahma_llm_provider 可用状态 ===')
    for role, ok in available_providers().items():
        cfg = COUNCIL_PROVIDERS[role]
        print(f'  {role:10s} ({cfg["model"]:35s}): {"✅" if ok else "❌无Key"}')
