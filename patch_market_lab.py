"""Idempotent patcher (v5 Pro): hooks Options Lab + Fast Tick + AI Quant Lab routes into app.py,
binds 0.0.0.0 for Azure VM, adds Azure VM public IP to _local() POST allowlist, and adds Options Lab link."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VM_PUBLIC_IP = os.environ.get("MARKET_LAB_PUBLIC_IP", "20.244.48.250")


def patch_app_py():
    p = ROOT / "app.py"
    if not p.exists():
        print("app.py not found in", ROOT)
        return
    s = p.read_text(encoding="utf-8")
    changed = False

    # 1. Bind 0.0.0.0 so Azure VM public IP can serve port 8810
    if 'Server(("127.0.0.1", PORT)' in s:
        s = s.replace('Server(("127.0.0.1", PORT)', 'Server(("0.0.0.0", PORT)')
        changed = True
    if "Server(('127.0.0.1', PORT)" in s:
        s = s.replace("Server(('127.0.0.1', PORT)", "Server(('0.0.0.0', PORT)")
        changed = True

    # 2. Allow Azure VM public IP in Host/Origin check for POST endpoints
    if '("localhost", "127.0.0.1")' in s:
        s = s.replace('("localhost", "127.0.0.1")', f'("localhost", "127.0.0.1", "{VM_PUBLIC_IP}")')
        changed = True

    # 3. Hook Options Lab + AI Quant Lab imports & routes if not already present
    if "/api/opt/overview" not in s:
        imp_lines = [
            "# --- Options Scalp Lab (v5 Pro) ---",
            "from options_lab import service as OPT",
            "from options_lab import angel_options as OPT_AO",
            "from options_lab import paper_trader as OPT_PT",
            "from options_lab import storage as OPT_ST",
            "from ai_lab import service as AI_LAB",
        ]
        lines = s.splitlines()
        inserted = False
        for idx, line in enumerate(lines):
            if "from lab import prices" in line:
                lines[idx + 1:idx + 1] = imp_lines
                inserted = True
                break
        if not inserted:
            lines = imp_lines + lines
        s = "\n".join(lines) + "\n"

        post_hook = (
            '            if u.path.startswith("/api/ai/"):\n'
            '                return self.send_json(AI_LAB.handle_ai_post(u.path, body))\n'
            '            if u.path.startswith("/api/opt/"):\n'
            '                return self.send_json(OPT.handle_post(u.path, body))\n'
        )
        s = s.replace('            if u.path == "/api/rt/keys":', post_hook + '            if u.path == "/api/rt/keys":', 1)

        get_hook = (
            '            if u.path == "/api/ai/overview":\n'
            '                return self.send_json(AI_LAB.get_ai_overview(q.get("symbol", "^NSEI"), q.get("range", "2y"), q.get("force") == "1"))\n'
            '            if u.path == "/api/ai/replay":\n'
            '                return self.send_json(AI_LAB.get_replay_stream(q.get("symbol", "^NSEI"), q.get("range", "1y"), q.get("strategy", "ema_cross")))\n'
            '            if u.path == "/api/ai/health":\n'
            '                return self.send_json(AI_LAB.get_health_status())\n'
            '            if u.path == "/api/opt/tick":\n'
            '                return self.send_json(OPT.get_fast_tick(q.get("index", "NIFTY"), q.get("expiry") or None))\n'
            '            if u.path == "/api/opt/news":\n'
            '                return self.send_json(OPT.get_news(q.get("q", "")))\n'
            '            if u.path == "/api/opt/overview":\n'
            '                return self.send_json(OPT.get_overview(q.get("index", "NIFTY"), q.get("expiry") or None, q.get("force") == "1"))\n'
            '            if u.path == "/api/opt/chart":\n'
            '                return self.send_json(OPT_AO.fetch_option_candles(q.get("exchange", "NFO"), q.get("token", ""), q.get("interval", "FIVE_MINUTE")))\n'
            '            if u.path == "/api/opt/replay/dates":\n'
            '                return self.send_json({"dates": OPT_ST.list_replay_dates(q.get("index", "NIFTY"))})\n'
            '            if u.path == "/api/opt/replay":\n'
            '                return self.send_json({"frames": OPT_ST.get_replay_day(q.get("day", ""), q.get("index", "NIFTY"))})\n'
            '            if u.path == "/api/opt/export.csv":\n'
            '                csv_data = OPT_PT.export_trades_csv().encode("utf-8")\n'
            '                self.send_response(200)\n'
            '                self.send_header("Content-Type", "text/csv; charset=utf-8")\n'
            '                self.send_header("Content-Disposition", "attachment; filename=options_lab_journal.csv")\n'
            '                self.send_header("Content-Length", str(len(csv_data)))\n'
            '                self.end_headers()\n'
            '                return self.wfile.write(csv_data)\n'
        )
        s = s.replace('            if u.path == "/api/sm/live":', get_hook + '            if u.path == "/api/sm/live":', 1)

        if "def boot():" in s and "OPT.start_background()" not in s:
            s = s.replace("def boot():\n", "def boot():\n    OPT.start_background()\n", 1)
        changed = True
    else:
        # Incremental upgrades for already-patched app.py
        if "/api/ai/overview" not in s:
            if "from ai_lab import service as AI_LAB" not in s:
                s = s.replace("from options_lab import storage as OPT_ST", "from options_lab import storage as OPT_ST\nfrom ai_lab import service as AI_LAB", 1)
            ai_get = (
                '            if u.path == "/api/ai/overview":\n'
                '                return self.send_json(AI_LAB.get_ai_overview(q.get("symbol", "^NSEI"), q.get("range", "2y"), q.get("force") == "1"))\n'
                '            if u.path == "/api/ai/replay":\n'
                '                return self.send_json(AI_LAB.get_replay_stream(q.get("symbol", "^NSEI"), q.get("range", "1y"), q.get("strategy", "ema_cross")))\n'
                '            if u.path == "/api/ai/health":\n'
                '                return self.send_json(AI_LAB.get_health_status())\n'
            )
            s = s.replace('            if u.path == "/api/opt/overview":', ai_get + '            if u.path == "/api/opt/overview":', 1)
            ai_post = (
                '            if u.path.startswith("/api/ai/"):\n'
                '                return self.send_json(AI_LAB.handle_ai_post(u.path, body))\n'
            )
            s = s.replace('            if u.path.startswith("/api/opt/"):', ai_post + '            if u.path.startswith("/api/opt/"):', 1)
            changed = True

        if "/api/opt/tick" not in s:
            tick_route = (
                '            if u.path == "/api/opt/tick":\n'
                '                return self.send_json(OPT.get_fast_tick(q.get("index", "NIFTY"), q.get("expiry") or None))\n'
            )
            s = s.replace('            if u.path == "/api/opt/overview":', tick_route + '            if u.path == "/api/opt/overview":', 1)
            changed = True

    if changed:
        p.write_text(s, encoding="utf-8")
        print("Patched app.py successfully (v5 Pro routes + /api/opt/tick + 0.0.0.0 bind + public IP allowlist).")
    else:
        print("app.py already up to date.")


def patch_index_html():
    p = ROOT / "web" / "index.html"
    if not p.exists():
        return
    s = p.read_text(encoding="utf-8")
    if "/options.html" in s:
        return
    fab = (
        '<a href="/options.html" style="position:fixed;right:14px;bottom:14px;z-index:9999;'
        'background:#10b981;color:#052e16;font-weight:800;font-size:12px;padding:9px 14px;'
        'border-radius:999px;text-decoration:none;box-shadow:0 4px 16px rgba(16,185,129,.45);">'
        '⚡ Options Lab</a></body>'
    )
    if "</body>" in s:
        s = s.replace("</body>", fab, 1)
    p.write_text(s, encoding="utf-8")
    print("Patched web/index.html successfully.")


if __name__ == "__main__":
    patch_app_py()
    patch_index_html()
