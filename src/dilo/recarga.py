"""Reiniciar Dilo solo cuando cambia su código (en desarrollo, en Mac).

Dilo carga el código una vez al arrancar, así que cada arreglo exigía salir y
volver a abrirlo a mano. Ahora el vigilante de archivos mira `src/dilo`.
Cuando algo cambia, espera a que deje de cambiar (un agente toca varios
archivos seguidos), comprueba en otro proceso que el código nuevo carga, y
avisa. El bucle de eventos se reinicia cuando no hay ningún dictado en curso:
nunca se corta una grabación ni se pierde un texto.

Si el código nuevo no carga, no se reinicia: un Dilo funcionando con el código
de antes es mejor que ninguno. Se anota el error y se espera al siguiente
cambio.

Empaquetado no aplica: ahí el código no cambia.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import log

# Segundos sin cambios antes de dar el código por terminado.
QUIETO_S = 4.0


def raiz_codigo() -> Path:
    return Path(__file__).resolve().parent


def firma(raiz: Path | None = None) -> tuple:
    """Cambia si cambia, se crea o se borra cualquier .py de Dilo."""
    raiz = raiz or raiz_codigo()
    partes = []
    for ruta in sorted(raiz.rglob("*.py")):
        try:
            st = ruta.stat()
        except OSError:
            continue
        partes.append((str(ruta), st.st_mtime_ns, st.st_size))
    return tuple(partes)


def _python() -> str:
    """El intérprete del .venv: dentro de Dilo.app, sys.executable es el
    lanzador, no un python al que se le pueda pasar -c."""
    repo = raiz_codigo().parents[1]
    for candidato in (repo / ".venv" / "bin" / "python",
                      repo / ".venv" / "Scripts" / "python.exe"):
        if candidato.exists():
            return str(candidato)
    return sys.executable


def error_al_cargar() -> str:
    """"" si el código nuevo se importa bien en un proceso aparte; si no, el
    error. No abre el micrófono ni toca teclas: solo importa módulos."""
    entorno = dict(os.environ)
    entorno["PYTHONPATH"] = str(raiz_codigo().parent)
    try:
        r = subprocess.run([_python(), "-c", "import dilo.__main__"],
                           capture_output=True, text=True, timeout=60,
                           env=entorno, cwd=str(raiz_codigo().parents[1]),
                           stdin=subprocess.DEVNULL)
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    if r.returncode == 0:
        return ""
    lineas = [l for l in (r.stderr or "").strip().splitlines() if l.strip()]
    return lineas[-1] if lineas else f"salió con código {r.returncode}"


def relanzar_al_morir() -> None:
    """Deja encargado abrir Dilo otra vez en cuanto este proceso termine.

    No puede abrirse antes: el candado de instancia única lo suelta el sistema
    al morir el proceso. Un `sh` aparte espera a que muera y lo abre, por
    `open` dentro de Dilo.app para que macOS lo reconozca como Dilo (sus
    permisos), o con el mismo intérprete en desarrollo.
    """
    from .mac.sistema import ruta_bundle

    bundle = ruta_bundle()
    cmd = (["open", "-n", "-a", str(bundle)] if bundle is not None
           else [sys.executable, "-m", "dilo"])
    guion = 'while kill -0 "$0" 2>/dev/null; do sleep 0.2; done; exec "$@"'
    subprocess.Popen(["/bin/sh", "-c", guion, str(os.getpid()), *cmd],
                     cwd=str(raiz_codigo().parents[1]),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    log.write("recarga: al cerrar, Dilo se vuelve a abrir solo")
