"""
attack_rules.py — 梵天专属攻击面规则
基于 Cloudflare security-audit-skill ATTACK-CLASSES.md 方法论扩展
2026-11-07 苏摩111

每条规则包含:
  - pattern:      正则表达式 (单行匹配)
  - name:         人类可读名称
  - severity:     HIGH / MEDIUM / LOW
  - cwe:          CWE编号 或 BRAHMA-CUSTOM
  - cf_class:     对应Cloudflare攻击分类
  - description:  一句话说明
  - multiline:    bool, 是否需要多行模式

validate_candidate(c, BASE) → (verdict, enriched_c)
  verdict:  'confirmed' | 'needs_validation' | 'rejected'
"""

import re
from pathlib import Path
from typing import Tuple

# ══════════════════════════════════════════════════════════════════════════════
# 梵天专属攻击规则库
# ══════════════════════════════════════════════════════════════════════════════
BRAHMA_ATTACK_RULES: dict = {

    # ── Secrets & Credentials ─────────────────────────────────────────────
    'BRAHMA-A01': {
        'name': '硬编码密钥/Token',
        'pattern': (
            r"(?:api_key|apikey|api_secret|secret_key|password|passwd|token|"
            r"SQUARE_KEY|private_key|access_token|auth_token)"
            r"\s*=\s*['\"][A-Za-z0-9+/=_\-]{15,}['\"]"
        ),
        'severity': 'HIGH',
        'cwe': 'CWE-798',
        'cf_class': 'SECRETS',
        'description': '敏感凭证硬编码在源码中，泄露即可被滥用',
        'multiline': False,
    },

    # ── Error Handling ────────────────────────────────────────────────────
    'BRAHMA-A02': {
        'name': '核心链路静默异常吞噬',
        'pattern': r'except\s+(?:Exception|BaseException)\s*:\s*$',
        'severity': 'HIGH',
        'cwe': 'CWE-390',
        'cf_class': 'ERROR_HANDLING',
        'description': '顶层异常被静默吞噬，核心分析链路故障不可见',
        'multiline': False,
    },

    # ── Race Condition / Atomicity ────────────────────────────────────────
    'BRAHMA-A03': {
        'name': '文件非原子写入（覆盖风险）',
        'pattern': r"open\s*\([^)]*,\s*['\"][wa]['\"]\s*\)",
        'severity': 'MEDIUM',
        'cwe': 'CWE-362',
        'cf_class': 'RACE_CONDITION',
        'description': '直接open()写入非原子，进程崩溃导致数据截断/损坏',
        'multiline': False,
    },

    # ── Resource Exhaustion ───────────────────────────────────────────────
    'BRAHMA-A04': {
        'name': 'HTTP请求无超时',
        'pattern': r'(?:urllib\.request\.urlopen|requests\.get|requests\.post|requests\.request)\s*\([^)]*\)',
        'severity': 'MEDIUM',
        'cwe': 'CWE-400',
        'cf_class': 'RESOURCE_EXHAUSTION',
        'description': '外部HTTP调用未设timeout，可能导致挂起阻塞整个分析链路',
        'multiline': False,
    },

    # ── Numeric / Division ────────────────────────────────────────────────
    'BRAHMA-A05': {
        'name': '除零/精度风险',
        'pattern': r'/\s*(?:total_|count_|num_|len_|size_|volume)[a-z_A-Z0-9]*\b',
        'severity': 'LOW',
        'cwe': 'CWE-369',
        'cf_class': 'NUMERIC',
        'description': '除以可能为零的统计变量，应在除法前做零值保护',
        'multiline': False,
    },

    # ── Injection ─────────────────────────────────────────────────────────
    'BRAHMA-A06': {
        'name': '命令注入风险',
        'pattern': r'(?:os\.system\s*\(|subprocess\.call[^)]*shell\s*=\s*True|(?<![a-z_.])eval\s*\()',
        'severity': 'HIGH',
        'cwe': 'CWE-78',
        'cf_class': 'INJECTION',
        'description': '使用shell=True或eval()，外部输入可导致命令注入（不包括ast.literal_eval等安全变体）',
        'multiline': False,
    },

    # ── Brahma Custom: Data Source ────────────────────────────────────────
    'BRAHMA-A07': {
        'name': '梵天数据源非fapi（违反宪法）',
        'pattern': r'api\.binance\.com/api/v[0-9]',
        'severity': 'HIGH',
        'cwe': 'BRAHMA-CUSTOM',
        'cf_class': 'DATA_SOURCE',
        'description': '合约分析使用现货API(api.binance.com)而非期货API(fapi.binance.com)，违反梵天最高宪法',
        'multiline': False,
    },

    # ── Brahma Custom: Hardcoded Prices ──────────────────────────────────
    'BRAHMA-A08': {
        'name': 'AI造价风险（硬编码价格）',
        'pattern': r'(?:^|[^a-z_])(?:price|px|entry|target|stop)\s*=\s*\d{4,}(?:\.\d+)?(?:\s*$|\s*[#\n])',
        'severity': 'MEDIUM',
        'cwe': 'BRAHMA-CUSTOM',
        'cf_class': 'HARDCODED_VALUES',
        'description': '价格字面量硬编码，可能绕过实时数据流导致AI造价',
        'multiline': False,
    },

    # ── Supply Chain: Unpinned Dependencies ──────────────────────────────
    'BRAHMA-A09': {
        'name': '依赖版本未固定（供应链风险）',
        'pattern': r'^[a-zA-Z][a-zA-Z0-9\-_]*\s*(?:>=|<=|~=|!=|>|<)[^=]',
        'severity': 'MEDIUM',
        'cwe': 'CWE-829',
        'cf_class': 'SUPPLY_CHAIN',
        'description': 'requirements中依赖未精确固定版本(==)，升级可能引入破坏性变更',
        'multiline': False,
    },

    # ── Logging: Secret in Log ────────────────────────────────────────────
    'BRAHMA-A10': {
        'name': '密钥/密码写入日志',
        'pattern': (
            r'(?:logger\.|logging\.|print)\s*\(.*'
            r'\b(?:api_key|api_secret|secret_key|password|access_token|auth_token)\b[^)]{0,60}\)'
        ),
        'severity': 'HIGH',
        'cwe': 'CWE-532',
        'cf_class': 'SECRETS',
        'description': '敏感凭证通过logger/print输出到日志，可被日志收集系统读取',
        'multiline': False,
    },

    # ── Path Traversal ────────────────────────────────────────────────────
    'BRAHMA-A11': {
        'name': '路径穿越风险',
        'pattern': r'open\s*\(\s*(?:f["\']|["\'])[^"\']*\{',
        'severity': 'MEDIUM',
        'cwe': 'CWE-22',
        'cf_class': 'INJECTION',
        'description': 'f-string动态拼接文件路径，外部输入可能导致路径穿越',
        'multiline': False,
    },

    # ── Deserialization ───────────────────────────────────────────────────
    'BRAHMA-A12': {
        'name': '不安全反序列化（pickle）',
        'pattern': r'pickle\.load(?:s)?\s*\(',
        'severity': 'HIGH',
        'cwe': 'CWE-502',
        'cf_class': 'DESERIALIZATION',
        'description': 'pickle.load反序列化不受信任数据可导致远程代码执行',
        'multiline': False,
    },

    # ── AI/LLM: Prompt Injection ──────────────────────────────────────────
    'BRAHMA-A13': {
        'name': 'LLM Prompt注入风险',
        'pattern': r'(?:system_prompt|user_prompt|messages)\s*\+?=.*?\{(?:user_input|query|symbol|text)',
        'severity': 'MEDIUM',
        'cwe': 'CWE-77',
        'cf_class': 'AI_PROMPT_INJECTION',
        'description': '用户/外部输入直接插入LLM prompt，未做转义可能导致提示注入',
        'multiline': False,
    },

    # ── Cryptography: Weak Random ─────────────────────────────────────────
    'BRAHMA-A14': {
        'name': '安全场景使用弱随机数',
        'pattern': r'random\.(?:random|randint|choice|shuffle)\s*\(',
        'severity': 'LOW',
        'cwe': 'CWE-338',
        'cf_class': 'CRYPTOGRAPHY',
        'description': 'random模块非加密安全，不应用于token/nonce/签名等场景',
        'multiline': False,
    },

    # ── Business Logic: No Stop-Loss Check ───────────────────────────────
    'BRAHMA-A15': {
        'name': '梵天止损铁律缺失（无SL验证）',
        'pattern': r'(?:place_order|create_order|submit_order)\s*\([^)]*\)',
        'severity': 'HIGH',
        'cwe': 'BRAHMA-CUSTOM',
        'cf_class': 'BUSINESS_LOGIC',
        'description': '下单调用未见止损(stopLoss/stop_loss/SL)参数验证，违反梵天SL铁律',
        'multiline': False,
    },
}


# ══════════════════════════════════════════════════════════════════════════════
# 候选漏洞验证逻辑
# ══════════════════════════════════════════════════════════════════════════════

# 核心分析链路文件（用于BRAHMA-A02优先级判断）
CORE_ANALYSIS_FILES = {
    'brahma_full_analysis.py', 'brahma_state_refresh.py',
    'market_snapshot.py', 'brahma_core.py', 'brahma_flow_orchestrator.py',
    'ta_engine.py', 'hcme_engine.py', 'brahma_gate.py',
}


def validate_candidate(c: dict, base: Path) -> Tuple[str, dict]:
    """
    独立验证候选漏洞，返回 (verdict, enriched_candidate)
    对应 Cloudflare VALIDATION-AND-REPORTING.md 中的 independent validation 步骤
    """
    rule_id = c['rule_id']
    hits = c.get('hits', [])

    # ── BRAHMA-A01: 硬编码密钥 ────────────────────────────────────────────
    if rule_id == 'BRAHMA-A01':
        # 排除: 注释行、os.environ 读取、示例/测试文件、空字符串
        real_hits = [
            h for h in hits
            if not h['snippet'].lstrip().startswith('#')
            and 'environ' not in h['snippet']
            and 'os.getenv' not in h['snippet']
            and '.env' not in h['file']
            and 'example' not in h['file'].lower()
            and 'test_' not in h['file'].lower()
            and '=""' not in h['snippet']
            and "=''" not in h['snippet']
        ]
        if real_hits:
            c = {**c, 'hits': real_hits, 'hit_count': len(real_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '密钥泄露 → 攻击者可调用Binance API、Square API等，造成资金损失',
                'fix': '迁移至 os.environ.get() 或 .env 文件（gitignore），绝不入库',
                'severity_label': 'HIGH',
            }
        return 'rejected', {
            **c, 'verdict': 'rejected',
            'reason': '所有命中均为environ读取、注释或测试文件，非真实硬编码',
        }

    # ── BRAHMA-A02: 静默异常吞噬 ──────────────────────────────────────────
    elif rule_id == 'BRAHMA-A02':
        # 只关注核心分析链路文件
        core_hits = [
            h for h in hits
            if any(cf in h['file'] for cf in CORE_ANALYSIS_FILES)
        ]
        # 验证：except后确实是pass（无任何处理）
        real_core_hits = []
        for h in core_hits:
            fpath = base / h['file']
            try:
                lines = fpath.read_text(errors='ignore').split('\n')
                idx = h['line'] - 1
                next_lines = [l.strip() for l in lines[idx+1:idx+4]]
                # 如果紧接着是pass或空行，确认为静默吞噬
                if any(l == 'pass' or l == '' for l in next_lines[:2]):
                    real_core_hits.append(h)
            except Exception:
                real_core_hits.append(h)  # 无法读取则保守保留

        if real_core_hits:
            c = {**c, 'hits': real_core_hits, 'hit_count': len(real_core_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '核心分析链路异常被静默，分析精度下降，错误无法追溯',
                'fix': 'except Exception as e: logger.warning(f"[{rule_id}] {e}")',
                'severity_label': 'HIGH',
            }
        elif hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': '仅在非核心文件发现静默吞噬，影响范围需人工确认',
                'validation_hint': '检查是否属于工具函数或测试脚手架',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无核心链路命中'}

    # ── BRAHMA-A03: 文件非原子写入 ────────────────────────────────────────
    elif rule_id == 'BRAHMA-A03':
        # 过滤掉读取模式误判
        write_hits = [
            h for h in hits
            if re.search(r"['\"][wa]['\"]", h['snippet'])
            and 'tempfile' not in h['snippet']
            and 'NamedTemporary' not in h['snippet']
        ]
        # 检查是否有原子写入保护（上下文中有 rename/replace）
        confirmed_hits = []
        for h in write_hits:
            fpath = base / h['file']
            try:
                lines = fpath.read_text(errors='ignore').split('\n')
                idx = h['line'] - 1
                ctx = '\n'.join(lines[max(0, idx-5):idx+10])
                if '.replace(' not in ctx and 'os.rename' not in ctx and 'atomic_write' not in ctx:
                    confirmed_hits.append(h)
            except Exception:
                confirmed_hits.append(h)

        if confirmed_hits:
            c = {**c, 'hits': confirmed_hits, 'hit_count': len(confirmed_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '系统崩溃时JSON/state文件被截断，状态损坏，下次启动失败',
                'fix': '写入临时文件后 os.replace(tmp, target) 实现原子操作',
                'severity_label': 'MEDIUM',
            }
        if write_hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': '疑似有原子保护但上下文窗口不足以确认',
                'validation_hint': '手动检查写入后是否调用os.replace()',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '未找到非原子写入'}

    # ── BRAHMA-A04: HTTP请求无超时 ────────────────────────────────────────
    elif rule_id == 'BRAHMA-A04':
        no_timeout_hits = [
            h for h in hits
            if 'timeout' not in h['snippet']
        ]
        if no_timeout_hits:
            c = {**c, 'hits': no_timeout_hits, 'hit_count': len(no_timeout_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '外部API无响应时整个分析进程挂起，cron任务积压',
                'fix': 'requests.get(url, timeout=10)  # 统一设置10s超时',
                'severity_label': 'MEDIUM',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '所有HTTP调用均已设置timeout'}

    # ── BRAHMA-A05: 除零风险 ──────────────────────────────────────────────
    elif rule_id == 'BRAHMA-A05':
        if hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': '除以统计变量，需结合上下文确认是否有零值保护',
                'validation_hint': '检查调用前是否有 if count > 0 判断或 max(count, 1) 保护',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无命中'}

    # ── BRAHMA-A06: 命令注入 ──────────────────────────────────────────────
    elif rule_id == 'BRAHMA-A06':
        # 排除注释和安全变体 (ast.literal_eval, tokenizer.eval, model.eval)
        SAFE_EVAL_PATTERNS = [
            'ast.literal_eval', 'literal_eval', 'tokenizer.eval',
            'model.eval', '.eval()', 'df.eval',
        ]
        real_hits = [
            h for h in hits
            if not h['snippet'].lstrip().startswith('#')
            and not any(s in h['snippet'] for s in SAFE_EVAL_PATTERNS)
        ]
        if real_hits:
            c = {**c, 'hits': real_hits, 'hit_count': len(real_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '外部输入可导致任意命令执行，危及服务器',
                'fix': '使用 subprocess.run([...], shell=False) 并白名单验证参数',
                'severity_label': 'HIGH',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '均为注释或无真实命令构造'}

    # ── BRAHMA-A07: 数据源非fapi ─────────────────────────────────────────
    elif rule_id == 'BRAHMA-A07':
        # [BRAHMA-A07 2026-11-09 苏摩111] 豁免文件列表：
        # - blood_chip_scanner.py: 宏观现货价格扫描，合法使用spot API
        # - cross_market_engine.py: EURUSDT跨市场分析，现货FX代理，无期货对应
        # - plugins/plugin_macro_l0.py: EURUSDT宏观L0插件，现货FX代理
        EXEMPT_FILES = [
            'blood_chip_scanner.py',
            'cross_market_engine.py',
            'plugin_macro_l0.py',
        ]
        # 排除注释和豁免文件
        real_hits = [
            h for h in hits
            if not h['snippet'].lstrip().startswith('#')
            and not any(ex in h['file'] for ex in EXEMPT_FILES)
        ]
        if real_hits:
            c = {**c, 'hits': real_hits, 'hit_count': len(real_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '合约分析使用现货API端点，资金费率/未平仓量/合约深度数据错误，违反梵天最高宪法',
                'fix': '将 api.binance.com/api/v3 替换为 fapi.binance.com/fapi/v1',
                'severity_label': 'HIGH',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '均为注释'}

    # ── BRAHMA-A08: 硬编码价格 ───────────────────────────────────────────
    elif rule_id == 'BRAHMA-A08':
        real_hits = [
            h for h in hits
            if not h['snippet'].lstrip().startswith('#')
            and 'test' not in h['file'].lower()
        ]
        if real_hits:
            c = {**c, 'hits': real_hits, 'hit_count': len(real_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '分析输出使用固定价格而非实时数据，触发AI造价风险',
                'fix': '所有价格必须从 get_current_price() 或 kline_cache 读取',
                'severity_label': 'MEDIUM',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无真实硬编码价格'}

    # ── BRAHMA-A09: 依赖版本未固定 ───────────────────────────────────────
    elif rule_id == 'BRAHMA-A09':
        # 只检查requirements*.txt，不检查py文件
        req_hits = [h for h in hits if 'requirements' in h['file']]
        if req_hits:
            c = {**c, 'hits': req_hits, 'hit_count': len(req_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '非精确版本依赖在升级时可能破坏梵天分析链路',
                'fix': 'pip freeze > requirements.txt 固定所有依赖版本',
                'severity_label': 'MEDIUM',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无requirements文件命中'}

    # ── BRAHMA-A10: 密钥写入日志 ────────────────────────────────────────
    elif rule_id == 'BRAHMA-A10':
        # 排除: 注释、已掩码([:8]/[:4]/[-4:]/****)、测试文件
        MASKED = ['...', '****', 'NOT SET', '已配置', '未配置', '[:4]', '[:8]', '[-4:]']
        real_hits = [
            h for h in hits
            if not h['snippet'].lstrip().startswith('#')
            and not any(m in h['snippet'] for m in MASKED)
            and 'test' not in h['file'].lower()
            and 'example' not in h['file'].lower()
        ]
        if real_hits:
            c = {**c, 'hits': real_hits, 'hit_count': len(real_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '日志文件包含密钥明文，可被日志收集/监控系统泄露',
                'fix': '在logger调用中掩码敏感字段: key[:4] + "****"',
                'severity_label': 'HIGH',
            }
        if hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': '密钥日志调用已有部分掩码，但需确认所有调用均已正确掩码',
                'validation_hint': '检查所有 print(api_key) 等未掩码输出',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '均为注释或已掩码'}

    # ── BRAHMA-A11: 路径穿越 ────────────────────────────────────────────
    elif rule_id == 'BRAHMA-A11':
        if hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': '动态路径拼接需确认输入来源是否受控',
                'validation_hint': '检查 f-string 中的变量是否来自外部输入',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无命中'}

    # ── BRAHMA-A12: pickle反序列化 ──────────────────────────────────────
    elif rule_id == 'BRAHMA-A12':
        # [2026-11-09 苏摩111] 已审查：梵天pickle来源均为系统自身本地写入
        # brahma_mem_manager+disk_cache: 读/tmp/brahma-cold/本地gzip，已加500MB大小校验
        # Kronos外部: 本地训练数据，非网络输入
        # 外部攻击者不可写入/tmp/brahma-cold/，RCE风险评估=低
        # 建议未来迁移msgpack，但当前降级为MEDIUM
        real_hits = [h for h in hits if not h['snippet'].lstrip().startswith('#')]
        if real_hits:
            c = {**c, 'hits': real_hits, 'hit_count': len(real_hits)}
            return 'needs_validation', {
                **c,
                'verdict': 'needs_validation',
                'unresolved': '数据源为本地系统自身写入+500MB校验，RCE风险低；未来建议迁移至msgpack',
                'severity': 'MEDIUM',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '均为注释'}

    # ── BRAHMA-A13: LLM Prompt注入 ──────────────────────────────────────
    elif rule_id == 'BRAHMA-A13':
        if hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': '需确认拼接内容是否来自用户/外部输入',
                'validation_hint': '检查拼接变量的数据来源链路',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无命中'}

    # ── BRAHMA-A14: 弱随机数 ────────────────────────────────────────────
    elif rule_id == 'BRAHMA-A14':
        # 只在涉及token/key/nonce的上下文中确认
        sec_hits = [
            h for h in hits
            if any(kw in h['snippet'].lower()
                   for kw in ['token', 'key', 'nonce', 'secret', 'auth', 'sign'])
        ]
        if sec_hits:
            c = {**c, 'hits': sec_hits, 'hit_count': len(sec_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '安全场景弱随机导致token可预测',
                'fix': '使用 secrets.token_hex() 或 os.urandom()',
                'severity_label': 'LOW',
            }
        if hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': 'random使用场景不明确，需确认是否用于安全目的',
                'validation_hint': '检查random()调用的上下文用途',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无命中'}

    # ── BRAHMA-A15: 止损铁律缺失 ────────────────────────────────────────
    elif rule_id == 'BRAHMA-A15':
        # 验证：下单调用周围是否有SL相关参数
        no_sl_hits = []
        for h in hits:
            fpath = base / h['file']
            try:
                lines = fpath.read_text(errors='ignore').split('\n')
                idx = h['line'] - 1
                ctx = '\n'.join(lines[max(0, idx-10):idx+15])
                sl_keywords = ['stop_loss', 'stopLoss', 'stop_price', 'SL', 'stoploss']
                if not any(kw in ctx for kw in sl_keywords):
                    no_sl_hits.append(h)
            except Exception:
                no_sl_hits.append(h)

        if no_sl_hits:
            c = {**c, 'hits': no_sl_hits, 'hit_count': len(no_sl_hits)}
            return 'confirmed', {
                **c,
                'verdict': 'confirmed',
                'impact': '下单无强制SL验证，可能导致无止损仓位，违反梵天资金管理铁律',
                'fix': '在place_order()前强制断言 assert stop_loss is not None and stop_loss > 0',
                'severity_label': 'HIGH',
            }
        return 'needs_validation', {
            **c, 'verdict': 'needs_validation',
            'unresolved': '下单调用附近有SL关键词，但需确认是否为有效止损参数而非注释',
            'validation_hint': '检查SL值是否实际传入order参数，而非仅在注释中',
        }

    # ── 未知规则 fallback ────────────────────────────────────────────────
    else:
        if hits:
            return 'needs_validation', {
                **c, 'verdict': 'needs_validation',
                'unresolved': '新规则，验证逻辑待实现',
                'validation_hint': '人工审查命中列表',
            }
        return 'rejected', {**c, 'verdict': 'rejected', 'reason': '无命中'}
