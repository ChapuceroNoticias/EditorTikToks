@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
set "PY="
if exist python.txt set /p PY=<python.txt
if exist entorno\Scripts\python.exe set "PY=entorno\Scripts\python.exe"
if not defined PY (echo Primero ejecuta revisar.bat y, si lo pide, instalar.bat & pause & exit /b 1)
"%PY%" actualizar.py & "%PY%" app.py & pause & exit /b
