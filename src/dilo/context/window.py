"""Contexto de la ventana activa.

Alimenta al pulido (proceso + título) para que el tono cambie solo entre
Slack, el correo y un editor de código, y decide dónde se pega el texto.

En Windows `process` es el ejecutable («slack.exe») y en macOS el nombre de
la app tal como sale en el Dock («Slack», «Code», «Terminal»).
"""

from __future__ import annotations

from dataclasses import dataclass

from ..plataforma import ES_MAC

if ES_MAC:
    from ..mac.sistema import app_activa as _activa
else:
    from .. import winapi as w

    def _activa() -> tuple[str, str]:
        return w.foreground_window_info()


@dataclass
class WindowContext:
    process: str = ""
    title: str = ""

    @property
    def app(self) -> str:
        return self.process.removesuffix(".exe")


def current() -> WindowContext:
    process, title = _activa()
    return WindowContext(process=process, title=title)
