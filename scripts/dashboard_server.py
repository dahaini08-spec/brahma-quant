#!/usr/bin/env python3
"""
[三仓库落地 P1 2026-11-05] 梵天v4.0实时看板
用标准库 http.server，无需aiohttp，兼容所有环境
访问: http://james-bond:8900
"""
import json, time, threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

BASE = Path(__file__).parent.parent
PORT = 8900

def _read_state(sym: str) -> dict:
    try:
        s = json.loads((BASE / f"data/brahma_state_{sym.lower()}.json").read_text())
        snap_ts = float(s.get("_snapshot_written_epoch", s.get("ts", 0)) or 0)
        state_age = round((time.time() - snap_ts) / 3600, 2) if snap_ts else 99
        return {
            "symbol":     sym.upper(),
            "price":      float(s.get("price", 0) or 0),
            "regime":     str(s.get("regime", "") or ""),
            "score":      float(s.get("score", 0) or 0),
            "trend_type": str(s.get("trend_day_type", "") or ""),
            "trend_score":int(s.get("trend_day_score", 0) or 0),
            "liq_breach": bool(s.get("liq_wall_breached", False)),
            "wave_conf":  round(float(s.get("wave_confidence", 1.0) or 1.0), 2),
            "oi_shock":   int(s.get("oi_shock_count_4h", 0) or 0),
            "oi_sig":     str(s.get("oi_signal", "") or ""),
            "lsr_big":    float(s.get("lsr_big", 50) or 50),
            "fr":         float(s.get("fr_now", 0) or 0),
            "hurst":      float(s.get("hurst", 0.5) or 0.5),
            "liq_up":     float(s.get("liq_short", 0) or 0),
            "liq_dn":     float(s.get("liq_long", 0) or 0),
            "gex_zf":     float(s.get("gex_zf", 0) or 0),
            "state_age":  state_age,
            "direction":  str(s.get("direction", "") or ""),
            "fc_signal":  str(s.get("fc_signal", "") or ""),
            "atr_1h":     float(s.get("atr_1h", 0) or 0),
            "regime_score":float(s.get("score", 0) or 0),
        }
    except Exception as e:
        return {"symbol": sym.upper(), "error": str(e), "ts": time.time()}

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta http-equiv="refresh" content="10">
<title>梵天 v4.0 实时看板</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{background:#0a0e1a;color:#e2e8f0;font-family:system-ui,sans-serif;font-size:13px}}
.header{{background:linear-gradient(135deg,#0f172a,#1e1b4b);padding:12px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e293b}}
.header h1{{font-size:15px;font-weight:700;color:#818cf8}}
.cards{{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:12px}}
.card{{background:#111827;border:1px solid #1e293b;border-radius:10px;padding:14px}}
.sym{{font-size:15px;font-weight:700;color:#818cf8;margin-bottom:8px}}
.price{{font-size:24px;font-weight:900;color:#00e676;margin-left:6px}}
.row{{display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px solid #1e293b20;font-size:12px}}
.lbl{{color:#64748b;min-width:80px}}
.red{{color:#ff4757}}.grn{{color:#00e676}}.ylw{{color:#ffd32a}}.blu{{color:#38bdf8}}
.age{{margin-top:6px;color:#64748b;font-size:11px;text-align:right}}
.footer{{text-align:center;padding:6px;color:#334155;font-size:11px}}
</style>
</head>
<body>
<div class="header">
    <h1>🔱 梵天 v4.0 实时看板</h1>
    <span style="color:#64748b;font-size:11px">{ts} UTC | 10s自动刷新</span>
</div>
<div class="cards">
{cards}
</div>
<div class="footer">三仓库落地 P1 · Perspective实时看板 · 2026-11-05</div>
</body></html>"""

def _render_card(s: dict) -> str:
    breach_cls = "red" if s.get("liq_breach") else "grn"
    wc = s.get("wave_conf", 1.0)
    wc_cls = "ylw" if wc < 0.3 else "grn" if wc > 0.7 else "blu"
    gate = "🚨做空封锁" if (s.get("liq_breach") or "TREND_BULL" in str(s.get("trend_type", ""))) else "✅可双向"
    atr = s.get("atr_1h", 0)
    return f"""<div class="card">
<div class="sym">{s["symbol"]} <span class="price">${s.get("price", 0):,.0f}</span></div>
<div class="row"><span class="lbl">体制/分数</span><span>{s.get("regime")} | {s.get("score", 0):.0f}分</span></div>
<div class="row"><span class="lbl">方向</span><span>{s.get("direction")} | fc={s.get("fc_signal")}</span></div>
<div class="row"><span class="lbl">趋势日</span><span>{s.get("trend_type")}({s.get("trend_score")}/4)</span></div>
<div class="row"><span class="lbl">Gate</span><span class="{breach_cls}">{gate}</span></div>
<div class="row"><span class="lbl">OI shock</span><span>{s.get("oi_shock")}次 | {s.get("oi_sig")}</span></div>
<div class="row"><span class="lbl">wave_conf</span><span class="{wc_cls}">{s.get("wave_conf", 0):.2f}</span></div>
<div class="row"><span class="lbl">清算墙↑</span><span>${s.get("liq_up", 0):,.0f} | 池↓${s.get("liq_dn", 0):,.0f}</span></div>
<div class="row"><span class="lbl">GEX磁铁</span><span>${s.get("gex_zf", 0):,.0f} | Hurst={s.get("hurst", 0):.3f}</span></div>
<div class="row"><span class="lbl">大户LSR</span><span>{s.get("lsr_big", 0):.1f}% | FR={s.get("fr", 0):.5f}%</span></div>
<div class="row"><span class="lbl">ATR1H/SL</span><span>${atr:.1f} | SL≥${atr*1.5:.1f}</span></div>
<div class="age">state={s.get("state_age", 99):.2f}h前</div>
</div>"""

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass  # 静默日志

    def do_GET(self):
        if self.path == "/api/states":
            data = {"BTC": _read_state("BTC"), "ETH": _read_state("ETH")}
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/api/state/"):
            sym = self.path.split("/")[-1].upper()
            body = json.dumps(_read_state(sym), ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            # 默认返回看板HTML
            cards = "".join(_render_card(_read_state(s)) for s in ["BTC","ETH"])
            html = DASHBOARD_HTML.format(
                ts=time.strftime("%H:%M:%S", time.gmtime()),
                cards=cards
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html)

def main():
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[dashboard] 梵天v4.0实时看板: http://james-bond:{PORT}", flush=True)
    print(f"[dashboard] REST API: http://james-bond:{PORT}/api/states", flush=True)
    server.serve_forever()

if __name__ == "__main__":
    main()
