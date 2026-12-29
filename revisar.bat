@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
set "PY="
py -3 -c "" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "" >nul 2>nul && set "PY=python"
if not defined PY for %%D in ("%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\miniconda3" "C:\ProgramData\miniconda3" "%USERPROFILE%\anaconda3") do if exist "%%~D\python.exe" set PY="%%~D\python.exe"
if not defined PY (echo No encontre Python. Abre instalar.bat: lo instala y prepara todo. & pause & exit /b 1)
%PY% revisar.py
echo.
echo El reporte quedo en reporte.txt
start "" notepad reporte.txt
pause
