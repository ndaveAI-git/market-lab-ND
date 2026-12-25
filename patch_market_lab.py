"""Idempotent patcher: hooks Options Lab routes (including /api/opt/news) into app.py and adds Options Lab link to web/index.html."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def patch_app_py():
    p = ROOT / "app.py"
    if not p.exists():
        print("app.py not found in", ROOT)
        return
    s = p.read_text(encoding="utf-8")

    # Ensure /api/opt/news route is added even if app.py was previously patched
    if "/api/opt/overview" in s:
        if "/api/opt/news" not in s:
            news_route = (
                '            if u.path == "/api/opt/news":\n'
                '                return self.send_json(OPT.get_news(q.get("q", "")))\n'
            )
            s = s.replace('            if u.path == "/api/opt/overview":', news_route + '            if u.path == "/api/opt/overview":', 1)
            p.write_text(s, encoding="utf-8")
            print("Added /api/opt/news to app.py.")
        else:
            print("app.py already up to date.")
        return

    imp_lines = [
        "# --- Options Scalp Lab (Phase 1) ---",
        "from options_lab import service as OPT",
        "from options_lab import angel_options as OPT_AO",
        "from options_lab import paper_trader as OPT_PT",
        "from options_lab import storage as OPT_ST",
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
        '            if u.path.startswith("/api/opt/"):\n'
        '                return self.send_json(OPT.handle_post(u.path, body))\n'
    )
    s = s.replace('            if u.path == "/api/rt/keys":', post_hook + '            if u.path == "/api/rt/keys":', 1)

    get_hook = (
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

    p.write_text(s, encoding="utf-8")
    print("Patched app.py successfully.")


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
