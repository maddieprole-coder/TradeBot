@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
set /p Q=Market to search for (e.g. FTSE, Gold, EUR/USD): 
%PY% bot.py find %Q%
pause
