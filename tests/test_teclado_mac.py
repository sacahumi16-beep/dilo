"""El atajo en macOS: la máquina de estados del event tap, sin teclado real.

Se le pasan al listener los mismos eventos que le daría macOS (tipo, código de
tecla, flags) y se mira qué emite y qué se traga. No crea el tap, no pide
permisos y no pulsa nada: se puede correr con el equipo en uso.

Solo corre en Mac (los códigos y las máscaras son de Quartz).
"""

import sys

sys.path.insert(0, "src")

if sys.platform != "darwin":
    print("  (se salta: es la prueba del teclado de macOS)")
    sys.exit(0)

import Quartz as Q  # noqa: E402

from dilo.eventos import Event  # noqa: E402
from dilo.mac import teclado  # noqa: E402
from dilo.mac.teclado import AtajoGlobal, HotkeyListener, parse_atajo, parse_chord  # noqa: E402

DOWN, UP, FLAGS = Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged
ALT, CMD, CTRL, SHIFT = 0x80000, 0x100000, 0x40000, 0x20000
# Bits de lado (dispositivo) que pone macOS junto al de clase.
B_LALT, B_RALT, B_RCMD, B_LCTRL, B_LSHIFT = 0x20, 0x40, 0x10, 0x1, 0x2
K_RALT, K_LALT, K_RCMD, K_LCTRL, K_LSHIFT = 61, 58, 54, 59, 56
K_ESPACIO, K_ESC, K_2, K_A, K_V, K_F13 = 49, 53, 19, 0, 9, 105

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def oyente(ptt="ralt"):
    eventos = []
    return HotkeyListener(on_event=eventos.append, ptt=ptt), eventos


def tipos(eventos):
    return [e.kind for e in eventos]


def main():
    print()
    # La línea «tecla … vista por el sistema» va al registro en un hilo; aquí
    # no hay registro abierto y log.write no hace nada.

    print("  Dictado normal con Option derecha")
    h, ev = oyente()
    tragada = h._handle(FLAGS, K_RALT, ALT | B_RALT, False)
    check("pulsar emite PTT_DOWN", tipos(ev) == [Event.PTT_DOWN])
    check("Option no se traga", tragada is False)
    h._handle(FLAGS, K_RALT, 0, False)
    check("soltar emite PTT_UP con tiempo", tipos(ev) == [Event.PTT_DOWN, Event.PTT_UP]
          and ev[-1].held_s >= 0)

    print("\n  ⌥ + Espacio: manos libres")
    h, ev = oyente()
    h._handle(FLAGS, K_RALT, ALT | B_RALT, False)
    t1 = h._handle(DOWN, K_ESPACIO, ALT | B_RALT, False)
    t2 = h._handle(DOWN, K_ESPACIO, ALT | B_RALT, True)   # autorrepetición
    t3 = h._handle(UP, K_ESPACIO, ALT | B_RALT, False)
    h._handle(FLAGS, K_RALT, 0, False)
    check("emite TOGGLE_HANDSFREE una vez", tipos(ev) == [Event.PTT_DOWN, Event.TOGGLE_HANDSFREE])
    check("el espacio no llega a la app (bajar, repetir, subir)", t1 and t2 and t3)
    check("soltar Option no corta el manos libres", Event.PTT_UP not in tipos(ev))

    print("\n  ⌥2 para la @: no dicta")
    h, ev = oyente()
    h._handle(FLAGS, K_RALT, ALT | B_RALT, False)
    t = h._handle(DOWN, K_2, ALT | B_RALT, False)
    h._handle(UP, K_2, ALT | B_RALT, False)
    h._handle(FLAGS, K_RALT, 0, False)
    check("emite PTT_CANCEL y nada más", tipos(ev) == [Event.PTT_DOWN, Event.PTT_CANCEL])
    check("el 2 sí llega a la app (sale la @)", t is False)

    print("\n  Esc")
    h, ev = oyente()
    h.recording = True
    t1 = h._handle(DOWN, K_ESC, 0, False)
    t2 = h._handle(UP, K_ESC, 0, False)
    check("grabando: emite ABORT", tipos(ev) == [Event.ABORT])
    check("grabando: Esc no llega a la app", t1 and t2)
    h, ev = oyente()
    t = h._handle(DOWN, K_ESC, 0, False)
    h._handle(UP, K_ESC, 0, False)
    check("sin grabar: Esc pasa intacto", t is False and ev == [])

    print("\n  Lados")
    h, ev = oyente()
    h._handle(FLAGS, K_LALT, ALT | B_LALT, False)
    h._handle(FLAGS, K_LALT, 0, False)
    check("Option izquierda no dicta", ev == [])
    h, ev = oyente()
    h._handle(FLAGS, K_LALT, ALT | B_LALT, False)
    h._handle(FLAGS, K_RALT, ALT | B_LALT | B_RALT, False)
    h._handle(FLAGS, K_RALT, ALT | B_LALT, False)
    check("con la izquierda pulsada, la derecha sí dicta",
          tipos(ev) == [Event.PTT_DOWN, Event.PTT_UP])
    h, ev = oyente()
    h._handle(FLAGS, K_RALT, ALT, False)      # teclado que no manda bits de lado
    h._handle(FLAGS, K_RALT, 0, False)
    check("teclado sin bits de lado: vale el de clase",
          tipos(ev) == [Event.PTT_DOWN, Event.PTT_UP])

    print("\n  Soltar perdido (macOS apagó el tap un momento)")
    h, ev = oyente()
    h._handle(FLAGS, K_RALT, ALT | B_RALT, False)
    h._handle(DOWN, K_A, 0, False)            # llega otra tecla ya sin Option
    check("el siguiente evento lo suelta: el dictado termina",
          tipos(ev) == [Event.PTT_DOWN, Event.PTT_UP])

    print("\n  Otros atajos")
    h, ev = oyente("f13")
    t1 = h._handle(DOWN, K_F13, 0, False)
    t2 = h._handle(DOWN, K_F13, 0, True)
    t3 = h._handle(UP, K_F13, 0, False)
    check("F13 dicta y no llega a la app", tipos(ev) == [Event.PTT_DOWN, Event.PTT_UP]
          and t1 and t2 and t3)
    h, ev = oyente("rcmd")
    h._handle(FLAGS, K_RCMD, CMD | B_RCMD, False)
    h._handle(FLAGS, K_RCMD, 0, False)
    check("Command derecha", tipos(ev) == [Event.PTT_DOWN, Event.PTT_UP])
    h, ev = oyente("ctrl+shift")
    h._handle(FLAGS, K_LCTRL, CTRL | B_LCTRL, False)
    check("Control solo no basta", ev == [])
    h._handle(FLAGS, K_LSHIFT, CTRL | B_LCTRL | SHIFT | B_LSHIFT, False)
    h._handle(FLAGS, K_LSHIFT, CTRL | B_LCTRL, False)
    check("Control + Shift", tipos(ev) == [Event.PTT_DOWN, Event.PTT_UP])

    print("\n  ⌥⇧V: pegar de nuevo")
    pulsado = []
    a = AtajoGlobal("alt+shift+v", lambda: pulsado.append(1))
    a._mods, a._tecla = parse_atajo(a.spec)
    mods = ALT | SHIFT | B_RALT | B_LSHIFT
    t1 = a._handle(DOWN, K_V, mods, False)
    t2 = a._handle(DOWN, K_V, mods, True)
    t3 = a._handle(UP, K_V, mods, False)
    check("se dispara una vez", pulsado == [1])
    check("y no escribe «◊» en la app", t1 and t2 and t3)
    t = a._handle(DOWN, K_V, CMD | 0x8, False)
    a._handle(UP, K_V, CMD | 0x8, False)
    check("⌘V sigue pegando normal", t is False and pulsado == [1])
    t = a._handle(DOWN, K_V, ALT | SHIFT | CMD, False)
    check("⌘⌥⇧V no es el atajo", t is False and pulsado == [1])

    print("\n  Nombres de teclas en config.toml")
    check("ralt", parse_chord("ralt") == ["ralt"])
    check("ropt / option derecha", parse_chord("ropt") == ["ralt"])
    check("win → Command", parse_chord("win") == ["cmd"])
    check("ctrl+win (la config de Windows) se entiende", parse_chord("ctrl+win") == ["ctrl", "cmd"])
    check("f19", parse_chord("f19") == ["f19"])
    for malo in ("capslock", "xyz", ""):
        try:
            parse_chord(malo)
            check(f"«{malo}» se rechaza", False)
        except ValueError as exc:
            check(f"«{malo}» se rechaza", True, str(exc)[:70])
    check("nombre bonito", teclado.pretty("ralt") == "Option derecha", teclado.pretty("ralt"))

    print()
    if failures:
        print(f"  {len(failures)} falla(s): {', '.join(failures)}")
        return 1
    print("  Todo en orden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
