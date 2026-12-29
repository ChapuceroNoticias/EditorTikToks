"""Transcripción, sincronía del guion con la voz y corte de silencios."""
import difflib, functools, glob, json, os, re, site, sys
import numpy as np
from .util import corre, normaliza, lee_audio, ruta, SR


def ajustes():
    try:
        with open(ruta('ajustes.json'), encoding='utf8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _dlls_nvidia():
    if os.name != 'nt':
        return
    for d in ajustes().get('dlls', []):          # librerías de otro programa tuyo (las halla revisar.bat)
        if os.path.isdir(d):
            os.add_dll_directory(d)
            os.environ['PATH'] = d + os.pathsep + os.environ['PATH']
    for s in site.getsitepackages() + [site.getusersitepackages()]:
        for d in glob.glob(os.path.join(s, 'nvidia', '*', 'bin')):
            os.add_dll_directory(d)
            os.environ['PATH'] = d + os.pathsep + os.environ['PATH']


def transcribe(video, avance=lambda p, m=None: None, ini=0., dur=None, quien='a Nacho'):
    """[(palabra, ini, fin)] con Whisper local: primero GPU, si no se puede, CPU.

    No se le da el guion como pista: con el texto delante, Whisper puede saltarse el principio.
    Al terminar se revisa que no quede voz sin transcribir y lo que falte se vuelve a escuchar aparte.
    """
    _dlls_nvidia()
    from faster_whisper import WhisperModel
    # el audio se lee con FFmpeg: así no depende de la versión de PyAV
    tramo = (['-ss', f'{ini:.3f}'] if ini else []) + (['-t', f'{dur:.3f}'] if dur else [])
    r = corre(['-v', 'error'] + tramo + ['-i', video, '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'])
    audio = np.frombuffer(r.stdout, 'f4').copy()
    if len(audio) < 4000 or np.abs(audio).max() < 1e-4:
        raise RuntimeError('el video no tiene audio que se pueda leer')
    total, voces = len(audio) / 16000, tramos_voz(np.repeat(audio, 3)[:, None], .3)
    error = None
    propio = ajustes().get('whisper')
    op = [('cuda', 'large-v3-turbo', 'float16'), ('cpu', 'small', 'int8')]
    if propio and os.path.isfile(os.path.join(propio, 'model.bin')):
        op.insert(0, ('cuda', propio, 'float16'))
    for disp, modelo, tipo in op:
        try:
            avance(0, f'Cargando Whisper {os.path.basename(modelo)} ({disp}); si no lo tienes, se descarga')
            m = WhisperModel(modelo, device=disp, compute_type=tipo)   # usa la caché compartida
            idioma = 'es' if quien == 'a Nacho' else None

            def oye(a, b, av=lambda p: None):
                segs, info = m.transcribe(audio[int(a * 16000):int(b * 16000)], language=idioma, word_timestamps=True,
                                          beam_size=5, condition_on_previous_text=False)
                L = []
                for s in segs:
                    L += [(w.word.strip(), a + float(w.start), a + float(w.end)) for w in s.words]
                    av(min(1, s.end / max(info.duration, 1)))
                return [q for q in (_ajusta(w, voces) for w in L if normaliza(w[0])) if q]
            L = oye(0, total, lambda p: avance(p * .85, 'Escuchando ' + quien))
            for a, b in huecos(voces, L):                      # voz que se quedó sin texto
                avance(.9, 'Repasando partes que no se entendieron')
                N = oye(max(0, a - .15), min(total, b + .15))
                L = sorted([w for w in L if not a <= (w[1] + w[2]) / 2 <= b] +
                           [w for w in N if a - .1 <= (w[1] + w[2]) / 2 <= b + .1], key=lambda w: w[1])
            return [(w, ini + a, ini + b) for w, a, b in L]
        except Exception as ex:
            error = ex
            print('Whisper', disp, 'falló:', ex, file=sys.stderr)
    raise RuntimeError(f'Whisper no pudo correr: {error}')


def _ajusta(w, voces):
    """Whisper a veces estira una palabra sobre la pausa vecina: se queda con la parte que sí suena. None: no hay voz ahí."""
    p, a, b = w
    c = [(min(b, y) - max(a, x), max(a, x), min(b, y)) for x, y in voces if y > a - .2 and x < b + .2]
    if not c:
        return None
    q, x, y = max(c)
    v = [v for v in voces if v[1] > a - .2 and v[0] < b + .2]
    if len(c) > 1 and v[0][1] - v[0][0] < .35 and c[-1][0] > .06:      # antes de la palabra solo hubo un ruidito
        q, x, y = c[-1]
    return (p, a, b) if len(c) == 1 or q < .06 else (p, x, y)


def huecos(voces, L, minimo=.9):
    """Tramos con voz clara donde no hay palabras (o hay tan pocas que algo se perdió)."""
    H = []
    for x, y in voces:
        t = x
        for w, a, b in [w for w in L if w[2] > x and w[1] < y] + [('', y, y)]:
            if a - t > minimo:
                H.append([t, a])
            t = max(t, min(b, a + .2 + .09 * len(w)))          # una palabra «estirada» no tapa un hueco
    J = []
    for a, b in H:
        if J and a - J[-1][1] < 1.5:
            J[-1][1] = b
        else:
            J.append([a, b])
    return J


def tramos_voz(audio, minimo=.28, umbral=25):
    """Tramos con voz [(a,b)] en segundos."""
    m = audio.mean(1)
    n = SR // 100
    k = len(m) // n
    db = 20 * np.log10(np.sqrt((m[:k * n].reshape(k, n) ** 2).mean(1)) + 1e-6)
    v = np.convolve(np.pad(db, 2, mode='edge'), np.ones(5) / 5, 'valid') > np.percentile(db, 95) - umbral
    cambios = np.flatnonzero(np.diff(np.r_[0, v.astype(int), 0]))
    T = [[a / 100, b / 100] for a, b in zip(cambios[::2], cambios[1::2])]
    J = []
    for a, b in T:
        if J and a - J[-1][1] < minimo:
            J[-1][1] = b
        else:
            J.append([a, b])
    return [t for t in J if t[1] - t[0] > .12]


def corte_bucle(T):
    """Mitad del silencio que separa el final (grabado al inicio) del título."""
    for (a, b), (c, d) in zip(T, T[1:]):
        if c - b >= .55:
            return (b + c) / 2
    return None


def segmentos(T, dur, cortes, bucle=None, aire=.06, cola=.09):
    """Tramos del video base que se conservan, en orden de salida."""
    S = [[max(0, a - aire), min(dur, b + cola)] for a, b in T]
    if bucle:                                  # la mitad de ese silencio se conserva en cada lado
        antes = [s for s in S if s[0] < bucle]
        desp = [s for s in S if s[0] >= bucle]
        if antes and desp:
            antes[-1][1], desp[0][0] = bucle, bucle
            S = desp + antes
    for x, y in cortes:
        N = []
        for a, b in S:
            if y <= a or x >= b:
                N.append([a, b])
            else:
                N += [s for s in ([a, x], [y, b]) if s[1] - s[0] > .2]       # sin retazos: se verían como un brinco
        S = N
    J = []
    for a, b in S:
        if J and 0 <= a - J[-1][1] < .02:
            J[-1][1] = b
        else:
            J.append([a, b])
    return [[round(a, 3), round(b, 3)] for a, b in J]


MULETILLAS = {'eh', 'ehh', 'em', 'mm', 'mmm', 'ah', 'este'}


_NUM = 'cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince'.split()


def _clave(p):
    n = normaliza(p)
    return _NUM[int(n)] if n.isdigit() and int(n) < len(_NUM) else 'cien' if n == '100' else n


@functools.lru_cache(60000)
def _parecido(a, b):
    """De 0 a 1: aguanta nombres mal oídos (Hershel/Herschel) y formas distintas (bloque/bloqueo)."""
    if a == b:
        return 1.
    if min(len(a), len(b)) < 4 or a[0] != b[0] and a[-1] != b[-1]:
        return 0.
    r = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    return r if r >= .7 else 0.


def alinea(A, B):
    """Empareja guion y lo dicho como un todo. Devuelve pasos ('equal'|'replace'|'delete'|'insert', a0, a1, b0, b1)."""
    n, m = len(A), len(B)
    ABRE, SIGUE = -1.1, -.06
    M = np.full((n + 1, m + 1), -1e9)
    X, Y = M.copy(), M.copy()                                  # X: palabra del guion no dicha; Y: dicha de más
    M[0, 0] = 0
    X[1:, 0] = ABRE + SIGUE * np.arange(n)
    Y[0, 1:] = ABRE + SIGUE * np.arange(m)
    pm, px, py = (np.zeros((n + 1, m + 1), np.int8) for _ in range(3))
    px[2:, 0], py[0, 2:] = 1, 2
    S = np.array([[(q * (1. if len(a) < 4 else 2.) if q else -1.3) for q in (_parecido(a, b) for b in B)] for a in A])
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            c = (M[i - 1, j - 1], X[i - 1, j - 1], Y[i - 1, j - 1])
            k = max(range(3), key=c.__getitem__)
            M[i, j], pm[i, j] = c[k] + S[i - 1, j - 1], k
            c = (M[i - 1, j] + ABRE, X[i - 1, j] + SIGUE, Y[i - 1, j] + ABRE)
            k = max(range(3), key=c.__getitem__)
            X[i, j], px[i, j] = c[k], k
            c = (M[i, j - 1] + ABRE, X[i, j - 1] + ABRE, Y[i, j - 1] + SIGUE)
            k = max(range(3), key=c.__getitem__)
            Y[i, j], py[i, j] = c[k], k
    i, j, P = n, m, []
    k = max(range(3), key=(M[n, m], X[n, m], Y[n, m]).__getitem__)
    while i or j:
        if k == 0:
            k = pm[i, j]
            i, j = i - 1, j - 1
            if S[i, j] > 0:
                P.append((i, j))
        elif k == 1:
            k = px[i, j]
            i -= 1
        else:
            k = py[i, j]
            j -= 1
    O, a0, b0 = [], 0, 0
    for a, b in P[::-1] + [(n, m)]:
        if a > a0 or b > b0:
            O.append(('replace' if a > a0 and b > b0 else 'delete' if a > a0 else 'insert', a0, a, b0, b))
        if a < n and b < m:
            if O and O[-1][0] == 'equal' and O[-1][2] == a and O[-1][4] == b:
                O[-1] = ('equal', O[-1][1], a + 1, O[-1][3], b + 1)
            else:
                O.append(('equal', a, a + 1, b, b + 1))
        a0, b0 = a + 1, b + 1
    return O


def _repite(B, b0, b1, desde=0):
    """¿Lo dicho entre b0 y b1 es una toma repetida de lo que sigue o de lo anterior?

    Pide un pedazo seguido que se repita, con al menos una palabra de peso: compartir «que», «de», «la» no basta.
    """
    n = b1 - b0
    if n == 1:
        return len(B[b0]) > 2 and B[b0] in B[max(desde, b0 - 1):b0] + B[b1:b1 + 1]
    for otra in (B[b1:b1 + n + 3], B[max(desde, b0 - n - 3):b0]):
        m = difflib.SequenceMatcher(None, B[b0:b1], otra, autojunk=False)
        q = m.find_longest_match(0, n, 0, len(otra))
        if q.size >= max(2, .45 * n) and any(len(w) > 3 for w in B[b0 + q.a:b0 + q.a + q.size]):
            return True
    return False


def _acomoda(O, B, oidas):
    """Una toma repetida puede empezar unas palabras antes: se corre el corte a donde hay pausa, no a media frase."""
    pausa = lambda k: oidas[k][1] - oidas[k - 1][2] if 0 < k < len(oidas) else 9.
    R = []
    for op in O:
        _, a0, a1, b0, b1 = op
        if op[0] == 'insert' and b1 - b0 > 2 and R and R[-1][0] == 'equal':
            _, x0, x1, y0, y1 = R[-1]
            k, mejor = 0, (pausa(b0) + pausa(b1), 0)
            while k < x1 - x0 and _parecido(B[b0 - k - 1], B[b1 - k - 1]):
                k += 1
                mejor = max(mejor, (pausa(b0 - k) + pausa(b1 - k) - .15, k))
            k = mejor[1]
            if k:
                R[-1] = ('equal', x0, x1 - k, y0, y1 - k)
                R += [('insert', a0 - k, a0 - k, b0 - k, b1 - k), ('equal', a0 - k, a0, b1 - k, b1)]
                continue
        R.append(op)
    return [o for o in R if o[2] > o[1] or o[4] > o[3]]


def sincroniza(palabras, oidas, bucle=None, quita=True):
    """Pone tiempo a cada palabra del guion.

    cortes: tomas repetidas (con quita=False se conservan y llevan su propio subtítulo). extras: lo que se dijo y no está en el guion (se conserva).
    fin: donde termina lo útil; lo que se oiga después de una pausa sobra.
    mudas: palabras del guion que no se dijeron (sin subtítulo). acierto: parte del guion que se reconoció.
    """
    if bucle:
        oidas = [o for o in oidas if o[1] >= bucle] + [o for o in oidas if o[1] < bucle]
    A, B = [_clave(p) for p in palabras], [_clave(o[0]) for o in oidas]
    T, cortes, extras, fin, hay = [None] * len(A), [], [], None, 0

    listo = 0                                   # hasta aquí ya se cortó: no cuenta como «la otra toma»

    def sobra(pos, b0, b1):
        nonlocal fin, listo
        if pos >= len(A) and b0 and oidas[b0][1] - oidas[b0 - 1][2] >= .6:
            fin = oidas[b0 - 1][2]
            return
        # una pausa larga separa tomas: se revisa cada parte por su cuenta
        c = [b0] + [k for k in range(b0 + 1, b1) if oidas[k][1] - oidas[k - 1][2] > 1.2] + [b1]
        for x, y in zip(c, c[1:]):
            if y < len(oidas) and _repite(B, x, y, listo) and 0 < oidas[y][1] - oidas[x][1] < 25:
                cortes.append([oidas[x][1], oidas[y][1]])
                listo = y
                if not quita:
                    extras.append((pos, list(oidas[x:y])))
            else:
                q = [o for o in oidas[x:y] if normaliza(o[0]) not in MULETILLAS]
                if q:
                    extras.append((pos, q))
    pegado = {}                                 # «mini portaaviones» dicho, «miniportaaviones» en el guion
    for op, a0, a1, b0, b1 in _acomoda(alinea(A, B), B, oidas):
        if op == 'equal':
            hay += a1 - a0
            for i in range(a1 - a0):
                T[a0 + i] = [oidas[b0 + i][1], oidas[b0 + i][2]]
        elif op == 'replace':
            na, nb = a1 - a0, b1 - b0
            if nb - na >= 3:
                sobra(a0, b0, b1 - na)
                b0 = b1 - na
            if na - (b1 - b0) >= 4 and na > 2 * (b1 - b0):     # el guion trae mucho más de lo que dijo
                continue
            if oidas[b1 - 1][2] > oidas[b0][1]:
                _reparte(T, palabras, a0, a1, oidas[b0][1], oidas[b1 - 1][2])
        elif op == 'insert':
            if b1 - b0 == 1 and b1 < len(B) and a0 < len(A) and _parecido(B[b0] + B[b1], A[a0]) > .9:
                pegado[a0] = oidas[b0][1]
            else:
                sobra(a0, b0, b1)
    for k, x in pegado.items():
        T[k] = [x, T[k][1]]
    for k in range(len(A) - 1):                 # al revés: «Díaz Canel» en el guion, «Díaz-Canel» en lo oído
        for u, v in ((k, k + 1), (k + 1, k)):
            if T[u] is None and T[v] and any(abs(o[1] - T[v][0]) < .001 and w == A[k] + A[k + 1] for o, w in zip(oidas, B)):
                _reparte(T, palabras, k, k + 2, *T[v])
    if fin is None and oidas:
        fin = oidas[-1][2]
    i, mudas = 0, []
    while i < len(T):                           # palabras del guion que no se oyeron
        if T[i] is None:
            j = i
            while j < len(T) and T[j] is None:
                j += 1
            ini = T[i - 1][1] if i else T[j][0] if j < len(T) else 0.
            f = T[j][0] if j < len(T) else ini
            if f - ini >= .13 * (j - i) and f - ini < 1.2 * (j - i):
                _reparte(T, palabras, i, j, ini, f)
            else:                               # no caben: no las dijo. No se amontonan en los subtítulos
                mudas.append([i, j])
                for k in range(i, j):
                    T[k] = [f, f]
            i = j
        else:
            i += 1
    return dict(tiempos=T, cortes=cortes, extras=extras, fin=fin, mudas=mudas, acierto=hay / max(1, len(A)))


def protege(T, oidas, fin, bucle=None, suave=()):
    """Une a los tramos de voz las palabras que Whisper sí oyó (finales suaves) y quita ruidos sueltos."""
    P = []
    if oidas:                                   # «mm», respiros y golpes sueltos, sin palabra y con pausa a los lados
        T = [list(t) for t in T]
        solo = lambda k: (k == 0 or T[k][0] - T[k - 1][1] > .4) and (k == len(T) - 1 or T[k + 1][0] - T[k][1] > .4)
        T = [t for k, t in enumerate(T) if t[1] - t[0] > .35 or not solo(k) or
             any(min(b, t[1]) - max(a, t[0]) > .03 for _, a, b in oidas)]
    for w, a, b in oidas:                       # solo donde de verdad hay sonido, aunque sea bajo
        b = min(b, a + .15 + .08 * len(w))
        P += [[max(a, x), min(b, y)] for x, y in suave if min(b, y) - max(a, x) > .03]
    J = []
    for a, b in sorted([list(t) for t in T] + P):
        if J and a - J[-1][1] < .12:
            J[-1][1] = max(J[-1][1], b)
        else:
            J.append([a, b])
    if not oidas:
        return J
    ini = min(o[1] for o in oidas)
    tope = max(o[2] for o in oidas) if bucle else fin
    return [[a, min(b, tope + .35)] for a, b in J if b > ini and a < tope + .05]


def sin_ruido_final(T):
    """Sin Whisper: descarta sonidos cortos y aislados al principio y al final."""
    T = [list(t) for t in T]
    while len(T) > 2 and T[-1][1] - T[-1][0] < .8 and T[-1][0] - T[-2][1] > .7:
        T.pop()
    while len(T) > 2 and T[0][1] - T[0][0] < .3 and T[1][0] - T[0][1] > .4:
        T.pop(0)
    return T


def _reparte(T, palabras, a, b, ini, fin):
    peso = np.cumsum([0] + [len(normaliza(p)) + 1.5 for p in palabras[a:b]])
    for k in range(b - a):
        T[a + k] = [float(ini + (fin - ini) * peso[k] / peso[-1]), float(ini + (fin - ini) * peso[k + 1] / peso[-1])]


def aproxima(palabras, S):
    """Sin Whisper: reparte el guion sobre la voz y ajusta la puntuación a las pausas."""
    dur = [b - a for a, b in S]
    ac = np.cumsum([0] + dur)

    def orig(t):
        i = min(int(np.searchsorted(ac, t, 'right')) - 1, len(S) - 1)
        return S[i][0] + min(t - ac[i], dur[i])
    peso = np.cumsum([0] + [len(normaliza(p)) + 1.5 for p in palabras]) * ac[-1]
    peso = peso / (sum(len(normaliza(p)) + 1.5 for p in palabras) or 1)
    anc, pausas = [(0, 0.)], list(ac[1:-1])
    for i, p in enumerate(palabras[:-1]):
        if re.search(r'[.,;:!?…]["”»)]?$', p) and pausas:
            des = np.interp(peso[i + 1], [peso[anc[-1][0]], ac[-1]], [anc[-1][1], ac[-1]])
            c = min(pausas, key=lambda x: abs(x - des))
            if abs(c - des) < .9 and c > anc[-1][1] + .15:
                anc.append((i + 1, c))
    anc.append((len(palabras), ac[-1]))
    t = np.interp(peso, [peso[i] for i, _ in anc], [c for _, c in anc])
    return [[round(orig(t[i] + .001), 3), round(max(orig(t[i] + .001) + .05, orig(t[i + 1] - .001)), 3)]
            for i in range(len(palabras))]
