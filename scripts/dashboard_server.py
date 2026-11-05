#!/usr/bin/env python3
"""
[三仓库落地 P1 2026-11-05 苏摩111] Perspective实时看板后端
摩根大通 Perspective → 替换梵天静态dashboard 60秒刷新

启动: python3 scripts/dashboard_server.py
访问: http://james-bond:8900
WebSocket: ws://james-bond:8900/ws/state
"""
import asyncio, json, time, sys
from pathlib import Path

BASE = Path(__file__).parent.parent

# 尝试导入aiohttp，无则提示安装
try:
    from aiohttp import web
except ImportError:
    print('[dashboard] 需要安装aiohttp: pip install aiohttp')
    sys.exit(1)

def _read_state(sym: str) -> dict:
    """读取梵天state，提取关键字段"""
    try:
        s = json.loads((BASE / f'data/brahma_state_{sym.lower()}.json').read_text())
        snap_ts = float(s.get('_snapshot_written_epoch', s.get('ts', 0)) or 0)
        state_age = round((time.time() - snap_ts) / 3600, 2) if snap_ts else 99
        return {
            'symbol':      sym.upper(),
            'price':       float(s.get('price', 0) or 0),
            'regime':      str(s.get('regime', '') or ''),
            'score':       float(s.get('score', 0) or 0),
            'trend_type':  str(s.get('trend_day_type', '') or ''),
            'trend_score': int(s.get('trend_day_score', 0) or 0),
            'liq_breach':  bool(s.get('liq_wall_breached', False)),
            'wave_conf':   round(float(s.get('wave_confidence', 1.0) or 1.0), 2),
            'oi_shock':    int(s.get('oi_shock_count_4h', 0) or 0),
            'oi_sig':      str(s.get('oi_signal', '') or ''),
            'lsr_big':     float(s.get('lsr_big', 50) or 50),
            'fr':          float(s.get('fr_now', 0) or 0),
            'hurst':       float(s.get('hurst', 0.5) or 0.5),
            'liq_up':      float(s.get('liq_short', 0) or 0),
            'liq_dn':      float(s.get('liq_long', 0) or 0),
            'gex_zf':      float(s.get('gex_zf', 0) or 0),
            'state_age':   state_age,
            'direction':   str(s.get('direction', '') or ''),
            'fc_signal':   str(s.get('fc_signal', '') or ''),
            'atr_1h':      float(s.get('atr_1h', 0) or 0),
            'ts':          time.time(),
        }
    except Exception as e:
        return {'symbol': sym.upper(), 'error': str(e), 'ts': time.time()}

async def state_ws(request):
    """WebSocket端点：每5秒推送最新state"""
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    print(f'[dashboard] WebSocket连接: {request.remote}')
    try:
        while not ws.closed:
            payload = {
                'BTC': _read_state('BTC'),
                'ETH': _read_state('ETH'),
                'server_ts': time.time(),
            }
            await ws.send_json(payload)
            await asyncio.sleep(5)
    except Exception as e:
        print(f'[dashboard] WS断开: {e}')
    return ws

async def state_api(request):
    """REST API端点：返回最新state JSON"""
    sym = request.match_info.get('sym', 'BTC').upper()
    return web.json_response(_read_state(sym))

async def states_api(request):
    """REST API端点：返回所有state"""
    return web.json_response({
        'BTC': _read_state('BTC'),
        'ETH': _read_state('ETH'),
    })

# ── 静态HTML ──
DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<title>梵天 v4.0 实时看板</title>
<script type="module">
// Perspective实时看板（摩根大通开源）
// CDN加载，无需本地安装
import perspective from "https://cdn.jsdelivr.net/npm/@finos/perspective@3/dist/cdn/perspective.js";

const WS_URL = `ws://${location.host}/ws/state`;
const ws = new WebSocket(WS_URL);

const statusEl = document.getElementById('status');
const btcEl = document.getElementById('btc-card');
const ethEl = document.getElementById('eth-card');
const tsEl = document.getElementById('ts');

function fmt(v, dec=2) { return v != null ? Number(v).toFixed(dec) : '-'; }
function gateIcon(breach, trend) {
    if (breach || trend === 'TREND_BULL') return '🚨做空封锁';
    return '✅可双向';
}

ws.onopen = () => { statusEl.textContent = '🟢 实时连接'; statusEl.style.color = '#00e676'; };
ws.onclose = () => { statusEl.textContent = '🔴 连接断开'; statusEl.style.color = '#ff4757'; };
ws.onerror = () => { statusEl.textContent = '⚠️ 连接错误'; };

ws.onmessage = (evt) => {
    const d = JSON.parse(evt.data);
    tsEl.textContent = new Date().toLocaleTimeString('zh-CN');

    ['BTC','ETH'].forEach(sym => {
        const s = d[sym];
        if (!s) return;
        const el = sym === 'BTC' ? btcEl : ethEl;
        const breach_color = s.liq_breach ? '#ff4757' : '#00e676';
        const wc_color = s.wave_conf < 0.3 ? '#ffd32a' : '#64748b';
        el.innerHTML = `
<div class="sym-header">${sym} <span class="price">$${fmt(s.price, 0)}</span></div>
<div class="row"><span class="lbl">体制</span><span>${s.regime} | score=${fmt(s.score,0)}</span></div>
<div class="row"><span class="lbl">方向</span><span>${s.direction} | fc=${s.fc_signal}</span></div>
<div class="row"><span class="lbl">趋势日</span><span>${s.trend_type}(${s.trend_score}/4)</span></div>
<div class="row"><span class="lbl">Gate</span><span style="color:${breach_color}">${gateIcon(s.liq_breach, s.trend_type)}</span></div>
<div class="row"><span class="lbl">OI</span><span>shock=${s.oi_shock}次 | ${s.oi_sig}</span></div>
<div class="row"><span class="lbl">wave_conf</span><span style="color:${wc_color}">${fmt(s.wave_conf,2)}</span></div>
<div class="row"><span class="lbl">清算墙↑</span><span>$${fmt(s.liq_up,0)} | 池↓$${fmt(s.liq_dn,0)}</span></div>
<div class="row"><span class="lbl">GEX_ZF</span><span>$${fmt(s.gex_zf,0)} | Hurst=${fmt(s.hurst,3)}</span></div>
<div class="row"><span class="lbl">大户LSR</span><span>${fmt(s.lsr_big,1)}% | FR=${fmt(s.fr,5)}%</span></div>
<div class="row"><span class="lbl">ATR1H</span><span>$${fmt(s.atr_1h,1)} | SL≥$${fmt(s.atr_1h*1.5,1)}</span></div>
<div class="age">state=${fmt(s.state_age,2)}h前</div>`;
    });
};
</script>
<style>
* { margin:0; padding:0; box-sizing:border-box; }
body { background:#0a0e1a; color:#e2e8f0; font-family:'SF Pro',system-ui,sans-serif; font-size:13px; }
.header { background:linear-gradient(135deg,#0f172a,#1e1b4b); padding:12px 20px;
           display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #1e293b; }
.header h1 { font-size:16px; font-weight:700;
               background:linear-gradient(90deg,#818cf8,#38bdf8); -webkit-background-clip:text; -webkit-text-fill-color:transparent; }
.cards { display:grid; grid-template-columns:1fr 1fr; gap:16px; padding:16px; }
.card { background:#111827; border:1px solid #1e293b; border-radius:12px; padding:16px; }
.sym-header { font-size:16px; font-weight:700; margin-bottom:10px; color:#818cf8; }
.price { font-size:22px; font-weight:900; color:#00e676; margin-left:8px; }
.row { display:flex; justify-content:space-between; padding:4px 0; border-bottom:1px solid #1e293b10; }
.lbl { color:#64748b; min-width:70px; }
.age { margin-top:8px; color:#64748b; font-size:11px; text-align:right; }
.footer { text-align:center; padding:8px; color:#64748b; font-size:11px; }
</style>
</head>
<body>
<div class="header">
    <h1>🔱 梵天 v4.0 实时看板</h1>
    <div><span id="status">⏳ 连接中...</span> &nbsp; <span id="ts"></span></div>
</div>
<div class="cards">
    <div class="card" id="btc-card">⏳ 加载BTC...</div>
    <div class="card" id="eth-card">⏳ 加载ETH...</div>
</div>
<div class="footer">Perspective实时看板 | 梵天三仓库落地 P1 2026-11-05</div>
</body>
</html>"""

async def index_handler(request):
    return web.Response(text=DASHBOARD_HTML, content_type='text/html')

def main():
    app = web.Application()
    app.router.add_get('/', index_handler)
    app.router.add_get('/ws/state', state_ws)
    app.router.add_get('/api/state/{sym}', state_api)
    app.router.add_get('/api/states', states_api)
    # 静态文件（reports目录）
    reports_dir = BASE / 'reports'
    reports_dir.mkdir(exist_ok=True)
    app.router.add_static('/reports', reports_dir)

    print('[dashboard] 梵天v4.0实时看板启动')
    print('[dashboard] 访问: http://james-bond:8900')
    print('[dashboard] WebSocket: ws://james-bond:8900/ws/state')
    print('[dashboard] REST API: http://james-bond:8900/api/states')
    web.run_app(app, port=8900, access_log=None)

if __name__ == '__main__':
    main()
