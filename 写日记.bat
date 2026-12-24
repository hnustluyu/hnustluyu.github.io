@echo off
title westbar studio
cd /d "%~dp0"
set "PY=C:\Users\lux\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" tools\studio_server.py
pause
