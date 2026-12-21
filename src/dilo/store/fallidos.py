"""Dictados que no se pudieron transcribir, guardados en disco para no perderlos.

Antes vivían solo en memoria (un `deque` de tres): si Dilo se cerraba, o si
fallaban cuatro seguidos, lo dicho se perdía. Pasó el 2/12: 16 dictados
fallidos por saldo agotado y cortes de red, y ninguno se pudo recuperar.

Es la única excepción a «nunca se guarda audio», y está acotada a propósito:

  * Solo se guarda el audio de un dictado que FALLÓ. Lo que se transcribe bien
    nunca toca el disco.
  * Vive en `fallidos/` junto a la base de datos, en este equipo. No se sube a
    ningún sitio salvo al reintentarlo, que es exactamente lo que ya se hacía.
  * Se borra solo a los `DIAS_MAXIMO` días, al recuperarlo o al pulsar Borrar.

Cada dictado son dos archivos con el mismo nombre: `<id>.wav` (mono, 16 bits)
y `<id>.json` (cuándo, en qué app, por qué falló, estado y texto recuperado).
El WAV va sin comprimir para que la ventana lo pueda reproducir tal cual.

Lo usan dos procesos a la vez (Dilo y la ventana de ajustes). Por eso cada
escritura es atómica (archivo temporal + `replace`) y quien no encuentre un
archivo lo trata como ya borrado, nunca como error.
"""

from __future__ import annotations

import json
import os
import time
import uuid
import wave
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from ..config import project_root

DIAS_MAXIMO = 7
# Tope por si algo falla en bucle (sin red durante horas en manos libres): a
# ~32 KB por segundo de audio, 200 dictados de 30 s son ~190 MB. Los más
# viejos se van primero.
MAXIMO = 200


def carpeta() -> Path:
    c = project_root() / "fallidos"
    c.mkdir(parents=True, exist_ok=True)
    return c


def _escribir_atomico(ruta: Path, datos: bytes) -> None:
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_bytes(datos)
    os.replace(tmp, ruta)


# Manos libres oyó demasiado sin una pausa (música, video) y no lo pegó. No
# falló nada: se guarda por si de verdad era alguien leyendo en voz alta.
SONIDO_CONTINUO = "sonido continuo sin pausas"


def motivo_legible(error: str) -> str:
    """El error técnico, contado como lo entendería una persona."""
    e = error or ""
    if e == SONIDO_CONTINUO:
        return "Sonaba algo sin pausas (¿música o un video?) y no lo pegué"
    if "402" in e:
        return "Sin saldo suficiente en OpenRouter (402)"
    if "401" in e or "403" in e:
        return "La llave de OpenRouter no es válida"
    if "429" in e:
        return "OpenRouter pidió esperar (429)"
    if any(c in e for c in ("500", "502", "503", "504")):
        return "OpenRouter tuvo un error de su lado"
    if any(p in e for p in ("Timeout", "timed out", "ReadTimeout")):
        return "OpenRouter tardó demasiado en responder"
    if any(p in e for p in ("Connect", "RemoteProtocol", "Network", "getaddrinfo",
                            "ConnectionTerminated", "StreamReset")):
        return "Se cortó la conexión a internet"
    return "No se pudo transcribir"


def guardar(samples: np.ndarray, sample_rate: int, app: str = "",
            titulo: str = "", error: str = "") -> str:
    """Guarda un dictado fallido y devuelve su id."""
    # Empieza por la fecha con microsegundos: ordenar por id es ordenar por
    # antigüedad, también entre dos fallos del mismo segundo.
    ident = datetime.now().strftime("%Y%m%d-%H%M%S%f-") + uuid.uuid4().hex[:4]
    c = carpeta()
    audio = np.asarray(samples)
    if audio.dtype != np.int16:
        # La captura entrega int16; esto es solo por si cambia.
        audio = (np.clip(audio.astype(np.float32), -1, 1) * 32767).astype(np.int16)

    tmp = c / f"{ident}.wav.tmp"
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio.tobytes())
    os.replace(tmp, c / f"{ident}.wav")

    meta = {
        "id": ident,
        "creado": datetime.now().isoformat(timespec="seconds"),
        "app": app or "",
        "titulo": titulo or "",
        "audio_s": round(len(audio) / sample_rate, 2) if sample_rate else 0.0,
        "error": (error or "")[:400],
        "motivo": motivo_legible(error),
        "estado": "pendiente",      # pendiente | recuperado
        "texto": "",
        "intentos": 0,
    }
    _escribir_atomico(c / f"{ident}.json",
                      json.dumps(meta, ensure_ascii=False, indent=1).encode("utf-8"))
    purgar()
    return ident


def _leer_meta(ruta: Path) -> dict | None:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def listar() -> list[dict]:
    """Los fallidos, del más reciente al más viejo."""
    out = []
    for j in carpeta().glob("*.json"):
        m = _leer_meta(j)
        if m and (carpeta() / f"{m['id']}.wav").exists():
            out.append(m)
    out.sort(key=lambda m: m.get("id", ""), reverse=True)
    return out


def pendientes() -> list[dict]:
    return [m for m in listar() if m.get("estado") != "recuperado"]


def meta(ident: str) -> dict | None:
    if not _id_valido(ident):
        return None
    return _leer_meta(carpeta() / f"{ident}.json")


def actualizar(ident: str, **cambios) -> dict | None:
    m = meta(ident)
    if m is None:
        return None
    m.update(cambios)
    _escribir_atomico(carpeta() / f"{ident}.json",
                      json.dumps(m, ensure_ascii=False, indent=1).encode("utf-8"))
    return m


def cargar(ident: str) -> tuple[np.ndarray, int] | None:
    """(muestras int16, frecuencia) o None si ya no está."""
    if not _id_valido(ident):
        return None
    try:
        with wave.open(str(carpeta() / f"{ident}.wav"), "rb") as wf:
            sr = wf.getframerate()
            datos = wf.readframes(wf.getnframes())
        return np.frombuffer(datos, dtype=np.int16).copy(), sr
    except (OSError, wave.Error, EOFError):
        return None


def wav_bytes(ident: str) -> bytes | None:
    if not _id_valido(ident):
        return None
    try:
        return (carpeta() / f"{ident}.wav").read_bytes()
    except OSError:
        return None


def borrar(ident: str) -> bool:
    if not _id_valido(ident):
        return False
    hubo = False
    for ext in (".wav", ".json"):
        try:
            (carpeta() / f"{ident}{ext}").unlink()
            hubo = True
        except FileNotFoundError:
            pass
    return hubo


def purgar(dias: int = DIAS_MAXIMO, maximo: int = MAXIMO) -> int:
    """Borra lo que pasó de `dias` y, si hay demasiados, los más viejos.

    También limpia restos: un .wav sin .json (se cortó a medio guardar) o un
    .tmp abandonado.
    """
    c = carpeta()
    limite = time.time() - dias * 86400
    borrados = 0
    for f in c.iterdir():
        try:
            if f.suffix == ".tmp" and f.stat().st_mtime < time.time() - 3600:
                f.unlink(); borrados += 1
            elif f.suffix == ".wav" and not f.with_suffix(".json").exists() \
                    and f.stat().st_mtime < time.time() - 60:
                f.unlink(); borrados += 1
        except OSError:
            pass
    todos = sorted(c.glob("*.json"), key=lambda p: p.name)  # el id empieza por la fecha
    for i, j in enumerate(todos):
        try:
            viejo = j.stat().st_mtime < limite
        except OSError:
            continue
        if viejo or i < len(todos) - maximo:
            if borrar(j.stem):
                borrados += 1
    return borrados


def _id_valido(ident: str) -> bool:
    """El id viene de la interfaz: que no pueda salirse de la carpeta."""
    return (isinstance(ident, str) and 0 < len(ident) < 64
            and all(ch.isalnum() or ch == "-" for ch in ident))


def hace(creado: str) -> timedelta:
    try:
        return datetime.now() - datetime.fromisoformat(creado)
    except ValueError:
        return timedelta(0)
