"""La música en macOS: pausar al dictar y reanudar sin dejarla parada.

El caso real (primera prueba en vivo): con Spotify sonando, ⌥2 para la @
empezaba un dictado y lo cancelaba al instante. Dilo pausaba y pedía seguir
70 ms después; Spotify aún no había aplicado la pausa, no hizo caso y la
música se quedó parada.

Habla con un Spotify falso: no manda nada a ninguna app. Se puede correr con
el equipo en uso.
"""

import sys
import time

sys.path.insert(0, "src")

if sys.platform != "darwin":
    print("  (se salta: es la prueba de la música en macOS)")
    sys.exit(0)

from dilo.mac import medios  # noqa: E402

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


class SpotifyFalso:
    def __init__(self, sonando=True):
        self.sonando = sonando
        self.ordenes = []            # (instante, "pausa" | "sigue")

    def osascript(self, lineas, plazo=30.0):
        guion = " ".join(lineas)
        if "is playing then" in guion and "pause" in guion:
            if self.sonando:
                self.sonando = False
                self.ordenes.append((time.monotonic(), "pausa"))
                return "pausado", ""
            return "", ""
        if "is paused then play" in guion and not self.sonando:
            self.sonando = True
            self.ordenes.append((time.monotonic(), "sigue"))
        return "", ""


def probar(spotify, pasos):
    """Corre `pasos(controlador)` contra el Spotify falso y espera a la cola."""
    originales = medios._osascript, medios._corriendo
    medios._osascript = spotify.osascript
    medios._corriendo = lambda ident: ident == "com.spotify.client"
    mc = medios.MediaController(enabled=True)
    mc.start()
    try:
        pasos(mc)
        time.sleep(mc.espera_pausa_s + mc.margen_reanudar_s + 0.4)
    finally:
        mc.stop()
        medios._osascript, medios._corriendo = originales
    return [o for _t, o in spotify.ordenes]


def main():
    print()
    print("  Dictados que se cancelan al instante")

    def tecla_y_otra(mc):           # ⌥2: pulsar y cancelar a los 50 ms
        mc.pause()
        time.sleep(0.05)
        mc.resume()

    s = SpotifyFalso()
    check("⌥2 con música: ni se pausa ni se toca", probar(s, tecla_y_otra) == [] and s.sonando,
          str(s.ordenes))

    def tarde(mc):                  # cancelar justo después de aplicar la pausa
        mc.pause()
        time.sleep(0.3)
        mc.resume()

    s = SpotifyFalso()
    orden = probar(s, tarde)
    check("cancelar justo tras la pausa: la música vuelve", orden == ["pausa", "sigue"] and s.sonando,
          str(orden))
    if len(s.ordenes) == 2:
        hueco = s.ordenes[1][0] - s.ordenes[0][0]
        check("...y no antes de que Spotify aplique la pausa", hueco >= 0.75,
              f"{hueco * 1000:.0f} ms entre pausar y seguir")

    print("\n  Dictados normales")

    def dictado(mc):
        mc.pause()
        time.sleep(0.6)
        check("mientras dictas, la música está en pausa", not s.sonando)
        mc.resume()

    s = SpotifyFalso()
    orden = probar(s, dictado)
    check("al terminar, vuelve a sonar", orden == ["pausa", "sigue"] and s.sonando, str(orden))

    def atajo_y_manos_libres(mc):   # el atajo pausa; manos libres pide otra
        mc.pause()                  # pausa y se apaga enseguida
        time.sleep(0.4)
        mc.pause()
        time.sleep(0.05)
        mc.resume()

    s = SpotifyFalso()
    orden = probar(s, atajo_y_manos_libres)
    check("manos libres apagado al instante: no se pierde la reanudación",
          orden == ["pausa", "sigue"] and s.sonando, str(orden))

    s = SpotifyFalso(sonando=False)
    orden = probar(s, dictado)
    check("si ya estaba en pausa, al terminar sigue en pausa", orden == [] and not s.sonando,
          str(orden))

    print()
    if failures:
        print(f"  {len(failures)} falla(s): {', '.join(failures)}")
        return 1
    print("  Todo en orden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
