"""Captura de audio con buffer circular y pre-roll.

Dos decisiones que importan y que costaron descubrir:

**WASAPI, no MME.** PortAudio elige MME por defecto, que es la API de audio
legacy de Windows. MME entrega muestras, pero pasa por una capa de
compatibilidad que no abre el endpoint del dispositivo de verdad: el LED del
micrófono no cambia y Windows no muestra el indicador de "micrófono en uso".
Para el usuario eso se ve exactamente igual que una app rota. WASAPI abre el
dispositivo real.

**Apertura bajo demanda.** El micrófono se abre al presionar la tecla y se
cierra unos segundos después. Mantenerlo abierto siempre daría un pre-roll
perfecto, pero deja el LED encendido de forma permanente y es peor para la
privacidad. Como compensación, tras un dictado el stream queda abierto unos
segundos: los dictados seguidos sí tienen pre-roll completo y cero latencia
de apertura.

**En macOS, 16 kHz directos.** Core Audio convierte la frecuencia él solo:
se pide el micrófono a 16 kHz y llegan 16 kHz, sin decimar en Python. WASAPI
en modo compartido no lo hace, por eso en Windows se captura a la frecuencia
nativa y se decima aquí. Si un aparato no acepta 16 kHz, se reintenta a su
frecuencia nativa, como en Windows.
"""

from __future__ import annotations

import sys
import threading
import time

import numpy as np
import sounddevice as sd

PREFERRED_HOST_APIS = ("Windows WASAPI", "Windows WDM-KS", "Windows DirectSound", "MME")

_MAC = sys.platform == "darwin"


def _host_api_name(index: int) -> str:
    try:
        return sd.query_hostapis(index)["name"]
    except Exception:
        return "?"


def resolve_candidates(name: str = "") -> list[int]:
    """Dispositivos de entrada candidatos, del mejor al peor.

    Devuelve una lista y no un índice único a propósito: los índices de
    PortAudio se reordenan cuando se refresca la lista de dispositivos, y un
    micrófono puede estar ocupado por otra aplicación. Abrir es la única forma
    de saber cuál sirve de verdad.
    """
    devices = sd.query_devices()
    inputs = [(i, d) for i, d in enumerate(devices) if d["max_input_channels"] > 0]
    if not inputs:
        raise ValueError("macOS no reporta ningún micrófono" if _MAC
                         else "Windows no reporta ningún micrófono")

    if name:
        needle = name.lower()
        matches = [(i, d) for i, d in inputs if needle in d["name"].lower()]
        if not matches:
            raise ValueError(f"No encontré un micrófono que contenga {name!r}")
    else:
        default_idx = sd.default.device[0]
        target = devices[default_idx]["name"] if default_idx is not None else None
        matches = []
        if target:
            # Cada host API trunca el nombre distinto ("Microphone Array
            # (Realtek(R) Au" en MME), así que comparamos por prefijo.
            stem = target.split("(")[0].strip().lower()
            matches = [(i, d) for i, d in inputs
                       if d["name"].split("(")[0].strip().lower() == stem]
        if not matches:
            matches = inputs

    ranked = sorted(
        matches,
        key=lambda pair: (
            PREFERRED_HOST_APIS.index(_host_api_name(pair[1]["hostapi"]))
            if _host_api_name(pair[1]["hostapi"]) in PREFERRED_HOST_APIS
            else len(PREFERRED_HOST_APIS)
        ),
    )
    return [i for i, _ in ranked]


def resolve_device(name: str = "") -> int | None:
    candidates = resolve_candidates(name)
    return candidates[0] if candidates else None


def describe_device(index: int | None) -> str:
    if index is None:
        return "(sin abrir todavía)"
    try:
        d = sd.query_devices(index, kind="input")
    except Exception:
        return f"dispositivo {index}"
    return (f"{d['name']} vía {_host_api_name(d['hostapi'])} "
            f"@ {d['default_samplerate']:.0f} Hz")


def decimate(x: np.ndarray, factor: int) -> np.ndarray:
    """Baja la frecuencia de muestreo con filtro anti-aliasing.

    Tomar una de cada N muestras sin filtrar pliega todo lo que esté por
    encima de la nueva Nyquist sobre la banda de voz, y el ASR lo nota.
    """
    if factor <= 1:
        return x.astype(np.int16)
    taps = 32 * factor + 1
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(n / factor) * np.hamming(taps)
    h /= h.sum()
    y = np.convolve(x.astype(np.float32), h, mode="same")[::factor]
    return np.clip(y, -32768, 32767).astype(np.int16)


class AudioCapture:
    def __init__(
        self,
        sample_rate: int = 16000,
        ring_seconds: int = 150,
        device: str | int | None = None,
        blocksize: int = 512,
        mode: str = "on_demand",
        idle_close_s: float = 8.0,
    ) -> None:
        self.sample_rate = sample_rate          # el que entregamos al ASR
        if isinstance(device, (list, tuple)):
            self.candidates = list(device)
        elif device is None:
            self.candidates = resolve_candidates("")
        else:
            self.candidates = [device]
        self.device: int | None = self.candidates[0] if self.candidates else None
        self.mode = mode
        self.idle_close_s = idle_close_s
        self.last_error: str | None = None
        self.level = 0.0
        self.open_ms = 0.0
        self._base_blocksize = blocksize
        self._ring_seconds = ring_seconds

        self._configure(self.device)
        self._capacity = self.native_rate * ring_seconds
        self._buf = np.zeros(self._capacity, dtype=np.int16)
        self._write = 0
        self._total = 0
        self._t0: float | None = None
        self._lock = threading.Lock()          # protege el buffer circular
        # Protege abrir/cerrar. Sin esto hay una carrera real: el timer de
        # cierre empieza a correr, presionas la tecla, ensure_open() cancela el
        # timer demasiado tarde y crea un stream nuevo que el close() en vuelo
        # cierra acto seguido. Efecto: funciona un rato y luego nunca más.
        # Orden de adquisición siempre _io_lock -> _lock, nunca al revés.
        self._io_lock = threading.RLock()
        self._stream: sd.InputStream | None = None
        self._close_timer: threading.Timer | None = None
        self._generation = 0                   # invalida cierres obsoletos

    # --- configuración por dispositivo --------------------------------------

    def _configure(self, index: int | None, nativa: bool = False) -> None:
        """Fija frecuencia nativa y factor de decimación para un dispositivo.

        WASAPI en modo compartido solo acepta la frecuencia nativa, así que
        capturamos ahí y decimamos nosotros. En macOS se pide directamente la
        de salida (Core Audio convierte), salvo que `nativa` diga lo contrario.
        """
        try:
            info = sd.query_devices(index, kind="input")
            native = int(info["default_samplerate"])
        except Exception:
            native = self.sample_rate
        if _MAC and not nativa:
            native = self.sample_rate
        self.native_rate = native
        self.factor = max(1, native // self.sample_rate)
        self.effective_rate = native // self.factor
        self.blocksize = self._base_blocksize * self.factor

    # --- ciclo de vida ------------------------------------------------------

    @property
    def is_open(self) -> bool:
        stream = self._stream
        return stream is not None and stream.active

    def start(self) -> None:
        if self.mode == "always_on":
            self.ensure_open()

    def ensure_open(self) -> float:
        """Abre el stream si hace falta. Devuelve cuánto tardó, en ms.

        Recorre los candidatos porque el índice del mejor dispositivo puede
        haber cambiado, o estar ocupado por otra aplicación.
        """
        with self._io_lock:
            self._generation += 1
            if self._close_timer is not None:
                self._close_timer.cancel()
                self._close_timer = None

            # `stream.active` en False significa que el driver lo tumbó por su
            # cuenta (el dispositivo se desconectó, o Windows lo reclamó).
            # Reabrir es la única salida; reutilizarlo daría silencio eterno.
            if self._stream is not None:
                if self._stream.active:
                    return 0.0
                self._shutdown_stream()

            t0 = time.perf_counter()
            errors: list[str] = []
            # En macOS cada aparato se prueba primero a 16 kHz y, si no lo
            # acepta, a su frecuencia nativa. En Windows, solo a la nativa.
            intentos = [(i, nat) for i in self.candidates
                        for nat in ((False, True) if _MAC else (False,))]
            for index, nativa in intentos:
                self._configure(index, nativa)
                needed = self.native_rate * self._ring_seconds
                if needed != self._capacity:
                    self._capacity = needed
                    self._buf = np.zeros(needed, dtype=np.int16)
                with self._lock:
                    self._write = 0
                    self._total = 0
                    self._t0 = None
                try:
                    stream = sd.InputStream(
                        samplerate=self.native_rate,
                        channels=1,
                        dtype="int16",
                        blocksize=self.blocksize,
                        device=index,
                        callback=self._callback,
                    )
                    stream.start()
                except Exception as exc:
                    errors.append(f"{describe_device(index)}: {_brief(exc)}")
                    continue
                self._stream = stream
                self.device = index
                self.open_ms = (time.perf_counter() - t0) * 1000
                return self.open_ms

            raise RuntimeError(
                "Ningún micrófono se pudo abrir:\n    " + "\n    ".join(errors)
            )

    def release(self) -> None:
        """Programa el cierre. No cierra de inmediato: así los dictados
        seguidos reutilizan el stream y conservan el pre-roll."""
        if self.mode == "always_on":
            return
        with self._io_lock:
            if self._close_timer is not None:
                self._close_timer.cancel()
            generation = self._generation
            # El cierre lleva pegada la generación en la que se programó. Si
            # para cuando dispare ya hubo otro ensure_open(), la generación no
            # coincide y el cierre se descarta en vez de matar un stream nuevo.
            self._close_timer = threading.Timer(
                self.idle_close_s, self._close_if_current, args=(generation,)
            )
            self._close_timer.daemon = True
            self._close_timer.start()

    def _close_if_current(self, generation: int) -> None:
        with self._io_lock:
            if generation != self._generation:
                return
            self.close()

    def _shutdown_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def close(self) -> None:
        with self._io_lock:
            self._generation += 1
            if self._close_timer is not None:
                self._close_timer.cancel()
                self._close_timer = None
            self._shutdown_stream()
            self.level = 0.0

    stop = close

    def cambiar_candidatos(self, candidatos: list[int]) -> None:
        """Otro micrófono, con Dilo en marcha (desde la ventana).

        Cierra el stream que hubiera abierto, así el siguiente `ensure_open()`
        ya abre el nuevo; en `always_on` se abre en el acto. Dilo solo lo llama
        sin dictado en curso: cerrar aquí a mitad de una grabación la cortaría.
        """
        with self._io_lock:
            self.candidates = list(candidatos)
            self.device = self.candidates[0] if self.candidates else None
            self.close()
        if self.mode == "always_on":
            self.ensure_open()

    # --- callback -----------------------------------------------------------

    def _callback(self, indata, frames, time_info, status) -> None:
        if status:
            self.last_error = str(status)
        chunk = indata[:, 0]
        now = time.perf_counter()

        rms = float(np.sqrt(np.mean((chunk.astype(np.float32) / 32768.0) ** 2)))
        target = min(1.0, rms * 6.0)
        k = 0.45 if target > self.level else 0.10
        self.level += (target - self.level) * k

        with self._lock:
            if self._t0 is None:
                self._t0 = now - frames / self.native_rate
            end = self._write + frames
            if end <= self._capacity:
                self._buf[self._write:end] = chunk
            else:
                split = self._capacity - self._write
                self._buf[self._write:] = chunk[:split]
                self._buf[:frames - split] = chunk[split:]
            self._write = end % self._capacity
            self._total += frames

    # --- lectura ------------------------------------------------------------

    def now(self) -> float:
        return time.perf_counter()

    @property
    def total_samples(self) -> int:
        """Muestras capturadas desde que se abrió el stream, a tasa nativa.

        Es un contador monótono, no un índice dentro del anillo: sirve como
        reloj estable para segmentar sin depender de marcas de tiempo.
        """
        with self._lock:
            return self._total

    def read_range(self, inicio: int, fin: int, decimar: bool = True) -> np.ndarray:
        """Audio entre dos posiciones absolutas del contador de muestras.

        Si el anillo ya dio la vuelta y `inicio` quedó atrás, se devuelve lo
        más antiguo disponible en vez de fallar: es preferible un segmento
        recortado a perder la frase entera.
        """
        with self._lock:
            total, write = self._total, self._write
            oldest = max(0, total - self._capacity)
            inicio = max(oldest, min(inicio, total))
            fin = max(inicio, min(fin, total))
            count = fin - inicio
            if count <= 0:
                return np.zeros(0, dtype=np.int16)

            start_idx = (write - (total - inicio)) % self._capacity
            end_idx = start_idx + count
            if end_idx <= self._capacity:
                raw = self._buf[start_idx:end_idx].copy()
            else:
                split = self._capacity - start_idx
                raw = np.empty(count, dtype=np.int16)
                raw[:split] = self._buf[start_idx:]
                raw[split:] = self._buf[:count - split]

        return decimate(raw, self.factor) if decimar else raw

    def indice_desde(self, t_start: float, preroll_ms: int = 0) -> int | None:
        """La posición del contador donde empieza `read_since(t_start, ...)`.

        Para quien trocea el mismo audio mientras se graba: así el primer
        trozo arranca exactamente donde arrancará el audio completo. None si
        el micrófono todavía no entregó nada.
        """
        with self._lock:
            if self._t0 is None or self._total == 0:
                return None
            begin = t_start - preroll_ms / 1000.0
            start_sample = int(round((begin - self._t0) * self.native_rate))
            oldest = max(0, self._total - self._capacity)
            return max(oldest, min(start_sample, self._total))

    def read_since(self, t_start: float, preroll_ms: int = 0) -> np.ndarray:
        """Audio desde `t_start` menos `preroll_ms`, ya decimado a sample_rate."""
        with self._lock:
            if self._t0 is None or self._total == 0:
                return np.zeros(0, dtype=np.int16)
            t0, total, write = self._t0, self._total, self._write

            begin = t_start - preroll_ms / 1000.0
            start_sample = int(round((begin - t0) * self.native_rate))
            oldest = max(0, total - self._capacity)
            start_sample = max(oldest, min(start_sample, total))
            count = total - start_sample
            if count <= 0:
                return np.zeros(0, dtype=np.int16)

            start_idx = (write - count) % self._capacity
            end_idx = start_idx + count
            if end_idx <= self._capacity:
                raw = self._buf[start_idx:end_idx].copy()
            else:
                split = self._capacity - start_idx
                raw = np.empty(count, dtype=np.int16)
                raw[:split] = self._buf[start_idx:]
                raw[split:] = self._buf[:count - split]

        return decimate(raw, self.factor)


def _brief(exc: Exception) -> str:
    """Los errores de PortAudio traen un volcado enorme; nos quedamos con lo útil."""
    text = str(exc).replace("\n", " ")
    return text[:120] + ("…" if len(text) > 120 else "")


def list_devices() -> str:
    return str(sd.query_devices())
