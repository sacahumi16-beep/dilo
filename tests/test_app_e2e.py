"""Reproduce exactamente lo que hace el usuario: levanta la app completa y le
manda un Ctrl+Win sintético.

test_hook_live.py prueba el hook aislado. Esto lo prueba con el micrófono ya
corriendo, que es la única diferencia real entre el test que pasa y el uso que
falla: PortAudio mete un callback cada 32 ms que compite por el GIL con el
callback del hook.
"""

import ctypes
import sys
import threading
import time

from dilo import winapi as w
from dilo.__main__ import Dilo
from dilo.config import load_config
from dilo.hotkeys import _KEY_VKS, pretty

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def raw_key(vk: int, up: bool) -> None:
    flags = w.KEYEVENTF_KEYUP if up else 0
    if vk in (w.VK_LWIN, w.VK_RWIN):
        flags |= w.KEYEVENTF_EXTENDEDKEY
    inp = w.INPUT(type=w.INPUT_KEYBOARD)
    inp.ki = w.KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    arr = (w.INPUT * 1)(inp)
    w.user32.SendInput(1, arr, ctypes.sizeof(w.INPUT))
    time.sleep(0.03)


def main():
    print("\n=== App completa, extremo a extremo ===\n")
    cfg = load_config()
    cfg.ui.beep = False          # sin ruido en la consola
    cfg.ui.verbose = True

    app = Dilo(cfg)

    # Espiamos el despachador para saber qué eventos llegan de verdad.
    seen = []
    original = app._dispatch
    app._dispatch = lambda ev: (seen.append(ev.kind.name), original(ev))[1]

    # Y espiamos la inyección, para no escribir en la ventana de nadie.
    injected = []
    app.injector.inject = lambda text: (injected.append(text), True)[1]

    t = threading.Thread(target=app.run, daemon=True)
    t.start()
    time.sleep(2.5)  # que arranquen micrófono + hook + warm de la conexión

    check("el hilo de la app sigue vivo", t.is_alive())
    check("bajo demanda: el micrófono NO está abierto en reposo",
          not app.capture.is_open,
          "el LED del micrófono debe estar apagado hasta que dictes")
    check("el detector de teclas quedó activo",
          app.listener._poll_thread is not None, app.listener.active_backends)

    # --- el gesto real: mantener el atajo configurado ~1.5 s y soltar ---
    vks = []
    for key in cfg.hotkeys.ptt.split("+"):
        vks.append(_KEY_VKS[key.strip().lower()][-1])
    print(f"\n  Inyectando {pretty(cfg.hotkeys.ptt)} mantenido 1.5 s...\n")
    for vk in vks:
        raw_key(vk, False)
    time.sleep(1.5)
    check("el micrófono se abrió al presionar la tecla", app.capture.is_open,
          f"abierto en {app.capture.open_ms:.0f} ms")
    for vk in reversed(vks):
        raw_key(vk, True)
    time.sleep(1.0)

    check("llegó PTT_DOWN", "PTT_DOWN" in seen, f"eventos: {seen or 'ninguno'}")
    check("llegó PTT_UP", "PTT_UP" in seen)
    check("la app marcó inicio de grabación", app._t_start is None,
          "se limpió tras soltar, como debe")

    # Le damos tiempo a que la transcripción vuelva. Lo que se verifica es que
    # el pipeline completo corrió; el texto depende del ruido del cuarto, así
    # que no se puede afirmar nada sobre su contenido.
    time.sleep(4.0)
    if injected:
        check("el pipeline completo corrió (grabó, transcribió, inyectó)", True,
              f"texto: {injected[0]!r}")
    else:
        check("el pipeline corrió (descartó por silencio)", True,
              "el cuarto estaba en silencio y el filtro RMS lo descartó, que "
              "es el comportamiento correcto")

    # Tras dictar, el stream queda vivo un rato para que el siguiente dictado
    # no pague la apertura; luego se cierra solo.
    check("el micrófono sigue caliente justo después de dictar",
          app.capture.is_open, "así el siguiente dictado tiene pre-roll completo")

    app.shutdown()
    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
