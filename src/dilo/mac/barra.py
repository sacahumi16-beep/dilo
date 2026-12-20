"""El icono de Dilo en la barra de menú, y sus avisos.

Es la bandeja de Windows (`output/tray.py`) con la misma interfaz: el icono
cambia de color con el estado, igual que el orbe, y su menú tiene las mismas
acciones. En reposo es una plantilla monocroma, como los iconos del sistema
(se ve bien con la barra clara y con la oscura); grabando se pone naranja,
transcribiendo azul, verde al terminar y rojo si algo falla.

Los avisos van al Centro de notificaciones, a nombre de Dilo. Eso exige correr
dentro de Dilo.app: en desarrollo (`python -m dilo` desde una terminal) salen
igual, con `osascript`, aunque macOS los atribuya a otra app.
"""

from __future__ import annotations

import subprocess
import threading
import uuid
from typing import Callable

import AppKit
import objc
import UserNotifications as UN   # antes de declarar el delegado: registra su protocolo
from Foundation import NSObject
from PyObjCTools import AppHelper

from .. import log
from . import sistema

# Los mismos colores que el orbe y la bandeja de Windows.
_COLORES = {
    "recording": (255, 138, 76),
    "processing": (130, 160, 255),
    "done": (110, 220, 150),
    "error": (255, 100, 90),
}

_SIMBOLO = "waveform"


def _imagen(estado: str):
    img = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
        _SIMBOLO, "Dilo")
    if img is None:
        return None
    tam = AppKit.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        15, AppKit.NSFontWeightRegular)
    color = _COLORES.get(estado)
    if color is None:
        img = img.imageWithSymbolConfiguration_(tam)
        img.setTemplate_(True)
        return img
    paleta = AppKit.NSImageSymbolConfiguration.configurationWithPaletteColors_(
        [AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(
            color[0] / 255, color[1] / 255, color[2] / 255, 1.0)])
    img = img.imageWithSymbolConfiguration_(
        tam.configurationByApplyingConfiguration_(paleta))
    img.setTemplate_(False)
    return img


class _ObjetivoMenu(NSObject):
    """El destino de los clics del menú (AppKit necesita un objeto ObjC)."""

    def elegir_(self, item):
        self.tray._elegido(int(item.tag()))

    def menuWillOpen_(self, menu):
        self.tray._refrescar_inicio()


class _DelegadoAvisos(NSObject, protocols=[objc.protocolNamed(
        "UNUserNotificationCenterDelegate")]):
    """Que los avisos salgan aunque Dilo sea la app activa."""

    def userNotificationCenter_willPresentNotification_withCompletionHandler_(
            self, centro, aviso, completar):
        completar(UN.UNNotificationPresentationOptionBanner
                  | UN.UNNotificationPresentationOptionList
                  | UN.UNNotificationPresentationOptionSound)


_ETIQUETA_INICIO = "Abrir Dilo al iniciar sesión"


class Tray:
    def __init__(self, titulo: str = "Dilo", acciones: dict[str, Callable] | None = None,
                 al_salir: Callable | None = None) -> None:
        self.titulo = titulo
        # dict ordenado: texto del menú -> función. "-" mete un separador.
        self.acciones = acciones or {}
        self.al_salir = al_salir
        self.error: str | None = None
        self._estado = "idle"
        self._listo = threading.Event()
        self._item = None
        self._objetivo = None
        self._funciones: dict[int, Callable] = {}
        self._item_inicio = None
        self._centro = None
        self._delegado_avisos = None

    # --- API pública --------------------------------------------------------

    def start(self) -> None:
        AppHelper.callAfter(self._crear)
        self._listo.wait(timeout=3.0)
        self._preparar_avisos()

    def stop(self) -> None:
        AppHelper.callAfter(self._quitar)

    def set_state(self, estado: str) -> None:
        if estado == self._estado:
            return
        self._estado = estado
        AppHelper.callAfter(self._pintar)

    def set_tip(self, texto: str) -> None:
        self.titulo = texto
        AppHelper.callAfter(self._pintar)

    def notificar(self, titulo: str, texto: str, aviso: bool = False) -> None:
        """Aviso del Centro de notificaciones, para lo que no puede esperar a
        que abras la ventana: un dictado que no se pudo transcribir, el saldo
        a punto de acabarse, un permiso que falta."""
        try:
            if self._centro is not None:
                contenido = UN.UNMutableNotificationContent.alloc().init()
                contenido.setTitle_(titulo)
                contenido.setBody_(texto)
                if aviso:
                    contenido.setSound_(UN.UNNotificationSound.defaultSound())
                peticion = UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(
                    str(uuid.uuid4()), contenido, None)
                self._centro.addNotificationRequest_withCompletionHandler_(peticion, None)
                return
            # Sin Dilo.app no hay Centro de notificaciones propio. Los textos
            # van como argumentos, no dentro del script: así ninguna comilla
            # del mensaje puede romperlo.
            subprocess.Popen(
                ["osascript", "-e", "on run argv",
                 "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                 "-e", "end run", titulo, texto],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
        except Exception as exc:
            log.write(f"aviso no mostrado ({titulo}): {exc}")

    # --- hilo principal ---------------------------------------------------------

    def _crear(self) -> None:
        try:
            barra = AppKit.NSStatusBar.systemStatusBar()
            item = barra.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
            self._objetivo = _ObjetivoMenu.alloc().init()
            self._objetivo.tray = self

            menu = AppKit.NSMenu.alloc().init()
            menu.setAutoenablesItems_(False)
            menu.setDelegate_(self._objetivo)
            for texto, fn in self.acciones.items():
                if texto == "-":
                    menu.addItem_(AppKit.NSMenuItem.separatorItem())
                    continue
                self._añadir(menu, texto, fn)
            menu.addItem_(AppKit.NSMenuItem.separatorItem())
            if sistema.ruta_bundle() is not None:
                # Arrancar con la sesión solo tiene sentido con Dilo.app.
                self._item_inicio = self._añadir(menu, _ETIQUETA_INICIO, None)
                menu.addItem_(AppKit.NSMenuItem.separatorItem())
            self._añadir(menu, "Salir de Dilo", None)
            item.setMenu_(menu)
            self._item = item
            self._pintar()
            log.write("barra de menú: icono añadido")
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self._listo.set()

    def _añadir(self, menu, texto: str, fn: Callable | None):
        etiqueta = len(self._funciones) + 1
        self._funciones[etiqueta] = fn if fn is not None else texto
        mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            texto, "elegir:", "")
        mi.setTarget_(self._objetivo)
        mi.setTag_(etiqueta)
        menu.addItem_(mi)
        return mi

    def _pintar(self) -> None:
        if self._item is None:
            return
        boton = self._item.button()
        img = _imagen(self._estado)
        if img is not None:
            boton.setImage_(img)
        else:
            boton.setTitle_("Dilo")
        boton.setToolTip_(self.titulo)

    def _elegido(self, etiqueta: int) -> None:
        fn = self._funciones.get(etiqueta)
        if fn == "Salir de Dilo":
            if self.al_salir is not None:
                threading.Thread(target=self.al_salir, daemon=True).start()
        elif fn == _ETIQUETA_INICIO:
            self._alternar_inicio()
        elif callable(fn):
            # En su propio hilo, como en Windows: una acción lenta (pegar de
            # nuevo espera a que sueltes las teclas) no congela la barra.
            threading.Thread(target=fn, daemon=True).start()

    def _quitar(self) -> None:
        if self._item is not None:
            AppKit.NSStatusBar.systemStatusBar().removeStatusItem_(self._item)
            self._item = None

    # --- abrir al iniciar sesión ---------------------------------------------------

    def _servicio(self):
        try:
            import ServiceManagement as SM

            return SM.SMAppService.mainAppService()
        except Exception:
            return None

    def _refrescar_inicio(self) -> None:
        if self._item_inicio is None:
            return
        import ServiceManagement as SM

        s = self._servicio()
        activo = s is not None and s.status() == SM.SMAppServiceStatusEnabled
        self._item_inicio.setState_(
            AppKit.NSControlStateValueOn if activo else AppKit.NSControlStateValueOff)

    def _alternar_inicio(self) -> None:
        import ServiceManagement as SM

        s = self._servicio()
        if s is None:
            return
        if s.status() == SM.SMAppServiceStatusEnabled:
            ok, err = s.unregisterAndReturnError_(None)
            log.write(f"inicio de sesión: desactivado ({'ok' if ok else err})")
        else:
            ok, err = s.registerAndReturnError_(None)
            log.write(f"inicio de sesión: activado ({'ok' if ok else err})")
            if s.status() == SM.SMAppServiceStatusRequiresApproval:
                self.notificar("Falta un paso",
                               "Aprueba Dilo en Ajustes del Sistema → General → "
                               "Ítems de inicio de sesión.")
                SM.SMAppService.openSystemSettingsLoginItems()
        self._refrescar_inicio()

    # --- avisos ---------------------------------------------------------------

    def _preparar_avisos(self) -> None:
        """El Centro de notificaciones, si estamos dentro de Dilo.app. La
        primera vez macOS pregunta si Dilo puede mandar avisos."""
        if sistema.ruta_bundle() is None:
            return
        try:
            centro = UN.UNUserNotificationCenter.currentNotificationCenter()
            self._delegado_avisos = _DelegadoAvisos.alloc().init()
            centro.setDelegate_(self._delegado_avisos)

            def respuesta(concedido, error):
                if not concedido:
                    log.write(f"avisos: macOS no dio permiso ({error})")

            centro.requestAuthorizationWithOptions_completionHandler_(
                UN.UNAuthorizationOptionAlert | UN.UNAuthorizationOptionSound,
                respuesta)
            self._centro = centro
        except Exception as exc:
            log.write(f"avisos: sin Centro de notificaciones ({exc})")
