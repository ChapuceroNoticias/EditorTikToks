"""Lee el guion con marcas y lo convierte en palabras + escenas.

  TITULO: ¡Corren a juez / que amparó / a Samuel!
  Samuel comerá pavo [samuel.jpg] en Navidad [nacho] pero sin amparo...

Marca:  [archivo | acomodo | opciones]
"""
import difflib, os, re
from .util import normaliza, es_video

ACOMODOS = {'completa': 'completa', 'completo': 'completa', 'arriba': 'arriba', 'abajo': 'abajo',
            'circulo': 'circulo', 'burbuja': 'circulo', 'recorte': 'recorte', 'inserto': 'inserto',
            'insertar': 'inserto', 'clip': 'inserto'}
TRANS = ('corte', 'barrido', 'regreso', 'empuje', 'subida', 'giro', 'zoom', 'partido', 'fundido', 'destello', 'iris',
         'cortina', 'persianas', 'espiral', 'glitch')
MOV = {'paneo': 'paneo', 'acercar': 'acercar', 'alejar': 'alejar', 'fija': 'fija', 'fijo': 'fija', 'golpe': 'golpe',
       'pulso': 'pulso', 'inclinar': 'inclinar', 'temblor': 'temblor', 'izquierda': 'izquierda', 'derecha': 'derecha',
       'subir': 'subir', 'bajar': 'bajar'}
VEL = {'lenta': .55, 'normal': 1., 'rapida': 1.8, 'muyrapida': 2.8}
PLANOS = {'cerca': 'cerca', 'medio': 'medio'}
MARCAS = {'marcar': 'circulo', 'tachar': 'tache', 'recuadro': 'recuadro', 'flecha': 'flecha', 'foco': 'foco',
          'impacto': 'impacto', 'palomita': 'palomita', 'pregunta': 'pregunta', 'alerta': 'alerta'}


def busca(nombre, medios):
    """Encuentra el archivo sin importar acentos, mayúsculas ni extensión."""
    n = normaliza(os.path.splitext(nombre)[0]) if nombre.lower().endswith(
        ('.jpg', '.jpeg', '.png', '.webp', '.mp4', '.mov', '.bmp', '.jfif', '.webm', '.mkv', '.m4v', '.avi')) \
        else normaliza(nombre)
    if not n:
        return None
    base = {m: normaliza(os.path.splitext(v['nombre'])[0]) for m, v in medios.items()}
    for m, b in base.items():
        if b == n:
            return m
    c = [m for m, b in base.items() if b.startswith(n)]
    return c[0] if len(c) == 1 else None


def lee(texto, medios):
    titulo, lineas = '', []
    for l in texto.replace('\r', '').split('\n'):
        m = re.match(r'\s*t[ií]tulo\s*:\s*(.*)', l, re.I)
        if m and not titulo:
            titulo = m.group(1).strip()
        elif not l.strip().startswith('#'):
            lineas.append(l)
    palabras, esc, avisos, saltos = [], [], [], {}
    cuerpo, ant, nl = '\n'.join(lineas), 0, 0
    for mt in re.finditer(r'\[[^\]]*\]|[^\s\[]+', cuerpo):
        tok = mt.group()
        nl += cuerpo.count('\n', ant, mt.start())
        ant = mt.end()
        if not tok.startswith('['):
            if normaliza(tok):
                if nl and palabras:
                    saltos[len(palabras)] = min(nl, 2)
                nl = 0
                palabras.append(tok)
            elif palabras:                       # signos sueltos se pegan a la palabra anterior
                palabras[-1] += tok
            continue
        partes = [p.strip() for p in re.split(r'[|]', tok[1:-1]) if p.strip()]
        if not partes:
            continue
        e = dict(p=len(palabras), tipo='completa', img=None, plano='auto', trans='auto', mov='auto',
                 marca='', sonido='auto', ajuste=0., foco=None, foco2=None, zoom=1., suby=None, uso='', entero=False, vel=None, movn='auto', pos='auto', falta='')
        nac = normaliza(partes[0])
        if nac in ('nacho', 'presentador', 'conductor'):
            e['tipo'] = 'nacho'
        else:
            e['img'] = busca(partes[0], medios)
            if not e['img']:
                e['falta'] = partes[0]
                avisos.append(f'No encontré la imagen «{partes[0]}»')
        for o in partes[1:]:
            n = normaliza(o)
            if n.startswith('sonido'):
                e['sonido'] = o.split(':', 1)[-1].strip()
            elif n.startswith('velocidad') and n[9:] in VEL:
                e['vel'] = VEL[n[9:]]
            elif n.startswith('nacho') and n[5:] in MOV:
                e['movn'] = MOV[n[5:]]
            elif n in ('habla', 'entrevista') and e['tipo'] != 'nacho':
                e.update(tipo='inserto', uso='habla')
            elif n == 'ambiente' and e['tipo'] != 'nacho':
                e['uso'] = 'ambiente'
            elif n == 'entero' and e['tipo'] != 'nacho':
                e['entero'] = True
            elif n in ACOMODOS and e['tipo'] != 'nacho':
                e['tipo'] = ACOMODOS[n]
            elif n in TRANS:
                e['trans'] = n
            elif n in MOV:
                e['movn' if e['tipo'] == 'nacho' else 'mov'] = MOV[n]
            elif n in PLANOS:
                e['plano'] = n
            elif n in MARCAS:
                e['marca'] = MARCAS[n]
            else:
                avisos.append(f'No reconozco la opción «{o}» en {tok}')
        if e['tipo'] == 'inserto' and (not e['img'] or not es_video(medios[e['img']]['archivo'])):
            if e['img']:
                avisos.append(f'{tok}: «inserto» necesita un video; la puse como imagen completa')
            e.update(tipo='completa', uso='')
        esc.append(e)
    nacho = dict(tipo='nacho', img=None, plano='auto', trans='auto', mov='auto', marca='', sonido='auto',
                 ajuste=0., foco=None, foco2=None, zoom=1., suby=None, uso='', entero=False, vel=None, movn='auto', pos='auto', falta='')
    if not esc or esc[0]['p'] > 0:
        esc.insert(0, dict(nacho, p=0))
    sal = []
    for i, e in enumerate(esc):
        if sal and sal[-1]['p'] == e['p'] and sal[-1]['tipo'] != 'inserto' and e['tipo'] != 'inserto':
            g = sal[-1].setdefault('junta', i)                    # varias seguidas: se reparten en el texto que sigue
            e['junta'] = g
        sal.append(e)
        sig = esc[i + 1]['p'] if i + 1 < len(esc) else len(palabras) + 1
        if e['tipo'] == 'inserto' and sig > e['p'] and e['p'] < len(palabras):
            sal.append(dict(nacho, p=e['p'], trans='corte'))      # tras el inserto vuelve Nacho
    sal = [e for e in sal if e['p'] < len(palabras) or e['tipo'] == 'inserto']
    for i, e in enumerate(sal):
        e['id'] = i
    return titulo, palabras, sal, avisos, saltos


_IDIOMA = dict(germany='alemania', spain='españa', france='francia', japan='japón', states='estados', kingdom='reino',
               ukraine='ucrania', korea='corea', turkey='turquía', greenland='groenlandia', england='inglaterra',
               italy='italia', israel='israel', iran='irán', iraq='irak', syria='siria', india='india', egypt='egipto',
               europe='europa', africa='áfrica', netherlands='holanda', switzerland='suiza', sweden='suecia', poland='polonia',
               greece='grecia', house='casa', army='ejército', oil='petróleo', world='mundo')
_VACIAS = {'los', 'las', 'del', 'una', 'uno', 'que', 'por', 'con', 'para', 'the', 'and', 'flag', 'image', 'images', 'imagen',
           'foto', 'scaled', 'como', 'este', 'esta', 'people', 'republic', 'logo'}


def reparte(esc, palabras, tiempos, medios):
    """Marcas juntas, «[Rusia] [China] [Sur] Rusia, China y el Sur…»: cada imagen entra cuando se dice su nombre;
    si el nombre no aparece, se reparten el tiempo. Devuelve avisos."""
    def nombra(e, k):
        w = normaliza(palabras[k])
        if len(w) < 3 or w in _VACIAS:
            return False
        n = os.path.splitext(medios[e['img']]['nombre'])[0] if e['img'] in medios else e['falta'] or 'nacho'
        for x in re.findall(r'[^\W\d_]+', n):
            for v in (normaliza(x), normaliza(_IDIOMA.get(normaliza(x), ''))):
                if len(v) >= 3 and v not in _VACIAS and (v == w or min(len(v), len(w)) >= 4 and v[0] == w[0] and
                                                         difflib.SequenceMatcher(None, v, w, autojunk=False).ratio() >= .8):
                    return True
        return False
    avisos, k = [], 0
    while k < len(esc):
        j = esc[k].pop('junta', None)
        G = [esc[k]]
        while j is not None and k + len(G) < len(esc) and esc[k + len(G)].get('junta') == j:
            G.append(esc[k + len(G)])
            G[-1].pop('junta')
        k += len(G)
        n, p0 = len(G), G[0]['p']
        if n < 2 or p0 >= len(palabras):
            continue
        aj = [e.get('ajuste') or 0 for e in G]
        if all('ajuste' in e.get('manual', {}) for e in G[1:]) and all(a < b for a, b in zip(aj, aj[1:])):
            continue                                              # ya se acomodaron a mano en la línea de tiempo
        fin = esc[k]['p'] if k < len(esc) else len(palabras)
        ini, tope = tiempos[p0][0], max([b for _, b in tiempos[p0:fin]] or [0])
        C = [i for i in range(p0 + 1, fin) if tiempos[i][1] - tiempos[i][0] > .012 and tiempos[i][0] - ini > .08]
        for e in G:
            e['ajuste'] = 0.
            e.get('manual', {}).pop('ajuste', None)
        if len(C) < n - 1:                                        # más imágenes que palabras: partes iguales
            for i, e in enumerate(G[1:], 1):
                q = p0 or min(1, len(palabras) - 1)
                e['p'], e['ajuste'] = q, round(ini + (tope - ini) * i / n - tiempos[q][0], 3)
                e['manual'] = dict(e.get('manual', {}), ajuste=e['ajuste'])
        else:
            pos, u = [None] * n, -1                               # posiciones dentro de C
            for i in range(1, n):
                h = next((c for c in range(u + 1, len(C) - (n - 1 - i)) if nombra(G[i], C[c])), None)
                if h is not None and h - u >= i - max([x for x in range(i) if pos[x] is not None], default=0):
                    pos[i] = u = h
            for i in range(1, n):
                if pos[i] is not None:
                    continue
                sig = next((x for x in range(i, n) if pos[x] is not None), n)
                a = pos[i - 1] if i > 1 else -1
                b = pos[sig] if sig < n else len(C)
                ta = tiempos[C[a]][0] if a >= 0 else ini
                tb = tiempos[C[b]][0] if sig < n else tope
                meta, paso = ta + (tb - ta) / (sig - i + 1), max(.01, (tb - ta) / (sig - i + 1))
                pos[i] = min(range(a + 1, b - (sig - i) + 1), key=lambda c: abs(tiempos[C[c]][0] - meta) -
                             .3 * paso * (palabras[C[c] - 1][-1] in ',.;:'))
            for i in range(1, n):
                G[i]['p'] = C[pos[i]]
        avisos.append(f'Repartí {n} imágenes juntas en «' + ' '.join(palabras[p0:fin][:8]) + ('…' if fin - p0 > 8 else '') +
                      '». Si quieres afinarlas, arrastra sus orillas en la línea de tiempo.')
    return avisos


def escribe(P):
    """Vuelve a escribir el guion con marcas a partir de lo que hay en la línea de tiempo."""
    porp, sal = {}, []
    for e in P['escenas']:
        porp.setdefault(e['p'], []).append(_marca(e, P['medios']))
    saltos = {int(k): v for k, v in (P.get('saltos') or {}).items()}
    for i in range(len(P['palabras']) + 1):
        if i in saltos and i < len(P['palabras']):
            sal.append('\n' * saltos[i])
        elif sal:
            sal.append(' ')
        if i in porp and not (i == 0 and porp[0] == ['[nacho]']):
            sal.append(' '.join(porp[i]) + ' ')
        if i < len(P['palabras']):
            sal.append(P['palabras'][i])
    t = re.sub(r' +\n', '\n', ''.join(sal)).strip()
    return (f"TITULO: {P['titulo']}\n\n" if P.get('titulo') else '') + t


def _marca(e, medios):
    if e['tipo'] == 'nacho':
        L = ['nacho'] + ([e['plano']] if e['plano'] != 'auto' else [])
        L += [e['movn']] if e.get('movn', 'auto') != 'auto' else []
    else:
        n = os.path.splitext(medios[e['img']]['nombre'])[0] if e['img'] in medios else e.get('falta') or 'imagen'
        L = [n] + (['habla' if e.get('uso') == 'habla' else e['tipo']] if e['tipo'] != 'completa' else [])
        L += (['ambiente'] if e.get('uso') == 'ambiente' else []) + (['entero'] if e.get('entero') else [])
        L += ([e['mov']] if e['mov'] != 'auto' else [])
        L += [k for k, v in MARCAS.items() if v == e['marca']]
        L += ['nacho:' + e['movn']] if e.get('movn', 'auto') != 'auto' and e['tipo'] in ('arriba', 'abajo') else []
    L += [e['trans']] if e['trans'] != 'auto' else []
    L += ['velocidad:' + k for k, v in VEL.items() if v == e.get('vel')]
    L += ['sonido:' + e['sonido']] if e['sonido'] != 'auto' else []
    return '[' + ' | '.join(L) + ']'
