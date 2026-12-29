"""Línea de tiempo: junta segmentos del base, insertos, escenas y subtítulos."""
import bisect, re
from .util import normaliza

CICLO = ('barrido', 'corte', 'giro', 'corte', 'empuje', 'corte', 'partido', 'corte', 'zoom', 'corte')
SON_TRANS = {'barrido': 'barrido', 'empuje': 'barrido', 'giro': 'giro', 'partido': 'giro', 'zoom': 'barrido',
             'regreso': 'barrido', 'subida': 'barrido', 'destello': 'golpe', 'iris': 'pop', 'cortina': 'barrido',
             'persianas': 'trazo', 'espiral': 'giro', 'glitch': 'trazo'}


def arma(P):
    """Devuelve dict con piezas (audio/video), escenas con t0/t1 y grupos de subtítulos."""
    S, W = P['segmentos'], P['tiempos']
    ac = [0.]
    for a, b in S:
        ac.append(ac[-1] + b - a)

    def sal(t):                                   # tiempo del base -> tiempo sin insertos
        mejor = None
        for i, (a, b) in enumerate(S):
            if a <= t <= b:
                return ac[i] + t - a
            d = a - t if t < a else (t - b) + .001
            if mejor is None or d < mejor[0]:
                mejor = (d, ac[i] if t < a else ac[i + 1])
        return mejor[1]
    n = len(W)
    crudo = []
    for e in P['escenas']:
        t = 0. if e['p'] == 0 else (ac[-1] if e['p'] >= n else sal(W[e['p']][0]) - .05)
        crudo.append(max(0, t + (e.get('ajuste') or 0 if e['p'] else 0)))
    for i in range(1, len(crudo)):
        crudo[i] = max(crudo[i], crudo[i - 1])
    ins, esc, corr = [], [], 0.
    for e, t in zip(P['escenas'], crudo):
        e = dict(e, t0=t + corr)
        if e['tipo'] == 'inserto' and e['img']:
            d = P['medios'][e['img']]['info'].get('dur', 2)
            ins.append((t, corr, d, e['img']))
            corr += d
        esc.append(e)
    total = ac[-1] + corr
    for i, e in enumerate(esc):
        e['t1'] = esc[i + 1]['t0'] if i + 1 < len(esc) else total
    esc = [e for e in esc if e['t1'] - e['t0'] > .04] or esc[:1]
    k = 0
    for i, e in enumerate(esc):                   # valores automáticos
        ant = esc[i - 1] if i else None
        if e['trans'] == 'auto':
            if i == 0 or e['t1'] - e['t0'] < .7:    # entradas muy rápidas: corte directo
                e['tr'] = 'corte'
            else:
                e['tr'] = CICLO[k % len(CICLO)]
                k += 1
        else:
            e['tr'] = e['trans'] if i else 'corte'
        if e['sonido'] == 'auto':
            e['son'] = SON_TRANS.get(e['tr'], 'pop' if e['tipo'] == 'circulo' else '')
            if e['marca']:
                e['son'] = {'tache': 'golpe', 'alerta': 'golpe', 'impacto': 'golpe', 'palomita': 'campana', 'pregunta': 'pop',
                            'foco': ''}.get(e['marca'], 'trazo')
        else:
            e['son'] = '' if e['sonido'] == 'ninguno' else e['sonido']
        if e['tipo'] == 'nacho' and e['plano'] == 'auto':
            prev = next((x for x in reversed(esc[:i]) if x['tipo'] == 'nacho'), None)
            e['pl'] = 'medio' if prev is None or prev.get('pl') == 'cerca' else 'cerca'
        else:
            e['pl'] = e['plano'] if e['plano'] != 'auto' else 'medio'
    # piezas: (t0 salida, duración, origen en el base | None, medio)
    piezas, off = [], 0.
    pend = list(ins)
    for i, (a, b) in enumerate(S):
        ini = a
        while pend and pend[0][0] <= ac[i + 1] - .001:
            t, c, d, m = pend.pop(0)
            x = max(ini, a + t - ac[i])
            if x > ini:
                piezas.append((ac[i] + ini - a + off, x - ini, ini, None))
            piezas.append((t + off, d, None, m))
            off += d
            ini = x
        if b > ini:
            piezas.append((ac[i] + ini - a + off, b - ini, ini, None))
    for t, c, d, m in pend:
        piezas.append((ac[-1] + off, d, None, m))
        off += d

    pseg = []                                     # a qué tramo del base pertenece cada pieza
    for t, d, s, m in piezas:
        pseg.append(next((i for i, (a, b) in enumerate(S) if a - .002 <= s and s + d <= b + .002), -1)
                    if m is None else -1)

    def viva(a, b):                               # ¿la palabra se oye en lo que quedó?
        return any(x - .12 < (a + b) / 2 < y + .12 for x, y in S)

    def fin(t):                                   # tiempo del base -> tiempo final
        s = sal(t)
        return s + sum(d for x, c, d, m in ins if x <= s + .02)
    pal = [[fin(a), max(fin(a) + .04, fin(b))] for a, b in W]
    tit = esc[0]['t1'] if P.get('titulo') or P.get('titulo_png') else 0
    tit = min(tit, 6.) if tit else 0
    if tit and esc[0]['t1'] > 6:
        tit = min(4., total)
    # ---- subtítulos: automáticos, salvo los que se movieron a mano (P['subt'], en tiempo del base)
    mano = {int(k): v for k, v in (P.get('subt') or {}).items()}
    G, i = [], 0
    while i < n:
        v = mano.get(i)
        if v:
            k = max(1, min(v['n'], n - i))
            A, B = fin(v['ini']), fin(v['fin'] - .03) + .03
            if B - A >= .05:
                g = dict(i=i, w=P['palabras'][i:i + k], a=[x[0] for x in pal[i:i + k]], b=[x[1] for x in pal[i:i + k]],
                         mano=True, fin=B, br=v.get('br'))
                _estira(g, A, B)
                G.append(g)
            i += k
            continue
        p, (a, b) = P['palabras'][i], pal[i]
        i += 1
        if a < tit - .1 or W[i - 1][1] - W[i - 1][0] < .012 or not viva(*W[i - 1]):
            continue
        g = G[-1] if G else None
        cad = (sum(len(x) + 1 for x in g['w']) + len(p)) if g else 0
        if (g is None or g.get('mano') or g['i'] + len(g['w']) != i - 1 or len(g['w']) >= 4 or cad > 26
                or a - g['b'][-1] > .6 or re.search(r'[.,;:!?…]["”»)]?$', g['w'][-1])
                or any(g['a'][-1] < t + c <= a for t, c, d, m in ins)):
            G.append(dict(i=i - 1, w=[p], a=[a], b=[b]))
        else:
            g['w'].append(p), g['a'].append(a), g['b'].append(b)
    clip = [(t + c, t + c + d) for t, c, d, m in ins]
    for k, g in enumerate(G):
        sig = G[k + 1]['a'][0] if k + 1 < len(G) else total
        if g.get('mano'):
            g['fin'] = max(g['a'][0] + .05, min(g['fin'], sig))
        else:
            g['fin'] = max(g['a'][0] + .02, min(sig, g['b'][-1] + .45))
        for x, y in clip:                         # el subtítulo no se encima en un inserto
            if g['a'][0] < x < g['fin']:
                g['fin'] = x
    corto = lambda g: g['fin'] - g['a'][0] < .12 + .13 * len(g['w'])
    junto = lambda g, h: not any(g['a'][0] < y <= h['a'][0] + .01 for x, y in clip)
    for g, h in zip(G, G[1:]):                    # sin huecos: ahí Nacho sigue hablando
        hueco = h['a'][0] - g['fin']
        if .001 < hueco <= 2 and junto(g, h):
            if not h.get('mano') and corto(h):
                _estira(h, g['fin'], h['fin'])
            elif not g.get('mano'):
                g['fin'] = h['a'][0]
    for g, h in zip(G, G[1:]):                    # los que duran un parpadeo comparten tiempo con el vecino
        if not g.get('mano') and not h.get('mano') and (corto(g) or corto(h)) and h['a'][0] - g['fin'] < .02 \
                and junto(g, h):
            A, B = g['a'][0], h['fin']
            p, q = [sum(len(w) + 1.5 for w in x['w']) for x in (g, h)]
            m = A + (B - A) * p / (p + q)
            if corto(g) and m > g['fin'] or corto(h) and m < h['a'][0]:
                _estira(g, A, m)
                _estira(h, m, B)
    for e in esc:
        if e['tipo'] == 'inserto' and e.get('uso') == 'habla' and e['img']:
            G += grupos_clip(e, P)
    G.sort(key=lambda g: g['a'][0])
    return dict(piezas=piezas, escenas=esc, grupos=G, total=total, titulo=tit, pal=pal, pseg=pseg)


def clip_de(P, m):
    """Texto editable de un clip: {pal, tie, subt}, en segundos del clip."""
    c = (P.get('clips') or {}).get(m)
    if c is None:
        o = P['medios'][m].get('oidas') or []
        c = dict(pal=[x[0] for x in o], tie=[[x[1], x[2]] for x in o], subt={})
    return c


def grupos_clip(e, P):
    """Subtítulos de un clip donde habla otra persona."""
    c, t0, d = clip_de(P, e['img']), e['t0'], e['t1'] - e['t0']
    mano, G, i, n = {int(k): v for k, v in c['subt'].items()}, [], 0, len(c['pal'])
    base = dict(m=e['img'], e=e['id'])
    while i < n:
        v = mano.get(i)
        if v:
            k = max(1, min(v['n'], n - i))
            A, B = max(0, v['ini']), min(d, v['fin'])
            if B - A > .05:
                g = dict(base, i=i, w=c['pal'][i:i + k], a=[t0 + x[0] for x in c['tie'][i:i + k]],
                         b=[t0 + x[1] for x in c['tie'][i:i + k]], mano=True, br=v.get('br'))
                _estira(g, t0 + A, t0 + B)
                G.append(g)
            i += k
            continue
        p, (a, b) = c['pal'][i], c['tie'][i]
        i += 1
        if not 0 <= (a + b) / 2 <= d:
            continue
        a, b = t0 + max(0, a), t0 + min(d, max(b, a + .05))
        g = G[-1] if G else None
        if (g is None or g.get('mano') or g['i'] + len(g['w']) != i - 1 or len(g['w']) >= 4
                or sum(len(x) + 1 for x in g['w']) + len(p) > 26 or a - g['b'][-1] > .6
                or re.search(r'[.,;:!?…]["”»)]?$', g['w'][-1])):
            G.append(dict(base, i=i - 1, w=[p], a=[a], b=[b]))
        else:
            g['w'].append(p), g['a'].append(a), g['b'].append(b)
    for k, g in enumerate(G):
        sig = G[k + 1]['a'][0] if k + 1 < len(G) else t0 + d
        if g.get('mano'):
            g['fin'] = max(g['a'][0] + .05, min(g['fin'], sig))
        else:
            f = g['b'][-1] + .45
            g['fin'] = max(g['a'][0] + .02, sig if sig - f < .5 else f)
    return G


def _estira(g, A, B):
    """Lleva un subtítulo al tramo A-B, con sus palabras en proporción."""
    a, b = g['a'][0], max(g['b'][-1], g['a'][0] + .05)
    k = (B - A) / (b - a)
    g['a'], g['b'] = [A + (x - a) * k for x in g['a']], [min(B, A + (x - a) * k) for x in g['b']]
    g['fin'] = B


def al_base(L, t, final=False):
    """Tiempo de la edición -> tiempo del base."""
    t = max(0., t - .002) if final else t
    P = L['piezas']
    i = max(0, bisect.bisect_right([p[0] for p in P], t + 1e-6) - 1)
    if P[i][2] is not None:
        return P[i][2] + min(t - P[i][0], P[i][1]) + (.002 if final else 0)
    if final:
        return next((p[2] + p[1] for p in reversed(P[:i]) if p[2] is not None), 0.)
    return next((p[2] for p in P[i:] if p[2] is not None), 0.)


def fuente_en(L, t):
    i = max(0, bisect.bisect_right([p[0] for p in L['piezas']], t + 1e-6) - 1)
    p = L['piezas'][i]
    return p, min(t - p[0], p[1])
