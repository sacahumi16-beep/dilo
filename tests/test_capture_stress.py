"""Reproduce la carrera abrir/cerrar del micrófono.

El síntoma reportado fue "funcionó un rato y después nada". La causa: el timer
de cierre empieza a ejecutarse, llega un ensure_open() que lo cancela demasiado
tarde y crea un stream nuevo, y el close() en vuelo lo cierra acto seguido.
A partir de ahí el micrófono nunca vuelve a grabar.

Aquí se fuerza ese punto exacto muchas veces seguidas.
"""

import sys
import threading
import time

from dilo.audio.capture import AudioCapture, resolve_candidates
from dilo.config import load_config

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def main():
    cfg = load_config()
    cands = resolve_candidates(cfg.audio.device)

    # --- 1. ciclos normales, como usarlo muchas veces seguidas ---
    cap = AudioCapture(sample_rate=cfg.audio.sample_rate, ring_seconds=30,
                       device=cands, mode="on_demand", idle_close_s=0.25)
    ok = 0
    for i in range(12):
        cap.ensure_open()
        t0 = cap.now()
        time.sleep(0.20)
        got = len(cap.read_since(t0, cfg.audio.preroll_ms))
        if got > 0:
            ok += 1
        cap.release()
        time.sleep(0.30)   # deja que el cierre dispare de verdad
    cap.close()
    check("12 ciclos abrir/grabar/cerrar seguidos", ok == 12, f"{ok}/12 con audio")

    # --- 2. la carrera: reabrir justo cuando el cierre está disparando ---
    cap = AudioCapture(sample_rate=cfg.audio.sample_rate, ring_seconds=30,
                       device=cands, mode="on_demand", idle_close_s=0.05)
    survived = 0
    for i in range(25):
        cap.ensure_open()
        cap.release()                 # cierre programado a 50 ms
        time.sleep(0.05)              # justo en el borde
        cap.ensure_open()             # reabrir en pleno cierre
        time.sleep(0.12)
        if cap.is_open:
            survived += 1
    check("el stream sobrevive a 25 reaperturas en pleno cierre",
          survived == 25, f"{survived}/25 quedaron abiertos")

    t0 = cap.now()
    time.sleep(0.3)
    check("y sigue entregando audio después de la tormenta",
          len(cap.read_since(t0, 0)) > 0)
    cap.close()

    # --- 3. abrir y cerrar desde hilos distintos a la vez ---
    cap = AudioCapture(sample_rate=cfg.audio.sample_rate, ring_seconds=30,
                       device=cands, mode="on_demand", idle_close_s=0.05)
    errors = []

    def hammer(fn):
        for _ in range(30):
            try:
                fn()
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
            time.sleep(0.01)

    threads = [
        threading.Thread(target=hammer, args=(cap.ensure_open,)),
        threading.Thread(target=hammer, args=(cap.release,)),
        threading.Thread(target=hammer, args=(cap.close,)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("abrir/cerrar concurrente no lanza excepciones",
          not errors, f"{len(errors)} errores: {errors[:2]}")

    # Lo que de verdad importa: después del caos, sigue funcionando.
    cap.ensure_open()
    t0 = cap.now()
    time.sleep(0.35)
    got = len(cap.read_since(t0, 0))
    check("se recupera y vuelve a grabar tras el caos", got > 0, f"{got} muestras")
    cap.close()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
