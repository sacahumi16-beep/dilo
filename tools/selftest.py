"""Diagnóstico sin red: audio, buffer circular, portapapeles, ventana activa.

Sirve para aislar problemas antes de meter OpenRouter en la ecuación.
Uso:  .venv\\Scripts\\python.exe tools\\selftest.py
"""

from __future__ import annotations

import sys
import time

import numpy as np

from dilo import winapi as w
from dilo.audio.capture import AudioCapture, resolve_device
from dilo.audio.encode import encode, rms_dbfs
from dilo.config import load_config

OK = "  [ok]  "
BAD = "  [FALLA] "


def check_config():
    cfg = load_config()
    key = cfg.openrouter.api_key
    if key:
        print(f"{OK}API key cargada ({key[:10]}…, {len(key)} chars)")
    else:
        print(f"{BAD}No hay OPENROUTER_API_KEY en .env ni en el entorno")
    print(f"{OK}Modelo STT: {cfg.openrouter.stt_model}")
    print(f"{OK}Acorde: {cfg.hotkeys.ptt} · manos libres: +{cfg.hotkeys.handsfree_key}")
    return cfg


def check_window():
    proc, title = w.foreground_window_info()
    if proc:
        print(f'{OK}Ventana activa: {proc} — "{title[:50]}"')
    else:
        print(f"{BAD}No pude leer la ventana activa")


def check_clipboard():
    original = w.get_clipboard_text()
    probe = "dilo-selftest-áéíóú-ñ-🎤"
    if not w.set_clipboard_text(probe):
        print(f"{BAD}No pude escribir en el portapapeles")
        return
    got = w.get_clipboard_text()
    if got == probe:
        print(f"{OK}Portapapeles lee/escribe unicode y emoji correctamente")
    else:
        print(f"{BAD}Portapapeles devolvió {got!r}")
    if original is not None:
        w.set_clipboard_text(original)
        print(f"{OK}Contenido original del portapapeles restaurado")


def check_audio(cfg, seconds=3.0):
    try:
        device = resolve_device(cfg.audio.device)
    except ValueError as exc:
        print(f"{BAD}{exc}")
        return

    cap = AudioCapture(
        sample_rate=cfg.audio.sample_rate,
        ring_seconds=cfg.audio.ring_seconds,
        device=device,
    )
    try:
        cap.start()
    except Exception as exc:
        print(f"{BAD}No pude abrir el micrófono: {exc}")
        return

    print(f"\n  Habla ahora durante {seconds:.0f} segundos...")
    time.sleep(0.4)  # deja que el pre-roll se llene
    t_start = cap.now()
    for i in range(int(seconds), 0, -1):
        print(f"    {i}...", end="\r", flush=True)
        time.sleep(1.0)
    print("    grabado.   ")

    samples = cap.read_since(t_start, cfg.audio.preroll_ms)
    cap.stop()

    expected = (seconds + cfg.audio.preroll_ms / 1000) * cfg.audio.sample_rate
    got = len(samples)
    drift = abs(got - expected) / expected if expected else 1.0
    if drift < 0.10:
        print(f"{OK}Buffer circular: {got} muestras ({got/cfg.audio.sample_rate:.2f}s), "
              f"desvío {drift*100:.1f}%")
    else:
        print(f"{BAD}Buffer circular devolvió {got} muestras, esperaba ~{int(expected)}")

    level = rms_dbfs(samples)
    if level > -55:
        print(f"{OK}Nivel de audio: {level:.1f} dBFS — se escucha algo")
    else:
        print(f"{BAD}Nivel de audio: {level:.1f} dBFS — solo silencio. "
              "¿Micrófono correcto? ¿Permisos de micrófono de Windows?")

    peak = int(np.abs(samples).max()) if got else 0
    if peak >= 32767:
        print(f"{BAD}El audio está saturando (pico {peak}). Baja la ganancia del micro.")

    for codec in ("flac", "wav"):
        data, ext, mime = encode(samples, cfg.audio.sample_rate, codec)
        kb = len(data) / 1024
        tag = OK if ext == codec else BAD
        print(f"{tag}Codec {codec} -> {ext}, {kb:.0f} KB ({mime})")

    if cap.last_error:
        print(f"{BAD}El stream reportó: {cap.last_error}")


def main() -> int:
    print("\n=== Dilo selftest ===\n")
    cfg = check_config()
    print()
    check_window()
    check_clipboard()
    check_audio(cfg)
    print("\n=== fin ===\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
