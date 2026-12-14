@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version >nul 2>nul || (echo Python is not installed. Get it from python.org - tick "Add python.exe to PATH" during install. & pause & exit /b)
%PY% -m pip install -r requirements.txt
echo.
echo Done. Next: double-click "2 - Test the strategy".
pause
