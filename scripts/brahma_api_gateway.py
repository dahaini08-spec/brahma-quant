"""
brahma_api_gateway.py — Brahma API Gateway V1
[Fix-APIGateway 2026-12-14 苏摩111]

统一HTTP REST接口，供ChatGPT/Claude/其他AI接入梵天SSOT
架构原则:
  - 只读SSOT，不重造数据副本
  - 分析与交易完全隔离
  - API Key认证 + 读写权限分离
  - 所有响应含统一元数据(timestamp/data_age/schema_version)

接口:
  GET  /health              基础健康检查
  GET  /openapi.json        API Schema
  GET  /brahma/status       系统状态+数据新鲜度
  GET  /brahma/btc          BTC当前策略(精简)
  GET  /brahma/eth          ETH当前策略(精简)
  GET  /brahma/full         80维SSOT完整数据(受控只读)
  POST /brahma/analyze      触发主链分析(异步任务)
  GET  /brahma/jobs/<id>    查询分析任务结果
"""
import json, time, os, hashlib, secrets, subprocess, threading
from pathlib import Path
from flask import Flask, jsonify, request, abort
from flask_cors import CORS

# ─── 路径 ────────────────────────────────────────────────
BASE        = Path(__file__).parent.parent
SSOT_PATH   = BASE / 'data' / 'brahma_vip_ssot.json'
JOBS_PATH   = BASE / 'data' / 'api_jobs.json'
LOG_PATH    = BASE / 'data' / 'api_access_log.json'
KEYS_PATH   = BASE / 'data' / 'api_keys.json'

# ─── 常量 ────────────────────────────────────────────────
SCHEMA_VERSION  = '1.0'
SYSTEM_NAME     = 'Brahma'
FRESH_THRESHOLD = 300    # 5min内=FRESH
STALE_THRESHOLD = 1800   # 30min以上=STALE
MAX_JOBS        = 100    # 最多保留100条任务
RATE_LIMIT_REQ  = 60     # 每分钟最多请求数
PORT            = 18800  # API端口(与gateway 18789分开)

app = Flask(__name__)
CORS(app, resources={r'/brahma/*': {'origins': '*'}})

# ─── API Key管理 ─────────────────────────────────────────
def _load_keys() -> dict:
    if KEYS_PATH.exists():
        return json.loads(KEYS_PATH.read_text())
    # 首次运行: 生成默认key
    keys = {
        'read_only': {
            'key': 'brahma_ro_' + secrets.token_hex(16),
            'role': 'read_only',
            'name': 'ChatGPT/Claude 只读',
            'created': time.time()
        },
        'analyst': {
            'key': 'brahma_an_' + secrets.token_hex(16),
            'role': 'analyst',
            'name': '分析触发(无交易权限)',
            'created': time.time()
        }
    }
    KEYS_PATH.write_text(json.dumps(keys, indent=2, ensure_ascii=False))
    print(f'[API] 首次运行 生成API Keys → {KEYS_PATH}')
    for name, v in keys.items():
        print(f'  {name}: {v["key"]}')
    return keys

API_KEYS = _load_keys()
_KEY_MAP = {v['key']: v for v in API_KEYS.values()}

def _auth(required_role='read_only'):
    """API Key认证中间件"""
    key = request.headers.get('X-Brahma-Key') or request.args.get('key')
    if not key:
        abort(401, 'Missing X-Brahma-Key header')
    info = _KEY_MAP.get(key)
    if not info:
        abort(403, 'Invalid API key')
    if required_role == 'analyst' and info['role'] not in ('analyst', 'admin'):
        abort(403, 'Insufficient permissions: analyst role required')
    return info

# ─── 访问日志 ─────────────────────────────────────────────
_rate_counters: dict = {}

def _log_access(endpoint: str, key_info: dict, status: int):
    try:
        logs = json.loads(LOG_PATH.read_text()) if LOG_PATH.exists() else []
        logs.append({
            'ts': time.time(),
            'endpoint': endpoint,
            'key_name': key_info.get('name', '?'),
            'status': status
        })
        LOG_PATH.write_text(json.dumps(logs[-500:], indent=2))  # 保留最近500条
    except Exception:
        pass

def _rate_check(key: str) -> bool:
    now = int(time.time() / 60)
    bucket = f'{key}:{now}'
    _rate_counters[bucket] = _rate_counters.get(bucket, 0) + 1
    # 清理旧bucket
    old = [k for k in _rate_counters if k.split(':')[1] != str(now)]
    for k in old: del _rate_counters[k]
    return _rate_counters[bucket] <= RATE_LIMIT_REQ

# ─── SSOT读取 ─────────────────────────────────────────────
def _read_ssot(sym: str) -> tuple:
    """读取SSOT，返回(data, age_seconds, status)"""
    if not SSOT_PATH.exists():
        return {}, 999, 'MISSING'
    raw = json.loads(SSOT_PATH.read_text())
    d = raw.get(sym.upper(), {})
    written = float(d.get('written_at', 0) or 0)
    age = round(time.time() - written, 1) if written else 999
    if age < FRESH_THRESHOLD:   status = 'FRESH'
    elif age < STALE_THRESHOLD: status = 'WARN'
    else:                       status = 'STALE'
    return d, age, status

def _meta(sym: str, age: float, status: str, source='SSOT') -> dict:
    """统一元数据"""
    return {
        'system': SYSTEM_NAME,
        'schema_version': SCHEMA_VERSION,
        'symbol': f'{sym.upper()}USDT',
        'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'data_age_seconds': age,
        'data_status': status,
        'source': source
    }

def _strategy_summary(d: dict, sym: str) -> dict:
    """策略摘要(脱敏: 不含账户/密钥信息)"""
    fmt = '.0f' if sym == 'BTC' else '.2f'
    px   = float(d.get('price', 0) or 0)
    elo  = float(d.get('entry_lo', 0) or 0)
    ehi  = float(d.get('entry_hi', 0) or 0)
    sl   = float(d.get('sl', 0) or 0)
    tp1  = float(d.get('tp1', 0) or 0)
    tp2  = float(d.get('tp2', 0) or 0)
    ev   = float(d.get('ev_pct', 0) or 0)
    rr   = float(d.get('rr', 0) or 0)
    gap  = abs(px - ehi) / px * 100 if px and ehi else 999
    return {
        'price': px,
        'signal_dir': d.get('signal_dir', 'NONE'),
        'entry_lo': elo, 'entry_hi': ehi,
        'sl': sl, 'tp1': tp1, 'tp2': tp2,
        'ev_pct': ev, 'rr': rr,
        'gap_pct': round(gap, 2),
        'regime': d.get('regime', ''),
        'lock_src': d.get('lock_src', ''),
        'decision': 'WAIT' if gap > 2.0 else ('READY' if gap <= 0.5 else 'PENDING'),
    }

def _cycle_summary(d: dict) -> dict:
    """五周期摘要"""
    cd = d.get('cycle_data', {}) or {}
    out = {}
    for tf in ['15M', '1H', '4H', '1D', '1W']:
        t = cd.get(tf, {})
        if t:
            out[tf] = {
                'rsi': t.get('rsi'), 'stoch': t.get('stoch'),
                'macd_hist': t.get('macd_hist'), 'atr': t.get('atr'),
                'ema_trend': t.get('ema_trend'), 'candles': t.get('candles'),
            }
    drv = cd.get('deriv', {}) or {}
    out['deriv'] = {
        'taker_15m': drv.get('taker_15m_seq', [])[:4],
        'taker_1h':  drv.get('taker_1h_seq', [])[:3],
        'oi_15m_chg': drv.get('oi_15m_chg', 0),
        'oi_1h_chg':  drv.get('oi_1h_chg', 0),
        'oi_4h_chg':  drv.get('oi_4h_chg', 0),
        'fr_hist':    drv.get('fr_hist', [])[:4],
    }
    return out

# ─── 任务管理 ─────────────────────────────────────────────
def _load_jobs() -> dict:
    return json.loads(JOBS_PATH.read_text()) if JOBS_PATH.exists() else {}

def _save_jobs(jobs: dict):
    # 只保留最近MAX_JOBS条
    if len(jobs) > MAX_JOBS:
        sorted_keys = sorted(jobs, key=lambda k: jobs[k].get('created', 0))
        for k in sorted_keys[:-MAX_JOBS]: del jobs[k]
    JOBS_PATH.write_text(json.dumps(jobs, indent=2, ensure_ascii=False))

def _run_analysis_async(job_id: str, syms: list):
    """后台线程执行主链分析"""
    jobs = _load_jobs()
    jobs[job_id]['status'] = 'running'
    _save_jobs(jobs)
    try:
        # 触发主链
        result = subprocess.run(
            ['python3', 'scripts/brahma_cycle_data.py'],
            capture_output=True, text=True, timeout=60,
            cwd=str(BASE)
        )
        jobs = _load_jobs()
        jobs[job_id]['status'] = 'done'
        jobs[job_id]['completed'] = time.time()
        jobs[job_id]['output'] = result.stdout[-500:] if result.stdout else ''
        # 读取最新SSOT结果
        for sym in syms:
            d, age, status = _read_ssot(sym)
            jobs[job_id]['results'][sym] = {
                **_strategy_summary(d, sym),
                **{'cycle': _cycle_summary(d)},
                'data_age_seconds': age,
                'data_status': status
            }
    except Exception as e:
        jobs = _load_jobs()
        jobs[job_id]['status'] = 'error'
        jobs[job_id]['error'] = str(e)
    _save_jobs(jobs)

# ─── 路由 ─────────────────────────────────────────────────

@app.route('/health', methods=['GET'])
def health():
    ssot_ok = SSOT_PATH.exists()
    _, age, status = _read_ssot('BTC')
    return jsonify({
        'status': 'ok',
        'system': SYSTEM_NAME,
        'version': SCHEMA_VERSION,
        'ssot_exists': ssot_ok,
        'ssot_age_seconds': age,
        'ssot_status': status,
        'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    })

@app.route('/brahma/status', methods=['GET'])
def status():
    ki = _auth('read_only')
    if not _rate_check(ki['key']):
        abort(429, 'Rate limit exceeded')
    out = {'_meta': {}, 'symbols': {}}
    for sym in ['BTC', 'ETH']:
        d, age, st = _read_ssot(sym)
        out['symbols'][sym] = {
            'price': float(d.get('price', 0) or 0),
            'regime': d.get('regime', ''),
            'signal_dir': d.get('signal_dir', ''),
            'ev_pct': float(d.get('ev_pct', 0) or 0),
            'gap_pct': round(abs(float(d.get('price',0) or 0) - float(d.get('entry_hi',0) or 0)) / max(float(d.get('price',1) or 1), 1) * 100, 2),
            'decision': 'WAIT' if abs(float(d.get('price',0) or 0) - float(d.get('entry_hi',0) or 0)) / max(float(d.get('price',1) or 1), 1) * 100 > 2.0 else 'PENDING',
            'data_age_seconds': age,
            'data_status': st
        }
    out['_meta'] = _meta('SYSTEM', min(out['symbols']['BTC']['data_age_seconds'], out['symbols']['ETH']['data_age_seconds']), 'FRESH')
    _log_access('/brahma/status', ki, 200)
    return jsonify(out)

@app.route('/brahma/<sym>', methods=['GET'])
def sym_strategy(sym):
    if sym.upper() not in ('BTC', 'ETH'):
        abort(404, f'Unknown symbol: {sym}')
    ki = _auth('read_only')
    if not _rate_check(ki['key']):
        abort(429, 'Rate limit exceeded')
    d, age, st = _read_ssot(sym)
    if not d:
        abort(503, 'SSOT data unavailable')
    resp = {
        '_meta': _meta(sym, age, st),
        'strategy': _strategy_summary(d, sym),
        'market': {
            'oi_consensus': d.get('oi_consensus', ''),
            'whale_signal': d.get('whale_signal', ''),
            'whale_score':  d.get('whale_score', 0),
            'l2_obi':       float(d.get('l2_obi', 0) or 0),
            'toxic_score':  float(d.get('toxic_score', 0) or 0),
            'smc_bias_4h':  d.get('smc_bias_4h', ''),
            'multiex':      d.get('multiex_consensus', ''),
        },
        'liquidity': {
            'liq_up': (d.get('nearest_liq_up') or {}).get('price', 0),
            'liq_dn': (d.get('nearest_liq_dn') or {}).get('price', 0),
        },
        'cycle': _cycle_summary(d),
    }
    _log_access(f'/brahma/{sym}', ki, 200)
    return jsonify(resp)

@app.route('/brahma/full', methods=['GET'])
def full_ssot():
    ki = _auth('read_only')
    if not _rate_check(ki['key']):
        abort(429, 'Rate limit exceeded')
    # 脱敏: 移除账户/密钥相关字段
    REDACT = {'binance_api_key', 'binance_secret', 'account_id', 'token'}
    out = {}
    for sym in ['BTC', 'ETH']:
        d, age, st = _read_ssot(sym)
        clean = {k: v for k, v in d.items() if k.lower() not in REDACT}
        out[sym] = {'_meta': _meta(sym, age, st), 'data': clean}
    _log_access('/brahma/full', ki, 200)
    return jsonify(out)

@app.route('/brahma/analyze', methods=['POST'])
def analyze():
    """触发主链分析(异步) - 仅分析,不执行交易"""
    ki = _auth('analyst')
    if not _rate_check(ki['key']):
        abort(429, 'Rate limit exceeded')
    body = request.get_json(silent=True) or {}
    syms = [s.upper() for s in body.get('symbols', ['BTC', 'ETH'])
            if s.upper() in ('BTC', 'ETH')]
    if not syms:
        abort(400, 'Invalid symbols')
    # 创建任务
    job_id = hashlib.md5(f'{time.time()}{ki["key"]}'.encode()).hexdigest()[:12]
    jobs = _load_jobs()
    jobs[job_id] = {
        'id': job_id, 'status': 'queued',
        'symbols': syms, 'created': time.time(),
        'requested_by': ki['name'],
        'results': {},
        'note': '分析任务仅更新SSOT,不执行任何交易操作'
    }
    _save_jobs(jobs)
    # 后台执行
    t = threading.Thread(target=_run_analysis_async, args=(job_id, syms), daemon=True)
    t.start()
    _log_access('/brahma/analyze', ki, 202)
    return jsonify({'job_id': job_id, 'status': 'queued',
                    'poll_url': f'/brahma/jobs/{job_id}'}), 202

@app.route('/brahma/jobs/<job_id>', methods=['GET'])
def get_job(job_id):
    ki = _auth('read_only')
    jobs = _load_jobs()
    job = jobs.get(job_id)
    if not job:
        abort(404, f'Job {job_id} not found')
    _log_access(f'/brahma/jobs/{job_id}', ki, 200)
    return jsonify(job)

@app.route('/openapi.json', methods=['GET'])
def openapi_schema():
    schema = {
        'openapi': '3.1.0',
        'info': {'title': 'Brahma API Gateway', 'version': '1.0',
                 'description': '梵天量化系统统一REST接口 · 只读分析 · 无交易权限'},
        'servers': [{'url': 'http://localhost:18800'}],
        'security': [{'ApiKeyAuth': []}],
        'components': {'securitySchemes': {'ApiKeyAuth': {
            'type': 'apiKey', 'in': 'header', 'name': 'X-Brahma-Key'}}},
        'paths': {
            '/health': {'get': {'summary': '健康检查', 'responses': {'200': {'description': 'OK'}}}},
            '/brahma/status': {'get': {'summary': '系统状态+数据新鲜度', 'responses': {'200': {'description': 'BTC/ETH状态概览'}}}},
            '/brahma/btc': {'get': {'summary': 'BTC当前策略', 'responses': {'200': {'description': 'BTC策略+市场数据+五周期'}}}},
            '/brahma/eth': {'get': {'summary': 'ETH当前策略', 'responses': {'200': {'description': 'ETH策略+市场数据+五周期'}}}},
            '/brahma/full': {'get': {'summary': '80维SSOT完整数据', 'responses': {'200': {'description': '完整字段含cycle_data'}}}},
            '/brahma/analyze': {'post': {'summary': '触发主链分析(异步,无交易)',
                'requestBody': {'content': {'application/json': {'schema': {'type': 'object',
                    'properties': {'symbols': {'type': 'array', 'items': {'type': 'string'}, 'example': ['BTC','ETH']}}}}}},
                'responses': {'202': {'description': '任务已创建'}}}},
            '/brahma/jobs/{job_id}': {'get': {'summary': '查询分析任务', 'responses': {'200': {'description': '任务状态+结果'}}}},
        }
    }
    return jsonify(schema)

# ─── 启动 ──────────────────────────────────────────────────
if __name__ == '__main__':
    print(f'[Brahma API Gateway V1] 启动在 0.0.0.0:{PORT}')
    print(f'[安全提示] API Keys: {KEYS_PATH}')
    print(f'[接口列表]')
    print(f'  GET  /health')
    print(f'  GET  /openapi.json')
    print(f'  GET  /brahma/status    (需X-Brahma-Key)')
    print(f'  GET  /brahma/btc       (需X-Brahma-Key)')
    print(f'  GET  /brahma/eth       (需X-Brahma-Key)')
    print(f'  GET  /brahma/full      (需X-Brahma-Key)')
    print(f'  POST /brahma/analyze   (需analyst key)')
    print(f'  GET  /brahma/jobs/<id> (需X-Brahma-Key)')
    app.run(host='0.0.0.0', port=PORT, debug=False, threaded=True)
