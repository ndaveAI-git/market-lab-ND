# Market Lab — AI Options Scalp Lab (Phase 1 Full + Phase 3 Roadmap)

Complete add-on for `https://github.com/ndaveAI-git/market-lab-ND`.

## Phase 1 Included Modules
- `options_lab/charges.py` — Exact Angel One Regulatory & Statutory Charges (NIFTY `65 qty`, SENSEX `20 qty`) + ₹20/order brokerage (configurable).
- `options_lab/greeks.py` — Local Black-Scholes IV solver, Delta, Gamma, Theta/day, Theta/hr, Vega, GEX (₹ Cr), Zero-Gamma Flip, Max Pain, PCR, OI Buildup.
- `options_lab/angel_options.py` — Live NIFTY (NFO) & SENSEX (BFO) option chain + 5m intraday candles reusing your existing saved Angel One API keys in `lab/prices.py`.
- `options_lab/top10_tracker.py` — Official **NIFTY 50 Top 10 Heavyweights** (NSE Factsheet Nov 30, 2026 — `54.66%` total weightage) with **7+ green VFX pulse glow / 5+ red VFX warning**, RVOL volume check, **Est. NIFTY Points contribution**, and **Count-vs-Weight Divergence warning**.
- `options_lab/macro_intel.py` — Global Markets (S&P 500, Nasdaq, Nikkei, KOSPI, DAX, FTSE), **DXY**, **Brent Crude**, **USD/INR**, **US 10Y Yield**, **Gold**, **Copper**, **India VIX** vs previous day close, with rule-based intermarket alerts (DXY → Metals/FII, Brent Crude → Banks/Asian Paints/IndiGo/ONGC).
- `options_lab/oi_traps.py` — Smart OI Institutional Trap Scanner (**Call Writers Trapped**, **Put Writers Trapped**, **Big-OI Spike ≥ 2.5× avg**).
- `options_lab/confluence.py` — 0–100 Confluence Score, No-Trade Filter, Best Strike Picker, AI Co-Pilot Insight.
- `options_lab/storage.py` — SQLite logger (`data/options_lab.db`) for 1-minute live snapshots, paper trade journal & settings.
- `options_lab/paper_trader.py` — ₹5,00,000 dummy fund, Ask/Bid fills, exact Angel One charges, **Auto-Buy CE/PE**, Break-Even & Trailing SL, 15:20 Auto Square-Off, 12-min Cooldown after SL, Kill-Switch, optional Telegram alerts, CSV Export, honest verified backtest stats.
- `options_lab/service.py` — Background worker + `/api/opt/*` route handler.
- `web/options.html` — Dark-mode mobile-first Quant Desk UI with collapsible cards, VFX Top 10 card, Global Macro Radar, OI Trap alerts, GEX chart, radial Confluence gauge, Live Option Chain with 1-click Strike Chart, Session Replay & Settings modal.
- `patch_market_lab.py` — Safe, idempotent patcher for `app.py` and `web/index.html`.

## Phase 3 Roadmap (`mws-charts` Integration)
- Deploy `https://github.com/heysanjeevv/mws-charts` side-by-side at `/home/azureuser/mws-charts` on port `8860` (`systemd` service, isolated `.venv`).
- Embed inside `market-lab` as a native **`MWS Charts`** tab (`<iframe>` + mobile **"Open Fullscreen"** button).
- **Single Angel One Session Proxy** (avoid dual login/rate-limit): keep live Angel One auth inside `options_lab`, and run `mws-charts` on free data or via a read-only local relay.
- **1-Click Strike → MWS Chart Bridge**: click any strike in Options Lab to open it directly inside MWS Charts.
- Optional **Nginx Reverse Proxy** on a single port (`8810/` + `8810/charts/`).

## Deploy to Azure VM (`market-lab-vm`)
1. Extract & push all files to `https://github.com/ndaveAI-git/market-lab-ND`.
2. On `market-lab-vm`:
   ```bash
   cd /home/azureuser/market-lab
   git remote set-url origin https://github.com/ndaveAI-git/market-lab-ND.git
   git pull
   python3 patch_market_lab.py
   sudo systemctl restart market-lab.service
   ```
3. Open on phone Chrome: `http://20.244.48.250:8810/options.html`

## Educational Disclaimer
Purely educational & paper-trading software. No real orders are placed.
