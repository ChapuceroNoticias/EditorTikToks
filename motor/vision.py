"""Rostros (YuNet), elemento principal (U2Net-p) y recorte del presentador (RVM)."""
import threading
import cv2, numpy as np
import onnxruntime as ort
from .util import ruta, corre, Proceso, ffmpeg
import subprocess

ort.set_default_logger_severity(3)
_ses = {}
_lock = threading.Lock()


def sesion(n):
    with _lock:
        if n not in _ses:
            with open(ruta('modelos', n + '.onnx'), 'rb') as f:
                disp = ort.get_available_providers()
                prov = [p for p in ('CUDAExecutionProvider', 'DmlExecutionProvider') if p in disp]
                _ses[n] = ort.InferenceSession(f.read(), providers=prov + ['CPUExecutionProvider'])
        return _ses[n]


def detector(w, h, umbral=.7):
    m = np.fromfile(ruta('modelos', 'yunet.onnx'), np.uint8)
    return cv2.FaceDetectorYN.create('onnx', m, np.zeros(0, np.uint8), (w, h), umbral)


def rostros(img, umbral=.72):
    """Lista [x,y,w,h] en px, del más grande al más chico. Busca en dos escalas."""
    H, W = img.shape[:2]
    res = []
    for lado in (960, 360):   # la escala chica atrapa rostros que llenan la foto
        e = min(1., lado / max(H, W))
        im = cv2.resize(img, (max(32, int(W * e)), max(32, int(H * e))), interpolation=cv2.INTER_AREA)
        r = detector(im.shape[1], im.shape[0], umbral).detect(im)[1]
        for f in (r if r is not None else []):
            x, y, w, h = [float(v) / e for v in f[:4]]
            if any(abs(x + w / 2 - a - c / 2) < max(w, c) * .5 and abs(y + h / 2 - b - d / 2) < max(h, d) * .5
                   for a, b, c, d in res):
                continue
            res.append([x, y, w, h])
    return sorted(res, key=lambda r: -r[2] * r[3])


def principal(img):
    """Caja del elemento que más destaca (objeto, edificio, documento...)."""
    H, W = img.shape[:2]
    x = cv2.resize(img, (320, 320), interpolation=cv2.INTER_AREA)[..., ::-1].astype('f4')
    x = (x / max(x.max(), 1) - (.485, .456, .406)) / (.229, .224, .225)
    s = sesion('u2netp')
    m = s.run(None, {s.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype('f4')})[0][0, 0]
    m = (m - m.min()) / (m.max() - m.min() + 1e-6)
    b = (m > .5).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(b)
    if n < 2:
        return [W * .2, H * .2, W * .6, H * .6]
    a = st[1:, 4]
    k = [i + 1 for i in range(n - 1) if a[i] > a.max() * .25]
    x0, y0 = min(st[i, 0] for i in k), min(st[i, 1] for i in k)
    x1, y1 = max(st[i, 0] + st[i, 2] for i in k), max(st[i, 1] + st[i, 3] for i in k)
    if (x1 - x0) * (y1 - y0) < 320 * 320 * .01:
        return [W * .2, H * .2, W * .6, H * .6]
    return [float(v) for v in (x0 * W / 320, y0 * H / 320, (x1 - x0) * W / 320, (y1 - y0) * H / 320)]


def textos(img):
    """Cajas de letreros dentro de la imagen (PP-OCR). Una página llena de texto no cuenta."""
    H, W = img.shape[:2]
    e = 736 / max(H, W)
    w, h = max(32, int(W * e / 32 + .5) * 32), max(32, int(H * e / 32 + .5) * 32)
    x = (cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA).astype('f4') / 255 - (.485, .456, .406)) / (.229, .224, .225)
    s = sesion('texto')
    m = s.run(None, {s.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype('f4')})[0]
    m = np.uint8(m.reshape(m.shape[-2:]) > .35)
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    L = []
    for a, b, c, d, q in st[1:]:
        if c < 14 or d < 5 or q < 70:
            continue
        g = d * .5                                   # el modelo marca solo el centro de la letra
        L.append([(a - g) * W / w, (b - g) * H / h, (c + 2 * g) * W / w, (d + 2 * g) * H / h])
    return [] if sum(c * d for _, _, c, d in L) > .3 * W * H or len(L) > 30 else L


def textos_video(video, inf):
    """Letreros y subtítulos que el video ya trae: se miran varios momentos, no solo uno."""
    v, d, J = cv2.VideoCapture(video), inf['dur'], []
    for t in sorted({round(x, 1) for x in [1., 2.5, 4., 6.] + [d * k / 9 for k in range(1, 9)] if x < d - .1}):
        v.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, im = v.read()
        for x, y, w, h in textos(im) if ok else []:
            q = [x, y, x + w, y + h]
            for z in J:                          # el mismo renglón en otro momento cuenta una sola vez
                c = max(0, min(q[2], z[2]) - max(q[0], z[0])) * max(0, min(q[3], z[3]) - max(q[1], z[1]))
                if c > .5 * min(w * h, (z[2] - z[0]) * (z[3] - z[1])):
                    z[:] = [min(z[0], q[0]), min(z[1], q[1]), max(z[2], q[2]), max(z[3], q[3])]
                    break
            else:
                J.append(q)
    return [[a, b, c - a, d - b] for a, b, c, d in J]


def analiza_imagen(img):
    H, W = img.shape[:2]
    return dict(w=W, h=H, rostros=rostros(img), principal=principal(img), textos=textos(img))


def sigue_presentador(video, info, avance=lambda p: None, fps=6):
    """Centro y ancho del rostro del presentador, suavizados. Devuelve lista [cx,cy,w] a `fps`."""
    w = 640
    h = int(round(info['h'] * w / info['w'] / 2)) * 2
    p = Proceso([ffmpeg(), '-v', 'error', '-i', video, '-vf', f'fps={fps},scale={w}:{h}',
                          '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], stdout=subprocess.PIPE)
    d = detector(w, h, .6)
    e, L, ult, total = info['w'] / w, [], None, max(1, info['dur'] * fps)
    while True:
        b = p.stdout.read(w * h * 3)
        if len(b) < w * h * 3:
            break
        r = d.detect(np.frombuffer(b, np.uint8).reshape(h, w, 3))[1]
        if r is None:
            L.append(None)
        else:
            f = max(r, key=lambda f: f[2] * f[3] - (abs(f[0] + f[2] / 2 - ult) * f[2] * .5 if ult else 0))
            ult = f[0] + f[2] / 2
            L.append(((f[0] + f[2] / 2) * e, (f[1] + f[3] / 2) * e, f[2] * e))
        if len(L) % 20 == 0:
            avance(min(1, len(L) / total))
    p.wait()
    ok = [i for i, v in enumerate(L) if v]
    if not ok:
        return [[info['w'] / 2, info['h'] * .43, info['w'] * .16]] * max(1, len(L))
    k = np.exp(-.5 * (np.arange(-12, 13) / (fps * .55)) ** 2)
    k /= k.sum()
    cols = []
    for j in range(3):
        v = np.interp(np.arange(len(L)), ok, [L[i][j] for i in ok])
        cols.append(np.convolve(np.pad(v, 12, mode='edge'), k, 'valid'))
    return np.round(np.stack(cols, 1), 1).tolist()


class Recortador:
    """Quita el fondo al presentador cuadro por cuadro, con memoria entre cuadros."""
    def __init__(self):
        self.s = sesion('rvm')
        self.reinicia()

    def reinicia(self):
        self.r = [np.zeros((1, 1, 1, 1), 'f4')] * 4
        self.t = None
        self.a = None

    def alfa(self, cuadro, t, paso=1 / 31):
        if self.t is not None and 0 <= t - self.t < paso and self.a is not None:
            return self.a
        if self.t is None or not 0 <= t - self.t < .3:
            self.reinicia()
        H, W = cuadro.shape[:2]
        im = cv2.resize(cuadro, (960, int(960 * H / W) // 2 * 2), interpolation=cv2.INTER_AREA)
        x = cv2.cvtColor(im, cv2.COLOR_BGR2RGB).astype('f4').transpose(2, 0, 1)[None] / 255
        for _ in range(3 if self.t is None else 1):
            o = self.s.run(None, {'src': x, 'r1i': self.r[0], 'r2i': self.r[1], 'r3i': self.r[2],
                                  'r4i': self.r[3], 'downsample_ratio': np.array([.4], 'f4')})
            self.r = o[2:]
        self.t = t
        a = np.clip((o[1][0, 0] - .08) / .86, 0, 1)      # limpia el halo de la pared
        self.a = cv2.resize(np.uint8(a * 255), (W, H), interpolation=cv2.INTER_LINEAR)
        return self.a


def tomas_de(video, info, avance=lambda p: None):
    """Divide un clip en tomas fijas: [[ini, fin, análisis]]. Corta donde cambia la escena o donde quien habla se mueve."""
    fps = min(30., info['fps'])
    w, h = 64, 36
    r = corre(['-v', 'error', '-i', video, '-vf', f'fps={fps},scale={w}:{h}', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'])
    G = np.frombuffer(r.stdout, np.uint8)
    G = G[:len(G) // (w * h) * w * h].reshape(-1, h, w).astype('i2')
    cortes = [0]
    if len(G) > 2:
        d = np.abs(np.diff(G, axis=0)).mean((1, 2))
        for i, v in enumerate(d):
            cerca = np.r_[d[max(0, i - 8):i], d[i + 1:i + 9]]
            if v > 14 and v > 3.2 * (np.median(cerca) + 1) and i + 1 - cortes[-1] > fps * .25:
                cortes.append(i + 1)
    lim = [c / fps for c in cortes] + [info['dur']]
    c = cv2.VideoCapture(video)

    def cuadro(t):
        c.set(cv2.CAP_PROP_POS_FRAMES, min(max(0, int(t * info['fps'] + .5)), info['n'] - 1))
        return c.read()[1]
    T, e = [], min(1., 720 / max(info['w'], info['h']))
    det = detector(int(info['w'] * e), int(info['h'] * e), .65)
    for a, b in zip(lim, lim[1:]):
        L, ult = [], None
        for t in np.arange(a + min(.12, (b - a) / 3), b - .04, .4):
            im = cuadro(t)
            if im is None:
                continue
            q = det.detect(cv2.resize(im, (int(info['w'] * e), int(info['h'] * e)), interpolation=cv2.INTER_AREA))[1]
            if q is None:
                L.append((t, None))
                continue
            f = max(q, key=lambda f: f[2] * f[3] * (1.5 if ult is not None and abs(f[0] - ult) < f[2] else 1))
            ult = f[0]
            L.append((t, (f[0] + f[2] / 2) / e))
        avance(b / max(info['dur'], .1))
        G2, tol = [], min(info['h'] * 9 / 16, info['w']) * .23
        for t, x in L:                                        # si se mueve, otra toma fija; nunca lo sigue
            g = G2[-1] if G2 else None
            if g is None or x is not None and g[1] and abs(x - np.median(g[1])) > tol and t - g[0] > 1.7:
                G2.append([t if G2 else a, [x] if x is not None else [], [t]])
            else:
                g[2].append(t)
                if x is not None:
                    g[1].append(x)
        for k, g in enumerate(G2 or [[a, [], [(a + b) / 2]]]):
            fin = G2[k + 1][0] if k + 1 < len(G2) else b
            m = np.median(g[1]) if g[1] else None
            t = min((q for q in L if q[0] in g[2] and q[1] is not None), key=lambda q: abs(q[1] - m))[0] if g[1] \
                else g[2][len(g[2]) // 2]
            im = cuadro(t)
            if im is not None:
                T.append([round(g[0], 3), round(fin, 3), analiza_imagen(im)])
    c.release()
    return T
