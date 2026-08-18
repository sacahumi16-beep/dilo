"""Diagnóstico guiado completo. Un solo comando, un solo reporte.

    .venv\\Scripts\\python.exe tools\\doctor.py

Te va pidiendo cosas (habla, mantén la tecla) y al final imprime un veredicto
por cada parte del sistema. Pega ese reporte y se sabe exactamente qué falla.
"""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time

import numpy as np

from dilo import winapi as w
from dilo.asr.openrouter_stt import OpenRouterSTT
from dilo.audio.capture import AudioCapture, resolve_device
from dilo.audio.encode import rms_dbfs
from dilo.config import load_config
from dilo.hotkeys import HotkeyListener, pretty
from dilo.output.overlay import Overlay

results: list[tuple[str, bool, str]] = []


def record(section: str, ok: bool, detail: str = "") -> None:
    results.append((section, ok, detail))
    print(f"  {'[ok]  ' if ok else '[FALLA]'} {section}{'  — ' + detail if detail else ''}")


# El redibujado con \r solo tiene sentido en una consola de verdad; si la
# salida va a un archivo o a un pipe, cada cuadro quedaría como una línea nueva.
LIVE = sys.stdout.isatty()


def countdown(seconds: float, label: str) -> None:
    end = time.perf_counter() + seconds
    if not LIVE:
        print(f"    {label} ({seconds:.0f}s)")
        time.sleep(seconds)
        return
    while time.perf_counter() < end:
        print(f"    {label} {end - time.perf_counter():.0f}s ", end="\r", flush=True)
        time.sleep(0.1)
    print(" " * 60, end="\r")


# --- 1. entorno --------------------------------------------------------------


def check_env(cfg):
    print("\n[1/5] Entorno\n")
    print(f"  Python        {sys.version.split()[0]}")
    print(f"  DPI awareness {w.set_dpi_awareness()}")
    admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    print(f"  Elevado       {'sí' if admin else 'no'}")
    print(f"  Atajo         {pretty(cfg.hotkeys.ptt)}  ({cfg.hotkeys.ptt})")
    print(f"  Backend       {cfg.hotkeys.backend}")
    print(f"  Modelo        {cfg.openrouter.stt_model}")
    record("API key presente", bool(cfg.openrouter.api_key))


# --- 2. micrófono ------------------------------------------------------------


def check_mic(cfg) -> np.ndarray | None:
    print("\n[2/5] Micrófono\n")
    try:
        device = resolve_device(cfg.audio.device)
    except ValueError as exc:
        record("resolver el micrófono", False, str(exc))
        return None

    import sounddevice as sd

    info = sd.query_devices(device if device is not None else None, kind="input")
    print(f"  Dispositivo: {info['name']}")
    print(f"  Nativo: {info['default_samplerate']:.0f} Hz · "
          f"pedimos {cfg.audio.sample_rate} Hz")

    cap = AudioCapture(
        sample_rate=cfg.audio.sample_rate,
        ring_seconds=cfg.audio.ring_seconds,
        device=device,
    )
    try:
        cap.start()
    except Exception as exc:
        record("abrir el micrófono", False, str(exc))
        return None
    record("abrir el micrófono", True, "el icono de micrófono debe salir "
           "ahora en la barra de tareas")

    time.sleep(0.5)
    print("\n  >>> HABLA AHORA, normal, durante 5 segundos.\n")
    t0 = cap.now()
    peak = 0.0
    end = time.perf_counter() + 5.0
    while time.perf_counter() < end:
        lvl = cap.level
        peak = max(peak, lvl)
        if LIVE:
            bars = int(lvl * 45)
            print(f"    [{'#' * bars}{'.' * (45 - bars)}] "
                  f"{end - time.perf_counter():.0f}s ", end="\r", flush=True)
        time.sleep(0.05)
    if LIVE:
        print(" " * 70, end="\r")

    samples = cap.read_since(t0, cfg.audio.preroll_ms)
    cap.stop()

    dbfs = rms_dbfs(samples)
    record("llegan muestras", len(samples) > 0, f"{len(samples)} muestras")
    heard = dbfs > -50
    record("se oye tu voz", heard, f"{dbfs:.0f} dBFS (pico del medidor {peak:.2f})")
    if not heard:
        print("      El micrófono abre pero no entra señal. Revisa que el Yeti")
        print("      no esté silenciado por su botón físico, y que sea el")
        print("      dispositivo de entrada por defecto en Windows.")
    return samples if heard else None


# --- 3. teclado --------------------------------------------------------------


def check_keys(cfg):
    print("\n[3/5] Teclado\n")
    q: queue.Queue = queue.Queue()
    listener = HotkeyListener(
        q.put, ptt=cfg.hotkeys.ptt, handsfree_key=cfg.hotkeys.handsfree_key,
        backend=cfg.hotkeys.backend,
    )
    try:
        listener.start()
    except OSError as exc:
        record("instalar el detector de teclas", False, str(exc))
        return
    record("detector activo", True, listener.active_backends)
    if listener.hook_error:
        record("hook instalado", False, str(listener.hook_error))

    hook_saw = {"n": 0}
    original = listener._handle

    def spy(vk, is_down):
        hook_saw["n"] += 1
        return original(vk, is_down)

    listener._handle = spy

    raw_seen = {"n": 0}
    stop = threading.Event()
    vks = []
    from dilo.hotkeys import _KEY_VKS
    for key in cfg.hotkeys.ptt.split("+"):
        vks.extend(_KEY_VKS[key.strip().lower()])

    def watch():
        while not stop.is_set():
            if any(w.is_key_down(vk) for vk in vks):
                raw_seen["n"] += 1
            time.sleep(0.01)

    threading.Thread(target=watch, daemon=True).start()

    print(f"\n  >>> MANTÉN PRESIONADA la tecla {pretty(cfg.hotkeys.ptt)} "
          f"durante 4 segundos.\n")
    countdown(4.5, "manteniendo...")
    stop.set()

    events = []
    while not q.empty():
        events.append(q.get().kind.name)

    record("Windows recibe la tecla (GetAsyncKeyState)", raw_seen["n"] > 0,
           f"{raw_seen['n']} lecturas con la tecla abajo")
    record("el hook ve teclas", hook_saw["n"] > 0, f"{hook_saw['n']} eventos")
    record("el atajo dispara el dictado", "PTT_DOWN" in events,
           f"eventos: {events or 'ninguno'}")

    if raw_seen["n"] == 0:
        print("\n      >>> La tecla NUNCA llegó a Windows. Ningún programa puede")
        print("          detectarla. Causa típica: Razer Synapse la tiene")
        print("          reasignada o desactivada. Cambia hotkeys.ptt.")
    listener.stop()


# --- 4. orbe -----------------------------------------------------------------


def check_orb():
    print("\n[4/5] Orbe\n")
    orb = Overlay(enabled=True)
    orb.start()
    if orb.error:
        record("crear el orbe", False, orb.error)
        return
    orb.set_state("recording")
    orb.set_level(0.7)
    print("  >>> Mira ABAJO AL CENTRO de la pantalla: debe haber un círculo naranja.")
    countdown(4.0, "mostrando...")
    orb.set_state("done", hold_s=1.0)
    time.sleep(1.5)
    orb.stop()
    record("orbe dibujado", True, "si no lo viste, dilo en el reporte")


# --- 5. red ------------------------------------------------------------------


def check_network(cfg, samples):
    print("\n[5/5] Transcripción\n")
    if not cfg.openrouter.api_key:
        record("transcribir", False, "sin API key")
        return
    if samples is None:
        record("transcribir", False, "no hubo audio audible que enviar")
        return
    asr = OpenRouterSTT(
        api_key=cfg.openrouter.api_key,
        model=cfg.openrouter.stt_model,
        fallback_model=cfg.openrouter.fallback_model,
        language=cfg.openrouter.language,
        timeout_s=cfg.openrouter.timeout_s,
        upload_mode=cfg.openrouter.upload_mode,
        codec=cfg.audio.codec,
    )
    try:
        r = asr.transcribe(samples, cfg.audio.sample_rate)
        record("transcribir", bool(r.text),
               f"{r.latency_s:.2f}s · {r.model} · ${r.cost_usd or 0:.6f}")
        print(f'      Escuchó: "{r.text}"')
    except Exception as exc:
        record("transcribir", False, f"{type(exc).__name__}: {exc}")
    finally:
        asr.close()


def main() -> int:
    print("\n" + "=" * 62)
    print("  DILO — diagnóstico completo")
    print("=" * 62)

    cfg = load_config()
    check_env(cfg)
    samples = check_mic(cfg)
    check_keys(cfg)
    check_orb()
    check_network(cfg, samples)

    print("\n" + "=" * 62)
    bad = [(s, d) for s, ok, d in results if not ok]
    if not bad:
        print("  Todo funciona. Si aun así la app no te sirve, el problema")
        print("  está en la inyección del texto: dilo y lo miramos.")
    else:
        print(f"  {len(bad)} problema(s):")
        for s, d in bad:
            print(f"    - {s}" + (f" ({d})" if d else ""))
    print("=" * 62 + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
