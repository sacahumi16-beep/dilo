"""El VAD, probado con audio sintético: sin micrófono y sin red.

Que EnergyVAD sea una función pura de tramas es lo que permite esto. Se
comprueba lo que de verdad importa: que no corte a mitad de frase, que no
confunda un clic de teclado con voz, y que rescate las fricativas sordas.
"""

import sys
import threading
import time

import numpy as np

from dilo.audio.vad import (EnergyVAD, FiltroSinPausas, FinSesion, Segmenter,
                            Segmento, zcr_por_segundo)

SR = 48000
failures = []


class CaptureFalsa:
    """Reproduce una señal como si fuera el micrófono, en tiempo real.

    Implementa solo lo que el Segmenter usa: total_samples y read_range. Eso
    permite probar la segmentación completa sin micrófono, sin red y sin
    esperar a que alguien hable.
    """

    def __init__(self, señal: np.ndarray, sample_rate: int = SR) -> None:
        self.native_rate = sample_rate
        self.effective_rate = sample_rate // 3
        self.factor = 3
        self._señal = señal
        self._pos = 0
        self._lock = threading.Lock()
        self.reproduciendo = False

    def start(self) -> None:
        self.reproduciendo = True
        threading.Thread(target=self._reproducir, daemon=True).start()

    def _reproducir(self) -> None:
        bloque = self.native_rate // 100          # 10 ms
        while self._pos < len(self._señal):
            time.sleep(0.01)
            with self._lock:
                self._pos = min(len(self._señal), self._pos + bloque)
        self.reproduciendo = False

    @property
    def total_samples(self) -> int:
        with self._lock:
            return self._pos

    def read_range(self, inicio: int, fin: int, decimar: bool = True) -> np.ndarray:
        with self._lock:
            inicio = max(0, min(inicio, self._pos))
            fin = max(inicio, min(fin, self._pos))
            trozo = self._señal[inicio:fin].copy()
        return trozo[::self.factor] if decimar else trozo


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def tramas(sig, tam):
    for i in range(0, len(sig) - tam + 1, tam):
        yield sig[i:i + tam]


def ruido(segundos, nivel=200):
    return (np.random.randn(int(SR * segundos)) * nivel).astype(np.int16)


def voz(segundos, f0=140, amp=7000):
    """Voz aproximada: fundamental con armónicos y envolvente silábica."""
    t = np.arange(int(SR * segundos)) / SR
    s = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in (1, 2, 3, 4))
    envolvente = 0.55 + 0.45 * np.sin(2 * np.pi * 4 * t)
    return (s * envolvente * amp / 2.5).astype(np.int16)


def fricativa(segundos, amp=1600):
    """Siseo de banda alta y poca energía: la -s final de 'las pruebas'.

    amp=1600 deja el RMS sobre -38 dBFS: unos 18 dB por debajo de la vocal,
    que es la caída típica de una fricativa sorda real. Cae justo en la banda
    donde el umbral de energía ya no la ve pero sigue estando claramente por
    encima del ruido de la sala, que es exactamente lo que el rescate por ZCR
    tiene que cubrir. Con amplitudes menores se confunde con el ruido y NO
    debe rescatarse.
    """
    x = np.random.randn(int(SR * segundos))
    # Diferenciar realza los agudos, que es lo que sube el ZCR.
    x = np.diff(np.concatenate([[0.0], x]))
    return (x / np.abs(x).max() * amp).astype(np.int16)


def clic():
    """Transitorio de 12 ms, como una tecla o el ratón."""
    x = np.zeros(int(SR * 0.012))
    x[0] = 1.0
    decaimiento = np.exp(-np.arange(len(x)) / (SR * 0.001))
    return (x.cumsum()[::-1] * 0 + decaimiento * 14000).astype(np.int16)


def correr(vad, señal):
    eventos = []
    for i, tr in enumerate(tramas(señal, vad.frame)):
        e = vad.feed(tr)
        if e:
            eventos.append((e, i * vad.frame / SR))
    return eventos


def _seg(i, forzado):
    return Segmento(indice=i, muestras=np.full(SR // 3, i, dtype=np.int16),
                    segundos=25.0 if forzado else 3.0, forzado=forzado,
                    motivo="forzado" if forzado else "silencio")


def probar_sonido_continuo():
    """Música en manos libres: el 20/12/2026 Dilo pegó en Claude la letra de
    una canción entera, 40 cortes por tiempo seguidos."""
    print("\n  Sonido sin pausas (música) en manos libres")
    F, P = True, False

    f = FiltroSinPausas(2)
    a, lote = f.recibir(_seg(1, P))
    check("una frase con pausa se pega al momento",
          a == "pegar" and [s.indice for s in lote] == [1], a)
    a1, _ = f.recibir(_seg(2, F))
    a2, lote = f.recibir(_seg(3, P))
    check("un corte por tiempo espera y sale junto a la pausa que lo sigue",
          a1 == "retener" and a2 == "pegar" and [s.indice for s in lote] == [2, 3],
          f"{a1}, {a2}, {[s.indice for s in lote]}")
    f.recibir(_seg(4, F))
    a, lote = f.recibir(_seg(5, F))
    check("dos cortes por tiempo seguidos son sonido continuo: no se pega nada",
          a == "continuo" and [s.indice for s in lote] == [4, 5], a)
    check("tras detectarlo no queda nada retenido", f.retenidos == [])

    f = FiltroSinPausas(2)
    f.recibir(_seg(1, F))
    check("al apagar manos libres normal, lo retenido se pega",
          [s.indice for s in f.fin_sesion(True)] == [1])
    f.recibir(_seg(2, F))
    check("al cancelar con Esc, lo retenido se tira", f.fin_sesion(False) == [])

    f = FiltroSinPausas(0)
    check("con max_forzados_seguidos = 0 se pega cada corte al momento",
          f.recibir(_seg(1, F))[0] == "pegar" and f.recibir(_seg(2, F))[0] == "pegar")

    # El worker de verdad, con la canción del log: 1 dictado real y luego
    # cortes por tiempo sin parar hasta que se apaga manos libres.
    from types import SimpleNamespace
    from dilo.__main__ import Dilo
    from dilo.config import Config
    import queue as _q

    pegados, continuos = [], []
    falso = SimpleNamespace(
        cfg=Config(), _segments=_q.Queue(), _ctx=None,
        _transcribir_e_inyectar=lambda m, ctx, continua=False: pegados.append(int(m[0])),
        _sonido_continuo=lambda lote: continuos.append([s.indice for s in lote]),
    )
    for item in ([_seg(1, P)] + [_seg(i, F) for i in range(2, 8)]
                 + [FinSesion(vaciar=False),
                    _seg(10, F), _seg(11, P), FinSesion(vaciar=True),
                    _seg(20, F), FinSesion(vaciar=True), None]):
        falso._segments.put(item)
    Dilo._worker_segmentos(falso)
    check("worker: el dictado real se pega y la canción no",
          pegados[:1] == [1] and not any(2 <= p < 10 for p in pegados), str(pegados))
    check("worker: avisa una sola vez por sesión", continuos == [[2, 3]],
          str(continuos))
    check("worker: la sesión siguiente vuelve a pegar con normalidad",
          pegados[1:] == [10, 11, 20], str(pegados))


def main():
    print()

    # --- ZCR ---
    t = np.arange(SR // 10) / SR
    grave = (np.sin(2 * np.pi * 150 * t) * 8000).astype(np.int16)
    agudo = fricativa(0.1)
    check("el ZCR distingue grave de fricativa",
          zcr_por_segundo(agudo, SR) > 3 * zcr_por_segundo(grave, SR),
          f"grave {zcr_por_segundo(grave, SR):.0f} vs fricativa {zcr_por_segundo(agudo, SR):.0f}")

    offset = grave.astype(np.float32) + 6000
    check("un offset de continua no anula el conteo",
          abs(zcr_por_segundo(offset.astype(np.int16), SR)
              - zcr_por_segundo(grave, SR)) < 60,
          "se resta la media antes de contar")

    # --- una frase entre silencios ---
    señal = np.concatenate([ruido(0.6), voz(2.0), ruido(1.5)])
    vad = EnergyVAD(sample_rate=SR)
    ev = correr(vad, señal)
    inicios = [e for e in ev if e[0] == "inicio"]
    fines = [e for e in ev if e[0] == "fin"]
    check("detecta una frase", len(inicios) == 1 and len(fines) == 1,
          f"eventos: {[(e[0], round(e[1],2)) for e in ev]}")
    if inicios:
        check("arranca cerca del comienzo real (0.6s)",
              abs(inicios[0][1] - 0.6) < 0.25, f"a los {inicios[0][1]:.2f}s")
    if fines:
        # El fin llega 900 ms DESPUÉS del último sonido, por diseño.
        check("cierra tras el silencio configurado",
              2.5 < fines[0][1] < 3.7, f"a los {fines[0][1]:.2f}s")

    # --- pausas normales del habla NO deben cortar ---
    señal = np.concatenate([
        ruido(0.5), voz(1.2), ruido(0.30), voz(1.2), ruido(0.25), voz(1.0),
        ruido(1.5),
    ])
    vad = EnergyVAD(sample_rate=SR)
    ev = correr(vad, señal)
    check("las pausas entre palabras (250-300 ms) NO parten la frase",
          len([e for e in ev if e[0] == "fin"]) == 1,
          f"{len([e for e in ev if e[0] == 'fin'])} cortes, esperaba 1")

    # --- dos frases separadas SÍ deben cortar ---
    señal = np.concatenate([ruido(0.5), voz(1.2), ruido(1.4), voz(1.2), ruido(1.4)])
    vad = EnergyVAD(sample_rate=SR)
    ev = correr(vad, señal)
    check("un silencio largo (1.4 s) SÍ separa dos frases",
          len([e for e in ev if e[0] == "fin"]) == 2,
          f"{len([e for e in ev if e[0] == 'fin'])} cortes, esperaba 2")

    # --- clics de teclado ---
    señal = np.concatenate([ruido(0.5)] + [np.concatenate([clic(), ruido(0.15)])
                                           for _ in range(8)] + [ruido(0.5)])
    vad = EnergyVAD(sample_rate=SR)
    ev = correr(vad, señal)
    check("los clics de teclado no se confunden con voz",
          not [e for e in ev if e[0] == "inicio"],
          f"eventos: {[e[0] for e in ev]}")

    # --- fricativa rescatada por ZCR ---
    vad = EnergyVAD(sample_rate=SR)
    for tr in tramas(ruido(0.5), vad.frame):
        vad.feed(tr)
    sin_zcr = EnergyVAD(sample_rate=SR, zcr_min=1e9)   # rescate desactivado
    for tr in tramas(ruido(0.5), sin_zcr.frame):
        sin_zcr.feed(tr)
    fr = fricativa(0.1)[: vad.frame]
    from dilo.audio.encode import rms_dbfs as _rms
    check("el rescate por ZCR salva la fricativa que el umbral descarta",
          vad._es_voz(fr) and not sin_zcr._es_voz(fr),
          f"fricativa a {_rms(fr):.0f} dBFS · umbral {vad.umbral_dbfs:.0f} · "
          f"listón ZCR {vad.piso_dbfs + vad.zcr_sobre_piso_db:.0f}")

    # Y el contrapeso: un siseo al nivel del ruido NO debe rescatarse, o el
    # propio ruido del micrófono mantendría la frase abierta para siempre.
    apenas = fricativa(0.1, amp=500)[: vad.frame]
    check("un siseo al nivel del ruido NO se rescata",
          not vad._es_voz(apenas), f"{_rms(apenas):.0f} dBFS")

    # --- la regla que impide solapes ---
    class FakeCapture:
        native_rate = SR
        effective_rate = 16000

    try:
        Segmenter(FakeCapture(), lambda s: None, silence_ms=400,
                  lead_ms=250, tail_ms=300)
        check("rechaza una configuración que solaparía segmentos", False)
    except ValueError as exc:
        check("rechaza una configuración que solaparía segmentos",
              "solapar" in str(exc))

    ok = Segmenter(FakeCapture(), lambda s: None, silence_ms=900,
                   lead_ms=250, tail_ms=300)
    check("acepta la configuración por defecto (250+300 < 900)", ok is not None)

    # --- el segmentador completo, reproduciendo audio en tiempo real ---
    print()
    señal = np.concatenate([
        ruido(0.6), voz(1.5), ruido(1.4),      # frase 1
        voz(1.3), ruido(1.4),                  # frase 2
        voz(1.2), ruido(1.2),                  # frase 3
    ])
    cap = CaptureFalsa(señal)
    recibidos = []
    seg = Segmenter(cap, on_segment=recibidos.append, silence_ms=900,
                    lead_ms=250, tail_ms=300, max_segment_s=25.0)
    cap.start()
    seg.start()
    fin = time.perf_counter() + len(señal) / SR + 2.0
    while time.perf_counter() < fin and cap.reproduciendo:
        time.sleep(0.05)
    seg.stop(vaciar=True)

    check("emite un segmento por frase", len(recibidos) == 3,
          f"{len(recibidos)} segmentos: "
          f"{[round(s.segundos, 2) for s in recibidos]}")
    check("los índices llegan en orden y sin huecos",
          [s.indice for s in recibidos] == list(range(1, len(recibidos) + 1)),
          f"índices: {[s.indice for s in recibidos]}")
    if recibidos:
        duraciones = [s.segundos for s in recibidos]
        check("cada segmento incluye la frase más el relleno",
              all(1.4 < d < 3.2 for d in duraciones),
              f"duraciones: {[round(d, 2) for d in duraciones]}")
        check("ninguno se marca como cortado por tiempo",
              not any(s.forzado for s in recibidos))
        check("las muestras viajan dentro del segmento",
              all(s.muestras.size > 0 for s in recibidos))

    # --- corte forzado cuando nadie calla ---
    print()
    largo = np.concatenate([ruido(0.5), voz(9.0), ruido(1.4)])
    cap = CaptureFalsa(largo)
    recibidos = []
    seg = Segmenter(cap, on_segment=recibidos.append, silence_ms=900,
                    lead_ms=250, tail_ms=300, max_segment_s=3.0)
    cap.start()
    seg.start()
    fin = time.perf_counter() + len(largo) / SR + 2.0
    while time.perf_counter() < fin and cap.reproduciendo:
        time.sleep(0.05)
    seg.stop(vaciar=True)

    check("un monólogo largo se parte en varios segmentos",
          len(recibidos) >= 3, f"{len(recibidos)} segmentos")
    forzados = [s for s in recibidos if s.forzado]
    check("los cortes por tiempo se marcan como 'la frase continúa'",
          len(forzados) >= 2,
          f"{len(forzados)} forzados de {len(recibidos)}")
    check("el último NO va marcado como forzado (ahí sí terminó)",
          recibidos and not recibidos[-1].forzado)

    probar_sonido_continuo()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
