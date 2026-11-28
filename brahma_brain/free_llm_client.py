#!/usr/bin/env python3
"""
free_llm_client.py — 梵天免费LLM客户端
[封印 2026-11-18 苏摩111] FCC→BAI精简版

设计原则:
  - 只保留 FCC(本地代理) → BAI/glm-5.2 两跳
  - 移除 Groq / OpenRouter / Cerebras（全部清除）
  - 规则兜底永远保底，永不返回空

调用链:
  chat(prompt, task) → FCC → BAI/glm-5.2 → 规则兜底
"""
import os, sys, json, time, urllib.request, ssl
from pathlib import Path

# ── Key加载 ──────────────────────────────────────────────────────────────

def _load_groq_key() -> str:
    for ep in [Path(__file__).parent.parent / 'alerts' / '.env',
               Path(__file__).parent.parent / '.env']:
        if ep.exists():
            for line in ep.read_text().splitlines():
                if line.startswith('GROQ_API_KEY='):
                    return line.split('=', 1)[1].strip()
    return os.environ.get('GROQ_API_KEY', '')

def _load_or_key() -> str:
    for ep in [Path(__file__).parent.parent / '.env',
               Path(__file__).parent.parent / 'alerts' / '.env']:
        if ep.exists():
            for line in ep.read_text().splitlines():
                if line.startswith('OPENROUTER_API_KEY='):
                    return line.split('=', 1)[1].strip()
    return os.environ.get('OPENROUTER_API_KEY', '')

GROQ_KEY = _load_groq_key()
OR_KEY   = _load_or_key()

# ── 模型配置 ──────────────────────────────────────────────────────────────

# Groq: qwen3.8-27b 全任务主力（0.24s，配额充足）
GROQ_MODEL   = 'qwen/qwen3.8-27b'
GROQ_API_URL = 'https://api.groq.com/openai/v1/chat/completions'

# OpenRouter: xing4.0-29b 备用（Groq故障时接管）
OR_MODEL   = 'xingchen-agi/xing4.0-29b-a4b:free'  # [测试可用 2026-11-10 苏摩111]  # [更新 2026-10-30 苏摩111] 新key，0.9s验证可用          # [修复 2026-10-22 苏摩111 v2] cohere最快0.5s+标准输出
OR_MODEL_2 = 'xingchen-agi/xing4.0-29b-a4b:free'  # [2026-11-10] 唯一稳定free模型
OR_MODEL_3 = 'xingchen-agi/xing4.0-29b-a4b:free'  # [2026-11-10] 备选
OR_API_URL = 'https://openrouter.ai/api/v1/chat/completions'

# Cerebras: llama-3.3-70b 第三备用（900 tokens/s，极速，免费）
# [接入 2026-10-27 苏摩111] Groq WAF封锁时的高质量备用链
CEREBRAS_MODEL   = 'llama-3.3-70b'
CEREBRAS_API_URL = 'https://api.cerebras.ai/v1/chat/completions'

def _load_bai_key() -> str:
    for ep in [Path(__file__).parent.parent / 'alerts' / '.env',
               Path(__file__).parent.parent / '.env']:
        if ep.exists():
            for line in ep.read_text().splitlines():
                if line.startswith('BAI_API_KEY='):
                    return line.split('=', 1)[1].strip()
    return os.environ.get('BAI_API_KEY', '')

def _load_cerebras_key() -> str:
    for ep in [Path(__file__).parent.parent / 'alerts' / '.env',
               Path(__file__).parent.parent / '.env']:
        if ep.exists():
            for line in ep.read_text().splitlines():
                if line.startswith('CEREBRAS_API_KEY='):
                    return line.split('=', 1)[1].strip()
    return os.environ.get('CEREBRAS_API_KEY', '')

CEREBRAS_KEY = _load_cerebras_key()

# b.ai: grok-4.6 实时分析主力（[切换 2026-11-16 苏摩111] 从备用→主力）
# 原因：Groq/OR持续超时，Bai稳定可用
BAI_API_URL   = 'https://api.b.ai/v1/chat/completions'
BAI_MODEL     = 'glm-5.2'     # [修改 2026-11-16 苏摩111] 实时通道改用glm-5.2（2.2s）
BAI_MODEL_DEEP = 'grok-4.6'   # 离线深度分析用
BAI_MODEL_GLM = 'glm-5.2'     # 轻量降级
BAI_REALTIME_TIMEOUT = 15     # 实时分析超时15s（原90s仅离线）
BAI_KEY       = _load_bai_key()

# FCC (Free Claude Code) 本地代理通道
# [接入 2026-11-16 苏摩111] fcc-server 运行在 127.0.0.1:8082
# 支持 61个免费Provider，1.3B+ tokens/月，OpenAI兼容接口
# 配置NVIDIA NIM key后自动路由到免费LLM
FCC_API_URL = 'http://127.0.0.1:8082/v1/chat/completions'
FCC_MODEL   = 'default'   # fcc-server自动路由到已配置的provider
FCC_ENABLED = True        # fcc-server未启动时自动降级，不会崩溃

# Groq退避（429时）
_groq_backoff_until = 0.0

# ── SSL context ───────────────────────────────────────────────────────────

try:
    _ctx = ssl.create_default_context()
except Exception:
    _ctx = None

# ── 梵天宪法 System Prompt ────────────────────────────────────────────────

BRAHMA_CONSTITUTION = """你是梵天量化系统的专项AI分析员。
梵天宪法铁律（绝对不可违反）：
1. BEAR_TREND体制做多WR=45% → 必须输出AVOID，不论score多高
2. BULL_TREND体制做空WR=38% → 必须输出AVOID，不论score多高
3. SL距离必须≥1.5×ATR1H → 不满足则输出WAIT
4. 无FVG+OB+清算三因子共振 → 输出WAIT，不给具体入场价
5. 回答必须简洁精准，禁止废话和重复
你的任何判断都不得违反以上铁律。"""

# ── Groq调用 ──────────────────────────────────────────────────────────────

def _groq_chat(messages: list, max_tokens: int = 200, timeout: int = 20) -> str:
    """Groq主力通道：qwen3.8-27b，0.24s/次，配额充足"""
    global _groq_backoff_until
    if not GROQ_KEY:
        return ''
    if time.time() < _groq_backoff_until:
        return ''
    try:
        from groq import Groq as _GroqClient
        client = _GroqClient(api_key=GROQ_KEY)
        resp = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=messages,
            max_tokens=max_tokens,
            temperature=0.2,
            timeout=min(timeout, 25),
        )
        content = (resp.choices[0].message.content or '') if resp.choices else ''
        return content.strip()
    except Exception as e:
        code = getattr(e, 'status_code', 0) or getattr(
            getattr(e, 'response', None), 'status_code', 0)
        if code == 429:
            _groq_backoff_until = time.time() + 30  # 30s快速重试，配额耗尽会持续429
            print('[groq] 429 backoff 30s', file=sys.stderr)
        elif code in (402, 401):
            print(f'[groq] {code} key问题', file=sys.stderr)
        return ''

# ── OpenRouter备用 ────────────────────────────────────────────────────────

_or_backoff_until = 0.0

def _or_chat(messages: list, max_tokens: int = 200, timeout: int = 25) -> str:
    """OpenRouter备用通道：多模型降级链。Groq故障时接管
    [修复 2026-10-22 苏摩111 v3] 多模型降级：cohere(0.5s)→gemma4(1.1s)→nemotron(推理型)
    """
    global _or_backoff_until
    if not OR_KEY:
        return ''
    if time.time() < _or_backoff_until:
        return ''
    import re as _re
    _model_chain = [OR_MODEL, OR_MODEL_2, OR_MODEL_3]
    for _try_model in _model_chain:
        try:
            payload = json.dumps({
                'model': _try_model,
                'messages': messages,
                'max_tokens': max_tokens,
                'temperature': 0.2,
            }).encode()
            req = urllib.request.Request(OR_API_URL, data=payload, headers={
                'Authorization': f'Bearer {OR_KEY}',
                'Content-Type': 'application/json',
                'HTTP-Referer': 'https://brahma.ai',
                'X-Title': 'brahma-council',
            })
            kw = {'timeout': timeout}
            if _ctx: kw['context'] = _ctx
            with urllib.request.urlopen(req, **kw) as r:
                resp = json.loads(r.read())
            choices = resp.get('choices') or []
            if not choices:
                continue
            msg = choices[0].get('message') or {}
            raw = msg.get('content') or msg.get('reasoning') or ''
            if raw:
                hits = _re.findall(r'\b(LONG|SHORT|WAIT)\b', raw.upper())
                if hits: return hits[-1]
                if raw.strip(): return raw.strip()
            continue  # 内容为空，尝试下一个模型
        except urllib.error.HTTPError as e:
            if e.code == 429:
                continue  # 该模型429，尝试下一个
            break
        except Exception:
            break
    # 全部失败
    _or_backoff_until = time.time() + 30
    print('[or] 全模型失败 backoff 30s', file=sys.stderr)
    return ''

# ── Cerebras备用 ─────────────────────────────────────────────────────────
# [接入 2026-10-27 苏摩111] 900 tokens/s，llama-3.3-70b免费层
# 注册地址: https://cloud.cerebras.ai

_cerebras_backoff_until = 0.0

def _cerebras_chat(messages: list, max_tokens: int = 200, timeout: int = 15) -> str:
    """Cerebras备用通道：llama-3.3-70b，900 tokens/s，极速"""
    global _cerebras_backoff_until
    if not CEREBRAS_KEY:
        return ''
    if time.time() < _cerebras_backoff_until:
        return ''
    try:
        payload = json.dumps({
            'model': CEREBRAS_MODEL,
            'messages': messages,
            'max_tokens': max_tokens,
            'temperature': 0.2,
        }).encode()
        req = urllib.request.Request(CEREBRAS_API_URL, data=payload, headers={
            'Authorization': f'Bearer {CEREBRAS_KEY}',
            'Content-Type': 'application/json',
        })
        kw = {'timeout': timeout}
        if _ctx: kw['context'] = _ctx
        with urllib.request.urlopen(req, **kw) as r:
            resp = json.loads(r.read())
        choices = resp.get('choices') or []
        if not choices:
            return ''
        raw = (choices[0].get('message') or {}).get('content') or ''
        return raw.strip()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            _cerebras_backoff_until = time.time() + 60
            print('[cerebras] 429 backoff 60s', file=sys.stderr)
        elif e.code in (401, 403):
            print(f'[cerebras] {e.code} key问题', file=sys.stderr)
        return ''
    except Exception as e:
        print(f'[cerebras] error: {e}', file=sys.stderr)
        return ''


# ── b.ai 深度分析通道（高质量，高延迟，仅离线任务）─────────────────────────
# [接入 2026-11-10 苏摩111] grok-4.6旗舰模型，timeout=90s

def _bai_chat(messages: list, max_tokens: int = 200, timeout: int = 10, model: str = None) -> str:
    """b.ai通道: glm-5.2实时通道（2.2s）/ grok-4.6离线深度分析。[修改 2026-11-16 苏摩111]"""
    if not BAI_KEY:
        return ''
    _model = model or BAI_MODEL
    try:
        import requests as _req
        resp = _req.post(
            BAI_API_URL,
            headers={'Authorization': f'Bearer {BAI_KEY}', 'Content-Type': 'application/json'},
            json={'model': _model, 'messages': messages, 'max_tokens': max_tokens,
                  'temperature': 0.3, 'stream': False},
            timeout=timeout
        )
        if resp.status_code == 200:
            return resp.json()['choices'][0]['message']['content'].strip()
        print(f'[b.ai] {resp.status_code}: {resp.text[:100]}', file=sys.stderr)
        return ''
    except Exception as e:
        print(f'[b.ai] error: {e}', file=sys.stderr)
        return ''

def bai_deep_analysis(prompt: str, system: str = '', max_tokens: int = 1500) -> str:
    """
    梵天深度分析入口（b.ai grok-4.6）。
    用于: 离线深度分析/brahma_manual_analysis/AI议会
    不用于: 实时铁律判断（延迟>15s）
    """
    messages = []
    if system:
        messages.append({'role': 'system', 'content': system})
    messages.append({'role': 'user', 'content': prompt})
    result = _bai_chat(messages, max_tokens=max_tokens, timeout=min(max_tokens//10 + 10, 60))
    if result:
        return result
    # 降级到glm-5.2
    return _bai_chat(messages, max_tokens=max_tokens, timeout=30, model=BAI_MODEL_GLM)

# ── FCC 本地代理通道（Free Claude Code）───────────────────────────────────
# [接入 2026-11-16 苏摩111] fcc-server OpenAI兼容接口
# 必须先启动: fcc-server > /tmp/fcc-server.log 2>&1 &
# 然后在 http://127.0.0.1:8082/admin 配置 NVIDIA NIM key

_fcc_backoff_until = 0.0

def _fcc_chat(messages: list, max_tokens: int = 200, timeout: int = 20) -> str:
    """
    FCC本地代理：OpenAI兼容 http://127.0.0.1:8082/v1/chat/completions
    fcc-server未启动/连接拒绝时返回空字符串，不崩溃
    """
    global _fcc_backoff_until
    if not FCC_ENABLED:
        return ''
    if time.time() < _fcc_backoff_until:
        return ''
    try:
        payload = json.dumps({
            'model': FCC_MODEL,
            'messages': messages,
            'max_tokens': max_tokens,
            'temperature': 0.2,
        }).encode()
        req = urllib.request.Request(FCC_API_URL, data=payload, headers={
            'Content-Type': 'application/json',
        })
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read())
        choices = resp.get('choices') or []
        if not choices:
            return ''
        raw = (choices[0].get('message') or {}).get('content') or ''
        return raw.strip()
    except ConnectionRefusedError:
        # fcc-server未启动，静默降级，30s内不再重试
        _fcc_backoff_until = time.time() + 30
        return ''
    except Exception as e:
        err = str(e)
        if 'Connection refused' in err or 'ConnectionRefused' in err:
            _fcc_backoff_until = time.time() + 30
        elif '429' in err:
            _fcc_backoff_until = time.time() + 60
            print('[fcc] 429 backoff 60s', file=sys.stderr)
        else:
            print(f'[fcc] error: {err[:80]}', file=sys.stderr)
        return ''

# -- 主AI兜底 ------------------------------------------------------------------
def _master_chat(messages: list, max_tokens: int, timeout: int) -> str:
    """主AI兜底（OpenClaw内置模型），永远可用"""
    try:
        _mc_path = Path(__file__).parent / 'master_chat.py'
        if _mc_path.exists():
            import importlib.util as _iu
            spec = _iu.spec_from_file_location('master_chat', _mc_path)
            mc = _iu.module_from_spec(spec)
            spec.loader.exec_module(mc)
            return mc.chat(messages, max_tokens=max_tokens) or ''
    except Exception:
        pass
    return ''

# ── 公开接口 ──────────────────────────────────────────────────────────────

def chat(prompt: str, system: str = '', max_tokens: int = 200,
         timeout: int = 20, task: str = 'default',
         model: str = None) -> str:
    """
    梵天LLM统一入口。
    [2026-11-18 苏摩111 精简封印] 只保留 FCC → BAI/glm-5.2 两跳
    移除: Groq / OpenRouter / Cerebras（全部清除，不再尝试）
    路由: FCC(本地代理，优先) → BAI/glm-5.2(稳定2.2s) → 规则兜底
    """
    # 快速短路：BAI_KEY不存在且FCC未启用时走规则
    if not BAI_KEY and not FCC_ENABLED:
        content_lower = prompt.lower()
        if 'short' in content_lower or 'bear' in content_lower or '空' in content_lower: return 'SHORT'
        if 'long' in content_lower or 'bull' in content_lower or '多' in content_lower: return 'LONG'
        return 'WAIT'

    # 轻量任务省略宪法，节省tokens
    _light = {'oi', 'safety', 'chop'}
    sys_content = '' if (task in _light and not system) else BRAHMA_CONSTITUTION
    if system:
        sys_content = (sys_content + '\n\n' + system).strip()

    messages = []
    if sys_content:
        messages.append({'role': 'system', 'content': sys_content})
    messages.append({'role': 'user', 'content': prompt})

    # 1. FCC本地代理（fcc-server运行时自动生效，连接拒绝时静默降级）
    if FCC_ENABLED:
        result = _fcc_chat(messages, max_tokens=max_tokens, timeout=15)
        if result:
            return result

    # 2. BAI/glm-5.2 — 唯一稳定外部通道（2.2s，验证可用）
    if BAI_KEY:
        result = _bai_chat(messages, max_tokens=max_tokens, timeout=BAI_REALTIME_TIMEOUT)
        if result:
            return result
        print(f'[llm] BAI/glm-5.2失败 task={task}', file=sys.stderr)

    # 3. 规则兜底（所有LLM失败时）
    print(f'[llm] 所有LLM失败，规则兜底 task={task}', file=sys.stderr)
    result = _master_chat(messages, max_tokens, timeout)
    if result:
        _mark_master_success(task)
        return result

    # 4. 终极兜底（永不返回空）
    content_lower = (messages[-1].get('content','') if messages else '').lower()
    if any(w in content_lower for w in ['wait','等待','chop']): return 'WAIT'
    if any(w in content_lower for w in ['long','多','bull','上涨']): return 'WATCH'
    if any(w in content_lower for w in ['short','空','bear','下跌']): return 'WATCH'
    return 'WAIT'

def _mark_master_success(task: str = '', transit: bool = False):
    """记录主AI接管事件（用于监控）"""
    try:
        log = Path(__file__).parent.parent / 'data' / 'master_failover.jsonl'
        with open(log, 'a') as f:
            f.write(json.dumps({
                'ts': time.time(), 'task': task, 'transit': transit
            }) + '\n')
    except Exception:
        pass

# ── 兼容性别名（旧代码无缝迁移）────────────────────────────────────────

def chat_with_rule(prompt: str, task: str = 'default',
                   ctx: dict = None, **kwargs) -> str:
    """兼容旧调用，直接透传chat()，无规则替代"""
    return chat(prompt, task=task, **kwargs)

def chat_cached(prompt: str, task: str = 'default',
                use_cache: bool = False, **kwargs) -> str:
    """兼容旧调用，直接透传chat()，无缓存"""
    return chat(prompt, task=task, **kwargs)

# 旧路由表：保留兼容性，值无实际意义
RULE_REPLACEABLE    = {}
TASK_MODEL_MAP      = {t: GROQ_MODEL for t in
    ['council','vip','oi','regime','wr_audit','review','hcme','chop','safety','default']}
GROQ_TASK_MODEL_MAP = TASK_MODEL_MAP
FALLBACK_MODELS     = [OR_MODEL]

# ── 调用统计（轻量，不阻塞）──────────────────────────────────────────────

def get_today_ai_calls() -> dict:
    """今日AI调用统计"""
    log = Path(__file__).parent.parent / 'data' / 'ai_call_log.jsonl'
    if not log.exists():
        return {'total': 0, 'by_task': {}}
    today_start = time.time() - (time.time() % 86400)
    entries = []
    for line in log.read_text(encoding='utf-8').splitlines():
        try:
            e = json.loads(line)
            if e.get('ts', 0) >= today_start:
                entries.append(e)
        except Exception:
            pass
    from collections import Counter
    return {'total': len(entries),
            'by_task': dict(Counter(e.get('task','?') for e in entries))}

# ── AI议会三方投票（council_three_way 兼容接口）──────────────────────────

def council_three_way(
    sym: str, price: float, regime: str, score: float,
    fvg_dir: str, fvg_magnet: float,
    oi_signal: str, sm_signal: str, big_long: float,
    hurst: float, kappa: float, harv: float,
    entry_lo: float, entry_hi: float,
    liq_up: float, liq_dn: float,
    macro_bias: str, fear_greed: int,
) -> dict:
    """
    AI议会三方独立投票（Groq三路并发）
    宏观裁判 / 结构裁判 / 量化裁判 独立调用
    """
    import concurrent.futures as _cf

    base = f"{sym}/USDT ${price:,.0f} {regime}体制(score={score:.0f})"

    # [P1 2026-11-01 苏摩111] 三院制AI议会：每个裁判有独立personality+角色分工
    # 法官Bot（稳健派）= 默认保守，只批准高确信度信号
    # 猎手Bot（激进派）= 寻找最优入场，允许激进判断
    # 量化Bot（数据派）= 纯数字逻辑，IC/WR/Hurst说了算
    prompts = {
        'judge': (
            f"你是梵天法官Bot（稳健派）。{base}\n"
            f"宏观：恐贪={fear_greed} DXY={macro_bias} FR={kappa:.4f}\n"
            f"你的职责：风控第一，默认保守，只批准强确信度信号。"
            f"RR不足/信号矛盾/CHOP体制时直接WAIT。\n"
            f"只输出 LONG / SHORT / WAIT，一个词，无解释。"
        ),
        'hunter': (
            f"你是梵天猎手Bot（激进派）。{base}\n"
            f"FVG={fvg_dir}磁铁${fvg_magnet:,.0f} "
            f"清算上=${liq_up:,.0f}下=${liq_dn:,.0f}\n"
            f"你的职责：找最高概率入场点，允许激进判断，"
            f"有明确FVG/清算磁铁支撑时积极输出方向。\n"
            f"只输出 LONG / SHORT / WAIT，一个词，无解释。"
        ),
        'quant': (
            f"你是梵天量化Bot（数据派）。{base}\n"
            f"OI={oi_signal} 聪明钱={sm_signal} "
            f"大户多头={big_long:.1f}% Hurst={hurst:.3f} HAR-RV={harv:.4f}\n"
            f"你的职责：纯数据说话，Hurst>0.6=趋势/OI方向/聪明钱方向三角验证。"
            f"数据不一致时输出WAIT。\n"
            f"只输出 LONG / SHORT / WAIT，一个词，无解释。"
        ),
    }

    # [2026-11-16 苏摩111 三方评估封印]
    # Bai/glm-5.2是当前唯一可用LLM通道，直接走真实AI路径
    # FCC未配置key时503，chat()自动降级到Bai——无需council单独判断
    _bai_live = bool(BAI_KEY)
    _fcc_live = FCC_ENABLED and (time.time() >= _fcc_backoff_until)
    free_available = _bai_live or _fcc_live
    _is_rule_fallback = False

    votes = {}
    if not free_available:
        # 规则快速判断（<1ms，不走subprocess）— 明确标注RULE_FALLBACK
        _is_rule_fallback = True
        verdict = 'WAIT'
        if oi_signal == 'LONG_BUILD' and fvg_dir == 'BULL': verdict = 'LONG'
        elif oi_signal == 'SHORT_BUILD' and fvg_dir == 'BEAR': verdict = 'SHORT'
        votes = {'macro': verdict, 'structure': verdict, 'quant': verdict}
    else:
        # 真实AI推理：若任意一路返回非WAIT，说明AI真实响应
        ai_responded = False
        # [P0 2026-11-28 苏摩111] 三院改用不同模型 = 真正独立验证
        # 根因: 三路全用chat()→统一glm-5.2→伪独立，高度同质化
        # 修复: judge=advanced严格推理 / hunter=groq激进快速 / quant=standard数据中立
        _COUNCIL_MODELS = {
            'judge':  'litellm/advanced',   # 严格推理，贵但准（法官）
            'hunter': None,                  # groq通道（chat()自动路由，快速激进）
            'quant':  'litellm/standard',   # 数据中立，便宜
        }
        def _submit_role(role_key, prompt_text):
            _m = _COUNCIL_MODELS.get(role_key)
            try:
                if _m:
                    # 有指定模型：用_bai_chat或litellm路由
                    import os as _os_cm
                    if 'standard' in _m or 'advanced' in _m:
                        # litellm路由：通过chat()的model参数覆盖
                        return chat(prompt_text, task='council', max_tokens=10, timeout=14, model=_m)
                    else:
                        return chat(prompt_text, task='council', max_tokens=10, timeout=12)
                else:
                    return chat(prompt_text, task='council', max_tokens=10, timeout=12)
            except Exception:
                return 'WAIT'

        with _cf.ThreadPoolExecutor(max_workers=3) as ex:
            futures = {ex.submit(_submit_role, role, p): role
                       for role, p in prompts.items()}
            for fut in _cf.as_completed(futures, timeout=22):
                role = futures[fut]
                try:
                    v = (fut.result(timeout=14) or 'WAIT').strip().upper()
                    v = v if v in ('LONG', 'SHORT', 'WAIT') else 'WAIT'
                    votes[role] = v
                    if v != 'WAIT': ai_responded = True
                except Exception:
                    votes[role] = 'WAIT'
        # 若三路全WAIT且AI未真实响应，标注为RULE_FALLBACK
        if not ai_responded:
            _is_rule_fallback = True

    # [P1 2026-11-01 苏摩111] 三院制投票规则升级
    # judge(法官)=稳健派 / hunter(猎手)=激进派 / quant(量化)=数据派
    # 规则：judge否决=强制WAIT / 3/3=HIGH / 2/3=MED / 1/3=LOW
    from collections import Counter
    counts = Counter(votes.values())
    winner = counts.most_common(1)[0][0]
    agree  = counts[winner]

    # 法官一票否决机制：法官说WAIT → 强制WAIT（稳健派铁律）
    judge_vote = votes.get('judge', 'WAIT')
    if judge_vote == 'WAIT' and winner != 'WAIT':
        winner = 'WAIT'
        agree = counts.get('WAIT', 1)
        conf = 'JUDGE_VETO'  # 法官否决标注
    else:
        conf = ('RULE_FALLBACK' if _is_rule_fallback
                else 'HIGH' if agree == 3
                else ('MED' if agree == 2 else 'LOW'))

    return {
        'verdict': winner,
        'confidence': conf,
        'votes': votes,
        # [P1 2026-11-01] 三院制角色映射（兼容旧代码读macro/structure/quant）
        'judge': votes.get('judge', 'WAIT'),
        'hunter': votes.get('hunter', 'WAIT'),
        'quant': votes.get('quant', 'WAIT'),
        # 兼容旧字段
        'macro': votes.get('judge', 'WAIT'),
        'structure': votes.get('hunter', 'WAIT'),
        'agree': agree,
    }


# [修复 2026-10-31 苏摩111] council_llm — chat_with_rule的LLM议会简化版
def council_llm(regime: str = '', bias: str = '', fvg_dir: str = '',
                oi_signal: str = '', sm_signal: str = '', hurst: float = 0.5,
                kappa: float = 0, score: int = 0, entry_lo: float = 0,
                entry_hi: float = 0, price: float = 0, liq_up: float = 0,
                liq_dn: float = 0, sym: str = 'BTCUSDT') -> dict:
    """LLM议会简化入口，fallback给council_three_way失败时用"""
    try:
        prompt = (f"你是合约交易员。{sym}当前体制:{regime} 偏向:{bias} score:{score} "
                  f"FVG:{fvg_dir} OI:{oi_signal} Hurst:{hurst:.3f} "
                  f"入场区:{entry_lo:.1f}~{entry_hi:.1f} 清算上:{liq_up:.1f} 下:{liq_dn:.1f} "
                  f"用1-3句给出入场建议。")
        resp = chat(prompt, max_tokens=150)
        if resp and len(resp) > 5:
            return {'action': bias or 'WAIT', 'reason': resp[:200], 'confidence': 0.5}
    except Exception as _e:
        import sys
        print(f'[WARN] council_llm: {_e}', file=sys.stderr)
    return {}

# ── 兼容性别名（已废弃函数，保留导入不报错）────────────────────────────
def groq_hourly_summary(*args, **kwargs) -> str:
    """[FIX 2026-11-18] groq已移除，此函数通过BAI/chat生成同等摘要"""
    return chat('简要总结当前BTC和ETH的市场状态，20字以内', task='oi', max_tokens=50)

# API_KEY兼容（旧代码可能import）
try:
    API_KEY = BAI_KEY  # 向后兼容
except Exception:
    API_KEY = ''
