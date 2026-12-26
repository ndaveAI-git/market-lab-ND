@echo off
title Market Lab — Options Scalp Lab + AI Quant Lab (Local)
echo Starting Market Lab + Options Scalp Lab + AI Quant Lab on your Laptop...
if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
)
python patch_market_lab.py
start "" http://localhost:8810/options.html
start "" http://localhost:8810/ai_lab.html
python app.py
pause
