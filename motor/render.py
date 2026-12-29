"""Compone cada cuadro 9:16 y exporta el video."""
import functools, itertools, math, os, subprocess, threading
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont
from .util import (ruta, ffmpeg, corre, Proceso, lee_imagen, lee_audio, info_video, es_video, SR)
from .vision import Recortador
from . import linea, sonidos

W, H = 1080, 1920
ROJO, SUBY = (165, 0, 45), 1575
RECORTE = 1.0                   # tamaño de Nacho recortado
BUR = 300                       # radio del círculo de Nacho
CORTE_ARRIBA, CORTE_ABAJO = 640, 850   # alto del bloque superior en pantalla dividida
suave = lambda x: (lambda u: u * u * (3 - 2 * u))(min(1., max(0., x)))
sale = lambda x: 1 - (1 - min(1., max(0., x))) ** 3
rebote = lambda x: 1 + 2.7 * (min(1., x) - 1) ** 3 + 1.7 * (min(1., x) - 1) ** 2


# ---------------------------------------------------------------- encuadre
def cabeza(r):
    x, y, w, h = r
    return [x - .22 * w, y - .42 * h, x + 1.22 * w, y + 1.22 * h]


def une(c):
    return [min(b[0] for b in c), min(b[1] for b in c), max(b[2] for b in c), max(b[3] for b in c)]


def encuadre(info, w, h, e, alto=.42):
    """Encuadre base sin cortar rostros: (recorte [cx, cy, alto], alto mínimo, extremos del paneo o None, caja)."""
    IW, IH, asp = info['w'], info['h'], w / h
    mx = min(IH, IW / asp)
    R = info['rostros']
    main = sorted([r for r in R if r[2] >= .5 * R[0][2]], key=lambda r: r[0]) if R else []

    def fija(cx, cy, ch):
        ch = min(ch, mx)
        cw = ch * asp
        return [min(max(cx, cw / 2), IW - cw / 2), min(max(cy, ch / 2), IH - ch / 2), ch]

    def sobre(b, frac, piso=.5):
        bw, bh = b[2] - b[0], b[3] - b[1]
        ch = min(mx, max(bh / frac, bw * 1.1 / asp, mx * piso, h / 2.6))
        cy = (b[1] + b[3]) / 2 + (.5 - alto) * ch
        cy = min(cy, b[1] - .02 * ch + ch / 2)               # nunca corta la cabeza
        return fija((b[0] + b[2]) / 2, cy, ch), max(bh * 1.04, bw * 1.04 / asp)

    def cruza(a, u):
        """Extremos de un paneo que pasa por lo importante; entre más dura la escena, más foto recorre."""
        largo = max(.55, .45 * (e['t1'] - e['t0'] if 't1' in e else 1.5) * (e.get('vel') or 1.))
        cw = a[2] * asp
        if IH - a[2] > a[2] * .2 and (IH - a[2]) / a[2] > (IW - cw) / cw:      # foto alta: de arriba hacia abajo
            d = min((IH - a[2]) / 2, a[2] * largo)
            c = min(max(a[1], a[2] / 2 + d), IH - a[2] / 2 - d)
            return fija(a[0], c - d, a[2]), fija(a[0], c + d, a[2])
        if IW - cw < cw * .12:                               # foto angosta: se acerca para tener a dónde moverse
            a = [a[0], a[1], a[2] / 1.22]
            cw = a[2] * asp
        d = min((IW - cw) / 2, cw * largo)
        c = min(max(a[0], cw / 2 + d), IW - cw / 2 - d)
        return fija(c - d, a[1], a[2]), fija(c + d, a[1], a[2])
    if e.get('foco'):
        z = max(1., e.get('zoom') or 1)
        a = fija(e['foco'][0] * IW, e['foco'][1] * IH, mx / z)
        fx, fy, k = e['foco'][0] * IW, e['foco'][1] * IH, a[2] * .12
        u = [fx - k, fy - k, fx + k, fy + k]
        if e.get('foco2'):
            return a, 0, (a, fija(e['foco2'][0] * IW, e['foco2'][1] * IH, mx / max(1., e.get('zoom2') or z))), u
        return a, 0, cruza(a, u) if e['mov'] == 'paneo' else None, u
    frac = .62 if h < 1000 else .46
    if main:
        cajas = [cabeza(r) for r in main]
        u = une(cajas)
        if len(main) > 1 and (e['mov'] == 'paneo' or (u[2] - u[0]) > mx * asp):
            if h > 1000 and (e['mov'] == 'paneo' or (e['mov'] == 'auto' and not e['marca']
                                                     and e['tipo'] == 'completa')):
                p, q = sobre(cajas[0], frac)[0], sobre(cajas[-1], frac)[0]
                return p, 0, (p, q), u
            u = cabeza(R[0])                             # no caben: manda el más grande
    else:
        x, y, bw, bh = info['principal']
        u = [x, y, x + bw, y + bh]
    a, minimo = sobre(u, frac if main else .8, .5 if main else .88)
    z = max(1., e.get('zoom') or 1)
    if z > 1:
        a = fija(a[0], a[1], a[2] / z)
    return a, minimo, cruza(a, u) if e['mov'] == 'paneo' else None, u


# ---------------------------------------------------------------- movimiento
RITMO = .055                    # acercamiento por segundo a velocidad normal (medido en la edición de referencia)
margen = lambda g: math.cos(math.radians(g)) + H / W * math.sin(math.radians(g))   # zoom para girar sin esquinas


def curva(m, t, dur, vel, tope):
    """Movimiento de cámara en el segundo t: (zoom, dx, dy, giro). dx y dy, en partes del cuadro."""
    A = min(tope, RITMO * vel * dur)
    u = min(1.15, max(0, t / dur))
    if m == 'acercar':
        return (1 + A) ** u, 0, 0, 0
    if m == 'alejar':
        return (1 + A) ** (1 - u), 0, 0, 0
    if m == 'golpe':                                         # golpe de zoom y luego sigue despacio
        B = min(.17, tope)
        k = sale((t - .18) * vel / .2)
        return 1 + B * k + min(max(0, tope - B), .02 * vel * max(0, t - .4)), 0, 0, 0
    if m == 'pulso':
        p = (t * vel / .85) % 1
        k = suave(p / .14) if p < .14 else 1 - suave((p - .14) / .86)
        return 1 + min(.06, tope) * k, 0, 0, 0
    if m == 'inclinar':
        g = min(3.2, 1.3 * vel * dur) / 2
        return margen(g) * (1 + A * .3 * u), 0, 0, g * (2 * u - 1)
    if m == 'temblor':
        q, n = t * vel * 6.3, math.sin
        return 1.05, .007 * (n(q * 1.7) + .6 * n(q * 2.9 + 1)), .005 * (n(q * 2.1 + 2) + .6 * n(q * 3.3)), \
            .35 * n(q * 1.3 + .5)
    return 1., 0, 0, 0


def a_salida(caja, c, w, h, oy=0):
    k = h / c[2]
    x0, y0 = c[0] - c[2] * w / h / 2, c[1] - c[2] / 2
    return [(caja[0] - x0) * k, (caja[1] - y0) * k + oy, (caja[2] - x0) * k, (caja[3] - y0) * k + oy]


def _cruce(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


# ---------------------------------------------------------------- texto
def _fuente(n, t):
    return ImageFont.truetype(ruta('fuentes', n), int(round(t)))


def fuente_titulo():
    for n in sorted(os.listdir(ruta('fuentes'))):
        if n.lower().startswith('titulo') and n.lower().endswith(('.otf', '.ttf')) and n != 'titulo.ttf':
            return n
    return 'titulo.ttf'


@functools.lru_cache(8)
def pinta_titulo(txt):
    """Título con el mismo armado que Titulares_Tiktok.psd: cara amarilla con bisel y
    copias rojas que se encogen hacia el centro. RGBA 1080x490."""
    L = [l.strip().upper() for l in txt.replace('|', '/').split('/') if l.strip()]
    if len(L) == 1 and len(L[0]) > 14:                     # largo y sin «/»: se acomoda solo en 2 o 3 renglones
        w, n = L[0].split(), 2 if len(L[0]) <= 30 else 3
        op = [[' '.join(w[a:b]) for a, b in zip((0,) + c, c + (len(w),))] for c in itertools.combinations(range(1, len(w)), n - 1)]
        L = min(op, key=lambda o: max(map(len, o))) if op else L
    if not L:
        return np.zeros((490, W, 4), np.uint8)
    f = _fuente(fuente_titulo(), 400)
    m = [f.getbbox(l, anchor='ls') for l in L]
    alto = -f.getbbox('H', anchor='ls')[1]                 # altura de mayúsculas
    paso = alto * 1.31
    an, al = max(b[2] - b[0] for b in m), int(paso * (len(L) - 1) + alto * 1.55)
    A = Image.new('L', (int(an + 200), al + 200))
    d = ImageDraw.Draw(A)
    for i, l in enumerate(L):
        d.text((A.width / 2 - (m[i][0] + m[i][2]) / 2, 100 + alto * 1.3 + i * paso), l, font=f, fill=255, anchor='ls')
    a = np.asarray(A)
    # comba ligera del PSD: los extremos bajan un poco y se abren hacia arriba
    h, w = a.shape
    X, Y = np.meshgrid(np.arange(w, dtype='f4'), np.arange(h, dtype='f4'))
    u, v = (X - w / 2) / (w / 2), (Y - h / 2) / (h / 2)
    a = cv2.remap(a, w / 2 + (X - w / 2) * (1 + .016 * v), Y - .05 * alto * u * u, cv2.INTER_LINEAR)
    ys, xs = np.where(a > 30)
    a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    k = min(712 / a.shape[1], 388 / a.shape[0], 150 / alto)
    a = cv2.resize(a, None, fx=k * 2, fy=k * 2 * 1.07, interpolation=cv2.INTER_AREA)   # se dibuja al doble
    CW, CH = W * 2, 980
    M = np.zeros((CH, CW), np.uint8)
    y0, x0 = (CH - a.shape[0]) // 2, (CW - a.shape[1]) // 2
    M[y0:y0 + a.shape[0], x0:x0 + a.shape[1]] = a

    def luz(sig):
        g = cv2.GaussianBlur(M, (0, 0), sig).astype('f4') / 255
        gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0) * sig, cv2.Sobel(g, cv2.CV_32F, 0, 1) * sig
        return np.clip((gx * .13 + gy * .99) * .75, -1, 1)
    s = luz(3.)[..., None]                                 # paredes: claras arriba, oscuras abajo
    med, cla, osc = [np.array(c, 'f4') for c in ((184, 6, 40), (232, 42, 80), (140, 0, 20))]
    lado = np.uint8(np.clip(med + np.maximum(s, 0) * (cla - med) * 1.5 + np.maximum(-s, 0) * (osc - med) * 1.5, 0, 255))
    col, alfa = np.zeros((CH, CW, 3), np.uint8), np.zeros((CH, CW), np.uint8)
    n = 90
    for i in range(n, 0, -1):
        e = 1 - .205 * i / n
        T = np.array([[e, 0, CW / 2 * (1 - e)], [0, e, CH / 2 * (1 - e)]])
        mi = cv2.warpAffine(M, T, (CW, CH), flags=cv2.INTER_LINEAR)
        ci = cv2.warpAffine(lado, T, (CW, CH), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        mezcla(col, cv2.convertScaleAbs(ci, alpha=1 - .24 * i / n), mi)
        alfa = cv2.max(alfa, mi)
    s = luz(2.)[..., None]
    cara = np.array((241, 188, 2), 'f4') + np.maximum(s, 0) * np.array((14, 60, 150)) * 1.5 - np.maximum(-s, 0) * 34
    mezcla(col, np.uint8(np.clip(cara, 0, 255)), M)
    alfa = cv2.max(alfa, M)
    som = cv2.convertScaleAbs(cv2.GaussianBlur(alfa, (0, 0), 11), alpha=.28)   # sombra suave
    tot = cv2.max(alfa, som)
    col = cv2.multiply(col, cv2.merge([alfa] * 3), scale=1 / 255)
    p = cv2.resize(np.dstack([col, tot]), (W, 490), interpolation=cv2.INTER_AREA).astype('f4')
    p[..., :3] = np.clip(p[..., :3] * 255 / np.maximum(p[..., 3:], 1), 0, 255)
    return np.uint8(p)


def parte_sub(ws, br=None):
    """En qué palabras empieza un renglón nuevo. br: los que eligió el usuario; None, automático y parejo."""
    n = len(ws)
    if br is not None:
        return sorted({k for k in br if 0 < k < n})
    f = _fuente('subtitulos.ttf', 92)
    esp = f.getlength(' ') * 1.4
    L = [f.getlength(w.upper()) for w in ws]
    ancho = lambda a, b: sum(L[a:b]) + esp * (b - a - 1)
    if ancho(0, n) <= 850 or n < 2:
        return []
    k = min(range(1, n), key=lambda k: max(ancho(0, k), ancho(k, n)))
    if max(ancho(0, k), ancho(k, n)) <= 1350 or n < 3:        # dos renglones; tres solo si ya no se leería
        return [k]
    tres = ((i, j) for i in range(1, n - 1) for j in range(i + 1, n))
    return list(min(tres, key=lambda q: max(ancho(0, q[0]), ancho(q[0], q[1]), ancho(q[1], n))))


def pinta_sub(ws, act, S, br=None):
    """Subtítulo con la palabra activa en recuadro rojo. Devuelve RGBA."""
    cor = [0] + parte_sub(ws, br) + [len(ws)]
    f = _fuente('subtitulos.ttf', 92 * S)
    medida = lambda f: [[(i, ws[i].upper(), f.getlength(ws[i].upper())) for i in range(a, b)] for a, b in zip(cor, cor[1:])]
    lin, esp = medida(f), f.getlength(' ') * 1.4
    mas = max(sum(x[2] for x in l) + esp * (len(l) - 1) for l in lin)
    if mas > 990 * S:                                         # renglón muy largo: letra más chica, nunca se corta
        f = _fuente('subtitulos.ttf', max(8, 92 * S * 990 * S / mas))
        lin, esp = medida(f), f.getlength(' ') * 1.4
    paso = 108 * S
    im = Image.new('RGBA', (int(W * S), int(paso * len(lin) + 50 * S)))
    d = ImageDraw.Draw(im)
    pos = []
    for j, li in enumerate(lin):
        tot = sum(x[2] for x in li) + esp * (len(li) - 1)
        x, y = (W * S - tot) / 2, 25 * S + paso * (j + .5)
        for i, t, l in li:
            pos.append((i, t, x, y, l))
            x += l + esp
    for i, t, x, y, l in pos:
        if i == act:
            d.rounded_rectangle((x - 21 * S, y - 57 * S, x + l + 21 * S, y + 53 * S), 13 * S, fill=ROJO + (255,))
    for i, t, x, y, l in pos:
        d.text((x, y), t, font=f, fill='white', anchor='lm', stroke_width=max(1, round(7 * S)), stroke_fill='black')
    return np.asarray(im).copy()


@functools.lru_cache(12)
def signo(c, tam):
    """Signo grande amarillo con contorno rojo y blanco."""
    f = _fuente(fuente_titulo(), max(12, tam))
    b = f.getbbox(c, anchor='ls')
    m = int(tam * .14)
    im = Image.new('RGBA', (b[2] - b[0] + 2 * m, b[3] - b[1] + 2 * m))
    d = ImageDraw.Draw(im)
    p = (m - b[0], m - b[1])
    d.text(p, c, font=f, fill='white', anchor='ls', stroke_width=max(2, int(tam * .085)), stroke_fill='white')
    d.text(p, c, font=f, fill=(255, 200, 0), anchor='ls', stroke_width=max(1, int(tam * .05)), stroke_fill=(190, 8, 40))
    return np.asarray(im).copy()


def encima(dst, rgba, x, y, op=1.):
    """Pega RGBA (arreglo RGB+A) sobre BGR, recortando a los bordes."""
    h, w = rgba.shape[:2]
    x, y = int(round(x)), int(round(y))
    x0, y0, x1, y1 = max(0, x), max(0, y), min(dst.shape[1], x + w), min(dst.shape[0], y + h)
    if x1 <= x0 or y1 <= y0:
        return
    s = rgba[y0 - y:y1 - y, x0 - x:x1 - x]
    a = s[..., 3] if op >= 1 else cv2.convertScaleAbs(s[..., 3], alpha=op)
    mezcla(dst[y0:y1, x0:x1], cv2.cvtColor(s, cv2.COLOR_RGBA2BGR), a)


def mezcla(d, s, a):
    a3 = cv2.merge([a, a, a])
    cv2.add(cv2.multiply(s, a3, scale=1 / 255), cv2.multiply(d, cv2.bitwise_not(a3), scale=1 / 255), dst=d)


# ---------------------------------------------------------------- medios
@functools.lru_cache(6)
def audio_de(p):
    return lee_audio(p)


class Foto:
    def __init__(self, p, h, maximo=2800):
        im = lee_imagen(p, maximo)
        self.n = [im]
        while max(self.n[-1].shape[:2]) > 900:
            self.n.append(cv2.resize(self.n[-1], None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA))
        self.h, self.f = h, im.shape[0] / h      # h: alto con el que se analizó la foto

    def foto(self, t):
        return self.n[min(1, len(self.n) - 1)]

    def tiempo(self, t, repite=True):
        return t

    def pinta(self, c, w, h, t):
        i = 0
        while i + 1 < len(self.n) and c[2] * self.f / 2 ** (i + 1) >= h * .98:
            i += 1
        k = self.n[i].shape[0] / self.h
        return recorta(self.n[i], [v * k for v in c[:3]] + list(c[3:]), w, h)


class Clip:
    def __init__(self, p):
        self.i, self.v = info_video(p), Lector(p)
        self.d = max(.1, self.i['dur'] - 1.5 / self.i['fps'])

    def tiempo(self, t, repite=True):
        """Segundo del clip que toca: de fondo se repite; cuando habla alguien, se queda en el último cuadro."""
        return t % self.d if repite else min(max(0, t), self.d)

    def foto(self, t):
        return self.v.en(t)

    def pinta(self, c, w, h, t):
        return recorta(self.v.en(t), c, w, h)


class Lector:
    """Lee cuadros por tiempo; avanza en orden y solo salta cuando hace falta."""
    def __init__(self, p):
        self.c = cv2.VideoCapture(p)
        self.fps = self.c.get(cv2.CAP_PROP_FPS) or 30
        self.n = int(self.c.get(cv2.CAP_PROP_FRAME_COUNT))
        self.i, self.f = -1, None

    def en(self, t):
        k = min(max(0, int(t * self.fps + .5)), max(0, self.n - 1))
        if k == self.i and self.f is not None:
            return self.f
        if k < self.i or k - self.i > 150:
            self.c.set(cv2.CAP_PROP_POS_FRAMES, k)
            self.i = k - 1
        while self.i < k - 1:
            self.c.grab()
            self.i += 1
        ok, f = self.c.read()
        self.i = k
        if ok:
            self.f = f
        return self.f


def recorta(im, c, w, h, borde=cv2.BORDER_REFLECT_101, modo=cv2.INTER_LINEAR):
    """Lleva el recorte c = [cx, cy, alto, giro en grados] a una imagen w x h."""
    k = c[2] / h
    if len(c) > 3 and abs(c[3]) > .001:
        q, n = k * math.cos(math.radians(c[3])), k * math.sin(math.radians(c[3]))
        x, y = (w - 1) / 2, (h - 1) / 2
        M = np.array([[q, n, c[0] - .5 - q * x - n * y], [-n, q, c[1] - .5 + n * x - q * y]])
        return cv2.warpAffine(im, M, (w, h), flags=modo | cv2.WARP_INVERSE_MAP, borderMode=borde)
    M = np.array([[k, 0, c[0] - w * k / 2 + k / 2 - .5], [0, k, c[1] - c[2] / 2 + k / 2 - .5]])
    return cv2.warpAffine(im, M, (w, h), flags=modo | cv2.WARP_INVERSE_MAP, borderMode=borde)


# ---------------------------------------------------------------- motor
class Motor:
    def __init__(self, P, carpeta, S=1.):
        self.P, self.dir, self.S = P, carpeta, S
        self.w, self.h = int(W * S), int(H * S)
        self.base = Lector(os.path.join(carpeta, P['video']))
        self.medios, self.subs, self.rec = {}, {}, None
        self.cara = np.array(P['cara'])
        self.VW, self.VH = P['info']['w'], P['info']['h']
        self.actualiza(P)

    def actualiza(self, P):
        self.P, self.L = P, linea.arma(P)
        self.plan = {}
        self.fijo = {e['id']: self.tomas(e) for e in self.L['escenas']}
        self.tit = None
        if self.L['titulo']:
            if P.get('titulo_png'):
                im = Image.open(os.path.join(self.dir, P['titulo_png'])).convert('RGBA')
                b = im.getchannel('A').getbbox()
                im = im.crop(b) if b else im
                k = min(840 / im.width, 430 / im.height)
                im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                q = Image.new('RGBA', (W, 490))
                q.paste(im, ((W - im.width) // 2, 40))
                self.tit = np.asarray(q)
            else:
                self.tit = pinta_titulo(P['titulo'])
            if self.S != 1:
                self.tit = cv2.resize(self.tit, None, fx=self.S, fy=self.S, interpolation=cv2.INTER_AREA)

    def medio(self, m):
        if m not in self.medios:
            p = os.path.join(self.dir, self.P['medios'][m]['archivo'])
            self.medios[m] = Clip(p) if es_video(p) else Foto(p, self.P['medios'][m]['info']['h'],
                                                               2800 if self.S > .3 else 900)
        return self.medios[m]

    # ---- presentador
    def tomas(self, e):
        """Toma fija por escena. Si Nacho se sale, se reacomoda con un corte, nunca siguiéndolo."""
        G, tol = [], self.VW * .055
        for t0, d, s, m in self.L['piezas']:
            a, b = max(t0, e['t0']), min(t0 + d, e['t1'])
            if m is not None or b - a < .02:
                continue
            a, b = s + a - t0, s + b - t0
            q = [self.cara[min(int(x * 6 + .5), len(self.cara) - 1)] for x in np.arange(a, b, 1 / 6)]
            if G and abs(np.median(q, 0)[0] - np.median(G[-1][2], 0)[0]) < tol * .5:
                G[-1][1] = b                          # mismo lugar: la toma no cambia
                G[-1][3].append((a, b))
                G[-1][2] += q
                continue
            g = [a, b, [], [(a, b)]]
            for k, c in enumerate(q):                 # dentro de una pieza larga
                x = a + k / 6
                if len(g[2]) > 8 and len(q) - k > 6 and all(
                        abs(z[0] - np.median(g[2], 0)[0]) > tol for z in q[k:k + 4]):
                    g[1], g[3] = x, [(a if g[0] == a else g[0], x)]
                    G.append(g)
                    g = [x, b, [], [(x, b)]]
                g[2].append(c)
            G.append(g)
        return [(r, np.median(g[2], 0)) for g in G for r in g[3]]

    def rostro(self, ts, e):
        T = self.fijo.get(e['id'])
        if not T:
            return self.cara[min(int(ts * 6), len(self.cara) - 1)]
        return min(T, key=lambda g: max(g[0][0] - ts, ts - g[0][1], 0))[1]

    def nacho(self, f, ts, e, w, h, alto, sube=.43, baja=0., t=None):
        """Recorte del presentador centrado en su rostro. alto: parte del alto del base que se ve."""
        return recorta(f, self.ventana(ts, e, w, h, alto, sube, baja, t), w, h)

    def ventana(self, ts, e, w, h, alto, sube=.43, baja=0., t=None):
        """Con t, aplica el movimiento de cámara de Nacho (nunca lo sigue: solo zoom y desplazamiento)."""
        cx, cy, cw = self.rostro(ts, e)
        ch = min(self.VH * alto, self.VW * h / w)
        z = dx = dy = g = 0
        if t is not None:
            z, dx, dy, g = self.mueve_nacho(e, t, alto)
            ch = min(ch / z, self.VH, self.VW * h / w)
            sube += max(0, z - 1) * .3 if e['t0'] < self.L['titulo'] - .01 else 0    # el pelo no sube al título
        an = ch * w / h
        x = min(max(cx + dx * an, an / 2), self.VW - an / 2)
        y = min(max(cy + (.5 - sube) * ch + dy * ch, ch / 2), self.VH - ch / 2) - baja * ch
        return [x, y, ch, g]

    def vel(self, e):
        return e.get('vel') or self.P.get('velocidad') or 1.

    def mueve_nacho(self, e, t, alto):
        m, dur, v = e.get('movn') or 'auto', max(.4, e['t1'] - e['t0']), self.vel(e)
        t = max(0, t - e['t0'])
        cerca = e['tipo'] == 'nacho' and e['pl'] == 'cerca' or not e['img'] and e['pl'] == 'cerca'
        tope = .04 if cerca else .24
        if m == 'auto':
            m = ('alejar' if cerca else 'acercar') if e['tipo'] == 'nacho' or not e['img'] else \
                ('acercar', 'alejar')[e['id'] % 2]
            if m == 'alejar' and cerca:                       # del plano cerrado hacia el medio
                return (1 + min(.24, RITMO * v * dur)) ** -min(1.15, t / dur), 0, 0, 0
        if m in ('izquierda', 'derecha', 'subir', 'bajar'):
            k = min(.05 if cerca else .13, .045 * v * dur) * (min(1.1, t / dur) - .5)
            k = k if m in ('izquierda', 'subir') else -k
            return 1.03 if cerca else 1.1, k if m in ('izquierda', 'derecha') else 0, k * .6 if m in ('subir', 'bajar') else 0, 0
        return curva(m, t, dur, v, tope)

    def analisis(self, e, t=None):
        """(número de toma, análisis) del medio en el tiempo t. Las fotos tienen una sola toma."""
        m = self.P['medios'][e['img']]
        T = m.get('tomas')
        if not T:
            return 0, m['info']
        x = self.medio(e['img']).tiempo((t if t is not None else e['t0']) - e['t0'], e['tipo'] != 'inserto')
        k = max(0, sum(a <= x + .012 for a, b, q in T) - 1)
        return k, T[k][2]

    def planea(self, e, t=None):
        toma, inf = self.analisis(e, t) if e['img'] else (0, None)
        k = (e['id'], e['tipo'], toma)
        if k in self.plan:
            return self.plan[k]
        r = {}
        if e['img']:
            y0, h = {'arriba': (0, CORTE_ARRIBA), 'abajo': (CORTE_ABAJO, H - CORTE_ABAJO)}.get(e['tipo'], (0, H))
            alto = {'arriba': .5, 'abajo': .47, 'recorte': .30, 'circulo': .56}.get(e['tipo'], .42)
            base, minimo, pan, caja = encuadre(inf, W, h, e, alto)
            if pan and e['mov'] == 'auto' and not e.get('foco2') and e['t1'] - e['t0'] < 1.3:      # muy corta: un paneo sería un latigazo
                base, pan = [(p + q) / 2 for p, q in zip(*(x[:3] for x in pan))], None
            r.update(base=base, minimo=minimo, pan=pan, mano=bool(e.get('foco') and e.get('foco2')), caja=caja, y0=y0, h=h, alto=alto, IW=inf['w'], IH=inf['h'],
                     inf=inf, entero=bool(e.get('entero')), video=bool(self.P['medios'][e['img']].get('video')))
            if r['entero']:                                   # se ve completo, con el mismo cuadro borroso detrás
                r.update(base=[inf['w'] / 2, inf['h'] / 2, max(inf['h'], inf['w'] * h / W)], minimo=0, pan=None)
            a, b = [self.camara(e, r, e['t0'] + k * (e['t1'] - e['t0'])) for k in (0, 1)]
            obj = [cabeza(q) for q in inf['rostros'][:4]]
            x, y, bw, bh = inf['principal']
            pr = [x, y, x + bw, y + bh]
            en = [a_salida(o, c, W, h, y0) for o in obj for c in (a, b)]
            ep = [a_salida(pr, c, W, h, y0) for c in (a, b)]
            if e['tipo'] == 'circulo':
                r['pos'], r['R'] = self.lugar_circulo(e, inf, a, b)
            if e['tipo'] == 'recorte':
                lados = {'izq': [0, 1060, 800, H], 'der': [280, 1060, W, H]}
                if e['pos'] in lados:
                    r['lado'] = e['pos']
                else:
                    r['lado'] = min(lados, key=lambda l: 10 * sum(_cruce(lados[l], q) for q in en)
                                    + (0 if en else sum(_cruce(lados[l], q) for q in ep)) + (l == 'der'))
            r['obj'] = une([cabeza(q) for q in inf['rostros'][:1]]) if inf['rostros'] else pr
        self.plan[k] = r
        return r

    def lugar_circulo(self, e, inf, a, b):
        """Dónde poner a Nacho para no tapar caras, letreros ni el objeto principal."""
        fijo = {'der': (1, 60), 'izq': (0, 60), 'der-medio': (1, 520), 'izq-medio': (0, 520),
                'der-abajo': (1, 870), 'izq-abajo': (0, 870)}
        sale = lambda q, c: a_salida([q[0], q[1], q[0] + q[2], q[1] + q[3]], c, W, H)
        Z = [(sale(q, c), 10) for q in inf['rostros'][:6] for c in (a, b)]
        Z += [(sale(q, c), 3) for q in inf.get('textos', []) for c in (a, b)]
        Z += [(sale(inf['principal'], c), .5 if inf['rostros'] else 3) for c in (a, b)]
        mejor = None
        for R0 in (BUR, 262, 225):
            R = R0 + 14
            op = [fijo[e['pos']]] if e['pos'] in fijo else [(l, y) for y in range(60, 1000, 90) for l in (1, 0)]
            for l, y0 in op:
                x, y = (W - R - 26 if l else R + 26), y0 + R
                k = R * .9                                    # caja equivalente al círculo
                c = sum(p * _cruce([x - k, y - k, x + k, y + k], z) / max(1, min((z[2] - z[0]) * (z[3] - z[1]), 4 * k * k))
                        for z, p in Z) + (BUR - R0) * .004 + y0 * .0004 + (1 - l) * .02
                if mejor is None or c < mejor[0]:
                    mejor = (c, (x, y), R0)
        return mejor[1:]

    # ---- subtítulos: lugar que no tape lo importante
    def zonas(self, e, t, ts):
        """[(caja en la salida, peso)] de lo que no se debe tapar en el tiempo t."""
        Z, tipo = [], e['tipo'] if e['img'] else 'nacho'
        cx, cy, cw = self.cara[min(int(ts * 6 + .5), len(self.cara) - 1)]
        caja = [cx - .62 * cw, cy - .85 * cw, cx + .62 * cw, cy + .84 * cw]   # de la frente a la barbilla

        def presenta(v, w, h, x0=0, y0=0, p=10):
            k = h / v[2]
            ax, ay = v[0] - v[2] * w / h / 2, v[1] - v[2] / 2
            Z.append(([(caja[0] - ax) * k + x0, (caja[1] - ay) * k + y0, (caja[2] - ax) * k + x0,
                       (caja[3] - ay) * k + y0], p))
        if tipo == 'nacho':
            presenta(self.ventana(ts, e, W, H, 1. if e['pl'] == 'medio' else .8, t=t), W, H)
            return Z
        pl = self.planea(e, t)
        inf = pl['inf']
        c = self.camara(e, pl, t)

        def s(q):                                             # solo la parte que se ve dentro de su bloque
            z = a_salida([q[0], q[1], q[0] + q[2], q[1] + q[3]], c, W, pl['h'], pl['y0'])
            return [z[0], max(z[1], pl['y0']), z[2], min(z[3], pl['y0'] + pl['h'])]
        for q in inf['rostros'][:8]:
            x, y, w, h = q
            p = 10 if w > .4 * inf['rostros'][0][2] else 3
            Z.append((s([x - .05 * w, y + .2 * h, 1.1 * w, .88 * h]), p))       # ojos a barbilla: intocable
            Z.append((s([x - .05 * w, y - .1 * h, 1.1 * w, .3 * h]), p * .3))   # frente: solo si no hay otro lugar
        Z += [(s(q), 4) for q in inf.get('textos', [])]
        if not inf['rostros']:
            Z.append((s(inf['principal']), .7))
        if tipo == 'arriba':
            presenta(self.ventana(ts, e, W, H - CORTE_ARRIBA, .97, .42, t=t), W, H - CORTE_ARRIBA, 0, CORTE_ARRIBA)
        elif tipo == 'abajo':
            presenta(self.ventana(ts, e, W, CORTE_ABAJO, .84, .47, t=t), W, CORTE_ABAJO)
        elif tipo == 'circulo':
            (x, y), R = pl['pos'], pl['R'] + 12
            Z.append(([x - R, y - R, x + R, y + R * .96], 2))
            presenta(self.ventana(ts, e, 2 * R, 2 * R, .84, .44), 2 * R, 2 * R, x - R, y - R)
        elif tipo == 'recorte':
            fx = self.rostro(ts, e)[0]
            dx = 370 if pl['lado'] == 'izq' else W - 370
            Z.append(([(caja[0] - fx) * RECORTE + dx, H - (self.VH - caja[1]) * RECORTE,
                       (caja[2] - fx) * RECORTE + dx, H - (self.VH - caja[3]) * RECORTE], 10))
        # lo que cubre a la imagen por debajo de su bloque no cuenta
        return [(z, p) for z, p in Z if z[2] > max(0, z[0]) and z[0] < W and z[3] > max(0, z[1]) and z[1] < H]

    def lugar_sub(self, e):
        """Altura (centro) del subtítulo para toda la escena, así no brinca mientras se lee."""
        if e.get('suby'):
            return e['suby']
        k = ('sub', e['id'])
        if k in self.plan:
            return self.plan[k]
        corta = lambda x: x['t1'] - x['t0'] < 1. and not x.get('suby')
        fila = [e]                                             # tomas rápidas seguidas comparten altura
        if corta(e):
            E = self.L['escenas']
            i = j = next((n for n, x in enumerate(E) if x['id'] == e['id']), 0)
            while i and corta(E[i - 1]):
                i -= 1
            while j + 1 < len(E) and corta(E[j + 1]):
                j += 1
            fila = E[i:j + 1] or [e]
        base = {'abajo': CORTE_ABAJO}.get(e['tipo'] if e['img'] else 'nacho', SUBY)
        muestras = []
        for e in fila:
            for g in self.L['grupos']:
                a, b = max(g['a'][0], e['t0']), min(g['fin'], e['t1'])
                if b - a < .05:
                    continue
                im = pinta_sub(g['w'], 0, .5, g.get('br'))
                xs = np.flatnonzero(im[..., 3].any(0))
                for t in np.linspace(a + .02, b - .02, max(2, int((b - a) / .35))):
                    muestras.append((im.shape[0] * 2 - 44, xs[0] * 2 - 14, xs[-1] * 2 + 14, self.zonas(e, t, self.fuente(t)[0])))
        mejor = (1e9, base)
        for y in sorted(set([base, SUBY] + list(range(300, 1711, 35))), key=lambda y: abs(y - base)):
            c = abs(y - base) * (.0016 if y > base else .001) * max(1, len(muestras))
            for h, x0, x1, Z in muestras:
                s = [x0, y - h / 2, x1, y + h / 2]
                c += sum(p * _cruce(s, z) / (h * (x1 - x0)) for z, p in Z)
            if c < mejor[0] - 1e-6:
                mejor = (c, y)
        for x in fila:
            self.plan[('sub', x['id'])] = mejor[1]
        return mejor[1]

    def camara(self, e, pl, t):
        """Recorte de la imagen en el tiempo t, según su movimiento y velocidad."""
        dur, v, a = max(.4, e['t1'] - e['t0']), self.vel(e), pl['base']
        t, asp = max(0, t - e['t0']), W / pl['h']
        if pl.get('entero'):
            return list(a[:3]) + [0.]
        if pl['pan']:                                          # se detiene en cada extremo
            if pl['mano']:                                     # recorrido a mano: ocupa toda la escena
                u = min(1., t / (dur * .96 / max(1., v)))
                k = .4 * u + .6 * suave(u)
            else:
                p, q = pl['pan'][:2]
                tramo = max(abs(q[0] - p[0]) / (p[2] * asp), abs(q[1] - p[1]) / p[2])
                d = min(dur * .9, max(.35, 1.5 / v, 1.3 * tramo / v))
                k = suave((t - (dur - d) / 2) / d)
            return [p + (q - p) * k for p, q in zip(*pl['pan'])] + [0.]

        def dentro(x, y, ch, g=0.):
            cw = ch * asp
            return [min(max(x, cw / 2), pl['IW'] - cw / 2), min(max(y, ch / 2), pl['IH'] - ch / 2), ch, g]
        m = e['mov']
        if m == 'auto':
            m = 'fija' if pl.get('video') else ('acercar', 'alejar')[e.get('id', 0) % 2]    # el video ya trae movimiento
        if m in ('izquierda', 'derecha', 'subir', 'bajar'):    # hacia dónde se desliza la foto
            ch = a[2] / min(1.14, max(1.02, a[2] / max(1., pl['minimo'])) if pl['minimo'] else 1.14)
            eje = 0 if m in ('izquierda', 'derecha') else 1
            lado, total, u = (ch * asp, pl['IW'], pl['caja']) if eje == 0 else (ch, pl['IH'], pl['caja'])
            lo, hi = lado / 2, total - lado / 2
            if not pl['inf']['rostros'] and not e.get('foco'):   # mapas, banderas, lugares: libre de orilla a orilla
                pass
            elif u[eje + 2] - u[eje] < lado * .94:               # lo importante no se sale
                lo, hi = max(lo, u[eje + 2] - lado * .49), min(hi, u[eje] + lado * .49)
            else:                                              # casi llena el cuadro: apenas se mueve
                q = a[eje] if eje == 0 else a[1] - (.5 - pl['alto']) * (a[2] - ch)
                lo, hi = max(lo, q - lado * .03), min(hi, q + lado * .03)
            if hi < lo:
                lo = hi = (lo + hi) / 2
            c = min(max(a[eje], lo), hi)
            viaje = max(0, min(hi - lo, .24 * v * dur * lado))
            p = min(max(c - viaje / 2, lo), max(lo, hi - viaje))
            k = min(1.05, t / dur)
            k = k if m in ('izquierda', 'subir') else 1 - k
            x, y = a[0], a[1]
            if eje == 0:
                return dentro(p + viaje * k, y - (.5 - pl['alto']) * (ch - a[2]), ch)
            return dentro(x, p + viaje * k, ch)
        tope = max(.05, a[2] / max(1., pl['minimo'] * .96) - 1) if pl['minimo'] else .45
        z, dx, dy, g = curva(m, t, dur, v, min(.45, tope))
        ch = a[2] / z
        y0 = a[1] - a[2] / 2
        return dentro(a[0] + dx * ch * asp, y0 + (a[2] - ch) * pl['alto'] + ch / 2 + dy * ch, ch, g)

    def fuente(self, t):
        """Tiempo del base que corresponde a t (en un inserto, el base queda en espera)."""
        L = self.L
        pz, dt = linea.fuente_en(L, t)
        if pz[2] is not None:
            return pz[2] + dt, pz
        return next((q[2] + q[1] for q in reversed(L['piezas']) if q[2] is not None and q[0] <= t),
                    next((q[2] for q in L['piezas'] if q[2] is not None), 0)), pz

    def escena(self, e, t, f, ts):
        w, h, S = self.w, self.h, self.S
        u = (t - e['t0']) / max(.1, e['t1'] - e['t0'])
        tipo = e['tipo'] if e['img'] else 'nacho'
        if tipo == 'nacho':
            al = 1. if e['pl'] == 'medio' else .8
            if e['t0'] < self.L['titulo'] - .01:
                k = 1 - suave((t - self.L['titulo'] + .05) / .3)
                return self.nacho(f, ts, e, w, h, 1., .43, .115 * k, t)
            return self.nacho(f, ts, e, w, h, al, t=t)
        pl, m = self.planea(e, t), self.medio(e['img'])
        c = self.camara(e, pl, t)
        hh = int(round(pl['h'] * S))
        tm = m.tiempo(t - e['t0'], tipo != 'inserto')
        im = self.entero(m.foto(tm), pl, w, hh) if pl['entero'] else m.pinta(c, w, hh, tm)
        if tipo == 'arriba':
            out = np.vstack([im, self.nacho(f, ts, e, w, h - hh, .97, .42, t=t)])
        elif tipo == 'abajo':
            out = np.vstack([self.nacho(f, ts, e, w, h - hh, .84, .47, t=t), im])
        else:
            out = im
        if e['marca']:
            self.marca(out, e, a_salida(pl['obj'], c, W, pl['h'], pl['y0']), t - e['t0'], pl)
        if tipo == 'circulo':
            k = rebote(min(1, (t - e['t0']) / .3))
            R = max(4, int(pl['R'] * S * k))
            q = self.nacho(f, ts, e, 2 * R, 2 * R, .84, .44)
            b = max(2, int(11 * S))
            M = np.zeros((2 * R + 2 * b + 4,) * 2, np.uint8)
            cc = (M.shape[0] / 2 - .5) * 16
            cv2.circle(M, (int(cc),) * 2, (R + b) * 16, 255, -1, cv2.LINE_AA, 4)
            col = np.full(M.shape + (3,), 255, np.uint8)
            N = np.zeros_like(M)
            cv2.circle(N, (int(cc),) * 2, R * 16, 255, -1, cv2.LINE_AA, 4)
            q = cv2.copyMakeBorder(q, b + 2, b + 2, b + 2, b + 2, cv2.BORDER_REPLICATE)
            mezcla(col, q, N)
            rgba = cv2.merge([col[..., 2], col[..., 1], col[..., 0], M])
            x, y = pl['pos'][0] * S - M.shape[0] / 2, pl['pos'][1] * S - M.shape[0] / 2
            encima(out, rgba, x, y)
        elif tipo == 'recorte':
            if self.rec is None:
                self.rec = Recortador()
            A = self.rec.alfa(f, ts)
            cx, cy, _ = self.rostro(ts, e)
            esc = RECORTE * S * (.94 + .06 * sale((t - e['t0']) / .35))
            k = 1 / esc
            dx = (370 if pl['lado'] == 'izq' else W - 370) * S
            dy = (1 - sale((t - e['t0']) / .35)) * 260 * S
            M = np.array([[k, 0, cx - dx * k], [0, k, self.VH - (h + dy) * k]])
            y0 = int(h * .4)
            M[1, 2] += y0 * k
            fl = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
            mezcla(out[y0:], cv2.warpAffine(f, M, (w, h - y0), flags=fl, borderMode=cv2.BORDER_REPLICATE),
                   cv2.warpAffine(A, M, (w, h - y0), flags=fl))
        return out

    def entero(self, q, pl, w, h):
        """El cuadro completo al centro y, detrás, el mismo cuadro agrandado y borroso."""
        H0, W0 = q.shape[:2]
        k = min(w / W0, h / H0)
        a, b = max(2, int(round(W0 * k))), max(2, int(round(H0 * k)))
        ch = min(H0, W0 * h / w)
        f = recorta(q, [W0 / 2, H0 / 2, ch], max(8, w // 12), max(8, h // 12), modo=cv2.INTER_AREA)
        f = cv2.resize(cv2.GaussianBlur(f, (0, 0), 3), (w, h), interpolation=cv2.INTER_CUBIC)
        o = cv2.convertScaleAbs(f, alpha=.55)
        x, y = (w - a) // 2, (h - b) // 2
        o[y:y + b, x:x + a] = cv2.resize(q, (a, b), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
        return o

    def marca(self, out, e, b, dt, pl):
        S = self.S
        cx, cy = (b[0] + b[2]) / 2 * S, (b[1] + b[3]) / 2 * S
        p = lambda x, y: (int(x * 16), int(y * 16))
        if e['marca'] == 'circulo':
            v = suave((dt - .25) / .45)
            if v <= 0:
                return
            rx = min((b[2] - b[0]) * .62, W * .45) * S
            ry = min((b[3] - b[1]) * .6, pl['h'] * .45) * S
            cx = min(max(cx, rx * 1.06), self.w - rx * 1.06)
            cy = min(max(cy, pl['y0'] * S + ry * 1.06), (pl['y0'] + pl['h']) * S - ry * 1.06)
            pts = [p(cx + rx * (1 + .05 * a / 6.3) * math.cos(a - 1.9), cy + ry * (1 + .04 * a / 6.3) * math.sin(a - 1.9))
                   for a in np.linspace(0, 6.6 * v, max(2, int(70 * v)))]
            cv2.polylines(out, [np.array(pts)], False, (38, 34, 226), max(2, int(17 * S)), cv2.LINE_AA, 4)
        elif e['marca'] == 'tache':
            yc, hh = (pl['y0'] + pl['h'] * .42) * S, min(pl['h'] * .34, 430) * S
            rw = min(430 * S, hh)
            g = max(3, int(92 * S * min(1, pl['h'] / 1200)))
            for i, (sx, d) in enumerate(((-1, .2), (1, .36))):
                v = sale((dt - d) / .16)
                if v > 0:
                    a = (self.w / 2 + sx * rw, yc - hh)
                    q = (a[0] - 2 * sx * rw * v, a[1] + 2 * hh * v)
                    cv2.line(out, p(*a), p(*q), (18, 56, 240), g, cv2.LINE_AA, 4)

        else:
            self.marca2(out, e, b, dt, pl)

    def marca2(self, out, e, b, dt, pl):
        S, m, w = self.S, e['marca'], self.w
        t0, t1 = int(pl['y0'] * S), int((pl['y0'] + pl['h']) * S)
        out = out[t0:t1]                                      # solo dentro del bloque de la imagen
        h = out.shape[0]
        x0, y0, x1, y1 = max(0, b[0] * S), max(0, b[1] * S - t0), min(w, b[2] * S), min(h, b[3] * S - t0)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rojo, P = (38, 34, 226), lambda L: np.int32(np.round(np.array(L) * 16))
        if m == 'recuadro':
            g = max(2, int(16 * S))
            x0, y0 = max(g * 1.5, x0 - 20 * S), max(g * 1.5, y0 - 20 * S)
            x1, y1 = min(w - g * 1.5, x1 + 20 * S), min(h - g * 1.5, y1 + 20 * S)
            L = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
            q = suave((dt - .2) / .5) * 4
            pts = [L[i] for i in range(int(q) + 1)]
            if q < 4:
                i = int(q)
                pts.append(tuple(L[i][k] + (L[i + 1][k] - L[i][k]) * (q - i) for k in (0, 1)))
            if q > 0:
                cv2.polylines(out, [P(pts)], False, rojo, g, cv2.LINE_AA, 4)
        elif m == 'flecha':
            k = rebote(min(1, (dt - .15) / .3)) if dt > .15 else 0
            if k <= 0:
                return
            lado = 1 if cx < w / 2 else -1                    # viene del lado con más espacio
            bx = min(max(cx + lado * (x1 - x0) * .5, w * .12), w * .88)
            by = min(cy + (y1 - y0) * .18, h * .86)
            ang = math.radians(28)
            va = 14 * S * math.sin(dt * 7)
            u = np.array([-lado * math.cos(ang), -math.sin(ang)])
            n = np.array([-u[1], u[0]])
            tam = min(1, h / (1100 * S)) * S * k
            p = np.array([bx, by]) - u * (22 * S + va)
            f = lambda a, l: p - u * a * tam + n * l * tam
            L = [f(0, 0), f(165, 125), f(150, 52), f(400, 38), f(400, -38), f(150, -52), f(165, -125)]
            cv2.polylines(out, [P(L)], True, (255, 255, 255), max(2, int(26 * S * k)), cv2.LINE_AA, 4)
            cv2.fillPoly(out, [P(L)], rojo, cv2.LINE_AA, 4)
        elif m == 'foco':
            v = suave((dt - .1) / .4)
            if v <= 0:
                return
            M = np.zeros((h // 4 + 1, w // 4 + 1), np.uint8)
            rx, ry = (x1 - x0) * .62, (y1 - y0) * .6
            cv2.ellipse(M, tuple(int(q * 4) for q in (cx, cy)), tuple(int(q * 4) for q in (rx, ry)), 0, 0, 360, 255, -1,
                        cv2.LINE_AA, 4)
            M = cv2.resize(cv2.GaussianBlur(M, (0, 0), max(1, 9 * S)), (w, h), interpolation=cv2.INTER_LINEAR)
            M = cv2.LUT(M, np.uint8(255 * (1 - v * .72 * (1 - np.arange(256) / 255.))))
            out[:] = cv2.multiply(out, cv2.merge([M] * 3), scale=1 / 255)
        elif m == 'impacto':
            v = suave((dt - .1) / .2)
            if v <= 0:
                return
            az = np.random.default_rng(int(dt * 12))
            R = math.hypot(w, h) * .75
            L = []
            for i in range(46):
                a = (i + az.uniform(-.35, .35)) * 2 * math.pi / 46
                r0 = az.uniform(1.12, 1.5) + (1 - v) * 1.2
                p = np.array([cx + math.cos(a) * (x1 - x0) * .62 * r0, cy + math.sin(a) * (y1 - y0) * .62 * r0])
                g, q = az.uniform(.006, .02), np.array([math.cos(a), math.sin(a)])
                c = np.array([cx, cy])
                L.append(P([p, c + R * np.array([math.cos(a - g), math.sin(a - g)]),
                            c + R * np.array([math.cos(a + g), math.sin(a + g)])]))
            for q in L:
                cv2.fillPoly(out, [q], (255, 255, 255), cv2.LINE_AA, 4)
        elif m == 'palomita':
            k, yc = min(pl['h'] * .26, 330) * S, h * (.64 if h > 1400 * S else .5)
            L = np.array([(-1, .05), (-.3, .75), (1, -.75)]) * k + (w / 2, yc)
            q = suave((dt - .2) / .32) * 3
            if q <= 0:
                return
            pts = [L[0], L[0] + (L[1] - L[0]) * min(1, q)] + ([L[1] + (L[2] - L[1]) * (q - 1) / 2] if q > 1 else [])
            g = max(3, int(92 * S * min(1, pl['h'] / 1200)))
            cv2.polylines(out, [P(pts)], False, (255, 255, 255), g + max(2, int(26 * S)), cv2.LINE_AA, 4)
            cv2.polylines(out, [P(pts)], False, (72, 176, 38), g, cv2.LINE_AA, 4)
        elif m in ('pregunta', 'alerta'):
            if dt < .12:
                return
            k = max(.05, rebote(min(1, (dt - .12) / .32)))
            im = signo('?' if m == 'pregunta' else '!', int(min(520, pl['h'] * .55) * S))
            ang = 7 * math.sin(dt * 4) + (-8 if m == 'pregunta' else 6)
            M = cv2.getRotationMatrix2D((im.shape[1] / 2, im.shape[0] / 2), ang, k)
            im = cv2.warpAffine(im, M, (im.shape[1], im.shape[0]), flags=cv2.INTER_LINEAR)
            izq = cx > w / 2
            if e['tipo'] == 'circulo':
                izq = pl['pos'][0] > W / 2
            encima(out, im, w * .06 if izq else w * .94 - im.shape[1], h * .05)

    # ---- transiciones: A sale, B entra, v de 0 a 1
    def transicion(self, tipo, A, B, v):
        w, h = self.w, self.h
        if tipo in ('barrido', 'empuje'):
            s = sale(v)
            vel = 3 * (1 - v) ** 2
            if tipo == 'barrido':
                x = int(w * s)
                o = np.hstack([A[:, x:], B[:, :x]])
                k = int(w * .05 * vel) | 1
                return cv2.blur(o, (k, 1)) if k > 3 else o
            y = int(h * s)
            o = np.vstack([B[h - y:], A[:h - y]])
            k = int(h * .035 * vel) | 1
            return cv2.blur(o, (1, k)) if k > 3 else o
        if tipo == 'giro':
            ang = math.radians(62 * (1 - sale(v)))
            px, py = w * .5, h * 1.35
            c, s = math.cos(ang), math.sin(ang)
            M = np.array([[c, s, px - c * px - s * py], [-s, c, py + s * px - c * py]])
            fl = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
            m = cv2.warpAffine(np.full((h, w), 255, np.uint8), M, (w, h), flags=fl)
            o = A.copy()
            mezcla(o, cv2.warpAffine(B, M, (w, h), flags=fl, borderMode=cv2.BORDER_REPLICATE), m)
            return o
        if tipo == 'partido':
            y = int(h * (1 - sale(v)))
            o, m = A.copy(), w // 2
            o[y:, :m] = B[:h - y, :m]
            o[:h - y, m:] = B[y:, m:]
            return o
        if tipo == 'zoom':
            z = 1 + .55 * (1 - sale(v))
            b = recorta(B, [w / 2, h / 2, h / z], w, h)
            return cv2.addWeighted(A, 1 - suave(v * 1.8), b, suave(v * 1.8), 0)
        if tipo == 'regreso':
            x = int(w * sale(v))
            o = np.hstack([B[:, w - x:], A[:, :w - x]])
            k = int(w * .15 * (1 - v) ** 2) | 1
            return cv2.blur(o, (k, 1)) if k > 3 else o
        if tipo == 'subida':
            y = int(h * sale(v))
            o = np.vstack([A[y:], B[:y]])
            k = int(h * .1 * (1 - v) ** 2) | 1
            return cv2.blur(o, (1, k)) if k > 3 else o
        if tipo == 'fundido':
            return cv2.addWeighted(A, 1 - suave(v), B, suave(v), 0)
        if tipo == 'destello':
            k = min(1., v / .28) if v < .28 else 1 - suave((v - .28) / .72)
            return cv2.addWeighted(A if v < .28 else B, 1 - k, np.full_like(A, 255), k, 0)
        if tipo == 'iris':
            R = math.hypot(w, h) / 2 * suave(v) * 1.02
            m, o = np.zeros((h, w), np.uint8), A.copy()
            c = (w * 8, h * 8)
            cv2.circle(o, c, int((R + 22 * self.S) * 16), (255, 255, 255), -1, cv2.LINE_AA, 4)
            cv2.circle(m, c, int(R * 16), 255, -1, cv2.LINE_AA, 4)
            mezcla(o, B, m)
            return o
        if tipo == 'cortina':                                 # banda roja en diagonal que descubre lo nuevo
            inc, x = w * .5, -w * .75 + suave(v) * w * 2.35
            P = lambda a, b: [np.int32([(a + inc, 0), (b + inc, 0), (b - inc, h), (a - inc, h)])]
            o, m = A.copy(), np.zeros((h, w), np.uint8)
            cv2.fillPoly(m, P(-4 * w, x), 255, cv2.LINE_AA)
            mezcla(o, B, m)
            g = w * .22
            cv2.fillPoly(o, P(x - g, x), (45, 0, 165), cv2.LINE_AA)
            cv2.fillPoly(o, P(x - g * .22, x), (10, 200, 255), cv2.LINE_AA)
            return o
        if tipo == 'persianas':
            o, n = A.copy(), 9
            for i in range(n):
                a, b = h * i // n, h * (i + 1) // n
                k = int((b - a) * suave(v * 1.5 - .5 * i / n))
                if k:
                    o[a:a + k] = B[a:a + k]
            return o
        if tipo == 'espiral':
            q = sale(v)
            a = recorta(A, [w / 2, h / 2, h / (1 + 1.4 * v), -110 * v], w, h)
            b = recorta(B, [w / 2, h / 2, h / (1 + 1.1 * (1 - q)), 75 * (1 - q)], w, h)
            k = suave((v - .12) / .4)
            return cv2.addWeighted(a, 1 - k, b, k, 0)
        if tipo == 'glitch':
            az = np.random.default_rng(int(v * 7))
            o = (B if v > .45 or int(v * 14) % 2 else A).copy()
            f = 1 - v * .7
            for _ in range(9):
                y, g = int(az.integers(0, h)), int(h * az.uniform(.015, .09))
                o[y:y + g] = np.roll(o[y:y + g], int(w * az.uniform(-.2, .2) * f), 1)
            d = int(w * .022 * f)
            if d:
                o[..., 2], o[..., 0] = np.roll(o[..., 2], d, 1), np.roll(o[..., 0], -d, 1)
            return o
        return B

    def cuadro(self, t):
        L, S = self.L, self.S
        t = min(max(0, t), L['total'] - .001)
        ts = self.fuente(t)[0]
        E = L['escenas']
        i = max(0, sum(e['t0'] <= t + 1e-6 for e in E) - 1)
        e = E[i]
        necesita = e['tipo'] not in ('completa', 'inserto') or not e['img']
        dur = min({'iris': .45, 'cortina': .5, 'espiral': .45, 'persianas': .42, 'subida': .34}.get(e['tr'], .34),
                  (e['t1'] - e['t0']) * .5)
        tr = i > 0 and e['tr'] != 'corte' and t - e['t0'] < dur
        a = E[i - 1] if tr else None
        if tr:
            necesita = necesita or a['tipo'] not in ('completa', 'inserto') or not a['img']
        f = self.base.en(ts) if necesita else None
        o = self.escena(e, t, f, ts)
        if tr:
            v = (t - e['t0'] + .5 / 60) / dur
            o = self.transicion(e['tr'], self.escena(a, t, f, ts), o, v)
        if L['titulo'] and t < L['titulo'] and self.tit is not None:
            encima(o, self.tit, 0, 0)
        elif self.P.get('subtitulos', True):
            self.sub(o, t, e)
        return o

    def sub(self, o, t, e):
        G = self.L['grupos']
        for gi, g in enumerate(G):
            if g['a'][0] - .03 <= t < g['fin']:
                act = max(0, sum(a - .03 <= t for a in g['a']) - 1)
                if len(self.subs) > 200:
                    self.subs.clear()
                k = (tuple(g['w']), act, tuple(g['br']) if g.get('br') is not None else None)
                if k not in self.subs:
                    self.subs[k] = pinta_sub(g['w'], act, self.S, g.get('br'))
                im = self.subs[k]
                y = self.lugar_sub(e)
                encima(o, im, 0, y * self.S - im.shape[0] / 2)
                return

    # ---- audio
    def audio(self):
        L = self.L
        n = int(L['total'] * SR) + SR // 10
        base = audio_de(os.path.join(self.dir, self.P['video']))
        voz = np.zeros((n, 2), 'f4')

        def pon(y, t, g=1., fd=.006):
            y = y.copy()
            q = min(int(fd * SR), len(y) // 2)
            if q:
                r = np.linspace(0, 1, q, dtype='f4')[:, None]
                y[:q] *= r
                y[-q:] *= r[::-1]
            i = int(round(t * SR))
            y = y[:max(0, n - i)]
            voz[i:i + len(y)] += y * g
        nivel = lambda y: float(np.sqrt(np.mean(np.square(y)))) if len(y) else 0
        for t0, d, s, m in L['piezas']:
            if m is None:
                pon(base[int(s * SR):int((s + d) * SR)], t0)
        nv = nivel(voz[np.abs(voz).max(1) > .01]) or .05
        for t0, d, s, m in L['piezas']:
            if m is not None:
                y = audio_de(os.path.join(self.dir, self.P['medios'][m]['archivo']))[:int(d * SR)]
                if len(y):
                    pon(y, t0, min(6, nv / max(nivel(y[np.abs(y).max(1) > .01]), 1e-3)), .02)
        for e in L['escenas']:                                 # video de fondo con su sonido bajito
            if e.get('uso') == 'ambiente' and e['tipo'] not in ('nacho', 'inserto') and e['img'] \
                    and self.P['medios'][e['img']].get('video'):
                y = audio_de(os.path.join(self.dir, self.P['medios'][e['img']]['archivo']))
                k = int((e['t1'] - e['t0']) * SR)
                if len(y) > SR // 10:
                    y = np.tile(y, (k // len(y) + 1, 1))[:k]
                    pon(y, e['t0'], min(4, nv * .22 / max(nivel(y), 1e-3)), .15)
        pico = float(np.percentile(np.abs(voz), 99.9)) or .3
        vol = self.P.get('vol_sonidos', .5)
        if vol > 0:
            for e in L['escenas']:
                y = sonidos.carga(e['son']) if e['son'] else None
                if y is not None:
                    atr = .06 if e['son'] in ('barrido', 'giro') else -.2 if e['marca'] else 0
                    pon(y, max(0, e['t0'] - atr), pico * vol / max(float(np.abs(y).max()), .05), .001)
        return voz

    def exporta(self, salida, fps=60, avance=lambda p, m=None: None, t0=0., t1=None, para=lambda: False):
        t1 = self.L['total'] if t1 is None else min(t1, self.L['total'])
        tmp = salida + '.wav'
        from scipy.io import wavfile
        y = self.audio()[int(t0 * SR):int(t1 * SR)]
        wavfile.write(tmp, SR, y)
        r = corre(['-i', tmp, '-af', 'ebur128', '-f', 'null', '-']).stderr.decode('utf8', 'ignore')
        try:
            lufs = float(r.rsplit('I:', 1)[1].split('LUFS')[0])
        except Exception:
            lufs = -20
        g = min(16, max(-12, -15 - lufs)) if lufs > -60 else 0
        n = max(1, int(round((t1 - t0) * fps)))
        p = Proceso([ffmpeg(), '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s',
                              f'{self.w}x{self.h}', '-r', str(fps), '-i', '-', '-i', tmp,
                              '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
                              '-af', f'volume={g:.1f}dB,alimiter=limit=0.84:level=0'] + codec(self.S) +
                             ['-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
                              '-c:a', 'aac', '-b:a', '120k', '-ar', '48000', '-t', f'{n / fps:.4f}',
                              '-movflags', '+faststart', salida], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for i in range(n):
                p.stdin.write(self.cuadro(t0 + i / fps).tobytes())
                if i % 15 == 0:
                    avance(i / n)
                    if para():
                        p.kill()
                        raise InterruptedError('Cancelado')
            p.stdin.close()
        except BrokenPipeError:
            pass
        err = p.stderr.read().decode('utf8', 'ignore')
        if p.wait():
            raise RuntimeError('ffmpeg: ' + err[-400:])
        os.remove(tmp)


_nv = None


def codec(S):
    global _nv
    if _nv is None:
        _nv = corre(['-v', 'error', '-f', 'lavfi', '-i', 'color=s=1080x1920:d=0.2', '-c:v', 'h264_nvenc',
                     '-f', 'null', '-']).returncode == 0
    if _nv:
        return ['-c:v', 'h264_nvenc', '-preset', 'p5', '-rc', 'vbr', '-cq', '20' if S == 1 else '27', '-b:v', '0']
    return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18' if S == 1 else '26']
