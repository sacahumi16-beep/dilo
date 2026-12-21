"""Transcribir por trozos mientras se habla: sin micrófono y sin red.

El audio sintético se reproduce como si fuera el micrófono (más rápido que
en tiempo real) y el transcriptor es falso: devuelve cuánto audio recibió.
Se comprueba lo que importa: que corte solo en pausas, nunca a mitad de una
palabra; que el texto salga entero y en orden; que un dictado corto no se
trocee, y que si un trozo falla quien llama pueda caer al audio completo.
"""

import sys
import threading
import time

import numpy as np

from dilo.asr.base import Transcript
from dilo.asr.trozos import TranscripcionPorTrozos

SR = 48000          # tasa nativa del micrófono falso
FACTOR = 3          # se entrega a 16 kHz, como la captura real
VELOCIDAD = 6.0     # veces más rápido que el tiempo real
failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def voz(segundos, f0=140, amp=7000):
    t = np.arange(int(SR * segundos)) / SR
    s = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in (1, 2, 3, 4))
    envolvente = 0.55 + 0.45 * np.sin(2 * np.pi * 4 * t)
    return (s * envolvente * amp / 2.5).astype(np.int16)


def silencio(segundos, nivel=60):
    return (np.random.randn(int(SR * segundos)) * nivel).astype(np.int16)


class MicFalso:
    """Lo que TranscripcionPorTrozos usa de AudioCapture, nada más."""

    def __init__(self, señal):
        self.native_rate = SR
        self.factor = FACTOR
        self._señal = señal
        self._pos = 0
        self._lock = threading.Lock()
        self.terminado = threading.Event()

    def start(self):
        threading.Thread(target=self._reproducir, daemon=True).start()

    def _reproducir(self):
        bloque = SR // 100
        while self._pos < len(self._señal):
            time.sleep(0.01 / VELOCIDAD)
            with self._lock:
                self._pos = min(len(self._señal), self._pos + bloque)
        self.terminado.set()

    def indice_desde(self, t_start, preroll_ms=0):
        with self._lock:
            return 0 if self._pos else None

    @property
    def total_samples(self):
        with self._lock:
            return self._pos

    def read_range(self, inicio, fin, decimar=True):
        with self._lock:
            inicio = max(0, min(inicio, self._pos))
            fin = max(inicio, min(fin, self._pos))
            trozo = self._señal[inicio:fin].copy()
        return trozo[::FACTOR] if decimar else trozo


def correr(señal, transcribir, min_trozo_s=6.0):
    mic = MicFalso(señal)
    cortes_vistos = []

    tr = TranscripcionPorTrozos(mic, transcribir, 0.0, sample_rate=SR // FACTOR,
                                min_trozo_s=min_trozo_s, pausa_ms=500)
    orig = tr._enviar

    def espiar(ini, fin):
        cortes_vistos.append(fin)
        orig(ini, fin)
    tr._enviar = espiar
    mic.start()
    mic.terminado.wait(timeout=30)
    time.sleep(0.05)
    tr.cerrar(mic.total_samples)
    return tr, cortes_vistos


def segundos_recibidos(m):
    return Transcript(text=f"[{m.size / (SR // FACTOR):.1f}]", model="falso",
                      cost_usd=0.001)


def main():
    print()
    np.random.seed(7)

    # Un dictado de ~22 s con pausas de 0,8 s entre frases.
    partes = [silencio(0.3), voz(4), silencio(0.8), voz(4), silencio(0.8),
              voz(3), silencio(0.8), voz(5), silencio(0.8), voz(2.5), silencio(0.2)]
    señal = np.concatenate(partes)
    total_s = len(señal) / SR

    tr, cortes = correr(señal, segundos_recibidos)
    r = tr.resultado()
    check("un dictado largo se corta mientras se habla",
          r is not None and tr.trozos_enviados >= 2,
          f"{tr.trozos_enviados} trozos enviados antes de soltar")
    piezas = [float(p.strip("[]")) for p in r.text.split()] if r else []
    check("el texto sale entero y en orden, un pedazo por trozo",
          len(piezas) == tr.trozos_enviados + 1, r.text if r else "")
    check("entre todos los trozos está todo el audio",
          abs(sum(piezas) - total_s) < 0.3,
          f"{sum(piezas):.1f} s de {total_s:.1f} s")
    check("cada trozo (menos el último) tiene al menos 6 s",
          all(p >= 5.9 for p in piezas[:-1]), str(piezas))
    # Cortar en una pausa: alrededor del corte no hay voz.
    en_silencio = all(np.abs(señal[max(0, c - 2400):c + 2400]).max() < 1000
                      for c in cortes)
    check("todos los cortes caen dentro de una pausa, nunca en una palabra",
          bool(cortes) and en_silencio, f"cortes en {[round(c / SR, 2) for c in cortes]} s")
    check("el costo es la suma de los trozos",
          abs(r.cost_usd - 0.001 * len(piezas)) < 1e-9, f"{r.cost_usd}")

    # Corto: nada que trocear, se transcribe entero como siempre.
    corto = np.concatenate([silencio(0.3), voz(3), silencio(0.8), voz(2), silencio(0.2)])
    tr, _ = correr(corto, segundos_recibidos)
    check("un dictado corto no se trocea (resultado None = transcribir entero)",
          tr.resultado() is None)

    # Sin pausas: tampoco se corta, aunque sea largo.
    seguido = np.concatenate([silencio(0.3), voz(14), silencio(0.2)])
    tr, _ = correr(seguido, segundos_recibidos)
    check("sin pausas no se corta, por largo que sea", tr.resultado() is None)

    # Un trozo falla: resultado() lanza y quien llama cae al audio entero.
    llamadas = []

    def falla_el_primero(m):
        llamadas.append(m.size)
        if len(llamadas) == 1:
            raise TimeoutError("el servidor tardó demasiado")
        return segundos_recibidos(m)
    tr, _ = correr(señal, falla_el_primero)
    try:
        tr.resultado()
        lanzo = False
    except TimeoutError:
        lanzo = True
    check("si un trozo falla, resultado() lo avisa para caer al audio entero", lanzo)

    # Cancelado: descartar no espera a la red ni deja hilos colgados.
    lento = lambda m: (time.sleep(2), segundos_recibidos(m))[1]
    tr, _ = correr(señal, lento)
    t = time.perf_counter()
    tr.descartar()
    check("descartar un dictado cancelado es inmediato",
          time.perf_counter() - t < 0.2, f"{(time.perf_counter() - t) * 1000:.0f} ms")

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
