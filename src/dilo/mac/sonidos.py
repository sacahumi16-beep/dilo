"""Los pitidos de Dilo en macOS.

Los mismos tonos que en Windows (`winsound.Beep`), sintetizados aquí como WAV
en memoria con numpy y reproducidos con NSSound. Dos diferencias: no bloquean
(en Windows el pitido de inicio frenaba 60 ms el arranque de la grabación) y
llevan una rampa de 5 ms en cada extremo, sin la que un seno puro hace «clic».
"""

from __future__ import annotations

import io
import wave

import numpy as np

# (frecuencia en Hz, duración en ms), idénticos a los de Windows.
TONOS = {
    "start": (880, 60),
    "stop": (660, 50),
    "done": (1320, 70),
    "error": (300, 180),
    "abort": (440, 90),
}

_VOLUMEN = 0.3
_HZ = 44100
_sonidos: dict = {}


def wav(freq: float, ms: float, volumen: float = _VOLUMEN) -> bytes:
    """Un tono seno como archivo WAV de 16 bits, en memoria."""
    n = max(1, int(_HZ * ms / 1000))
    t = np.arange(n) / _HZ
    onda = np.sin(2 * np.pi * freq * t)
    rampa = min(n // 4, int(_HZ * 0.005))
    if rampa:
        env = np.ones(n)
        env[:rampa] = np.linspace(0.0, 1.0, rampa)
        env[-rampa:] = np.linspace(1.0, 0.0, rampa)
        onda *= env
    pcm = (onda * volumen * 32767).astype("<i2").tobytes()
    salida = io.BytesIO()
    with wave.open(salida, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_HZ)
        w.writeframes(pcm)
    return salida.getvalue()


def pitido(kind: str) -> None:
    """Suena sin bloquear. Desde cualquier hilo: el sonido se lanza en el
    hilo principal, que es donde AppKit lo quiere."""
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(_sonar, kind)
    except Exception:
        pass


def _sonar(kind: str) -> None:
    import AppKit
    from Foundation import NSData

    try:
        s = _sonidos.get(kind)
        if s is None:
            freq, ms = TONOS.get(kind, (800, 60))
            datos = wav(freq, ms)
            s = AppKit.NSSound.alloc().initWithData_(
                NSData.dataWithBytes_length_(datos, len(datos)))
            if s is None:
                return
            _sonidos[kind] = s
        if s.isPlaying():
            s.stop()
        s.play()
    except Exception:
        pass
