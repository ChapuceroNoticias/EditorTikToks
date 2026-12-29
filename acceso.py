"""Crea «Editor de TikToks» en el escritorio. iniciar.bat lo llama la primera vez; acceso_directo.bat, cuando quieras."""
import os, subprocess, sys

AQUI = os.path.dirname(os.path.abspath(__file__))
MARCA = os.path.join(AQUI, 'acceso.txt')                       # ya se creó: si lo borras del escritorio, no insiste
PS = ("$ErrorActionPreference='Stop'; $l=(New-Object -ComObject WScript.Shell).CreateShortcut($env:ED_LNK); "
      "$l.TargetPath=$env:ED_BAT; $l.WorkingDirectory=$env:ED_DIR; $l.IconLocation=$env:ED_ICO+',0'; $l.WindowStyle=7; $l.Save()")


def escritorio():
    """El escritorio que se ve, aunque esté en OneDrive o en otro disco."""
    import ctypes
    b = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, b) == 0 and os.path.isdir(b.value):
        return b.value
    return os.path.join(os.path.expanduser('~'), 'Desktop')


def crea(d):
    lnk, url = (os.path.join(d, 'Editor de TikToks' + x) for x in ('.lnk', '.url'))
    bat, ico = os.path.join(AQUI, 'iniciar.bat'), os.path.join(AQUI, 'icono.ico')
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', PS], capture_output=True, timeout=40,
                           env=dict(os.environ, ED_LNK=lnk, ED_BAT=bat, ED_DIR=AQUI, ED_ICO=ico))
        if r.returncode == 0 and os.path.exists(lnk):
            return lnk
    except (OSError, subprocess.SubprocessError):
        pass
    import pathlib
    with open(url, 'w', encoding='mbcs' if os.name == 'nt' else 'utf8', errors='replace') as f:      # sin PowerShell
        f.write(f'[InternetShortcut]\nURL={pathlib.Path(bat).as_uri()}\nWorkingDirectory={AQUI}\nIconFile={ico}\nIconIndex=0\n')
    return url


def main():
    solo = '--primera' in sys.argv
    if solo and os.path.exists(MARCA) or os.name != 'nt':
        return
    try:
        p = crea(escritorio())
        with open(MARCA, 'w', encoding='utf8') as f:
            f.write(p + '\n')
        print(f'  Acceso directo creado: {p}')
        if not solo:
            subprocess.Popen(f'explorer /select,"{p}"')
    except Exception as ex:
        print(f'  No se pudo crear el acceso directo ({ex}).\n'
              '  A mano: clic derecho en iniciar.bat > Mostrar más opciones > Enviar a > Escritorio.')


if __name__ == '__main__':
    main()
