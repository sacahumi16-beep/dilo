"""El bucle de AppKit: cómo corre Dilo en macOS.

macOS exige que todo lo que sea ventana (la barra de menú, el orbe) viva en el
hilo principal, con su bucle de eventos. En Windows ese hilo era el del
dictado; aquí se invierte: el hilo principal es de AppKit y la máquina de
estados del dictado (`Dilo.run`) corre al lado, en su propio hilo. Nada más
cambia: sigue recibiendo los eventos del atajo por la misma cola.

Formas de cerrar, y las tres pasan por el mismo `shutdown()` (reanudar la
música, vaciar las frases pendientes, cerrar el registro):
  * «Salir de Dilo» en la barra de menú.
  * Ctrl+C o `kill` si se arrancó desde una terminal.
  * macOS cerrando la sesión o apagando: se le pide que espere a que Dilo
    termine (NSTerminateLater) y luego se le contesta que ya puede.
"""

from __future__ import annotations

import os
import signal
import threading

import AppKit
from Foundation import NSObject
from PyObjCTools import AppHelper, MachSignals

from .. import log


class _Delegado(NSObject):
    def applicationShouldTerminate_(self, app):
        dilo = self.dilo
        if dilo._shutdown_done:
            return AppKit.NSTerminateNow
        # Lo pidió macOS (cierre de sesión, apagado): se apaga en orden y se
        # contesta al terminar, en `terminar`.
        self.respuesta_pendiente = True
        dilo._salir.set()
        return AppKit.NSTerminateLater

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visibles):
        """Abrir Dilo.app con Dilo ya corriendo (Launchpad, Finder, Spotlight)
        abre la ventana: es lo que uno espera al «abrir» una app."""
        from . import sistema

        sistema.lanzar_ajustes()
        return False

    def terminar(self):
        """Hilo principal, cuando el núcleo ya se apagó."""
        app = AppKit.NSApplication.sharedApplication()
        if getattr(self, "respuesta_pendiente", False):
            app.replyToApplicationShouldTerminate_(True)
            return
        app.stop_(None)
        # `stop:` surte efecto al acabar el evento en curso: se le manda uno
        # vacío para que el bucle despierte y vuelva ya.
        ev = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0)
        app.postEvent_atStart_(ev, True)


def correr(dilo) -> None:
    """Corre Dilo hasta que se pida salir. Hay que llamarla desde el hilo
    principal."""
    app = AppKit.NSApplication.sharedApplication()
    # Sin icono en el Dock ni menú propio: Dilo vive en la barra de menú.
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    delegado = _Delegado.alloc().init()
    delegado.dilo = dilo
    delegado.respuesta_pendiente = False
    app.setDelegate_(delegado)

    def salir(_signum):
        if dilo._salir.is_set():
            # Segundo Ctrl+C: algo se quedó colgado apagando. Fuera ya.
            log.write("segunda señal de salida: cierre inmediato")
            log.close()
            os._exit(1)
        dilo._salir.set()

    # El bucle de AppKit es código nativo: una señal normal de Python no se
    # atendería hasta el siguiente evento. MachSignals la entrega al bucle.
    MachSignals.signal(signal.SIGINT, salir)
    MachSignals.signal(signal.SIGTERM, salir)

    def nucleo():
        try:
            dilo.run()
        finally:
            AppHelper.callAfter(delegado.terminar)

    hilo = threading.Thread(target=nucleo, name="dilo-nucleo")
    hilo.start()
    app.run()
    hilo.join(timeout=25.0)
