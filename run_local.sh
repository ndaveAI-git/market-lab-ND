#!/usr/bin/env bash
set -e
echo "Starting Market Lab + Options Scalp Lab + AI Quant Lab locally..."
if [ -f ".venv/bin/activate" ]; then
  source .venv/bin/activate
fi
python3 patch_market_lab.py
echo "Open: http://localhost:8810/options.html  |  http://localhost:8810/ai_lab.html"
python3 app.py
