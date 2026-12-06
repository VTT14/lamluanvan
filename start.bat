@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ================================================================
echo   KHOI DONG CONG TY AI VIET BAO CAO VA LUAN VAN (SCHOLARSTUDIO)
echo ================================================================
uv run python main.py
pause
