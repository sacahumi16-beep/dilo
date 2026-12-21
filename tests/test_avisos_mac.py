"""Un aviso del sistema al frente en macOS no se queda con el dictado.

El caso real: al empezar el primer dictado con Spotify sonando, macOS saca
«Dilo quiere controlar Spotify». Ese aviso se pone al frente, y Dilo tomaba
como app activa «UserNotificationCenter» en vez de la app donde escribías; si
el texto llegaba antes de contestarlo, el ⌘V se lo llevaba el aviso.

No pulsa nada ni toca el portapapeles: el pegado va contra un sistema falso.
Solo lee qué ventanas hay en pantalla. Se puede correr con el equipo en uso.
"""

import os
import sys

sys.path.insert(0, "src")

if sys.platform != "darwin":
    print("  (se salta: es la prueba de los avisos de macOS)")
    sys.exit(0)

import AppKit  # noqa: E402
import Quartz  # noqa: E402

from dilo.mac import inyectar, sistema  # noqa: E402

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def ventana(pid, capa=0):
    return {Quartz.kCGWindowOwnerPID: pid, Quartz.kCGWindowLayer: capa}


def pid_de(ident):
    apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(ident)
    return int(apps[0].processIdentifier()) if apps else 0


class SistemaFalso:
    """Lo que el inyector usa de `sistema`, sin teclas ni portapapeles."""

    def __init__(self, avisos):
        self.avisos = avisos            # cuántas consultas más sigue el aviso
        self.pegados = 0
        self.borrados = 0
        self.portapapeles = []

    def aviso_al_frente(self):
        if self.avisos > 0:
            self.avisos -= 1
            return True
        return False

    def accesibilidad(self):
        return True

    def tomar_portapapeles(self):
        return [], False

    def poner_texto(self, texto, transitorio=True):
        self.portapapeles.append((texto, transitorio))
        return 1

    def pegar(self):
        self.pegados += 1

    def borrar_atras(self, n):
        self.borrados += n

    def escribir(self, texto):
        self.pegados += 1

    def restaurar_portapapeles(self, *a):
        pass


def con_sistema(falso, fn):
    real = inyectar.sistema
    inyectar.sistema = falso
    try:
        return fn()
    finally:
        inyectar.sistema = real


def main():
    print()
    print("  La app de detrás de un aviso")
    finder = pid_de("com.apple.finder")
    aviso = pid_de("com.apple.UserNotificationCenter") or 999999
    check("el Finder está corriendo (lo uso de app normal)", finder > 0)

    app = sistema.app_detras(aviso, [ventana(aviso, 8), ventana(aviso, 0),
                                     ventana(finder, 25), ventana(finder, 0)])
    check("salta las ventanas del aviso y la barra de menús",
          app is not None and int(app.processIdentifier()) == finder,
          str(app.localizedName()) if app is not None else "nada")

    app = sistema.app_detras(aviso, [ventana(os.getpid(), 0), ventana(finder, 0)])
    check("salta procesos que no son apps (como Dilo, que vive en la barra)",
          app is not None and int(app.processIdentifier()) == finder)

    check("sin ventanas no inventa nada", sistema.app_detras(aviso, []) is None)

    real = sistema.app_detras(-1)
    check("con las ventanas reales de esta pantalla encuentra una app",
          real is not None, str(real.localizedName()) if real is not None else "nada")

    check("UserNotificationCenter cuenta como aviso",
          "com.apple.UserNotificationCenter" in sistema._AVISOS)

    print("\n  El pegado espera a que contestes el aviso")
    falso = SistemaFalso(avisos=3)
    iny = inyectar.TextInjector()
    iny.restore_ms = 0
    ok = con_sistema(falso, lambda: iny.inject("hola"))
    check("contestado a tiempo: pega", ok and falso.pegados == 1)

    falso = SistemaFalso(avisos=10_000)
    iny.plazo_aviso_s = 0.3
    ok = con_sistema(falso, lambda: iny.inject("hola"))
    check("sin contestar: no pega encima del aviso", not ok and falso.pegados == 0)
    check("...y deja el texto en el portapapeles, para quedarse",
          falso.portapapeles == [("hola", False)], str(falso.portapapeles))

    falso = SistemaFalso(avisos=10_000)
    ok = con_sistema(falso, lambda: iny.reemplazar(12, "nuevo"))
    check("reescribir con el aviso delante no borra nada", not ok and falso.borrados == 0)

    falso = SistemaFalso(avisos=0)
    ok = con_sistema(falso, lambda: iny.reemplazar(12, "nuevo"))
    check("sin aviso, reescribir borra y pega como siempre",
          ok and falso.borrados == 12 and falso.pegados == 1)

    print()
    if failures:
        print(f"  {len(failures)} falla(s): {', '.join(failures)}")
        return 1
    print("  Todo en orden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
