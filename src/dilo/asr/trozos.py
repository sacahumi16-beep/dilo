"""Transcribir un dictado largo mientras se sigue hablando.

Medido sobre 45 dictados reales en Mac (20/12/2026): de los 3,3 s que pasan
de media entre soltar la tecla y ver el texto, 2,6 s son la transcripción, y
crece con el largo del audio. Los dictados de más de 12 s esperaban 2,8 s
solo por ella. Pero casi todo ese audio ya estaba grabado mucho antes de
soltar.

Así que, con la tecla todavía pulsada, cada vez que hay una pausa natural y
ya van al menos `min_trozo_s`, se corta en el MEDIO de la pausa y ese trozo
se manda a transcribir en segundo plano. Al soltar solo falta el último
trozo, que es corto. Los textos se juntan en orden y el resto del camino
(pulido, filtros, pegado) no cambia: el pulido sigue viendo el texto entero.

Cortar en mitad de una pausa es lo que evita partir palabras: es el mismo
detector de pausas del manos libres (`EnergyVAD`), solo que con un silencio
más corto, porque aquí nada se pega por trozos y no hace falta esperar a que
termine una frase.

Los trozos se transcriben de uno en uno (`max_paralelo=1`): OpenRouter
aparta crédito por cada petición en curso, y con poco saldo varias a la vez
dan 402 aunque haya dinero (pasó el 21/12/2026 con US$4 disponibles).

Si algo falla en un trozo, `resultado()` lanza la excepción y quien llama
transcribe el audio completo, como siempre. Trocear nunca puede perder texto,
como mucho no ahorra nada.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

import numpy as np

from .. import log
from ..audio.encode import has_speech, looks_hallucinated
from ..audio.vad import EnergyVAD
from .base import Transcript


class TranscripcionPorTrozos:
    """Corta en pausas mientras se graba y transcribe cada trozo aparte.

    Ciclo: se crea al empezar a grabar, `cerrar()` al soltar la tecla (rápido,
    desde el hilo de eventos) y `resultado()` después, en el hilo que procesa
    (espera a la red). `descartar()` si el dictado se cancela.
    """

    def __init__(
        self,
        capture,
        transcribir: Callable[[np.ndarray], Transcript],
        t_start: float,
        preroll_ms: int = 0,
        *,
        sample_rate: int = 16000,
        min_trozo_s: float = 6.0,
        pausa_ms: int = 400,
        frame_ms: int = 20,
        max_paralelo: int = 1,
    ) -> None:
        self.capture = capture
        self._transcribir = transcribir
        self._t_start = t_start
        self._preroll_ms = preroll_ms
        self.sample_rate = sample_rate
        self.min_trozo_s = min_trozo_s
        self.pausa_ms = pausa_ms
        self.frame_ms = frame_ms

        self._pool = ThreadPoolExecutor(max_workers=max_paralelo,
                                        thread_name_prefix="dilo-trozo")
        self._futuros: list[Future] = []
        self._segundos: list[float] = []
        self._inicio_trozo: int | None = None
        self._resto: np.ndarray | None = None
        # Para el registro: dónde vio pausas (s desde el inicio) y el piso
        # de ruido. Sin esto, «no cortó» no se puede distinguir de «no hubo
        # pausas».
        self._pausas: list[float] = []
        self._piso: float | None = None
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, name="dilo-trozos",
                                      daemon=True)
        self._hilo.start()

    # --- mientras se habla -------------------------------------------------

    def _bucle(self) -> None:
        sr = self.capture.native_rate
        # El micrófono puede tardar unos milisegundos en entregar el primer
        # bloque: hasta entonces no se sabe dónde empieza el audio.
        inicio = None
        while not self._parar.is_set():
            inicio = self.capture.indice_desde(self._t_start, self._preroll_ms)
            if inicio is not None:
                break
            time.sleep(0.01)
        if inicio is None:
            return
        self._inicio_trozo = inicio

        # El detector mira el audio ya bajado a la tasa del ASR (16 kHz), no
        # el crudo del micrófono (48 kHz). Es lo que se midió sobre dictados
        # reales, y en vivo hace falta: a 48 kHz el siseo agudo de la sala
        # pasa el rescate de fricativas por cruces por cero y las pausas
        # parecen voz. El 21/12/2026, en vivo, el primer corte de un dictado
        # de 22 s llegó a los 21,8 s; el mismo detector a 16 kHz veía pausas
        # cada pocos segundos en otro dictado de la misma persona.
        factor = max(1, int(getattr(self.capture, "factor", 1)))
        vad = EnergyVAD(sample_rate=self.sample_rate, frame_ms=self.frame_ms,
                        silence_ms=self.pausa_ms)
        trama_nativa = vad.frame * factor
        bloque = trama_nativa * 5                 # 100 ms: el filtro de bajar
        media_pausa = int(sr * self.pausa_ms / 2000)  # de tasa necesita margen
        cursor = inicio
        while not self._parar.is_set():
            if self.capture.total_samples - cursor < bloque:
                time.sleep(self.frame_ms / 2000.0)
                continue
            audio = self.capture.read_range(cursor, cursor + bloque)
            if audio.size < vad.frame * 5:
                time.sleep(self.frame_ms / 2000.0)
                continue
            for j in range(5):
                trama = audio[j * vad.frame:(j + 1) * vad.frame]
                fin_trama = cursor + (j + 1) * trama_nativa
                # "fin" llega tras `pausa_ms` de silencio: el corte va a la
                # mitad, con silencio a los dos lados.
                if vad.feed(trama) != "fin":
                    continue
                corte = fin_trama - media_pausa
                self._pausas.append((corte - inicio) / sr)
                if (corte - self._inicio_trozo) / sr >= self.min_trozo_s:
                    self._enviar(self._inicio_trozo, corte)
                    self._inicio_trozo = corte
            cursor += bloque
            self._piso = vad.piso_dbfs

    def _enviar(self, inicio: int, fin: int) -> None:
        muestras = self.capture.read_range(inicio, fin)
        self._segundos.append(muestras.size / self.sample_rate)
        self._futuros.append(self._pool.submit(self._trozo, muestras))

    def _trozo(self, muestras: np.ndarray) -> Transcript | None:
        """Un trozo sin voz o que el modelo rellena con basura no aporta
        nada: se queda fuera en vez de colarse en mitad del dictado."""
        if muestras.size < int(0.35 * self.sample_rate):
            return None
        hay_voz, _ = has_speech(muestras)
        if not hay_voz:
            return None
        t = self._transcribir(muestras)
        if t.text and looks_hallucinated(t.text):
            log.write(f"trozos: un trozo parecía alucinación, fuera: {t.text[:60]!r}")
            return None
        return t

    # --- al soltar ---------------------------------------------------------

    @property
    def trozos_enviados(self) -> int:
        return len(self._futuros)

    def cerrar(self, fin: int) -> None:
        """Deja de trocear y guarda el último trozo. No espera a la red."""
        self._parar.set()
        self._hilo.join(timeout=1.0)
        if self._futuros and self._inicio_trozo is not None:
            self._resto = self.capture.read_range(self._inicio_trozo, fin)
        elif self._inicio_trozo is not None:
            dur = (fin - self._inicio_trozo) / self.capture.native_rate
            if dur >= 2 * self.min_trozo_s:
                log.write(f"trozos: ningún corte en {dur:.1f} s · {self._diagnostico()}")

    def _diagnostico(self) -> str:
        pausas = ", ".join(f"{p:.1f}" for p in self._pausas[:12]) or "ninguna"
        piso = f"{self._piso:.0f} dBFS" if self._piso is not None else "?"
        return f"pausas vistas en {pausas} s · piso {piso}"

    def resultado(self) -> Transcript | None:
        """El texto de todo el dictado, o None si no hubo ningún corte (y
        entonces se transcribe entero como siempre). Lanza la excepción del
        primer trozo que falle."""
        if not self._futuros:
            self._pool.shutdown(wait=False)
            return None
        t0 = time.perf_counter()
        try:
            # El último trozo aquí mismo, mientras terminan los anteriores.
            ultimo = self._trozo(self._resto) if self._resto is not None else None
            espera_previos = time.perf_counter()
            partes = [f.result() for f in self._futuros] + [ultimo]
        finally:
            self._pool.shutdown(wait=False, cancel_futures=True)
        total = time.perf_counter() - t0
        hechas = [p for p in partes if p is not None and p.text.strip()]
        resto_s = (self._resto.size / self.sample_rate) if self._resto is not None else 0.0
        log.write(f"trozos: {len(self._futuros)} transcritos mientras hablabas "
                  f"({', '.join(f'{s:.1f}' for s in self._segundos)} s) · al soltar "
                  f"quedaban {resto_s:.1f} s · esperé "
                  f"{(time.perf_counter() - espera_previos) * 1000:.0f} ms a los anteriores"
                  f" · {self._diagnostico()}")
        return Transcript(
            text=" ".join(p.text.strip() for p in hechas),
            model=hechas[-1].model if hechas else "",
            cost_usd=sum(p.cost_usd or 0.0 for p in hechas),
            latency_s=total,
            encode_ms=ultimo.encode_ms if ultimo is not None else 0.0,
        )

    def descartar(self) -> None:
        """Dictado cancelado: nada de esto se usa."""
        self._parar.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
