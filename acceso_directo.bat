@echo off
cd /d "%~dp0"
set "CARPETA=%CD%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $c=$env:CARPETA; $e=[Environment]::GetFolderPath('Desktop'); $l=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $e 'Editor de TikToks.lnk')); $l.TargetPath=(Join-Path $c 'iniciar.bat'); $l.WorkingDirectory=$c; $l.IconLocation=(Join-Path $c 'icono.ico')+',0'; $l.WindowStyle=7; $l.Save()"
if errorlevel 1 (echo No se pudo crear el acceso directo.) else (echo Listo: Editor de TikToks esta en tu escritorio.)
pause
