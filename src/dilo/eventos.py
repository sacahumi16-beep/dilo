"""Los eventos del atajo, comunes a Windows y macOS.

Los produce el detector de teclas de cada sistema (`hotkeys.py` en Windows,
`mac/teclado.py` en macOS) y los consume la máquina de estados de `__main__`.
Viven aparte para que esa máquina no tenga que importar nada de Win32.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto


class Event(Enum):
    PTT_DOWN = auto()
    PTT_UP = auto()
    TOGGLE_HANDSFREE = auto()
    ABORT = auto()
    # La tecla del atajo resultó ser parte de otra combinación: en Mac la
    # Option derecha también escribe caracteres (⌥2 es la @ en teclado
    # español). Se descarta en silencio, sin transcribir ni pitar. Solo lo
    # emite macOS; en Windows el Ctrl derecho no tiene ese doble uso.
    PTT_CANCEL = auto()
    # Manos libres lleva demasiado sonido sin pausas (música, un video): lo
    # emite Dilo mismo, no el teclado, y apaga manos libres sin pegar nada.
    SONIDO_CONTINUO = auto()


@dataclass
class HotkeyEvent:
    kind: Event
    held_s: float = 0.0
