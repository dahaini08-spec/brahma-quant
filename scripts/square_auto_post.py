try:
    from square.square_base import post_to_square as _sb_post, BRAND_SUFFIX as _sb_brand  # [P4-1 2026-12-22]
except ImportError:
    _SQUARE_BASE_OK = False
#!/usr/bin/env python3
"""
square_auto_post.py — VIP策略→Binance Square全自动发帖 v2.0
[设计院封印 2026-09-11 苏摩111]

v2.0变更：
  - 废弃LLM重写（free_llm_client 45秒超时+风格漂移）
  - 改用square_template.py纯模板引擎（0秒+0漂移）
  - 旗舰帖接入brahma_manual_analysis 80维输出
  - IP放在后缀，顶端不出现姓赵不宣

接入位置：
  - cron: supercronic brahma_crontab.txt
  - 调用：python3 scripts/square_auto_post.py --sym BTC ETH
"""
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留


import json, os, ssl, sys, time, urllib.request
import os
from pathlib import Path
from datetime import datetime, timezone, timedelta
import sys

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / "scripts"))
sys.path.insert(0, str(BASE / "scripts" / "square"))

CST = timezone(timedelta(hours=8))

# Square API
from square.square_key_router import get_square_key as _get_sq_key
SQUARE_KEY = _get_sq_key('auto_post')

# 三账号差异化改写引擎 [2026-10-03 苏摩111]
try:
    from square.multi_voice_rewriter import generate_three_versions as _gen3v
    _MULTI_VOICE_ENABLED = True
except ImportError:
    _MULTI_VOICE_ENABLED = False
    _gen3v = None
SQUARE_URL = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'

_ctx = ssl.create_default_context()
_ctx.check_hostname = True
_ctx.verify_mode = ssl.CERT_REQUIRED

# 去重
DEDUP_FILE = BASE / 'data' / 'square_post_dedup.json'
LOG_FILE = BASE / 'data' / 'square_post_log.jsonl'


def _post_to_square(content: str, key: str = None) -> dict:
    """POST到Binance Square
    [封印 2026-10-06 苏摩111] key参数化：支持多账号路由
    key=None → 默认KEY_0(姓赵不宣)；传入具体key→指定账号
    接入位置：flush_flagship_queue.py / square_auto_post.run()
    """
    _key = key if key else SQUARE_KEY
    payload = json.dumps({'bodyTextOnly': content}).encode()
    req = urllib.request.Request(
        SQUARE_URL, data=payload,
        headers={
            'X-Square-OpenAPI-Key': _key,
            'Content-Type': 'application/json',
            'clienttype': 'binanceSkill',
        },
    )
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=15, context=_ctx).read())
        return resp
    except Exception as e:
        return {'error': str(e)}


# [封印 2026-10-06 苏摩111] _post_multi_voice已废弃删除
# 三账号差异化实际走 square_multi_voice_worker.py setsid子进程

def _semantic_dedup_key(content: str) -> str:
    """[封印 2026-10-06 苏摩111] 语义去重key：价格区间+方向+时间窗口
    原MD5(全文)缺陷：多一个空格=不同hash=重复发出
    新策略：提取价格($数字)+方向词(多单/空单/WAIT)+当前小时，相同=重复
    """
    import re as _re
    prices = _re.findall(r'\$[\d,]+(?:\.\d+)?', content)
    price_key = ','.join(prices[:3]) if prices else 'noprice'
    dirs = []
    for w in ['空单', '多单', 'WAIT', '暂无操作', '观望']:
        if w in content:
            dirs.append(w)
    dir_key = '+'.join(dirs[:2]) if dirs else 'nodir'
    import time as _t
    hour_key = str(int(_t.time()) // 3600)  # 每小时一个窗口
    return f'{price_key}|{dir_key}|{hour_key}'

def _is_duplicate(content: str) -> bool:
    import hashlib
    # 双重去重：语义key（宽松）+ MD5(全文)（严格）
    sem_key = _semantic_dedup_key(content)
    md5_key = hashlib.md5(content.encode()).hexdigest()[:12]
    if DEDUP_FILE.exists():
        try:
            d = json.loads(DEDUP_FILE.read_text())
            now = time.time()
            d = {k: v for k, v in d.items() if now - v < 86400}
            if sem_key in d or md5_key in d:
                return True
        except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
    return False


def _mark_posted(content: str):
    import hashlib
    h = hashlib.md5(content.encode()).hexdigest()[:12]
    sem = _semantic_dedup_key(content)  # [封印 2026-10-06] 同时写语义key
    d = {}
    if DEDUP_FILE.exists():
        try:
            d = json.loads(DEDUP_FILE.read_text())
        except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
    now = time.time()
    d = {k: v for k, v in d.items() if now - v < 86400}
    d[h] = now
    d[sem] = now
    # [9.28瘟疫清扫 苏摩111] 原子写: tmp+os.replace 防空读竞态（9.26路线A同款）
    _tmp = DEDUP_FILE.with_suffix(".tmp")
    _tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(_tmp), str(DEDUP_FILE))
def _log_post(post_type: str, content: str, resp: dict):
    entry = {
        'ts': time.time(),
        'post_type': post_type,
        'post_id': resp.get('data', {}).get('id', 0) if isinstance(resp.get('data'), dict) else 0,
        'chars': len(content),
        'preview': content[:200],
    }
    with open(LOG_FILE, 'a') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')


def run(syms: list, dry_run: bool = False) -> None:
    """跑分析→模板填充→发帖

    [2026-09-27 苏摩111 P0-2] BTC/ETH合并为单帖双币联读：
    - 复盘实锤：早间战场报告周发14帖0爆款、数据开头无钩子
    - 合并后频率减半（省出额度给旗舰帖），主题钩子开头（事件反直觉公式）
    - 2币并行分析→build_battlefield_report_combined单帖发布
    - 接入位置：cron square-auto-post（11:30/17:30 UTC触发，--sym BTC ETH）
    - 兼容性：单币种调用（--sym BTC）自动回退逐币旧路径build_battlefield_report
    """
    from square.square_template import build_battlefield_report, build_battlefield_report_combined, parse_analysis_output, audit_post
# [P0 2026-12-22] brahma_manual_analysis已DEPRECATED → 调用走SSOT主链
    from pathlib import Path as _P
    import json as _json, time as _time

    # [2026-11-22 苏摩111 修正] 目标15-21条/天，不限制数量，靠标题7天去重+内容多样性保质量

    # ── [W1 2026-09-28 苏摩111] 信号包SSOT：优先读auto_analysis_latest(≤2h新鲜)，不再重复跑分析 ──
    # 断层1根治：cron触发→先读包，包不新鲜才跑run_analysis(并回写包)
    def _fresh_signal_pkg(syms_needed: list, max_age_s: int = 7200):
        try:
            f = _P(__file__).parent.parent / 'data' / 'auto_analysis_latest.json'
            if not f.exists():
                return {}
            d = _json.loads(f.read_text())
            # [封印 2026-10-06 苏摩111] 统一用 ts 数值字段（brahma_manual_analysis已写入）
            # 旧路径：timestamp字符串解析脆弱（格式变化→crash→每次重跑分析）
            # 新路径：直接读 ts epoch，zero-dependency，永不crash
            _ts_val = d.get('ts', 0)
            if _ts_val:
                age = _time.time() - float(_ts_val)
            else:
                # 兜底：旧timestamp字符串降级解析
                try:
                    from datetime import datetime as _dt, timezone as _tz
                    t = _dt.strptime(d.get('timestamp',''), '%Y-%m-%d %H:%M:%S UTC').replace(tzinfo=_tz.utc)
                    age = _time.time() - t.timestamp()
                except Exception:
                    age = max_age_s + 1  # 解析失败→视为过期→重跑分析
            if age > max_age_s:
                # [方案C Step2 2026-11-19 苏摩111] 过期降级：从 brahma_state_btc/eth 读方向和信号
                # 根因：auto_analysis_latest 可能10h过期，VIP方向过时，而 state_btc 由 state_refresh 实时刷新
                # 降级路径：从 state_btc/eth 拼装最小信号包，至少方向和挂单区是对的
                try:
                    _fallback = {}
                    for _fs in syms_needed:
                        _sp = _P(__file__).parent.parent / 'data' / f'brahma_state_{_fs.lower()}.json'
                        if not _sp.exists():
                            continue
                        _st = _json.loads(_sp.read_text())
                        _ns_lo = float(_st.get('near_short_entry_lo') or 0)
                        _nl_lo = float(_st.get('near_long_entry_lo') or 0)
                        _direction = _st.get('last_analysis_direction') or _st.get('cf_action', '')
                        if _ns_lo > 0 or _nl_lo > 0 or _direction:
                            # [2026-12-01 苏摩111 P0] 补全liq_wall/price等关键价位字段
                            # 根因：fallback包缺少liq_wall→_short()返回空→battlefield价位显示文字非数字
                            _fallback[_fs] = {
                                'bias': 'SHORT' if _ns_lo > 0 else ('LONG' if _nl_lo > 0 else 'NONE'),
                                'price': float(_st.get('price', 0) or 0),
                                'liq_wall':  float(_st.get('liq_wall',0) or _st.get('liq_short',0) or 0),
                                'liq_pool':  float(_st.get('liq_pool',0) or _st.get('liq_long',0) or 0),
                                'liq_short': float(_st.get('liq_short',0) or _st.get('liq_wall',0) or 0),
                                'liq_long':  float(_st.get('liq_long',0) or _st.get('liq_pool',0) or 0),
                                'lsr_retail': float(_st.get('lsr_retail', 0) or 0),
                                'fr_pct':    float(_st.get('fr_pct', 0) or 0),
                                'regime':    _st.get('regime', 'UNKNOWN'),
                                'short_entry_lo': _ns_lo,
                                'short_entry_hi': float(_st.get('near_short_entry_hi') or _ns_lo * 1.003),
                                'long_entry_lo': _nl_lo,
                                'long_entry_hi': float(_st.get('near_long_entry_hi') or _nl_lo * 1.003),
                                'entry_lo': _ns_lo if _ns_lo > 0 else _nl_lo,
                                'entry_hi': float(_st.get('near_short_entry_hi') or _st.get('near_long_entry_hi') or 0),
                                'sl': float(_st.get('near_short_sl') or _st.get('near_long_sl') or 0),
                                'tp1': 0, 'tp2': 0,
                                'score': float(_st.get('score_final') or _st.get('score') or 0),
                                'rf_signal': _st.get('rf_signal', ''),
                                'vip_status': 'ENTER' if _direction in ('ENTER', 'ENTER_WATCH') else 'WAIT',
                                '_source': 'state_fallback',
                            }
                            print(f'[fresh_signal_pkg] {_fs} 降级读 state_{_fs.lower()}.json (auto_analysis过期{age/3600:.1f}h)', flush=True)
                    if _fallback:
                        return _fallback
                except Exception as _fb_e:
                    print(f'[fresh_signal_pkg] 降级读 state 失败: {_fb_e}', flush=True)
                return {}
            out = d.get('output', '')
            globals()['_fresh_out'] = out   # [2026-09-30 苏摩111] 供合并路径切片用
            pkgs = {}
            for sym in syms_needed:
                seg = _extract_sym_segment(out, sym)   # [2026-09-30 苏摩111] 单币段解析，修复串币
                if seg:
                    pkgs[sym] = parse_analysis_output(seg)
            return pkgs
        except Exception:
            return {}

    def _extract_sym_segment(full_out: str, sym: str) -> str:
        """从全文截取单币段
        [2026-11-02 苏摩111 根因修复] 实际输出格式是:
          🏛️ 梵天80维全能力分析 | BTC/USDT 基准$78,263...
        不是【BTCUSDT...】，旧正则永远匹配失败 → 全文混用 → 价格串币
        新逻辑：匹配「梵天...| SYM/USDT」或「梵天...| SYMUSDT」作为段落分界
        """
        import re as _re
        # 优선순위1: 실제 출력 형식 「梵天...| BTC/USDT」 또는 「梵天...| BTCUSDT」
        patterns = [
            rf'梵天[^|\n]{{0,30}}\|[^|\n]{{0,10}}{sym}/USDT',
            rf'梵天[^|\n]{{0,30}}\|[^|\n]{{0,10}}{sym}USDT',
            rf'【{sym}USDT[^】]*】',
            rf'【{sym}[^】]*】',
        ]
        m = None
        for pat in patterns:
            m = _re.search(pat, full_out)
            if m:
                break
        if not m:
            return ''
        # 단락 시작: 헤더 앞 분리선(━━ 또는 ——)까지 포함
        seg_start = full_out.rfind('━━', 0, m.start())
        if seg_start < 0 or m.start() - seg_start > 200:
            seg_start = full_out.rfind('——', 0, m.start())
        if seg_start < 0 or m.start() - seg_start > 200:
            seg_start = m.start()
        # 다음 심볼 섹션 찾기 (같은 分隔线 패턴)
        other_syms = [s for s in ['BTC','ETH','SOL','BNB','XRP'] if s != sym]
        other_pat = '|'.join([rf'梵天[^|\n]{{0,30}}\|[^|\n]{{0,10}}{s}(?:/USDT|USDT)' for s in other_syms])
        nxt = _re.search(other_pat, full_out[seg_start + 1:])
        seg_end = (seg_start + 1 + nxt.start()) if nxt else len(full_out)
        # nxt 앞의 분리선까지만 포함
        if nxt:
            sep = _re.search(r'[━—]{5,}', full_out[seg_start+1:seg_start+1+nxt.start()][::-1])
            if sep:
                seg_end = seg_start + 1 + nxt.start() - sep.start()
        return full_out[seg_start:seg_end]

    fresh = _fresh_signal_pkg(syms)
    # ── 多币种：合并单帖路径（P0-2）──
    if len(syms) > 1:
        analysis_by_sym = {}
        for sym in syms:
            if sym in fresh:
                print(f'[{sym}] 信号包SSOT命中(≤2h新鲜)，跳过重复分析', flush=True)
                # [2026-09-30 苏摩111 价格串币bug根修] SSOT包=全文，必须切出单币段再parse
                # 根因：直接parse全文→两sym共用同一dict（正则全文first-match=ETH数字覆盖BTC）→BTC用ETH价位发布
                seg = _extract_sym_segment(globals().get('_fresh_out', ''), sym) if globals().get('_fresh_out') else ''
                _parsed = {}  # [2026-12-14 苏摩111] 兜底防UnboundLocalError
                if seg:
                    _parsed = parse_analysis_output(seg)
                # [2026-12-01 苏摩111 P0] 若解析不到liq_wall，从brahma_state直接补充
                if not _parsed.get('liq_wall'):
                    _sp2 = _P(__file__).parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
                    if _sp2.exists():
                        _st2 = _json.loads(_sp2.read_text())
                        _parsed['liq_wall']  = float(_st2.get('liq_wall',0) or _st2.get('liq_short',0) or 0)
                        _parsed['liq_pool']  = float(_st2.get('liq_pool',0) or _st2.get('liq_long',0) or 0)
                        _parsed['liq_short'] = float(_st2.get('liq_short',0) or 0)
                        _parsed['liq_long']  = float(_st2.get('liq_long',0) or 0)
                        if not _parsed.get('price'):
                            _parsed['price'] = float(_st2.get('price',0) or 0)
                analysis_by_sym[sym] = _parsed
            else:
                # [2026-12-08 苏摩111 P0] KeyError守卫：fresh无对应sym时降级到brahma_state
                if sym in fresh:
                    analysis_by_sym[sym] = fresh[sym]
                else:
                    _sp3 = _P(__file__).parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
                    if _sp3.exists():
                        _st3 = _json.loads(_sp3.read_text())
                        analysis_by_sym[sym] = {
                            'price':     float(_st3.get('price',0) or 0),
                            'bias':      _st3.get('signal_dir','NONE') or 'NONE',
                            'regime':    _st3.get('regime','CHOP_MID') or 'CHOP_MID',
                            'liq_wall':  float(_st3.get('liq_short',0) or _st3.get('liq_wall',0) or 0),
                            'liq_pool':  float(_st3.get('liq_long',0)  or _st3.get('liq_pool',0)  or 0),
                            'liq_short': float(_st3.get('liq_short',0) or 0),
                            'liq_long':  float(_st3.get('liq_long',0)  or 0),
                            'lsr_retail':float(_st3.get('lsr_retail',65) or 65),
                            'fr_pct':    float(_st3.get('fr_pct',0) or 0),
                            '_source':   'state_direct',
                        }
                        print(f'[{sym}] fresh无数据→直接读brahma_state', flush=True)
                    else:
                        print(f'[{sym}] 无数据源，跳过', flush=True)
                        continue
            continue
            print(f'[{sym}] 生成分析报告...', flush=True)
            try:
                report = run_analysis(sym, push_jarvis=False)
            except Exception as e:
                print(f'[{sym}] 分析失败: {e}')
                continue
            analysis_by_sym[sym] = parse_analysis_output(report)

        if not analysis_by_sym:
            print('全部分析失败，本轮跳过发帖')
            return

        content = build_battlefield_report_combined(analysis_by_sym)

        # [感知中枢 2026-11-20 苏摩111] 发帖前用ctx验证观点方向一致���
        # 根因：content可能因分析过期而包含与当前cf_action反向的观点
        try:
            import sys as _sys_sq; _sys_sq.path.insert(0, str(Path(__file__).parent))
            from brahma_ctx_hub import get_ctx as _gc_sq
            _ctx_sq = _gc_sq()
            _res_sq = _ctx_sq.get('double_resonance', 'NONE')
            _res_dir_sq = _ctx_sq.get('resonance_direction', 'WAIT')
            _cf_btc = _ctx_sq.get('cf_action_btc', 'WAIT')
            _cf_eth = _ctx_sq.get('cf_action_eth', 'WAIT')
            # 双空共振时确保帖子有空方观点
            if _res_sq in ('STRONG','MODERATE') and _res_dir_sq == 'SHORT':
                if '做空' not in content and '空单' not in content and '下破' not in content:
                    content = '【今日双空共振 BTC+ETH同步做空信号】\n\n' + content
                    print(f'[ctx] 双空共振({_res_sq}) → 自动在帖首注入方向标注')
            # 双多共振
            elif _res_sq in ('STRONG','MODERATE') and _res_dir_sq == 'LONG':
                if '做多' not in content and '多单' not in content and '上破' not in content:
                    content = '【今日双多共振 BTC+ETH同步做多信号】\n\n' + content
                    print(f'[ctx] 双多共振({_res_sq}) → 自动在帖首注入方向标注')
            # 方向分裂时加提示
            elif _res_sq == 'SPLIT':
                content += '\n\n⚠️ BTC/ETH方向分歧，观望为主。'
                print(f'[ctx] 方向分裂 → 末尾追加观望提示')
            print(f'[ctx] 发帖方向校验: 共振={_res_sq} 方向={_res_dir_sq} BTC_cf={_cf_btc} ETH_cf={_cf_eth}')
        except Exception as _sq_ctx_e:
            print(f'[ctx] 方向校验跳过: {_sq_ctx_e}')

        # [设计院 2026-11-18 苏摩111] 三重防护层接入
        # ①实时价格核验（3%） ②梵天术语拦截 ③姓赵不宣口味强制校验
        try:
            from square.square_post_guard import guard_before_post
            _guard_sym = list(analysis_by_sym.keys())[0] if analysis_by_sym else 'BTC'
            _guard_ok, _guard_reason, _guard_detail = guard_before_post(
                content, sym=_guard_sym, check_state_freshness=False
            )
            if not _guard_ok:
                print(f'[三重防护] 拦截发帖: {_guard_reason}')
                try:
                    from push_hub import push_jarvis
                    push_jarvis(f'⚠️ [发帖防护] {_guard_reason}\n内容预览: {content[:200]}', priority='P1')
                except Exception: pass
                return
            # [2026-12-10 苏摩111 P0] 使用guard补全后的content（含CTA）
            content = _guard_detail.get('patched_content', content)
            # 软警告记录但不阻断
            _soft = _guard_detail.get('ip', {}).get('warnings', [])
            if _soft:
                print(f'[三重防护] 软警: {_soft}')
        except ImportError:
            print('[WARN] square_post_guard未安装，跳过三重防护')

        ok, issues = audit_post(content)
        if not ok:
            print(f'审计失败: {issues}')
            return

        # [D: 宪法风控审查 2026-10-10 苏摩111] Groq发布前违规拦截+品质强化
        try:
            import sys as _sauto; _sauto.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
            from free_llm_client import chat as _gc_auto
            # 违规检查
            _chk = _gc_auto(
                f'检查以下帖子是否违反交易铁律（禁止：无止损/过度杠杆/虚假信号/夸大收益）。'
                f'回答格式：PASS或BLOCK:原因\n\n{content[:300]}',
                max_tokens=30, task='safety', timeout=10
            )
            # [修复 2026-11-16] 只有 BLOCK: 格式（含原因）才拦截；裸BLOCK可能是Groq格式异常，跳过
            if _chk and 'BLOCK:' in _chk.upper():
                print(f'[square-D] 宪法审查拦截: {_chk.strip()[:60]}')
                return
            # 品质强化
            _enh = _gc_auto(
                f'优化以下Binance Square帖子，保留所有数字，语气专业简洁，去掉废话，'
                f'保留🌿姓赵不宣结尾，输出纯文本：\n\n{content[:600]}',
                max_tokens=700, task='vip', timeout=25
            )
            if _enh and len(_enh) > 100:
                content = _enh.strip()
                print(f'[square-D] Groq品质强化完成 ({len(content)}字)')
        except Exception as _de:
            print(f'[square-D] Groq跳过: {_de}')

        if _is_duplicate(content):
            print('24h内重复，跳过')
            return

        print(f'准备合并发帖 ({len(content)}字):')
        print(content[:200] + '...')

        if dry_run:
            print('DRY-RUN，跳过发帖')
            return

        resp = _post_to_square(content)
        if 'error' in resp:
            print(f'发帖失败: {resp["error"]}')
        else:
            print('✅ 合并发布成功 (KEY_0 姓赵不宣)')
            _mark_posted(content)
            _log_post('battlefield', content, resp)
            # [三账号差异化分发 2026-10-03 苏摩111]
            # [Fix 2026-10-04 苏摩111] 改为独立后台进程：原同进程sleep300s被cron timeout kill
            if _MULTI_VOICE_ENABLED and not dry_run:
                import subprocess, sys, tempfile, os
                # 把content写临时文件，setsid子进程独立执行
                _tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.json',
                    delete=False, encoding='utf-8')
                import json as _j
                _j.dump({'content': content}, _tmp)
                _tmp.close()
                _script = str(Path(__file__).parent / 'square_multi_voice_worker.py')
                subprocess.Popen(
                    [sys.executable, _script, _tmp.name],
                    start_new_session=True,
                    stdout=open('logs/multi_voice.log','a'),
                    stderr=subprocess.STDOUT,
                )
                print('[multi_voice] 后台进程已启动 (setsid)', flush=True)
        return

    # ── 单币种：优先SSOT，降级才重跑分析 ──
    # [封印 2026-10-06 苏摩111] P1⑤修复：单币种旧路径直接重跑94维分析浪费60s
    # 与多币种路径统一：先读auto_analysis_latest，新鲜则直接用
    sym = syms[0]
    data = None
    _fresh1 = _fresh_signal_pkg([sym])
    if _fresh1 and sym in _fresh1:
        print(f'[{sym}] SSOT命中，跳过重复分析', flush=True)
        seg1 = _extract_sym_segment(globals().get('_fresh_out',''), sym)
        data = parse_analysis_output(seg1) if seg1 else _fresh1[sym]
    if not data:
        print(f'[{sym}] SSOT过期，生成分析报告...', flush=True)
        try:
            report = run_analysis(sym, push_jarvis=False)
        except Exception as e:
            print(f'[{sym}] 分析失败: {e}')
            return
        data = parse_analysis_output(report)
    data['price'] = data.get('price', 0)
    content = build_battlefield_report(sym, data)

    ok, issues = audit_post(content)
    if not ok:
        print(f'[{sym}] 审计失败: {issues}')
        return

    if _is_duplicate(content):
        print(f'[{sym}] 24h内重复，跳过')
        return

    print(f'[{sym}] 准备发帖 ({len(content)}字):')
    print(content[:200] + '...')

    if dry_run:
        print(f'[{sym}] DRY-RUN，跳过发帖')
        return

    resp = _post_to_square(content)
    if 'error' in resp:
        print(f'[{sym}] 发帖失败: {resp["error"]}')
    else:
        print(f'[{sym}] ✅ 发布成功')
        _mark_posted(content)
        _log_post('battlefield', content, resp)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--sym', nargs='+', default=['BTC', 'ETH'])
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    run(args.sym, dry_run=args.dry_run)
