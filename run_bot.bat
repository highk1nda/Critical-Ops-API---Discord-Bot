@echo off
title SyrnykBot
cd /d "%~dp0"
set LOG=run_bot.log
echo ==== %date% %time% ==== > %LOG%

rem Same interpreter as the PyCharm project: .venv first, then Python 3.12
set PY=
if exist ".venv\Scripts\python.exe" set PY=".venv\Scripts\python.exe"
if not defined PY py -3.12 --version >nul 2>&1 && set PY=py -3.12
if not defined PY where py >nul 2>&1 && set PY=py -3
if not defined PY set PY=python
echo using: %PY% >> %LOG%
%PY% --version >> %LOG% 2>&1

rem Windows Python has no built-in time zone data (needed for Europe/Berlin)
%PY% -c "import tzdata" >nul 2>&1 || %PY% -m pip install -q tzdata >> %LOG% 2>&1

echo [*] Starting SyrnykBot... close this window to stop it.
%PY% app.py >> %LOG% 2>&1
echo [!] Bot stopped (code %errorlevel%) - see run_bot.log
echo [!] app.py exited with code %errorlevel% >> %LOG%
pause
