"""Busca lo que ya tienes instalado para no descargarlo otra vez. Solo lee; no instala ni cambia nada tuyo.
Escribe reporte.txt (para compartir) y ajustes.json (lo que el editor puede reutilizar)."""
import glob, json, os, shutil, subprocess, sys, time

AQUI = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == 'nt'
CASA = os.path.expanduser('~')
NECESITA = ['flask', 'numpy', 'scipy', 'PIL', 'cv2', 'onnxruntime', 'faster_whisper']
EXTRA = ['imageio_ffmpeg', 'torch', 'whisper', 'whisperx', 'mediapipe', 'ultralytics', 'insightface', 'moviepy', 'rembg']
OMITE = {'windows', '$recycle.bin', 'system volume information', 'node_modules', '.git', 'windowsapps', 'winsxs',
         'site-packages', '__pycache__', 'pkgs', 'temp', 'perflogs', 'recovery', 'onedrivetemp', 'steamapps'}
R = []


def di(x=''):
    x = x.replace(CASA, '~')
    print(x)
    R.append(x)


def corre(*a, t=25):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=t, errors='replace',
                           creationflags=0x08000000 if WIN else 0)
        return r.stdout.strip() if r.returncode == 0 else ''
    except Exception:
        return ''


def raices():
    L = [CASA]
    if WIN:
        for u in 'CDEFGH':
            if os.path.isdir(u + ':\\'):
                L += [d.path for d in os.scandir(u + ':\\') if d.is_dir(follow_symlinks=False)
                      and d.name.lower() not in OMITE | {'users', 'program files (x86)', 'programdata'}]
    return L


def busca(limite=120):
    fin, py, mod = time.time() + limite, [], []
    for r in raices():
        base = r.count(os.sep)
        for d, S, F in os.walk(r):
            if time.time() > fin:
                di('(La búsqueda llegó a su límite de tiempo; puede faltar algo.)')
                return py, mod
            S[:] = [] if d.count(os.sep) - base > 8 else [s for s in S if s.lower() not in OMITE]
            if ('python.exe' if WIN else 'python3') in F:
                py.append(os.path.join(d, 'python.exe' if WIN else 'python3'))
            if 'model.bin' in F and 'config.json' in F:
                try:
                    mb = os.path.getsize(os.path.join(d, 'model.bin')) // 2 ** 20
                    voc = any(f.startswith('vocabulary') or f == 'tokenizer.json' for f in F)
                    if mb > 60 and voc:
                        mod.append((mb, d))
                except OSError:
                    pass
    return py, mod


PRUEBA = """
import sys,json,importlib.util as u,importlib.metadata as m
n={'PIL':'pillow','cv2':'opencv-python','faster_whisper':'faster-whisper','imageio_ffmpeg':'imageio-ffmpeg','whisper':'openai-whisper'}
def v(p):
    for q in (n.get(p,p),'opencv-contrib-python','opencv-python-headless') if p=='cv2' else ((n.get(p,p),'onnxruntime-gpu') if p=='onnxruntime' else (n.get(p,p),)):
        try: return m.version(q)
        except Exception: pass
    return 'si'
print(json.dumps([sys.version.split()[0],sys.prefix,{p:v(p) for p in %r if u.find_spec(p)}]))
"""


def main():
    di('REPORTE DEL EQUIPO')
    di('GPU: ' + (corre('nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader') or 'no detectada'))
    ff = shutil.which('ffmpeg')
    if not ff:
        NECESITA.append('imageio_ffmpeg')          # sin FFmpeg propio, el editor usa este paquete
    di('FFmpeg: ' + (ff + (' (con NVENC)' if 'h264_nvenc' in corre(ff, '-hide_banner', '-encoders') else '') if ff
                     else 'no está en el PATH'))
    di('Docker: ' + (corre('docker', 'ps', '-a', '--format', '{{.Names}} [{{.Image}}] {{.Status}}').replace('\n', ' | ')
                     or 'apagado o no instalado'))
    di('Ollama: ' + (', '.join(l.split()[0] for l in corre('ollama', 'list').split('\n')[1:] if l.split()) or 'no responde'))
    print('\nBuscando Python y modelos (hasta 2 minutos)...\n')
    py, mod = busca()
    py += [p for p in (shutil.which('python'), sys.executable) if p]
    vistos, listo, dlls = set(), None, []
    di('\nPYTHON ENCONTRADOS')
    for p in py:
        if 'WindowsApps' in p:
            continue
        s = corre(p, '-c', PRUEBA % (NECESITA + EXTRA))
        try:
            ver, pre, q = json.loads(s.split('\n')[-1])
        except (ValueError, IndexError):
            continue
        if os.path.normcase(pre) in vistos:
            continue
        vistos.add(os.path.normcase(pre))
        falta = [n for n in NECESITA if n not in q]
        di(f'- {p}  (Python {ver})')
        di('    tiene: ' + (', '.join(f'{a} {b}' for a, b in q.items()) or 'nada útil'))
        num = tuple(int(x) for x in ver.split('.')[:2])
        if not falta and num >= (3, 9) and listo is None:
            listo = p
        elif falta:
            di('    falta: ' + ', '.join(falta))
        sp = os.path.join(pre, 'Lib', 'site-packages')
        c = glob.glob(os.path.join(sp, 'nvidia', '*', 'bin')) + [os.path.join(sp, 'torch', 'lib')]
        hay = lambda f: [d for d in c if os.path.isfile(os.path.join(d, f))]
        if not dlls and hay('cublas64_12.dll') and hay('cudnn64_9.dll'):
            dlls = sorted(set(hay('cublas64_12.dll') + hay('cudnn64_9.dll')))
    di('\nMODELOS DE FASTER-WHISPER')
    for mb, d in sorted(mod, reverse=True):
        di(f'- {mb} MB  {d}')
    if not mod:
        di('- ninguno')
    # los medianos y grandes sirven; los chicos fallan más con nombres propios
    bueno = sorted((abs(mb - 1550), d) for mb, d in mod if mb > 1300)
    A = dict(python=listo or '', dlls=dlls, whisper=bueno[0][1] if bueno else '')
    with open(os.path.join(AQUI, 'ajustes.json'), 'w', encoding='utf8') as f:
        json.dump(A, f, ensure_ascii=False, indent=1)
    for n, v in (('python.txt', listo), ('dlls.txt', dlls and dlls[0])):
        p = os.path.join(AQUI, n)
        if v:
            with open(p, 'w', encoding='utf8') as f:
                f.write(v)
        elif os.path.exists(p):
            os.remove(p)
    di('\nRESULTADO')
    di('Python: ' + ('uso el que ya tienes, no hace falta instalar.bat' if listo else 'ejecuta instalar.bat (entorno aparte; no toca tus proyectos)'))
    di('Librerías CUDA de Whisper: ' + ('ya las tienes' if dlls else 'se descargan con instalar.bat' if not listo else 'no las encontré; si Whisper falla en GPU, ejecuta instalar.bat'))
    di('Modelo Whisper: ' + ('ya lo tienes' if bueno else 'se descarga la primera vez (1.6 GB)'))
    with open(os.path.join(AQUI, 'reporte.txt'), 'w', encoding='utf-8-sig') as f:
        f.write('\n'.join(R))


main()
