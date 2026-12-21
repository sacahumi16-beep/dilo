"""Detección de voz y segmentación por silencios, para el modo manos libres.

**Por qué VAD por energía y no Silero.** Silero es más preciso con relación
señal-ruido baja, micrófono lejano o ruido de bar. Nada de eso aplica aquí: el
usuario tiene un Yeti Orb de cerca, y Dilo ya pausa la reproducción antes de
grabar, que elimina el interferente más difícil. A cambio, Silero traería
onnxruntime: ~45 MB en disco y una DLL nativa cargada en proceso, en un
programa cuyo modo de fallo característico ha sido «funcionó un rato y después
nada». La asimetría decide: si este VAD corta pronto o tarde, la costura cae en
un sitio raro pero el texto llega completo y en orden; la precisión de Silero
compraría costuras más bonitas, no corrección.

Queda el hueco por si decepciona: `EnergyVAD` es una función pura de tramas,
sin hilos ni audio propio, así que sustituirla es cambiar una clase.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import numpy as np

from .. import log
from ..context.window import WindowContext
from .encode import rms_dbfs


@dataclass
class Segmento:
    indice: int
    muestras: np.ndarray          # ya decimadas a la tasa del ASR
    segundos: float
    forzado: bool                 # cortado por tiempo: la frase CONTINÚA
    motivo: str                   # "silencio" | "forzado" | "cierre"
    ctx: WindowContext = field(default_factory=WindowContext)


def zcr_por_segundo(trama: np.ndarray, sample_rate: int) -> float:
    """Cruces por cero por segundo.

    Se resta la media antes de contar: un offset de continua —que algunas
    interfaces tienen— anularía el conteo por completo. Y se normaliza por
    segundo, no por muestra, para no depender de la frecuencia de muestreo.
    """
    if trama.size < 2:
        return 0.0
    x = trama.astype(np.float32)
    x -= x.mean()
    cruces = int(np.count_nonzero(np.diff(np.signbit(x))))
    return cruces * sample_rate / trama.size


class EnergyVAD:
    """Decide voz/silencio trama a trama. Sin hilos, sin estado global.

    Que sea una función pura de tramas es lo que la hace probable sin
    micrófono y sin red, que es justo lo que costó verificar en las otras
    partes de este proyecto.
    """

    def __init__(
        self,
        sample_rate: int = 48000,
        frame_ms: int = 20,
        silence_ms: int = 900,
        speech_frames: int = 3,
        noise_margin_db: float = 9.0,
        umbral_minimo_dbfs: float = -55.0,
        zcr_min: float = 2500.0,
        zcr_sobre_piso_db: float = 3.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame = max(1, int(sample_rate * frame_ms / 1000))
        self.silence_frames = max(1, int(silence_ms / frame_ms))
        self.speech_frames = speech_frames
        self.noise_margin_db = noise_margin_db
        self.umbral_minimo_dbfs = umbral_minimo_dbfs
        self.zcr_min = zcr_min
        self.zcr_sobre_piso_db = zcr_sobre_piso_db
        self.reset()

    def reset(self) -> None:
        self.piso_dbfs = -60.0
        self._calibrando: list[float] = []
        self.en_voz = False
        self._seguidas_voz = 0
        self._seguidas_silencio = 0
        self.tramas = 0

    @property
    def umbral_dbfs(self) -> float:
        return max(self.piso_dbfs + self.noise_margin_db, self.umbral_minimo_dbfs)

    def _es_voz(self, trama: np.ndarray) -> bool:
        nivel = rms_dbfs(trama)
        if nivel >= self.umbral_dbfs:
            return True
        # Rescate por cruces por cero: las fricativas sordas (la -s final de
        # «las pruebas») están 15-25 dB por debajo de la vocal, así que no
        # llegan al umbral de voz ni de lejos. Sin esto el corte cae justo
        # encima de la -s.
        #
        # El listón se mide SOBRE EL PISO DE RUIDO, no bajo el umbral de voz:
        # basta con que la fricativa se oiga por encima del ruido de la sala.
        # Medirlo contra el umbral dejaba el rescate demasiado alto para que
        # sirviera de algo. Se sigue exigiendo estar por encima del piso, o el
        # siseo del propio micrófono pasaría por voz.
        if nivel >= self.piso_dbfs + self.zcr_sobre_piso_db:
            return zcr_por_segundo(trama, self.sample_rate) >= self.zcr_min
        return False

    def feed(self, trama: np.ndarray) -> str | None:
        """Devuelve "inicio", "fin" o None."""
        self.tramas += 1
        nivel = rms_dbfs(trama)

        # Piso de ruido adaptativo. Las primeras 15 tramas (300 ms) son
        # pre-voz: presionar el acorde siempre precede a hablar.
        if len(self._calibrando) < 15:
            self._calibrando.append(nivel)
            if len(self._calibrando) == 15:
                medido = float(np.median(self._calibrando))
                # Acotado: una calibración mala no puede desactivar el VAD.
                self.piso_dbfs = min(medido, -40.0)
            return None

        voz = self._es_voz(trama)

        if not voz and not self.en_voz:
            # Baja rápido y sube despacio: sigue al ventilador cuando arranca,
            # pero una sílaba suelta no arrastra el piso hacia arriba.
            k = 0.05 if nivel < self.piso_dbfs else 0.01
            self.piso_dbfs += (nivel - self.piso_dbfs) * k

        if voz:
            self._seguidas_voz += 1
            self._seguidas_silencio = 0
            # Entrar exige varias tramas seguidas: es lo que descarta los clics
            # de teclado y ratón, transitorios de 10-20 ms con factor de cresta
            # enorme que un umbral simple deja pasar siempre.
            if not self.en_voz and self._seguidas_voz >= self.speech_frames:
                self.en_voz = True
                return "inicio"
        else:
            self._seguidas_voz = 0
            if self.en_voz:
                self._seguidas_silencio += 1
                if self._seguidas_silencio >= self.silence_frames:
                    self.en_voz = False
                    return "fin"
        return None


@dataclass
class FinSesion:
    """Marca en la cola de segmentos: manos libres se apagó.

    Sin ella, un corte por tiempo retenido se quedaría esperando a la sesión
    siguiente y acabaría pegado en otra ventana, minutos después.
    """
    vaciar: bool


class FiltroSinPausas:
    """Decide si lo que oye manos libres es alguien dictando o música.

    Señal: las pausas. Dictando, en 25 s siempre hay al menos una pausa de
    0,9 s (respirar, pensar); una canción o un video casi nunca la tienen. El
    20/12/2026 una canción produjo 40 cortes por tiempo seguidos y Dilo pegó
    la letra entera en Claude, además de aprender de ella una ficha de estilo.

    Por eso un corte por tiempo no se pega al momento: se RETIENE hasta ver en
    qué acaba. Si lo sigue una pausa natural, era voz y sale todo en orden.
    Si se acumulan `maximo` cortes seguidos, es sonido continuo y no se pega
    nada. Cuesta un retraso de hasta `max_segment_s` en el caso raro de
    dictar 25 s sin respirar, a cambio de no pegar nunca una canción.

    Sin hilos ni red: devuelve qué hacer y quien la usa lo hace.
    """

    def __init__(self, maximo: int = 2) -> None:
        self.maximo = maximo
        self.retenidos: list[Segmento] = []

    def recibir(self, seg: Segmento) -> tuple[str, list[Segmento]]:
        """Devuelve ("pegar", segmentos en orden), ("retener", []) o
        ("continuo", todo lo retenido incluido este)."""
        if self.maximo <= 0:
            return "pegar", [seg]
        if seg.forzado:
            self.retenidos.append(seg)
            if len(self.retenidos) >= self.maximo:
                lote, self.retenidos = self.retenidos, []
                return "continuo", lote
            return "retener", []
        lote, self.retenidos = self.retenidos + [seg], []
        return "pegar", lote

    def fin_sesion(self, vaciar: bool) -> list[Segmento]:
        """Lo retenido que hay que pegar al apagar manos libres: todo si se
        vacía (apagado normal), nada si el usuario canceló con Esc."""
        lote, self.retenidos = self.retenidos, []
        return lote if vaciar else []


class Segmenter:
    """Corta el audio en frases y las entrega en orden.

    Las MUESTRAS se copian del anillo en el momento del corte y viajan dentro
    del Segmento. Si en la cola viajaran marcas de tiempo, un worker atascado
    dejaría que el anillo diera la vuelta y ese audio ya no existiría.
    """

    def __init__(
        self,
        capture,
        on_segment,
        frame_ms: int = 20,
        silence_ms: int = 900,
        lead_ms: int = 250,
        tail_ms: int = 300,
        max_segment_s: float = 25.0,
        min_speech_ms: int = 250,
    ) -> None:
        # lead + tail < silence garantiza que dos ventanas nunca se solapen, y
        # por tanto que ninguna palabra se duplique entre segmentos.
        if lead_ms + tail_ms >= silence_ms:
            raise ValueError(
                f"lead_ms + tail_ms ({lead_ms}+{tail_ms}) debe ser menor que "
                f"silence_ms ({silence_ms}), o los segmentos se solaparían"
            )
        self.capture = capture
        self.on_segment = on_segment
        self.frame_ms = frame_ms
        self.lead_ms = lead_ms
        self.tail_ms = tail_ms
        self.max_segment_s = max_segment_s
        self.min_speech_ms = min_speech_ms
        self.silence_ms = silence_ms

        self._vad = EnergyVAD(
            sample_rate=capture.native_rate, frame_ms=frame_ms,
            silence_ms=silence_ms,
        )
        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()
        self._indice = 0
        self.segmentos_emitidos = 0
        self.ultima_voz = time.perf_counter()

    # --- ciclo de vida ------------------------------------------------------

    def start(self) -> None:
        self._parar.clear()
        self._vad.reset()
        self._indice = 0
        self.ultima_voz = time.perf_counter()
        self._hilo = threading.Thread(target=self._bucle, name="dilo-vad",
                                      daemon=True)
        self._hilo.start()

    def stop(self, vaciar: bool = True) -> None:
        """`vaciar=True` emite lo que quede grabado. Se usa SIEMPRE salvo en
        una cancelación explícita del usuario: descartar audio ya hablado por
        un error ajeno sería perder texto dictado."""
        self._vaciar = vaciar
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=3.0)
            self._hilo = None

    # --- bucle --------------------------------------------------------------

    def _bucle(self) -> None:
        sr = self.capture.native_rate
        tam = self._vad.frame
        cursor = self.capture.total_samples      # arrancamos en el presente
        inicio_voz = 0
        fin_voz = 0
        self._vaciar = True

        while not self._parar.is_set():
            disponible = self.capture.total_samples
            if disponible - cursor < tam:
                time.sleep(self.frame_ms / 2000.0)
                continue

            trama = self.capture.read_range(cursor, cursor + tam, decimar=False)
            if trama.size < tam:
                time.sleep(self.frame_ms / 2000.0)
                continue

            evento = self._vad.feed(trama)
            if evento == "inicio":
                inicio_voz = cursor
                self.ultima_voz = time.perf_counter()
            elif evento == "fin":
                fin_voz = cursor
                self._emitir(inicio_voz, fin_voz, sr, "silencio", False)
            elif self._vad.en_voz:
                self.ultima_voz = time.perf_counter()
                # Corte forzado: alguien lee en voz alta y no calla nunca.
                if (cursor - inicio_voz) / sr >= self.max_segment_s:
                    self._emitir(inicio_voz, cursor, sr, "forzado", True)
                    inicio_voz = cursor
                    self._vad._seguidas_silencio = 0

            cursor += tam

        # Al parar, si quedaba voz abierta se emite: nunca se tira audio hablado.
        if getattr(self, "_vaciar", True) and self._vad.en_voz:
            self._emitir(inicio_voz, self.capture.total_samples, sr, "cierre", False)

    def _emitir(self, inicio: int, fin: int, sr: int, motivo: str,
                forzado: bool) -> None:
        pad_ini = int(sr * self.lead_ms / 1000)
        pad_fin = int(sr * self.tail_ms / 1000)
        muestras = self.capture.read_range(inicio - pad_ini, fin + pad_fin)
        if muestras.size == 0:
            return
        duracion = muestras.size / self.capture.effective_rate
        if duracion * 1000 < self.min_speech_ms:
            return

        self._indice += 1
        self.segmentos_emitidos += 1
        seg = Segmento(
            indice=self._indice, muestras=muestras, segundos=duracion,
            forzado=forzado, motivo=motivo,
        )
        log.write(f"vad: segmento {seg.indice} · {duracion:.1f}s · {motivo}"
                  + (" (la frase continúa)" if forzado else ""))
        try:
            self.on_segment(seg)
        except Exception as exc:
            log.write(f"vad: el consumidor falló — {exc}")
