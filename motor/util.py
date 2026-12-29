"""Utilidades comunes: rutas, ffmpeg, lectura de imágenes y audio."""
import os, re, shutil, subprocess, unicodedata
import cv2, numpy as np
from PIL import Image, ImageOps, ImageCms
import io

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SR = 48000
VIDEO_EXT = ('.mp4', '.mov', '.mkv', '.webm', '.m4v', '.avi')
IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.jfif')


def ruta(*p):
    return os.path.join(RAIZ, *p)


def ffmpeg():
    f = shutil.which('ffmpeg')
    if f:
        return f
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


VIVOS, cerrando = set(), False


class Proceso(subprocess.Popen):
    """Un FFmpeg en marcha; queda anotado para poder detenerlo al cerrar el editor."""
    def __init__(self, *a, **kw):
        if cerrando:
            raise InterruptedError('El editor se está cerrando')
        for p in [p for p in list(VIVOS) if p.returncode is not None]:
            VIVOS.discard(p)
        super().__init__(*a, **kw)
        VIVOS.add(self)
        if cerrando:
            self.kill()


def detiene():
    global cerrando
    cerrando = True
    for p in list(VIVOS):
        try:
            p.kill()
            p.wait(2)
        except Exception:
            pass


def corre(args, input=None):
    a = [ffmpeg(), '-hide_banner', '-y'] + args
    with Proceso(a, stdin=subprocess.PIPE if input is not None else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        o, e = p.communicate(input)
    return subprocess.CompletedProcess(a, p.returncode, o, e)


def normaliza(s):
    s = unicodedata.normalize('NFD', s.lower())
    return re.sub(r'[^a-z0-9]', '', ''.join(c for c in s if unicodedata.category(c) != 'Mn'))


def es_video(n):
    return n.lower().endswith(VIDEO_EXT)


def lee_imagen(p, maximo=2800):
    im = ImageOps.exif_transpose(Image.open(p))
    perfil = im.info.get('icc_profile')
    if perfil and im.mode in ('RGB', 'RGBA'):
        try:
            im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(perfil)),
                                           ImageCms.createProfile('sRGB'))
        except Exception:
            pass
    if im.mode in ('RGBA', 'LA', 'P'):
        im = im.convert('RGBA')
        f = Image.new('RGBA', im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(f, im)
    im = im.convert('RGB')
    if max(im.size) > maximo:
        im.thumbnail((maximo, maximo), Image.LANCZOS)
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def guarda_jpg(p, img, q=88):
    cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tofile(p)


def lee_audio(p, canales=2):
    """Audio como float32 (n, canales). Si no hay pista devuelve vacío."""
    r = corre(['-v', 'error', '-i', p, '-vn', '-ac', str(canales), '-ar', str(SR), '-f', 'f32le', '-'])
    return np.frombuffer(r.stdout, 'f4').reshape(-1, canales).copy()


def info_video(p):
    c = cv2.VideoCapture(p)
    fps = c.get(cv2.CAP_PROP_FPS) or 30
    n = int(c.get(cv2.CAP_PROP_FRAME_COUNT))
    d = dict(fps=fps, n=n, w=int(c.get(3)), h=int(c.get(4)), dur=n / fps)
    c.release()
    return d
