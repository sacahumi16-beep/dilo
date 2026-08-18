"""Contexto de la ventana activa.

En la fase 1 solo se usa para decidir el atajo de pegado. En la fase 5 esto
alimenta al formatter (proceso + título) para que el tono cambie solo entre
Slack, Gmail y un IDE, que es la "Context Awareness" de Wispr Flow.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import winapi as w


@dataclass
class WindowContext:
    process: str = ""
    title: str = ""

    @property
    def app(self) -> str:
        return self.process.removesuffix(".exe")


def current() -> WindowContext:
    process, title = w.foreground_window_info()
    return WindowContext(process=process, title=title)
