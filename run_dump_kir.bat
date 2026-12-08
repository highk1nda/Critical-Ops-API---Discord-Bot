@echo off
title Syrnyk dump Kir
cd /d "%~dp0"
set PY=
if exist ".venv\Scripts\python.exe" set PY=".venv\Scripts\python.exe"
if not defined PY py -3.12 --version >nul 2>&1 && set PY=py -3.12
if not defined PY where py >nul 2>&1 && set PY=py -3
if not defined PY set PY=python
%PY% cops_dump.py Kir > dump_Kir.log 2>&1
echo done (code %errorlevel%) >> dump_Kir.log
