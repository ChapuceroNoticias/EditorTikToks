"""Al abrir el editor: si en GitHub hay una versión más nueva, la baja y la instala.

Nunca toca los proyectos, los ajustes ni el Python de esta PC. Si no hay internet, abre la versión instalada.
Uso manual: actualizar.py --no  (no hace nada)
"""
import filecmp, os, shutil, socket, subprocess, sys, tempfile, time, urllib.request, zipfile

REPO = 'ChapuceroNoticias/EditorTikToks'
AQUI = os.path.dirname(os.path.abspath(__file__))
RAW = os.environ.get('EDITOR_RAW') or f'https://raw.githubusercontent.com/{REPO}/main'
ZIP = os.environ.get('EDITOR_ZIP') or f'https://github.com/{REPO}/archive/refs/heads/main.zip'
PROPIO = {'proyectos', 'entorno', 'anterior', 'ajustes.json', 'acceso.txt', 'python.txt', 'dlls.txt', 'reporte.txt', '.git'}


def num(v):
    try:
        return tuple(int(x) for x in v.strip().lstrip('v').split('.'))
    except ValueError:
        return ()


def local():
    try:
        with open(os.path.join(AQUI, 'version.txt'), encoding='utf8') as f:
            return f.read().strip()
    except OSError:
        return '0.0.0'


def baja(url, seg=8):
    return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'EditorTikToks', 'Cache-Control': 'no-cache'}), timeout=seg)


def remota():
    with baja(f'{RAW}/version.txt?t={int(time.time())}') as r:
        return r.read(100).decode('utf8').strip()


def abierto():
    with socket.socket() as s:
        s.settimeout(.4)
        return s.connect_ex(('127.0.0.1', int(os.environ.get('PUERTO', 5050)))) == 0


def instala(tmp):
    """Baja el paquete completo, lo revisa y copia solo lo que cambió. Devuelve la versión instalada."""
    z = os.path.join(tmp, 'editor.zip')
    with baja(ZIP, 60) as r, open(z, 'wb') as f:
        shutil.copyfileobj(r, f)
    with zipfile.ZipFile(z) as q:
        if q.testzip():
            raise RuntimeError('la descarga llegó dañada')
        q.extractall(os.path.join(tmp, 'n'))
    n = os.path.join(tmp, 'n')
    if not os.path.exists(os.path.join(n, 'app.py')):
        n = os.path.join(n, os.listdir(n)[0])
    with open(os.path.join(n, 'version.txt'), encoding='utf8') as f:
        nueva = f.read().strip()
    if num(nueva) <= num(local()) or not os.path.exists(os.path.join(n, 'motor', 'render.py')):
        raise RuntimeError('GitHub todavía no termina de publicar; se intentará la próxima vez')
    L = []
    for d, _, F in os.walk(n):
        for f in F:
            r = os.path.relpath(os.path.join(d, f), n)
            if r.split(os.sep)[0] in PROPIO:
                continue
            a, b = os.path.join(n, r), os.path.join(AQUI, r)
            if not os.path.exists(b) or not filecmp.cmp(a, b, False):
                L.append((r, a, b))
    L.sort(key=lambda x: x[0] == 'version.txt')                   # la versión, al final: si algo falla, se repite
    respaldo, hechos = os.path.join(AQUI, 'anterior'), []
    shutil.rmtree(respaldo, ignore_errors=True)
    try:
        for r, a, b in L:
            g = os.path.join(respaldo, r)
            habia = os.path.exists(b)
            if habia:
                os.makedirs(os.path.dirname(g), exist_ok=True)
                shutil.copy2(b, g)
                os.chmod(b, 0o644)
            os.makedirs(os.path.dirname(b), exist_ok=True)
            hechos.append((b, g if habia else None))
            shutil.copyfile(a, b)
        if any(r == 'requirements.txt' for r, _, _ in L):
            print('  Instalando componentes nuevos…')
            subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-r', os.path.join(AQUI, 'requirements.txt')], check=True)
    except Exception:
        for b, g in hechos:                                        # todo vuelve a como estaba
            shutil.copyfile(g, b) if g else os.path.exists(b) and os.remove(b)
        raise
    return nueva


def main():
    if '--no' in sys.argv:
        return
    try:
        v, n = local(), remota()
        if num(n) <= num(v):
            print(f'  Versión {v}, al día.')
            return
        if abierto():
            print(f'  Hay versión {n}, pero el editor ya está abierto. Ciérralo y vuelve a abrirlo para actualizar.')
            return
        print(f'  Actualizando de {v} a {n}…')
        tmp = tempfile.mkdtemp()
        try:
            print(f'  Listo, versión {instala(tmp)}. La anterior quedó en la carpeta «anterior».')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception as ex:
        print(f'  No se pudo actualizar ({ex}). Abro la versión instalada.')


if __name__ == '__main__':
    main()
