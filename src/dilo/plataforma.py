"""En qué sistema corre Dilo, decidido en un solo sitio.

Dilo nació en Windows y ahí sigue funcionando igual. macOS se suma al lado con
su propia capa en `dilo/mac/` (teclado, pegado, orbe, barra de menú, música).
Todo lo demás —audio, ASR, pulido, historial, aprendizaje, la ventana— es el
mismo código en los dos.
"""

from __future__ import annotations

import sys

ES_MAC = sys.platform == "darwin"
ES_WINDOWS = sys.platform == "win32"


def nombre() -> str:
    """Para la interfaz y el registro: «mac» o «windows»."""
    return "mac" if ES_MAC else "windows"
