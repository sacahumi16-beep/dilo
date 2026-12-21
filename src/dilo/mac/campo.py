"""El campo de texto donde Dilo acaba de pegar, leído por Accesibilidad.

Lo usa el vigilante de ediciones (`learn/ediciones.py`): justo después de
pegar se toma una foto del campo, y durante un rato se relee para ver qué
corregiste a mano. Se lee solo el campo que tiene el foco, nunca uno de
contraseña, y su texto no sale de la memoria de Dilo: lo único que se guarda
son pares de palabras.

Las apps hechas con Electron (Claude, Slack, VS Code…) no publican su texto
por Accesibilidad hasta que otra app se lo pide con el atributo
`AXManualAccessibility`: es el mecanismo que documenta Electron para lectores
de pantalla y herramientas parecidas. Dilo lo enciende solo en la app donde
acaba de pegar, y lo apaga al salir o al desactivar el aprendizaje.

Usa el mismo permiso de Accesibilidad que ya necesita Dilo para pegar.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import AppKit

from .. import log

# Plazo para cada pregunta a otra app: una app colgada no puede trabar al
# vigilante (el mismo que usa sistema._titulo_ventana).
_PLAZO_S = 0.25

# Su «campo» es todo el historial de la sesión, y lo que escribes se mezcla
# con lo que imprime cada comando: no hay nada que aprender ahí.
_TERMINALES = frozenset({
    "com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable",
    "com.mitchellh.ghostty", "net.kovidgoyal.kitty", "org.alacritty",
    "co.zeit.hyper", "com.github.wez.wezterm",
})

_ELECTRON = "AXManualAccessibility"


@dataclass
class Captura:
    """Lo que había en el campo con foco. Sin `texto`, `motivo` dice por qué."""
    pid: int = 0
    elemento: object = None
    texto: str | None = None
    cursor: int | None = None     # índice en `texto` donde quedó el cursor
    motivo: str = ""              # "sin foco", "ilegible", "contraseña", "terminal", "largo"


def _ax():
    import ApplicationServices as AS
    return AS


def _atributo(AS, elemento, nombre):
    """El valor de un atributo, o None si la app no lo da."""
    err, valor = AS.AXUIElementCopyAttributeValue(elemento, nombre, None)
    return None if err else valor


def indice_python(texto: str, unidades_utf16: int) -> int:
    """Pasa una posición de Accesibilidad (cuenta en UTF-16, como NSString) a
    índice de Python. Solo difieren si antes hay emojis u otros caracteres
    fuera del plano básico."""
    if unidades_utf16 <= 0:
        return 0
    if texto.isascii():
        return min(unidades_utf16, len(texto))
    bruto = texto.encode("utf-16-le", "surrogatepass")[: 2 * unidades_utf16]
    return len(bruto.decode("utf-16-le", "ignore"))


class LectorCampos:
    """Captura y relee campos de texto de otras apps. Lo usa un solo hilo."""

    def __init__(self) -> None:
        self._electron: dict[int, bool] = {}
        # Apps en las que Dilo encendió AXManualAccessibility, para apagarlo.
        self._encendidas: set[int] = set()
        self._propio = os.getpid()

    def capturar(self, max_caracteres: int) -> Captura:
        """El campo con foco ahora mismo, con su texto y el cursor."""
        try:
            AS = _ax()
            sistema = AS.AXUIElementCreateSystemWide()
            # Sobre el elemento de sistema fija el plazo para todas las llamadas.
            AS.AXUIElementSetMessagingTimeout(sistema, _PLAZO_S)
            elemento = _atributo(AS, sistema, AS.kAXFocusedUIElementAttribute)
            if elemento is None:
                # Electron sin la accesibilidad encendida no dice qué tiene el
                # foco (pasó con Claude en la primera prueba en vivo). Se
                # pregunta a la app del frente, y si tampoco contesta cuenta
                # como ilegible: así el vigilante le pide que publique su texto.
                pid = self._pid_al_frente()
                if not pid or pid == self._propio:
                    return Captura(motivo="sin foco")
                app = AS.AXUIElementCreateApplication(pid)
                AS.AXUIElementSetMessagingTimeout(app, _PLAZO_S)
                elemento = _atributo(AS, app, AS.kAXFocusedUIElementAttribute)
                if elemento is None:
                    return Captura(pid=pid, motivo="ilegible")
            err, pid = AS.AXUIElementGetPid(elemento, None)
            pid = 0 if err else int(pid)
            if not pid or pid == self._propio:
                return Captura(pid=pid, motivo="sin foco")
            if self._bundle(pid) in _TERMINALES:
                return Captura(pid=pid, motivo="terminal")
            rol = str(_atributo(AS, elemento, AS.kAXRoleAttribute) or "")
            subrol = str(_atributo(AS, elemento, AS.kAXSubroleAttribute) or "")
            if AS.kAXSecureTextFieldSubrole in (rol, subrol):
                return Captura(pid=pid, motivo="contraseña")
            texto = _atributo(AS, elemento, AS.kAXValueAttribute)
            if not isinstance(texto, str):
                return Captura(pid=pid, motivo="ilegible")
            texto = str(texto)
            if len(texto) > max_caracteres:
                return Captura(pid=pid, motivo="largo")
            return Captura(pid=pid, elemento=elemento, texto=texto,
                           cursor=self._cursor(AS, elemento, texto))
        except Exception as exc:
            log.write(f"ediciones: no pude mirar el campo ({type(exc).__name__}: {exc})")
            return Captura(motivo="ilegible")

    @staticmethod
    def _cursor(AS, elemento, texto: str) -> int | None:
        rango = _atributo(AS, elemento, AS.kAXSelectedTextRangeAttribute)
        if rango is None:
            return None
        try:
            ok, (inicio, largo) = AS.AXValueGetValue(rango, AS.kAXValueCFRangeType, None)
        except Exception:
            return None
        return indice_python(texto, int(inicio) + int(largo)) if ok else None

    def leer(self, elemento) -> str | None:
        """El texto actual del campo. None si ahora no se puede leer (la app
        está ocupada, o el campo ya no existe)."""
        try:
            AS = _ax()
            err, texto = AS.AXUIElementCopyAttributeValue(
                elemento, AS.kAXValueAttribute, None)
            if err == AS.kAXErrorNoValue:
                return ""           # vacío: pasa en algunos campos al enviar
            if err or not isinstance(texto, str):
                return None
            return str(texto)
        except Exception:
            return None

    def preparar(self, pid: int) -> bool:
        """Si la app es de Electron, le pide que publique su texto. True si
        cambió algo y vale la pena volver a mirar en un momento (Electron
        tarda en armar lo que publica)."""
        if pid in self._encendidas or not self._es_electron(pid):
            return False
        try:
            AS = _ax()
            app = AS.AXUIElementCreateApplication(pid)
            AS.AXUIElementSetMessagingTimeout(app, _PLAZO_S)
            if _atributo(AS, app, _ELECTRON) is True:
                return False        # ya lo tenía encendido otro (VoiceOver…)
            err = AS.AXUIElementSetAttributeValue(app, _ELECTRON, True)
        except Exception as exc:
            log.write(f"ediciones: no pude pedirle el texto a {self._nombre(pid)} "
                      f"({type(exc).__name__}: {exc})")
            return False
        if err:
            log.write(f"ediciones: {self._nombre(pid)} no aceptó publicar su texto "
                      f"(error {err})")
            return False
        self._encendidas.add(pid)
        log.write(f"ediciones: {self._nombre(pid)} es de Electron; le pedí que "
                  "publique su texto para ver lo que corriges")
        return True

    def preparar_frente(self) -> bool:
        """`preparar` con la app del frente: se llama al empezar a grabar."""
        pid = self._pid_al_frente()
        return bool(pid) and pid != self._propio and self.preparar(pid)

    def restaurar(self) -> None:
        """Apaga lo que Dilo encendió. Con VoiceOver activo no se toca: lo
        necesita encendido."""
        encendidas, self._encendidas = self._encendidas, set()
        if not encendidas:
            return
        try:
            if AppKit.NSWorkspace.sharedWorkspace().isVoiceOverEnabled():
                return
            AS = _ax()
            for pid in encendidas:
                if AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) is None:
                    continue
                app = AS.AXUIElementCreateApplication(pid)
                AS.AXUIElementSetMessagingTimeout(app, _PLAZO_S)
                AS.AXUIElementSetAttributeValue(app, _ELECTRON, False)
        except Exception as exc:
            log.write(f"ediciones: no pude devolver la accesibilidad como estaba ({exc})")

    # --- de qué app se trata ---------------------------------------------------

    @staticmethod
    def _pid_al_frente() -> int:
        try:
            app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            return int(app.processIdentifier()) if app is not None else 0
        except Exception:
            return 0

    @staticmethod
    def _app(pid: int):
        return AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)

    def _bundle(self, pid: int) -> str:
        app = self._app(pid)
        return str(app.bundleIdentifier() or "") if app is not None else ""

    def _nombre(self, pid: int) -> str:
        app = self._app(pid)
        return str(app.localizedName() or "") if app is not None else f"pid {pid}"

    def _es_electron(self, pid: int) -> bool:
        if pid not in self._electron:
            es = False
            try:
                app = self._app(pid)
                url = app.bundleURL() if app is not None else None
                if url is not None:
                    es = (Path(str(url.path())) / "Contents" / "Frameworks"
                          / "Electron Framework.framework").exists()
            except Exception:
                pass
            self._electron[pid] = es
        return self._electron[pid]
