@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if exist python.txt (echo Ya tienes un Python con todo lo necesario. Abre iniciar.bat & choice /m "Instalar de todos modos un entorno aparte" & if errorlevel 2 exit /b 0)
set "PY="
py -3 -c "" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "" >nul 2>nul && set "PY=python"
if not defined PY for %%D in ("%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\miniconda3" "C:\ProgramData\miniconda3" "%USERPROFILE%\anaconda3") do if exist "%%~D\python.exe" set PY="%%~D\python.exe"
if not defined PY (echo No encontre Python. Instala Python 3.12 desde python.org & pause & exit /b 1)
%PY% -m venv entorno || (pause & exit /b 1)
entorno\Scripts\python.exe -m pip install --upgrade pip
entorno\Scripts\python.exe -m pip install -r requirements.txt || (echo Fallo la instalacion. & pause & exit /b 1)
if exist dlls.txt (echo Uso las librerias CUDA que ya tienes.) else (where nvidia-smi >nul 2>nul && entorno\Scripts\python.exe -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*")
echo.
echo Listo. Abre iniciar.bat
pause
