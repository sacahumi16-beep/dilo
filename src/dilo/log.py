"""Registro a archivo.

Los fallos de esta app son intermitentes por naturaleza (dispositivos que se
ocupan, drivers que tumban el stream, la red que se traba). Sin un registro con
marcas de tiempo, diagnosticarlos es adivinar.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

from .config import project_root

_lock = threading.Lock()
_file = None
_path: Path | None = None
MAX_BYTES = 2 * 1024 * 1024


def start(name: str = "dilo.log") -> Path:
    global _file, _path
    _path = project_root() / name
    # Rotación simple: si creció demasiado, se conserva una generación.
    try:
        if _path.exists() and _path.stat().st_size > MAX_BYTES:
            _path.replace(_path.with_suffix(".log.old"))
    except OSError:
        pass
    # utf-8-sig (con BOM): sin él, `type` y Get-Content de PowerShell leen el
    # archivo como ANSI y los acentos salen como mojibake.
    _file = open(_path, "a", encoding="utf-8-sig", buffering=1)
    write("=" * 60)
    write(f"inicio {datetime.now():%Y-%m-%d %H:%M:%S}")
    return _path


def write(message: str) -> None:
    if _file is None:
        return
    with _lock:
        try:
            _file.write(f"{datetime.now():%H:%M:%S.%f}"[:-3] + f"  {message}\n")
        except (OSError, ValueError):
            pass


def close() -> None:
    global _file
    with _lock:
        if _file is not None:
            try:
                _file.close()
            except OSError:
                pass
            _file = None


class Timer:
    """Mide un bloque y lo registra: `with Timer("transcribir"): ...`"""

    def __init__(self, label: str) -> None:
        self.label = label

    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        ms = (time.perf_counter() - self.t0) * 1000
        if exc is None:
            write(f"{self.label}: ok en {ms:.0f} ms")
        else:
            write(f"{self.label}: FALLÓ tras {ms:.0f} ms — "
                  f"{exc_type.__name__}: {exc}")
        return False
