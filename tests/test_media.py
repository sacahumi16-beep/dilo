"""Prueba el control de reproducción contra las sesiones reales de Windows.

Necesita algo sonando (Spotify, YouTube, VLC) para probar de verdad. Si no hay
nada, verifica lo segundo más importante: que NO arranque música que no estaba.
"""

import sys
import time

from dilo import media
from dilo.config import load_config

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def playing(mc):
    return [app for app, status in mc.describe() if status == "PLAYING"]


def main():
    cfg = load_config()
    check("la API de medios de Windows está disponible", media.available())
    if not media.available():
        return 1

    mc = media.MediaController(enabled=True)
    mc.start()
    time.sleep(0.6)

    sessions = mc.describe()
    print(f"\n  Sesiones vistas: {sessions or 'ninguna'}\n")

    before = playing(mc)
    if not before:
        print("  Nada está sonando. Se prueba el caso inverso, que es igual de\n"
              "  importante: no debe arrancar música por su cuenta.\n")
        mc.pause()
        time.sleep(1.0)
        mc.resume()
        time.sleep(1.2)
        check("no arranca música que no estaba sonando", not playing(mc),
              f"ahora suena: {playing(mc)}")
        check("no cree haber pausado nada", not mc.paused_apps)
        mc.stop()
        print("\n  Para la prueba completa, pon música y vuelve a correr esto.\n")
        return 1 if failures else 0

    print(f"  Sonando ahora: {', '.join(before)}\n")

    # --- pausar ---
    t0 = time.perf_counter()
    mc.pause()
    time.sleep(1.2)
    ms = (time.perf_counter() - t0) * 1000
    after = playing(mc)
    check("la reproducción se detiene", not after, f"tardó ~{mc.last_ms:.0f} ms")
    check("recuerda qué pausó", bool(mc.paused_apps), str(mc.paused_apps))
    check("pausar es rápido (menos de 400 ms)", mc.last_ms < 400,
          f"{mc.last_ms:.0f} ms")

    # --- reanudar ---
    mc.resume()
    time.sleep(1.5)
    again = playing(mc)
    check("la reproducción se reanuda", bool(again), f"sonando: {again}")
    check("olvida lo pausado tras reanudar", not mc.paused_apps)

    # --- la regla que evita el comportamiento molesto ---
    print("\n  Pausando manualmente para probar que NO lo reanude solo...")
    mc.pause()
    time.sleep(1.0)
    mc.paused_apps.clear()      # simula: lo pausaste tú, no nosotros
    mc.resume()
    time.sleep(1.2)
    check("no reanuda lo que pausó el usuario", not playing(mc),
          f"sonando: {playing(mc)}")

    # --- la carrera: dictado tan corto que resume llega pisando a pause ---
    mc.paused_apps.extend(before)
    mc.resume()
    time.sleep(1.5)
    print("\n  Probando la carrera: pause y resume casi simultáneos...")
    for i in range(5):
        mc.pause()
        time.sleep(0.02)   # dictado ultracorto: resume pisa al pause
        mc.resume()
        time.sleep(1.0)
    check("tras pause/resume solapados la música NO queda muda",
          bool(playing(mc)), f"sonando: {playing(mc)}")
    check("no quedan apps marcadas como pausadas", not mc.paused_apps,
          str(mc.paused_apps))

    # Lo dejamos como estaba.
    print("\n  Devolviendo la reproducción a como estaba...")
    mc.paused_apps.extend(before)
    mc.resume()
    time.sleep(1.2)

    mc.stop()
    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
