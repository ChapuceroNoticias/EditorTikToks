@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
set "PY="
if exist python.txt set /p PY=<python.txt
if exist entorno\Scripts\python.exe set "PY=entorno\Scripts\python.exe"
if not defined PY (echo Primero ejecuta revisar.bat y, si lo pide, instalar.bat & pause & exit /b 1)
"%PY%" actualizar.py & "%PY%" acceso.py --primera & "%PY%" app.py || (powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.MessageBox]::Show('El editor se cerro por un error. Abre su ventana negra en la barra de tareas para ver el detalle.', 'Editor de TikToks')" & pause) & exit /b
