@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if not exist python.txt goto busca
echo Ya tienes un Python con todo lo necesario. Abre iniciar.bat
choice /m "Instalar de todos modos un entorno aparte"
if errorlevel 2 exit /b 0

:busca
rem Python 3.15 y posteriores todavia no tienen todos los componentes: se busca uno de 3.11 a 3.14, de 64 bits
set "PY="
for %%V in (3.12 3.13 3.11 3.14) do if not defined PY call :prueba py -%%V
if not defined PY call :prueba python
if not defined PY for %%D in ("%LOCALAPPDATA%\Programs\Python\Python312" "%LOCALAPPDATA%\Programs\Python\Python313" "%LOCALAPPDATA%\Programs\Python\Python311" "%ProgramFiles%\Python312" "%ProgramFiles%\Python313" "%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\miniconda3" "C:\ProgramData\miniconda3" "%USERPROFILE%\anaconda3") do if not defined PY if exist "%%~D\python.exe" call :prueba "%%~D\python.exe"
if defined PY goto entorno

echo.
echo Esta PC no tiene un Python compatible. Descargo Python 3.12 de python.org (25 MB)...
echo No quita ni cambia el Python que ya tengas.
set "INST=%TEMP%\python-3.12.10-amd64.exe"
curl -L --fail -o "%INST%" https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe
if errorlevel 1 goto sinpython
powershell -NoProfile -Command "$s=Get-AuthenticodeSignature $env:INST; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Python Software Foundation'){exit 1}"
if errorlevel 1 goto sinpython
echo Instalando Python 3.12...
start "" /wait "%INST%" /passive InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_test=0
del "%INST%" >nul 2>nul
call :prueba "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY goto sinpython

:entorno
echo Uso: %PY%
if exist entorno rmdir /s /q entorno
if exist entorno (echo No pude borrar la carpeta entorno. Cierra el editor y vuelve a intentar. & pause & exit /b 1)
%PY% -m venv entorno
if errorlevel 1 goto fallo
entorno\Scripts\python.exe -m pip install --upgrade pip
entorno\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto fallo
if exist dlls.txt (echo Uso las librerias CUDA que ya tienes.) else (where nvidia-smi >nul 2>nul && entorno\Scripts\python.exe -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*")
echo.
echo Listo. Abre iniciar.bat
pause
exit /b 0

:prueba
%* -c "import sys,venv;sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12),(3,13),(3,14)) and sys.maxsize==2**63-1 else 1)" >nul 2>nul
if not errorlevel 1 set PY=%*
exit /b 0

:sinpython
echo.
echo No pude instalar Python 3.12. Descargalo e instalalo a mano, y vuelve a abrir instalar.bat:
echo https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe
pause
exit /b 1

:fallo
if exist entorno rmdir /s /q entorno
echo.
echo Fallo la instalacion. Manda una captura de esta ventana.
pause
exit /b 1
