"""Editor de TikToks: servidor local. Ejecuta `python app.py` y abre http://127.0.0.1:5050"""
import socket, bisect, copy, difflib, json, os, re, shutil, sys, threading, time, traceback, unicodedata, uuid, webbrowser
import cv2
import numpy as np
from scipy.io import wavfile
from flask import Flask, jsonify, request, send_file, send_from_directory, abort, Response
from motor import guion, linea, sonidos, util, vision, voz
from motor.render import Motor, codec, parte_sub
from motor.util import (SR, corre, ruta, es_video, guarda_jpg, info_video, lee_audio, lee_imagen, IMG_EXT, VIDEO_EXT)

app = Flask(__name__, static_folder=None)
PROY = ruta('proyectos')
LOCK, MLOCK = threading.RLock(), threading.Lock()
TRAB, MOT, MOTM, HIST, MLOCKM = {}, {}, {}, {}, threading.Lock()
EDITA = ('guion', 'palabras', 'saltos', 'tiempos', 'segmentos', 'escenas', 'seg_manual', 'subt', 'velocidad', 'clips')
CAMPOS = ('guion', 'nombre', 'bucle', 'cortes', 'repetidas', 'silencios', 'vol_sonidos', 'subtitulos')


def carpeta(i):
    if not re.fullmatch(r'[0-9a-f]{10}', i) or not os.path.isdir(os.path.join(PROY, i)):
        abort(404)
    return os.path.join(PROY, i)


def abre(i):
    with LOCK, open(os.path.join(carpeta(i), 'proyecto.json'), encoding='utf8') as f:
        return json.load(f)


def guarda(P):
    with LOCK:
        p = os.path.join(carpeta(P['id']), 'proyecto.json')
        with open(p + '.tmp', 'w', encoding='utf8') as f:
            json.dump(P, f, ensure_ascii=False)
        os.replace(p + '.tmp', p)


def cambia(i, fn):
    with LOCK:
        P = abre(i)
        fn(P)
        guarda(P)
        return P


def edita(i, fn):
    """Cambio de edición: se puede deshacer y el guion se actualiza con él."""
    def f(P):
        antes = copy.deepcopy({k: P.get(k) for k in EDITA})
        fn(P)
        P['guion'] = guion.escribe(P)
        h = HIST.setdefault(i, ([], []))
        h[0].append(antes)
        del h[0][:-60]
        h[1].clear()
    return jsonify(vista(cambia(i, f)))


def quitados(P):
    """Lo que se cortó del base: dónde, cuánto y qué se decía."""
    S, d = P['segmentos'], P['info']['dur']
    L = [(-1, 0., S[0][0])] if not P['bucle'] else []
    L += [(k, S[k][1], S[k + 1][0]) for k in range(len(S) - 1) if S[k + 1][0] >= S[k][1] - .001]
    L += [(len(S) - 1, S[-1][1], d)] if not P['bucle'] else []
    return [dict(k=k, a=a, b=b, texto=' '.join(w for w, x, y in P['oidas'] if a - .05 < (x + y) / 2 < b + .05))
            for k, a, b in L if b - a > .015 or 0 <= k < len(S) - 1]


def vista(P):
    """Lo que necesita la página (sin los datos pesados)."""
    V = {k: v for k, v in P.items() if k not in ('cara', 'oidas', 'tiempos', 'saltos')}
    if P.get('escenas') and P.get('tiempos'):
        L = linea.arma(P)
        V['linea'] = dict(total=L['total'], titulo=L['titulo'], escenas=L['escenas'], grupos=L['grupos'],
                          piezas=L['piezas'], pseg=L['pseg'])
        for g in L['grupos']:
            g['lin'] = parte_sub(g['w'], g.get('br'))
        V['quitados'] = quitados(P)
        h = HIST.get(P['id'], ([], []))
        V['deshacer'], V['rehacer'] = len(h[0]), len(h[1])
    V['medios'] = {k: {a: b for a, b in m.items() if a not in ('tomas', 'oidas')} | {'texto': bool(m.get('oidas'))}
                   for k, m in P['medios'].items()}
    V.pop('clips', None)
    V['trabajo'] = TRAB.get(P['id'])
    V['sonidos'] = sonidos.lista()
    c = carpeta(P['id'])
    V['salidas'] = {k: int(os.path.getmtime(os.path.join(c, k + '.mp4')))
                    for k in ('borrador', 'final') if os.path.exists(os.path.join(c, k + '.mp4'))}
    return V


def motor(k, mini=False):
    """Motor de vista previa; solo se recalcula cuando el proyecto cambió."""
    v = os.stat(os.path.join(carpeta(k), 'proyecto.json')).st_mtime_ns
    MO, S = (MOTM, .25) if mini else (MOT, .5)
    m = MO.get(k)
    if not m or m.v != v:
        P = abre(k)
        if not P['tiempos']:
            abort(404)
        if m and m.P['video'] == P['video']:
            m.actualiza(P)
        else:
            m = MO[k] = Motor(P, carpeta(k), S)
        m.v = v
    return m


def trabajo(i, nombre, fn):
    with LOCK:
        if TRAB.get(i, {}).get('activo'):
            abort(409)
        T = TRAB[i] = dict(nombre=nombre, activo=True, p=0, msg=nombre, error='', cancela=False)

    def av(p, m=None):
        T['p'] = round(float(p), 3)
        if m:
            T['msg'] = m

    def corre():
        try:
            fn(av, T)
            T['p'] = 1
        except InterruptedError:
            T['error'] = 'Cancelado'
        except Exception as e:
            traceback.print_exc()
            T['error'] = str(e) or type(e).__name__
        T['activo'] = False
    threading.Thread(target=corre, daemon=True).start()
    return jsonify(T)


def nombre_salida(P):
    t = re.sub(r'\s*/\s*', ' ', P['titulo']).upper() or P['nombre']
    return re.sub(r'[\\/:*?"<>|]', '', t).strip()[:120] + '.mp4'


def nombre_seguro(n):
    b, e = os.path.splitext(os.path.basename(n))
    b = unicodedata.normalize('NFD', b).encode('ascii', 'ignore').decode()
    return uuid.uuid4().hex[:6] + '_' + (re.sub(r'\W+', '_', b)[:50] or 'archivo') + e.lower()


@app.errorhandler(409)
def ocupado(e):
    return jsonify(error='Ya hay un proceso corriendo en este proyecto; espera a que termine.'), 409


@app.before_request
def solo_local():
    if request.host.split(':')[0] not in ('127.0.0.1', 'localhost'):
        abort(403)
    o = request.headers.get('Origin')
    if request.method != 'GET' and o and o.split('://')[-1] != request.host:
        abort(403)


@app.get('/')
def inicio():
    return send_from_directory(ruta('web'), 'index.html')


@app.get('/fuente.ttf')
def fuente():
    return send_file(ruta('fuentes', 'subtitulos.ttf'))


@app.get('/api/proyectos')
def lista():
    L = []
    for d in os.listdir(PROY):
        try:
            with open(os.path.join(PROY, d, 'proyecto.json'), encoding='utf8') as f:
                P = json.load(f)
            L.append(dict(id=P['id'], nombre=P['nombre'], fecha=os.path.getmtime(os.path.join(PROY, d, 'proyecto.json'))))
        except (OSError, ValueError, KeyError):
            pass
    return jsonify(sorted(L, key=lambda p: -p['fecha']))


@app.post('/api/proyectos')
def nuevo():
    i = uuid.uuid4().hex[:10]
    os.makedirs(os.path.join(PROY, i))
    P = dict(id=i, nombre=(request.json.get('nombre') or 'TikTok ' + time.strftime('%d-%m-%Y'))[:80], video='', info={},
             cara=[], medios={}, guion='', titulo='', titulo_png='', palabras=[], tiempos=[], segmentos=[], escenas=[],
             avisos=[], oidas=[], cortes=[], repetidas=True, silencios=True, bucle=False, vol_sonidos=.5, subtitulos=True)
    guarda(P)
    return jsonify(vista(P))


@app.get('/api/p/<i>')
def ver(i):
    P = abre(i)
    falta = {k: m for k, m in P['medios'].items() if 'textos' not in m['info'] or m.get('video') and not m['info'].get('tv')}
    if falta:                                                  # proyectos de versiones anteriores
        T = {}
        for k, m in falta.items():
            if m.get('video'):
                p = os.path.join(carpeta(i), m['archivo'])
                T[k] = vision.textos_video(p, info_video(p))
                continue
            im = lee_imagen(os.path.join(carpeta(i), m['mini']))
            e = m['info']['w'] / im.shape[1]
            T[k] = [[v * e for v in q] for q in vision.textos(im)]

        def pon(P):
            for k, q in T.items():
                if k in P['medios']:
                    P['medios'][k]['info'].update(textos=q, tv=1)
        P = cambia(i, pon)
    return jsonify(vista(P))


@app.delete('/api/p/<i>')
def borra(i):
    MOT.pop(i, None), MOTM.pop(i, None)
    shutil.rmtree(carpeta(i))
    return jsonify(ok=True)


@app.get('/api/p/<i>/trabajo')
def estado(i):
    return jsonify(TRAB.get(i) or dict(activo=False, p=0, msg='', error=''))


@app.post('/api/p/<i>/cancelar')
def cancelar(i):
    if i in TRAB:
        TRAB[i]['cancela'] = True
    return jsonify(ok=True)


@app.post('/api/p/<i>/guardar')
def guardar(i):
    d = {k: v for k, v in request.json.items() if k in CAMPOS}
    if d.keys() & {'cortes', 'silencios', 'repetidas', 'bucle'}:
        d['seg_manual'] = False                       # estas opciones rehacen los cortes al armar
    if 'cortes' in d:
        d['cortes'] = sorted([float(a), float(b)] for a, b in d['cortes'] if float(b) > float(a))
    return jsonify(vista(cambia(i, lambda P: P.update(d))))


@app.post('/api/p/<i>/video')
def sube_video(i):
    f = request.files['archivo']
    if not f.filename.lower().endswith(VIDEO_EXT):
        return jsonify(error='Ese archivo no es un video.'), 400
    n = nombre_seguro(f.filename)
    p = os.path.join(carpeta(i), n)
    f.save(p)
    inf = info_video(p)
    if inf['n'] < 2:
        os.remove(p)
        return jsonify(error='No pude leer ese video.'), 400
    MOT.pop(i, None), MOTM.pop(i, None)
    return jsonify(vista(cambia(i, lambda P: P.update(video=n, video_nombre=f.filename, info=inf, cara=[], oidas=[],
                                                      escenas=[], tiempos=[], segmentos=[], cortes=[]))))


@app.post('/api/p/<i>/medios')
def sube_medio(i):
    f = request.files['archivo']
    c = carpeta(i)
    if not f.filename.lower().endswith(VIDEO_EXT + IMG_EXT):
        return jsonify(error=f'{f.filename}: formato no compatible (usa JPG, PNG, WEBP o MP4).'), 400
    n = nombre_seguro(f.filename)
    p = os.path.join(c, n)
    f.save(p)
    try:
        if es_video(n):
            iv = info_video(p)
            v = cv2.VideoCapture(p)
            v.set(cv2.CAP_PROP_POS_FRAMES, iv['n'] // 2)
            im = v.read()[1]
            inf = dict(vision.analiza_imagen(im), dur=max(.2, iv['dur'] - 1 / iv['fps']),
                       textos=vision.textos_video(p, iv), tv=1)
        else:
            im = lee_imagen(p)
            inf = vision.analiza_imagen(im)
    except Exception:
        os.remove(p)
        return jsonify(error=f'{f.filename}: no pude abrir el archivo.'), 400
    k = min(1, 900 / max(im.shape[:2]))
    guarda_jpg(os.path.join(c, n + '.mini.jpg'), cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA))

    def pon(P):
        viejo = next((m for m, v in P['medios'].items() if v['nombre'].lower() == f.filename.lower()), None)
        m = viejo or uuid.uuid4().hex[:8]
        P['medios'][m] = dict(nombre=f.filename, archivo=n, mini=n + '.mini.jpg', info=inf, video=es_video(n))
        for e in P['escenas']:                       # completa las marcas que esperaban esta imagen
            if e.get('falta') and guion.busca(e['falta'], P['medios']) == m:
                e.update(img=m, falta='')
            if viejo and e['img'] == m:
                e.update(foco=None, foco2=None)
    MOT.pop(i, None), MOTM.pop(i, None)
    return jsonify(vista(cambia(i, pon)))


@app.delete('/api/p/<i>/medios/<m>')
def quita_medio(i, m):
    if any(x.get('origen') == m for x in abre(i)['medios'].values()):
        return jsonify(error='De ese video salen pedazos que estás usando. Quita primero los pedazos.'), 400

    def q(P):
        if any(x.get('origen') == m for x in P['medios'].values()):
            return
        v = P['medios'].pop(m, None)
        for e in P['escenas']:
            if v and e['img'] == m:
                e.update(img=None, falta=v['nombre'], tipo='completa' if e['tipo'] == 'inserto' else e['tipo'])
    MOT.pop(i, None), MOTM.pop(i, None)
    return jsonify(vista(cambia(i, q)))


@app.route('/api/p/<i>/titulo_png', methods=['POST', 'DELETE'])
def titulo_png(i):
    n = ''
    if request.method == 'POST':
        f = request.files['archivo']
        if not f.filename.lower().endswith('.png'):
            return jsonify(error='El título debe ser un PNG con fondo transparente.'), 400
        n = nombre_seguro(f.filename)
        f.save(os.path.join(carpeta(i), n))
    return jsonify(vista(cambia(i, lambda P: P.update(titulo_png=n, version=int(time.time())))))


@app.get('/api/p/<i>/archivo/<path:n>')
def archivo(i, n):
    r = send_from_directory(carpeta(i), n, conditional=True, as_attachment='bajar' in request.args,
                            download_name=nombre_salida(abre(i)) if n == 'final.mp4' else None)
    r.headers['Cache-Control'] = 'no-cache'
    return r


# ---------------------------------------------------------------- pedazos de video
def oye_video(i, o, a, b, av):
    """Transcribe de a a b del video o, solo si no se había hecho. Las palabras se guardan en segundos del original."""
    M = abre(i)['medios'][o]
    if any(x <= a + .05 and y >= b - .05 for x, y in M.get('oido', [])):
        return M['oidas_o']
    L = voz.transcribe(os.path.join(carpeta(i), M['archivo']), av, a, b - a, 'el video')

    def pon(P):
        m = P['medios'][o]
        m['oidas_o'] = sorted([w for w in m.get('oidas_o', []) if not a <= (w[1] + w[2]) / 2 <= b] +
                              [[w, round(x, 3), round(y, 3)] for w, x, y in L], key=lambda w: w[1])
        m['oido'] = [q for q in m.get('oido', []) if q[1] < a or q[0] > b] + [[a, b]]
    return cambia(i, pon)['medios'][o]['oidas_o']


def pon_texto(P, k):
    """Pasa al pedazo k lo transcrito del original, sin perder lo que ya se había corregido."""
    m = P['medios'][k]
    o, a, b = m.get('origen') or k, m.get('ini', 0.), m.get('fin', m['info'].get('dur', 0))
    T = [[w, round(x - a, 3), round(y - a, 3)] for w, x, y in P['medios'][o].get('oidas_o', []) if a <= (x + y) / 2 <= b]
    m['oidas'] = T
    c = (P.get('clips') or {}).get(k)
    if c and c['pal']:
        x0, x1 = c['tie'][0][0], c['tie'][-1][1]
        antes, desp = [w for w in T if w[2] <= x0 + .05], [w for w in T if w[1] >= x1 - .05]
        c['subt'] = {str(int(q) + len(antes)): v for q, v in c['subt'].items()}
        c['pal'] = [w[0] for w in antes] + c['pal'] + [w[0] for w in desp]
        c['tie'] = [w[1:] for w in antes] + c['tie'] + [w[1:] for w in desp]


def asegura_texto(i, k, av):
    m = abre(i)['medios'][k]
    if not m.get('oidas'):
        oye_video(i, m.get('origen') or k, m.get('ini', 0.), m.get('fin', m['info']['dur']), av)
        cambia(i, lambda P: pon_texto(P, k))


@app.post('/api/p/<i>/medios/<m>/pedazo')
def pedazo(i, m):
    """Saca un pedazo de un video (o ajusta uno que ya existe) a su propio archivo."""
    d, P = request.json, abre(i)
    if m not in P['medios'] or not P['medios'][m].get('video'):
        abort(404)
    ya = P['medios'][m].get('origen') and m
    o = P['medios'][m].get('origen') or m
    M = P['medios'][o]
    tot = info_video(os.path.join(carpeta(i), M['archivo']))['dur']
    a, b = max(0., float(d['ini'])), min(tot, float(d['fin']))
    if b - a < .3:
        return jsonify(error='El pedazo es muy corto.'), 400
    if b - a > 300:
        return jsonify(error='El pedazo puede durar hasta 5 minutos.'), 400
    usados = {os.path.splitext(x['nombre'])[0].lower() for q, x in P['medios'].items() if q != ya}
    nom = re.sub(r'[\[\]|/\\:*?"<>]', ' ', d.get('nombre') or '').strip()[:60]
    if not nom:
        nom = P['medios'][ya]['nombre'][:-4] if ya else os.path.splitext(M['nombre'])[0][:40] + '_1'
    base, n = re.sub(r'_\d+$', '', nom), 1
    while nom.lower() in usados:
        nom, n = f'{base}_{n}', n + 1
    k, habla = ya or uuid.uuid4().hex[:8], d.get('uso') == 'habla'
    igual = ya and abs(P['medios'][ya]['ini'] - a) < .01 and abs(P['medios'][ya]['fin'] - b) < .01

    def fn(av, T):
        c = carpeta(i)
        if not igual:
            av(.05, 'Sacando el pedazo')
            n = nombre_seguro(nom + '.mp4')
            p = os.path.join(c, n)
            iv = info_video(os.path.join(c, M['archivo']))
            fps = 60 if iv['fps'] > 45 else 30
            r = corre(['-v', 'error', '-ss', f'{a:.3f}', '-i', os.path.join(c, M['archivo']), '-t', f'{b - a:.3f}',
                       '-map', '0:v:0', '-map', '0:a:0?', '-vf',
                       f"scale='min(2560,iw)':-2,fps={fps},format=yuv420p"] + codec(1) +
                      ['-g', '30', '-af', 'aresample=async=1:first_pts=0', '-ar', '48000', '-ac', '2', '-c:a', 'aac',
                       '-b:a', '192k', '-movflags', '+faststart', p])
            inf = info_video(p) if os.path.exists(p) else dict(n=0)
            if inf['n'] < 2:
                raise RuntimeError('No pude sacar ese pedazo. ' + r.stderr.decode('utf8', 'ignore')[-200:])
            if T['cancela']:
                raise InterruptedError
            av(.3, 'Buscando a quien habla')
            tomas = vision.tomas_de(p, inf, lambda x: av(.3 + x * (.2 if habla else .65), 'Buscando a quien habla'))
            v = cv2.VideoCapture(p)
            v.set(cv2.CAP_PROP_POS_FRAMES, inf['n'] // 2)
            im = v.read()[1]
            v.release()
            q = min(1, 900 / max(im.shape[:2]))
            guarda_jpg(p + '.mini.jpg', cv2.resize(im, None, fx=q, fy=q, interpolation=cv2.INTER_AREA))
            medio = next((t[2] for t in tomas if t[0] <= inf['dur'] / 2 < t[1]), None) or vision.analiza_imagen(im)

            def pon(P):
                v = P['medios'].get(k, {})
                dif = v.get('ini', a) - a
                P['medios'][k] = dict(nombre=nom + '.mp4', archivo=n, mini=n + '.mini.jpg', video=True, origen=o,
                                      ini=round(a, 3), fin=round(b, 3), tomas=tomas,
                                      info=dict(medio, dur=max(.2, inf['dur'] - 1 / inf['fps']),
                                                textos=vision.textos_video(p, inf), tv=1))
                q = (P.get('clips') or {}).get(k)
                if q and dif:                                 # lo corregido se mueve con el nuevo inicio
                    q['tie'] = [[x + dif, y + dif] for x, y in q['tie']]
                    for s in q['subt'].values():
                        s['ini'], s['fin'] = s['ini'] + dif, s['fin'] + dif
                P['version'] = int(time.time())
            cambia(i, pon)
        else:
            cambia(i, lambda P: P['medios'][k].update(nombre=nom + '.mp4'))
        MOT.pop(i, None), MOTM.pop(i, None)
        HIST.pop(i, None)
        if habla or (abre(i).get('clips') or {}).get(k):
            try:
                oye_video(i, o, a, b, lambda x, t=None: av(.5 + x * .45, t))
                cambia(i, lambda P: pon_texto(P, k))
            except Exception as e:
                T['aviso'] = f'El pedazo quedó listo, pero no lo pude transcribir: {e}'
        cambia(i, lambda P: P.update(ultimo=k, guion=guion.escribe(P) if P['escenas'] else P['guion']))
    return trabajo(i, 'Sacando el pedazo', fn)


@app.post('/api/p/<i>/medios/<m>/oir')
def oir(i, m):
    """Transcribe un tramo del original para recortar leyendo; o el pedazo completo si no se da tramo."""
    d = request.json
    if m not in abre(i)['medios']:
        abort(404)
    if 'ini' in d and float(d['fin']) - float(d['ini']) > 600:
        return jsonify(error='Puedes transcribir hasta 10 minutos a la vez.'), 400
    return trabajo(i, 'Transcribiendo el video', lambda av, T: oye_video(i, m, float(d['ini']), float(d['fin']), av)
                   if 'ini' in d else asegura_texto(i, m, av))


@app.get('/api/p/<i>/medios/<m>/datos')
def datos_video(i, m):
    P = abre(i)
    M = P['medios'].get(m) or abort(404)
    o = M.get('origen') or m
    O = P['medios'][o]
    return jsonify(origen=o, archivo=O.get('proxy') or O['archivo'], nombre=O['nombre'], oidas=O.get('oidas_o', []), oido=O.get('oido', []),
                   dur=info_video(os.path.join(carpeta(i), O['archivo']))['dur'])


@app.post('/api/p/<i>/medios/<m>/proxy')
def proxy(i, m):
    """Copia ligera para los formatos que el navegador no puede reproducir."""
    M = abre(i)['medios'].get(m) or abort(404)

    def fn(av, T):
        c = carpeta(i)
        av(.1, 'Preparando el video para verlo aquí')
        n = M['archivo'] + '.proxy.mp4'
        corre(['-v', 'error', '-i', os.path.join(c, M['archivo']), '-map', '0:v:0', '-map', '0:a:0?', '-vf',
               'scale=640:-2,fps=30,format=yuv420p'] + codec(.5) + ['-c:a', 'aac', '-ac', '2', '-movflags', '+faststart',
               os.path.join(c, n)])
        if info_video(os.path.join(c, n))['n'] < 2:
            raise RuntimeError('No pude abrir ese video.')
        cambia(i, lambda P: P['medios'][m].update(proxy=n))
    return trabajo(i, 'Preparando el video', fn)


@app.get('/api/p/<i>/medios/<m>/ondas')
def ondas_video(i, m):
    """Volumen del video, 10 valores por segundo."""
    M = abre(i)['medios'].get(m) or abort(404)
    r = corre(['-v', 'error', '-i', os.path.join(carpeta(i), M['archivo']), '-vn', '-ac', '1', '-ar', '4000', '-f', 's16le', '-'])
    y = np.abs(np.frombuffer(r.stdout, '<i2').astype('f4'))
    y = y[:len(y) // 400 * 400].reshape(-1, 400).max(1)
    y = np.uint8(np.clip(y / max(float(np.percentile(y, 99.5)) if len(y) else 1, 1), 0, 1) ** .7 * 255)
    return Response(y.tobytes(), mimetype='application/octet-stream')


OIDO_V = 2


def oye(i, P, av):
    if not P['oidas'] or P.get('oidas_v') != OIDO_V:      # las transcripciones de versiones anteriores se rehacen
        L = voz.transcribe(os.path.join(carpeta(i), P['video']), av)
        P = cambia(i, lambda P: P.update(oidas=L, oidas_v=OIDO_V))
    return P


@app.post('/api/p/<i>/transcribir')
def transcribir(i):
    if not abre(i)['video']:
        return jsonify(error='Primero sube el video base.'), 400

    def fn(av, T):
        P = oye(i, abre(i), av)
        cambia(i, lambda Q: Q.update(guion=' '.join(o[0] for o in P['oidas'])))
    return trabajo(i, 'Transcribiendo', fn)


def traslada(S, viejas, nuevas):
    """Conserva los subtítulos ajustados cuyas palabras siguen en el guion, aunque cambien de posición."""
    N = {}
    for a, b, n in difflib.SequenceMatcher(None, viejas, nuevas, autojunk=False).get_matching_blocks():
        for k, v in S.items():
            if a <= int(k) and int(k) + v['n'] <= a + n:
                N[str(int(k) - a + b)] = v
    return N


@app.post('/api/p/<i>/armar')
def armar(i):
    P = abre(i)
    aprox, rehacer = bool(request.json.get('aproximado')), bool(request.json.get('rehacer'))
    otra = bool(request.json.get('escuchar'))
    if not P['video']:
        return jsonify(error='Falta el video base.'), 400
    if not guion.lee(P['guion'], P['medios'])[1]:
        return jsonify(error='Falta el guion.'), 400

    def fn(av, T):
        P = abre(i)
        if otra:
            P = cambia(i, lambda P: P.update(oidas=[]))
        if rehacer:
            P = cambia(i, lambda P: P.update(seg_manual=False))
        vid = os.path.join(carpeta(i), P['video'])
        if not P['cara']:
            c = vision.sigue_presentador(vid, P['info'], lambda p: av(p * .5, 'Siguiendo el rostro de Nacho'))
            P = cambia(i, lambda P: P.update(cara=c))
        extra = []
        if not aprox:
            try:
                P = oye(i, P, lambda p, m=None: av(.5 + p * .45, m))
            except Exception as e:
                extra.append(f'Whisper no corrió ({e}). Usé tiempos aproximados: revisa las entradas de cada imagen.')
        if T['cancela']:
            raise InterruptedError
        av(.96, 'Sincronizando guion y voz')
        titulo, pal, esc, avisos, saltos = guion.lee(P['guion'], P['medios'])
        au = lee_audio(vid)
        tr = voz.tramos_voz(au, .28 if P['silencios'] else .9)
        if not tr:
            raise RuntimeError('No escucho voz en el video base.')
        buc = voz.corte_bucle(tr) if P['bucle'] else None
        rep, conserva = [], P.get('seg_manual') and P['segmentos']
        if P['oidas'] and not aprox:
            z = voz.sincroniza(pal, P['oidas'], buc, P['repetidas'])
            t, rep = z['tiempos'], [[round(a, 2), round(b, 2)] for a, b in z['cortes']] if P['repetidas'] else []
            if z['cortes'] and not P['repetidas']:
                extra.append('Hay tomas repetidas en ' + ', '.join(f'{a:.1f}–{b:.1f} s' for a, b in z['cortes']) +
                             ' del base y las dejé. Para quitarlas activa «Quitar tomas repetidas» en Material y vuelve a armar.')
            if z['mudas']:
                q = ['«' + ' '.join(pal[a:b][:9]) + ('…' if b - a > 9 else '') + '»' for a, b in z['mudas'] if b - a > 1]
                if q:
                    extra.append('Nacho no dijo esta parte del guion, así que no lleva subtítulo: ' + ' · '.join(q[:6]))
            if z['acierto'] < .6:
                extra.insert(0, f"OJO: solo reconocí el {z['acierto'] * 100:.0f} % del guion en el video. Revisa que el guion sea "
                                'el de este video base o usa «Transcribir el video».')
            tr = voz.protege(tr, P['oidas'], z['fin'], buc, voz.tramos_voz(au, .05, 33))
            for pos, q in reversed(z['extras']):          # lo que dijo de más entra a los subtítulos
                pal[pos:pos] = [o[0] for o in q]
                t[pos:pos] = [[o[1], o[2]] for o in q]
                for e in esc:
                    e['p'] += len(q) if e['p'] > pos or e['p'] == pos and (pos or e['tipo'] != 'nacho') else 0
                if esc[0]['p'] > 0:                       # p. ej. leyó el título y no venía en el guion
                    esc.insert(0, dict(guion.lee('x', {})[2][0], id=max(e['id'] for e in esc) + 1))
                saltos = {k + len(q) if k >= pos else k: v for k, v in saltos.items()}
            z['extras'] = [(p, q) for p, q in z['extras'] if len(q) > 1 and (P['repetidas'] or not any(a <= q[0][1] < b for a, b in z['cortes']))]
            if z['extras']:
                extra.append('Nacho dijo esto fuera del guion y lo conservé: ' + ' · '.join(
                    '«' + ' '.join(o[0] for o in q) + '»' for _, q in z['extras'][:8]) +
                    '. Si sobra, córtalo en la línea de tiempo.')
            S = conserva or voz.segmentos(tr, P['info']['dur'], P['cortes'] + rep, buc)
        else:
            S = conserva or voz.segmentos(voz.sin_ruido_final(tr), P['info']['dur'], P['cortes'], buc)
            t = voz.aproxima(pal, S)
        if not S:
            raise RuntimeError('Los cortes quitaron todo el video.')
        if len(esc) == 1 and esc[0]['tipo'] == 'nacho':
            extra.append('El guion no tiene marcas de imágenes, por eso solo hay una escena. En Material, pon el cursor '
                         'donde entra cada imagen y haz clic en ella; luego vuelve a armar.')
        if rep:
            extra.append('Quité tomas repetidas: ' +
                         ', '.join(f'{a:.1f}–{b:.1f} s' for a, b in rep) + ' del base. Puedes recuperarlas en la línea de tiempo.')
        # conserva lo que ya se había corregido a mano en la misma marca
        cl = lambda E: [(e['img'] or e['falta'] or 'nacho', sum((x['img'] or x['falta'] or 'nacho') ==
                         (e['img'] or e['falta'] or 'nacho') for x in E[:k])) for k, e in enumerate(E)]
        viejas = {c: e.get('manual', {}) for c, e in zip(cl(P['escenas']), P['escenas'])}
        for c, e in zip(cl(esc), esc):
            m = viejas.get(c)
            if m:
                e.update(copy.deepcopy(m), manual=m)
        extra += guion.reparte(esc, pal, t, P['medios'])
        for k in {e['img'] for e in esc if e.get('uso') == 'habla' and e['img']}:
            try:
                asegura_texto(i, k, lambda x, t=None: av(.97, t))
            except Exception as ex:
                extra.append(f"No pude transcribir «{P['medios'][k]['nombre']}»: {ex}")
        if conserva:
            rep, extra = [], [x for x in extra if not x.startswith('Quité')]
        HIST.pop(i, None)

        def pon(P):
            if P['palabras'] != pal:
                P['subt'] = traslada(P.get('subt') or {}, P['palabras'], pal)
            P.update(titulo=titulo, palabras=pal, tiempos=t, segmentos=S, escenas=esc,
                                     version=int(time.time()), avisos=avisos + extra, aproximado=aprox or not P['oidas'], saltos=saltos)
            P['guion'] = guion.escribe(P)
        cambia(i, pon)
    return trabajo(i, 'Armando la edición', fn)


@app.post('/api/cerrar')
def cerrar():
    """Detiene trabajos, FFmpeg, Whisper y los modelos, y apaga el servidor."""
    if request.headers.get('Origin') not in (None, request.host_url.rstrip('/')):
        abort(403)
    if not request.is_json:
        abort(400)
    vivos = [t['nombre'] for t in TRAB.values() if t.get('activo')]
    if vivos and not request.json.get('forzar'):
        return jsonify(trabajando=vivos[0])

    def fin():
        time.sleep(.5)                                            # deja salir la respuesta
        for t in TRAB.values():
            t['cancela'] = True
        util.detiene()
        LOCK.acquire(timeout=3)                                   # no corta un proyecto a medio guardar
        MLOCK.acquire(timeout=1)
        print('  Editor cerrado.', flush=True)
        os._exit(0)                                               # libera también la memoria de la tarjeta de video
    threading.Thread(target=fin, daemon=True).start()
    return jsonify(listo=True)


@app.get('/api/version')
def version():
    with open(ruta('version.txt'), encoding='utf8') as f:
        return f.read().strip()


@app.post('/api/p/<i>/escena/<int:k>')
def escena(i, k):
    ok = ('tipo', 'img', 'plano', 'trans', 'mov', 'marca', 'sonido', 'ajuste', 'foco', 'foco2', 'zoom', 'zoom2', 'pos', 'suby', 'vel', 'movn', 'uso', 'entero')
    d = {a: b for a, b in request.json.items() if a in ok}

    def fn(P):
        e = next((e for e in P['escenas'] if e['id'] == k), None) or abort(404)
        if d.get('img') and d['img'] not in P['medios']:
            abort(400)
        if 'img' in d and d['img'] != e['img']:
            e.update(foco=None, foco2=None, zoom=1., zoom2=None, falta='')
            for a in ('foco', 'foco2', 'zoom', 'zoom2'):
                e.get('manual', {}).pop(a, None)
        era = e['tipo']
        if 'mov' in d and e.get('foco2') and 'foco2' not in d:    # otro movimiento sustituye al recorrido a mano
            d.update(foco=None, foco2=None, zoom=1., zoom2=None)
        e.update(d)
        if e['tipo'] == 'inserto' and not (e['img'] and P['medios'][e['img']]['video']):
            e['tipo'] = 'completa'
        if e['tipo'] != 'inserto' and e.get('uso') == 'habla':
            e['uso'] = ''
        acomoda_inserto(P, e, era)
        e['manual'] = dict(e.get('manual', {}), **{a: b for a, b in d.items() if a != 'img'})
    return edita(i, fn)


def acomoda_inserto(P, e, era):
    """Tras un clip con audio vuelve Nacho; si deja de serlo, esa vuelta ya no hace falta."""
    E = P['escenas']
    k = E.index(e)
    sig = E[k + 1] if k + 1 < len(E) else None
    if e['tipo'] == 'inserto' and era != 'inserto':
        if (not sig or sig['p'] > e['p']) and e['p'] < len(P['palabras']):
            E.insert(k + 1, dict(guion.lee('x', {})[2][0], p=e['p'], trans='corte', ajuste=e['ajuste'],
                                 id=max(x['id'] for x in E) + 1, manual=dict(ajuste=e['ajuste'])))
    elif era == 'inserto' and e['tipo'] != 'inserto' and sig and sig['p'] == e['p'] and sig['tipo'] != 'inserto':
        E.remove(sig)


def indice(P, t):
    """Palabra más cercana al tiempo t de la edición."""
    ini = [a for a, b in linea.arma(P)['pal']]
    return min(range(len(ini)), key=lambda k: abs(ini[k] - t)) if ini else 0


@app.post('/api/p/<i>/escenas')
def nueva_escena(i):
    """Mete una imagen (o a Nacho) en el tiempo t."""
    d = request.json

    def fn(P):
        t, img, uso = float(d['t']), d.get('img'), d.get('uso', '')
        ins = uso in ('habla', 'clip') and img and P['medios'].get(img, {}).get('video')
        if img and img not in P['medios']:
            abort(400)
        p = indice(P, t)
        E, LE = P['escenas'], linea.arma(P)['escenas']
        j = next((k for k in range(len(LE) - 1, -1, -1) if LE[k]['t0'] <= t + .001), 0)
        if not ins and LE[j]['tipo'] != 'inserto' and t - LE[j]['t0'] >= .08:
            # parte la escena donde está el cursor, aunque caiga en la misma palabra que otra
            c = next(k for k, x in enumerate(E) if x['id'] == LE[j]['id'])
            a, b = E[c]['p'], E[c + 1]['p'] if c + 1 < len(E) else len(P['palabras'])
            p = min(max(p, a), b)
            p = a + 1 if p == a and a + 1 < b else b - 1 if p == b and b - 1 > a else p
            p = min(max(1, p), len(P['palabras']) - 1)
            n = dict(guion.lee('x', {})[2][0], p=p, tipo='completa' if img else 'nacho', img=img,
                     uso='ambiente' if uso == 'ambiente' else '', id=max(x['id'] for x in E) + 1)
            E.insert(c + 1, n)
            for _ in range(2):                                # lo deja exactamente en t
                L = linea.arma(dict(P, escenas=[dict(x, ajuste=n['ajuste']) if x is n else x for x in E[:c + 2]]))
                q = next((x for x in L['escenas'] if x['id'] == n['id']), None)
                n['ajuste'] = round(n['ajuste'] + t - (q['t0'] if q else L['total']), 3)
            n['manual'] = dict(ajuste=n['ajuste'])
            P['nueva'] = n['id']
            return
        aqui = [e for e in P['escenas'] if e['p'] == p and e['tipo'] != 'inserto']
        L = linea.arma(P)
        if aqui and p + 1 < len(P['palabras']) and (p == 0 or t > L['pal'][p][0]):
            p += 1                                        # no encima la que ya entra en esa palabra
            aqui = [e for e in P['escenas'] if e['p'] == p and e['tipo'] != 'inserto']
        if ins:                                           # entra completo entre dos palabras y luego sigue lo que había
            L0 = L['pal']
            p = next((k for k in range(len(L0)) if L0[k][0] >= t - .12), len(L0)) if t > .3 else 0
            E = P['escenas']
            k = bisect.bisect_right([x['p'] for x in E], p)
            nid = max(x['id'] for x in E) + 1
            n = dict(guion.lee('x', {})[2][0], p=p, tipo='inserto', img=img, uso='habla' if uso == 'habla' else '', id=nid,
                     manual={})
            mismo = [x for x in E if x['p'] == p and x['tipo'] != 'inserto']
            if mismo:
                E.insert(E.index(mismo[0]), n)
            else:
                E.insert(k, n)
                if p < len(P['palabras']) and k:
                    E.insert(k + 1, dict(copy.deepcopy(next(x for x in reversed(E[:k]) if x['tipo'] != 'inserto')), p=p,
                                         trans='corte', sonido='ninguno', ajuste=0., id=nid + 1, manual={}))
            P['nueva'] = nid
            return
        e = dict(p=p, tipo='completa' if img else 'nacho', img=img, plano='auto', trans='auto', mov='auto', marca='',
                 sonido='auto', ajuste=round(t - L['pal'][p][0] + .05, 3) if p else 0., foco=None, foco2=None, zoom=1., suby=None,
                 vel=None, movn='auto', uso='ambiente' if uso == 'ambiente' else '', entero=False,
                 pos='auto', falta='', id=max([x['id'] for x in P['escenas']], default=-1) + 1)
        e['manual'] = dict(ajuste=e['ajuste'])
        P['escenas'] = [x for x in P['escenas'] if x not in aqui]
        P['escenas'].insert(bisect.bisect_right([x['p'] for x in P['escenas']], p), e)
        P['nueva'] = e['id']
    return edita(i, fn)


@app.delete('/api/p/<i>/escena/<int:k>')
def quita_escena(i, k):
    def fn(P):
        e = next((e for e in P['escenas'] if e['id'] == k), None) or abort(404)
        P['escenas'].remove(e)
        if not P['escenas'] or P['escenas'][0]['p'] > 0 or P['escenas'][0]['tipo'] == 'inserto':
            P['escenas'].insert(0, dict(e, p=0, tipo='nacho', img=None, falta='', ajuste=0., marca='', trans='auto',
                                        plano='auto', mov='auto', sonido='auto', manual={}))
    return edita(i, fn)


@app.post('/api/p/<i>/segmentos')
def segmentos(i):
    """Tramos del base que se conservan: recortar, alargar, partir, borrar o recuperar."""
    N = [[round(float(a), 3), round(float(b), 3)] for a, b in request.json['segmentos']]

    def fn(P):
        d, S = P['info']['dur'], []
        for a, b in N:
            a, b = max(0., a), min(d, b)
            for x, y in S:                                # nunca se repite audio
                if a < y and b > x:
                    a, b = (max(a, y), b) if b > y else (a, min(b, x))
            if b - a >= .04:
                S.append([a, b])
        if not S:
            abort(400)
        P.update(segmentos=S, seg_manual=True)
    return edita(i, fn)


@app.post('/api/p/<i>/texto')
def texto(i):
    """Corrige las palabras de un subtítulo."""
    d = request.json
    k, n = int(d['i']), int(d['n'])
    R = [r.split() for r in re.sub(r'[\[\]]', '', d['texto']).split('\n')]
    R = [r for r in R if r]
    nv = [w for r in R for w in r][:60]
    br = [sum(len(r) for r in R[:j]) for j in range(1, len(R))]
    if not br:                                            # sin Enter: reparto automático, salvo que pida un renglón
        br = [] if d.get('una') else None

    def cambia_texto(pal, tie, subt, lugar):
        """Cambia n palabras desde k. Devuelve (subt nuevo, diferencia de palabras)."""
        W = tie[k:k + n]
        if not W or k < 0:
            abort(400)
        lugar = lugar or (W[0][0], W[-1][1])
        dif = len(nv) - len(W)
        if dif:
            a, b = W[0][0], W[-1][1]
            T = [None] * len(nv)
            if nv:
                voz._reparte(T, nv, 0, len(nv), a, max(b, a + .05))
            tie[k:k + n] = T
        pal[k:k + n] = nv
        S = {}
        for x, v in subt.items():                         # los demás subtítulos ajustados siguen en su lugar
            x = int(x)
            if not k <= x < k + n:
                S[str(x + dif if x >= k + n else x)] = v
        if nv:                                            # queda como un solo subtítulo, aunque sea largo
            S[str(k)] = dict(n=len(nv), ini=round(lugar[0], 4), fin=round(lugar[1], 4), br=br)
        return S, dif

    def fn(P):
        L = linea.arma(P)
        g = next((g for g in L['grupos'] if g['i'] == k and g.get('m') == d.get('m') and g.get('e') == d.get('e')), None)
        if d.get('m'):
            C = copy.deepcopy(linea.clip_de(P, d['m']))
            t0 = next(e['t0'] for e in L['escenas'] if e['id'] == d['e'])
            C['subt'], _ = cambia_texto(C['pal'], C['tie'], C['subt'], g and (g['a'][0] - t0, g['fin'] - t0))
            P.setdefault('clips', {})[d['m']] = C
            return
        P['subt'], dif = cambia_texto(P['palabras'], P['tiempos'], P.get('subt') or {},
                                      g and (linea.al_base(L, g['a'][0]), linea.al_base(L, g['fin'], True)))
        if dif:
            for e in P['escenas']:
                e['p'] = e['p'] + dif if e['p'] >= k + n else min(e['p'], k + max(0, len(nv) - 1)) if e['p'] > k else e['p']
            P['saltos'] = {str(int(x) + dif if int(x) >= k + n else x): v for x, v in (P.get('saltos') or {}).items()}
    return edita(i, fn)


@app.post('/api/p/<i>/velocidad')
def velocidad(i):
    """Velocidad de los movimientos para todas las escenas."""
    v = min(4., max(.2, float(request.json['v'])))

    def fn(P):
        P['velocidad'] = v
        for e in P['escenas']:
            e['vel'] = None
            e.get('manual', {}).pop('vel', None)
    return edita(i, fn)


@app.post('/api/p/<i>/subs')
def subs(i):
    """Mueve, recorta, une o parte subtítulos. cambios: [{i, n, a, b}] en tiempo de la edición."""
    C = [dict(i=int(c['i']), n=int(c['n']), a=float(c['a']), b=float(c['b']),
              **({'br': [int(x) for x in c['br']] if c['br'] is not None else None} if 'br' in c else {})) for c in request.json['cambios']]

    def fn(P):
        L = linea.arma(P)
        m = request.json.get('m')
        if m:                                             # subtítulos de un clip: en segundos del clip
            c0 = copy.deepcopy(linea.clip_de(P, m))
            t0 = next(e['t0'] for e in L['escenas'] if e['id'] == request.json['e'])
            S, n, ida = c0['subt'], len(c0['pal']), lambda t, f=False: t - t0
        else:
            S, n, ida = P.get('subt') or {}, len(P['palabras']), lambda t, f=False: linea.al_base(L, t, f)
        S = {int(k): v for k, v in S.items()}
        for c in C:
            antes = S.get(c['i'], {})
            if not (0 <= c['i'] and 1 <= c['n'] <= 60 and c['i'] + c['n'] <= n and c['b'] - c['a'] > .04):
                abort(400)
            S = {k: v for k, v in S.items() if k + v['n'] <= c['i'] or k >= c['i'] + c['n']}
            S[c['i']] = dict(n=c['n'], ini=round(ida(c['a']), 4), fin=round(ida(c['b'], True), 4),
                             br=c['br'] if 'br' in c else antes.get('br') if antes.get('n') == c['n'] else None)
        S = {str(k): v for k, v in sorted(S.items())}
        if m:
            P.setdefault('clips', {})[m] = dict(c0, subt=S)
        else:
            P['subt'] = S
    return edita(i, fn)


@app.delete('/api/p/<i>/subs')
def subs_auto(i):
    def fn(P):
        P['subt'] = {}
        for c in (P.get('clips') or {}).values():
            c['subt'] = {}
    return edita(i, fn)


@app.post('/api/p/<i>/historial')
def historial(i):
    de, a = HIST.get(i, ([], []))[::1 if request.json.get('atras') else -1]

    def fn(P):
        if de:
            a.append(copy.deepcopy({k: P.get(k) for k in EDITA}))
            P.update(de.pop())
    return jsonify(vista(cambia(i, fn)))


@app.get('/api/p/<i>/ondas')
def ondas(i):
    """Volumen del base, 50 valores por segundo."""
    from motor.render import audio_de
    y = np.abs(audio_de(os.path.join(carpeta(i), abre(i)['video']))).max(1)
    n = SR // 50
    y = y[:len(y) // n * n].reshape(-1, n).max(1)
    y = np.uint8(np.clip(y / max(float(np.percentile(y, 99.5)), .01), 0, 1) ** .6 * 255)
    return Response(y.tobytes(), mimetype='application/octet-stream')


@app.get('/api/p/<i>/audio.wav')
def audio_previo(i):
    with MLOCK:
        m = motor(i)
        p = os.path.join(carpeta(i), 'previo.wav')
        if getattr(m, 'va', None) != m.v:
            for e in m.L['escenas']:                      # deja listo lo pesado para que no se trabe al reproducir
                if e['img']:
                    m.medio(e['img']), m.planea(e)
                m.lugar_sub(e)
            y = m.audio()
            y = np.int16(np.clip(y * min(8, .8 / max(float(np.percentile(np.abs(y), 99.9)), .02)), -1, 1) * 32767)
            wavfile.write(p + '.tmp', SR, y)
            os.replace(p + '.tmp', p)
            m.va = m.v
        with open(p, 'rb') as f:
            b = f.read()
    r = Response(b, mimetype='audio/wav')
    r.headers['Cache-Control'] = 'no-store'
    return r


@app.get('/api/p/<i>/sub/<int:k>')
def lugar_sub(i, k):
    with MLOCK:
        m = motor(i)
        e = next((e for e in m.L['escenas'] if e['id'] == k), None) or abort(404)
        return jsonify(y=int(m.lugar_sub(e)))


@app.get('/api/p/<i>/cuadro')
def cuadro(i):
    e = 'mini' in request.args                    # las miniaturas usan su propio lector: no frenan la reproducción
    with MLOCKM if e else MLOCK:
        im = motor(i, e).cuadro(float(request.args.get('t', 0)))
    if e:
        im = cv2.resize(im, (162, 288), interpolation=cv2.INTER_AREA)
    r = Response(cv2.imencode('.jpg', im, [cv2.IMWRITE_JPEG_QUALITY, 74 if 'vivo' in request.args else 88])[1].tobytes(), mimetype='image/jpeg')
    r.headers['Cache-Control'] = 'no-store'
    return r


@app.post('/api/p/<i>/exportar')
def exportar(i):
    d = request.json
    P = abre(i)
    if not P['tiempos']:
        return jsonify(error='Primero arma la edición.'), 400
    tipo = d.get('tipo') if d.get('tipo') in ('borrador', 'final', 'tramo') else 'borrador'
    fps = 30 if tipo != 'final' or int(d.get('fps', 60)) == 30 else 60
    t0, t1 = (max(0, float(d['t0'])), float(d['t1'])) if tipo == 'tramo' else (0., None)

    def fn(av, T):
        c = carpeta(i)
        sal, tmp = os.path.join(c, tipo + '.mp4'), os.path.join(c, tipo + '_tmp.mp4')
        ini = time.time()

        def p(x, m=None):
            r = (time.time() - ini) * (1 - x) / x if x > .02 else 0
            av(x, f'Exportando {tipo}' + (f' · faltan {int(r // 60)}:{int(r % 60):02d}' if r else ''))
        Motor(P, c, 1. if tipo == 'final' else .5).exporta(tmp, fps, p, t0, t1, lambda: T['cancela'])
        os.replace(tmp, sal)
    return trabajo(i, 'Exportando ' + tipo, fn)


if __name__ == '__main__':
    os.makedirs(PROY, exist_ok=True)
    sonidos.genera()
    puerto = int(os.environ.get('PUERTO', 5050))
    with socket.socket() as q:                                    # ya estaba abierto: solo muestra la página
        q.settimeout(.5)
        if q.connect_ex(('127.0.0.1', puerto)) == 0:
            print('  El editor ya estaba abierto.')
            if '--sin-navegador' not in sys.argv:
                webbrowser.open(f'http://127.0.0.1:{puerto}')
            sys.exit(0)
    if '--sin-navegador' not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(f'http://127.0.0.1:{puerto}')).start()
    print(f'\n  Editor de TikToks listo en http://127.0.0.1:{puerto}\n  Cierra esta ventana para apagarlo.\n')
    app.run('127.0.0.1', puerto, threaded=True)
