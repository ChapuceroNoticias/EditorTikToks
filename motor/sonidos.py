"""Efectos de sonido básicos. Se generan una sola vez en /sonidos; puedes cambiarlos por los tuyos."""
import os
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, istft, stft
from .util import ruta, SR, lee_audio

_cache = {}


def _barrido(d, f0, f1, pico=.5):
    n = int(SR * d)
    x = np.random.default_rng(4).normal(0, 1, n)
    f, t, Z = stft(x, SR, nperseg=1024)
    c = f0 * (f1 / f0) ** (t / d)
    Z *= np.exp(-.5 * (np.log2((f[:, None] + 1) / c[None]) / .55) ** 2)
    y = istft(Z, SR, nperseg=1024)[1][:n]
    u = np.arange(len(y)) / n
    return y * np.where(u < pico, (u / pico) ** 2, ((1 - u) / (1 - pico)) ** 1.6)


def genera():
    t = lambda d: np.arange(int(SR * d)) / SR
    S = {}
    S['barrido'] = _barrido(.42, 350, 3200)
    S['giro'] = _barrido(.5, 2600, 420, .4)
    x = t(.16)
    S['pop'] = np.sin(2 * np.pi * (420 * x + 1500 * x ** 2)) * np.exp(-x * 34)
    x = t(.6)
    g = np.sin(2 * np.pi * (48 * x + 70 * (1 - np.exp(-x * 22)) / 22)) * np.exp(-x * 7)
    r = sosfilt(butter(2, 1800, 'low', fs=SR, output='sos'), np.random.default_rng(1).normal(0, 1, len(x)))
    S['golpe'] = g + .5 * r * np.exp(-x * 45)
    x = t(.9)
    S['campana'] = sum(a * np.sin(2 * np.pi * f * x) * np.exp(-x * k) for f, a, k in
                       ((1318, 1, 5), (2637, .5, 8), (3951, .25, 12)))
    x = t(.28)
    S['trazo'] = _barrido(.28, 1800, 4200, .35)
    os.makedirs(ruta('sonidos'), exist_ok=True)
    for n, y in S.items():
        p = ruta('sonidos', n + '.wav')
        if not os.path.exists(p):
            y = y / (np.abs(y).max() + 1e-9) * .8
            wavfile.write(p, SR, np.int16(y * 32767))


def lista():
    return sorted(os.path.splitext(f)[0] for f in os.listdir(ruta('sonidos'))
                  if f.lower().endswith(('.wav', '.mp3', '.ogg', '.m4a')))


def carga(n):
    if n not in _cache:
        for f in os.listdir(ruta('sonidos')):
            if os.path.splitext(f)[0].lower() == n.lower():
                _cache[n] = lee_audio(ruta('sonidos', f))
                break
        else:
            return None
    return _cache[n]
