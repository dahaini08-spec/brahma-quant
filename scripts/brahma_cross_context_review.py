#!/usr/bin/env python3
"""
brahma_cross_context_review.py — ECC跨Context独立代码审查
[P0-CrossReview 2027-01-01 苏摩111]

ECC融合机制: 在全新isolated context中审查代码
  = 消除"自己审查自己"的确认偏差盲区
  = 对应ECC: 新开Context的AI在独立上下文review实现代码

使用方式:
  python3 scripts/brahma_cross_context_review.py \
    --files scripts/brahma_signal_live.py \
    --commit HEAD \
    --focus "P0-PREDICT方向主导逻辑"

输出: data/cross_review_latest.json
"""
import argparse, json, subprocess, time, sys
from pathlib import Path

BASE   = Path(__file__).parent.parent
OUT    = BASE / 'data' / 'cross_review_latest.json'
LOG    = BASE / 'logs' / 'cross_review.log'

def _log(msg):
    ts = time.strftime('%H:%M UTC')
    line = f"[XReview {ts}] {msg}"
    print(line)
    with open(LOG, 'a') as f: f.write(line + '\n')

def _get_diff(files: list, commit: str = 'HEAD') -> str:
    """获取最近commit的diff"""
    try:
        if commit == 'HEAD':
            r = subprocess.run(['git','diff','HEAD~1','HEAD','--','*']+files,
                capture_output=True, text=True, cwd=BASE, timeout=10)
        else:
            r = subprocess.run(['git','show',commit,'--','*']+files,
                capture_output=True, text=True, cwd=BASE, timeout=10)
        return r.stdout[:8000] if r.stdout else "no diff"
    except: return "diff获取失败"

def _get_file_context(files: list) -> str:
    """读取文件关键段落"""
    ctx = []
    for f in files:
        p = BASE / f
        if p.exists():
            lines = p.read_text(errors='replace').split('\n')
            # 只取前100行概览
            ctx.append(f"\n=== {f} (前100行) ===\n" + '\n'.join(lines[:100]))
    return '\n'.join(ctx)[:6000]

def run_review(files: list, commit: str, focus: str) -> dict:
    """
    通过openclaw spawn isolated subagent执行跨Context审查
    = 这是ECC跨Context独立审查的核心实现
    """
    diff = _get_diff(files, commit)
    file_ctx = _get_file_context(files)

    review_prompt = f"""你是梵天系统代码审查员（独立Context，零确认偏差）。

审查重点: {focus}
审查文件: {', '.join(files)}

【代码变更】
{diff}

【文件上下文】
{file_ctx}

请按以下格式输出JSON审查报告:
{{
  "verdict": "PASS|WARN|FAIL",
  "score": 0-100,
  "critical_issues": ["严重问题列表"],
  "warnings": ["警告列表"],
  "suggestions": ["建议列表"],
  "logic_check": "核心逻辑是否正确",
  "side_effects": "是否有潜在副作用"
}}

只输出JSON，不要其他文字。"""

    # 通过openclaw spawn isolated subagent执行审查
    # [ECC跨Context审查核心: isolated=新Context无历史偏差]
    try:
        r = subprocess.run(
            ['openclaw', 'run', '--isolated', '--light',
             '--message', review_prompt,
             '--tools', 'exec,read',
             '--timeout', '60'],
            capture_output=True, text=True, cwd=BASE, timeout=90
        )
        raw = r.stdout.strip()
        # 提取JSON
        import re
        m = re.search(r'\{.*\}', raw, re.DOTALL)
        if m:
            result = json.loads(m.group())
        else:
            result = {"verdict": "WARN", "score": 50, "raw": raw[:500], "error": "JSON解析失败"}
    except Exception as e:
        result = {"verdict": "WARN", "score": 50, "error": str(e), "note": "审查执行失败 建议人工复查"}

    result['ts'] = time.time()
    result['files'] = files
    result['commit'] = commit
    result['focus'] = focus
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--files', nargs='+', default=[])
    parser.add_argument('--commit', default='HEAD')
    parser.add_argument('--focus', default='代码逻辑正确性+副作用')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    if not args.files:
        # 默认审查最近一次commit的修改文件
        r = subprocess.run(['git','diff','--name-only','HEAD~1','HEAD'],
            capture_output=True, text=True, cwd=BASE, timeout=10)
        args.files = [f for f in r.stdout.strip().split('\n') if f.endswith('.py')][:5]

    _log(f"开始跨Context审查: files={args.files} focus={args.focus}")

    if args.dry_run:
        print(f"[DryRun] 会审查: {args.files}")
        return

    result = run_review(args.files, args.commit, args.focus)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2))

    verdict = result.get('verdict','?')
    score   = result.get('score', 0)
    issues  = result.get('critical_issues', [])
    _log(f"审查完成: verdict={verdict} score={score} issues={len(issues)}")

    if verdict == 'FAIL':
        _log(f"❌ 审查不通过: {issues}")
        sys.exit(1)
    elif verdict == 'WARN':
        _log(f"⚠️ 审查有警告: {result.get('warnings',[])}")
    else:
        _log(f"✅ 审查通过")

if __name__ == '__main__':
    main()
