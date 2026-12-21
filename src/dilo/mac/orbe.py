"""El orbe en macOS: el mismo dibujo que en Windows, en un NSPanel.

Restricciones que definen el diseño, las mismas que en Windows con otro nombre:
  * **No roba el foco.** Un NSPanel sin bordes y «no activante»: si el orbe se
    llevara el foco, el texto se pegaría en el lugar equivocado.
  * **Deja pasar los clics** (`ignoresMouseEvents`): no bloquea lo de debajo.
  * **Está en todos los escritorios y encima de las apps a pantalla completa**
    (`canJoinAllSpaces` + `fullScreenAuxiliary`), que es donde más se dicta.
  * **Nítido en Retina.** Se dibuja al doble de píxeles con la misma geometría
    en puntos (`orbe_dibujo._render` con scale=2).
  * **Sigue al ratón**: abajo al centro de la pantalla donde está el cursor,
    en cada cuadro, por si cambias de pantalla a mitad del dictado.

AppKit exige el hilo principal para todo lo que sea ventana. La API pública
(`set_state`, `set_level`) se puede llamar desde cualquier hilo: solo toca
campos y le pide al hilo principal que se despierte. El temporizador de 30 fps
solo corre mientras el orbe se ve; oculto no gasta nada.
"""

from __future__ import annotations

import threading
import time

import AppKit
import Quartz
from Foundation import NSData, NSRunLoop, NSRunLoopCommonModes, NSTimer
from PyObjCTools import AppHelper

from .. import log
from ..output.orbe_dibujo import SIZE_PX, _render

# Separación desde el borde inferior del área útil (por encima del Dock), en
# puntos. La misma que en Windows a 100 %.
_MARGEN_INFERIOR = 130


class Overlay:
    """Orbe flotante. Seguro de llamar desde cualquier hilo."""

    def __init__(
        self,
        enabled: bool = True,
        fps: int = 30,
        level_source=None,
        follow: str = "cursor",
    ) -> None:
        self.enabled = enabled
        self.follow = follow
        self._interval = 1.0 / fps
        # Callable que devuelve el nivel de entrada 0..1. Lo consulta el
        # cuadro, así no hace falta que nadie le esté empujando datos.
        self.level_source = level_source
        self._state = "idle"
        self._level = 0.0
        self._visible = False
        self._hide_at = 0.0
        self.error: str | None = None
        self.last_move: tuple[float, float, float] | None = None
        self._ready = threading.Event()

        # Solo los toca el hilo principal.
        self._panel = None
        self._capa = None
        self._espacio = None
        self._timer = None
        self._mostrado = False
        self._fase = 0.0
        self._origen: tuple[float, float] | None = None
        self._escala = 2.0
        self._fallo_cuadro = False
        self._cuadros_visible = 0
        self._rehecho = False

    # --- API pública (hilo-segura) -----------------------------------------

    def start(self) -> None:
        if not self.enabled:
            return
        AppHelper.callAfter(self._crear)
        self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        # Si llegó a crearse, aunque después lo apagaran desde la ventana.
        if self._ready.is_set():
            AppHelper.callAfter(self._destruir)

    def activar(self, si: bool) -> None:
        """Encenderlo o apagarlo con Dilo en marcha (desde la ventana).

        Apagado, el panel se queda creado pero oculto. Si nunca se encendió,
        se crea aquí, en el hilo principal, como al arrancar.
        """
        self.enabled = si
        if not self._ready.is_set():
            if si:
                self.start()
            return
        # Ya existía: que el siguiente cuadro lo muestre u oculte según toque.
        AppHelper.callAfter(self._despertar)

    def set_state(self, state: str, hold_s: float = 0.0) -> None:
        """`hold_s` > 0 vuelve solo a oculto tras ese tiempo (para done/error)."""
        self._state = state
        self._visible = state != "idle"
        self._hide_at = (time.perf_counter() + hold_s) if hold_s else 0.0
        if state != "recording":
            self._level = 0.0
        if self.enabled:
            AppHelper.callAfter(self._despertar)

    def set_level(self, level: float) -> None:
        # Suavizado asimétrico: sube rápido para que reaccione a la voz, baja
        # lento para que no parpadee entre sílabas.
        k = 0.5 if level > self._level else 0.12
        self._level += (level - self._level) * k

    # --- hilo principal ---------------------------------------------------------

    def _crear(self) -> None:
        try:
            self._montar_panel()
            self._espacio = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self._ready.set()

    def _montar_panel(self) -> None:
        marco = ((0, 0), (SIZE_PX, SIZE_PX))
        estilo = (AppKit.NSWindowStyleMaskBorderless
                  | AppKit.NSWindowStyleMaskNonactivatingPanel)
        p = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            marco, estilo, AppKit.NSBackingStoreBuffered, False)
        p.setOpaque_(False)
        p.setBackgroundColor_(AppKit.NSColor.clearColor())
        p.setHasShadow_(False)
        p.setIgnoresMouseEvents_(True)
        p.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorStationary
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
        p.setHidesOnDeactivate_(False)
        p.setFloatingPanel_(True)
        # El nivel va DESPUÉS de setFloatingPanel_: ese método lo pisa con
        # el nivel flotante (3), donde otras apps tienen ventanas propias
        # y pueden tapar el orbe. Pasó el 20/12/2026: el panel quedaba en
        # la capa 3 aunque aquí se pedía el de barra de estado.
        p.setLevel_(AppKit.NSStatusWindowLevel)
        p.setReleasedWhenClosed_(False)
        p.setAnimationBehavior_(AppKit.NSWindowAnimationBehaviorNone)

        vista = AppKit.NSView.alloc().initWithFrame_(marco)
        vista.setWantsLayer_(True)
        capa = vista.layer()
        capa.setContentsGravity_(Quartz.kCAGravityResize)
        p.setContentView_(vista)

        self._panel, self._capa = p, capa

    def _despertar(self) -> None:
        """Arranca el temporizador si hace falta (oculto no corre ninguno)."""
        if self._panel is None or self._timer is not None:
            return
        if not (self._visible or self._mostrado):
            return
        self._timer = NSTimer.timerWithTimeInterval_repeats_block_(
            self._interval, True, lambda _t: self._cuadro())
        # En los modos comunes: si no, el orbe se congelaría mientras tienes
        # abierto el menú de la barra.
        NSRunLoop.mainRunLoop().addTimer_forMode_(self._timer, NSRunLoopCommonModes)
        self._cuadro()

    def _cuadro(self) -> None:
        try:
            if self._hide_at and time.perf_counter() >= self._hide_at:
                self._visible = False
                self._state = "idle"
                self._hide_at = 0.0

            # `enabled` en False: lo apagaron desde la ventana.
            if not (self._visible and self.enabled):
                if self._mostrado:
                    self._panel.orderOut_(None)
                    self._mostrado = False
                if self._timer is not None:
                    self._timer.invalidate()
                    self._timer = None
                return

            self._fase += self._interval
            self._recolocar()
            if self._state == "recording" and self.level_source is not None:
                self.set_level(self.level_source())
            self._dibujar()
            if not self._mostrado:
                self._panel.orderFrontRegardless()
                self._mostrado = True
                self._cuadros_visible = 0
                self._rehecho = False
                if not self._panel.isOnActiveSpace():
                    self._rehacer("al mostrarlo")
            self._cuadros_visible += 1
            if self._cuadros_visible == 15:
                self._diagnostico()
        except Exception as exc:
            if not self._fallo_cuadro:
                self._fallo_cuadro = True
                log.write(f"orbe: fallo dibujando: {type(exc).__name__}: {exc}")

    def _diagnostico(self) -> None:
        """Medio segundo después de mostrarlo: ¿lo ve de verdad la persona?

        Mostrarlo no garantiza verlo: otra ventana encima, otro escritorio o
        una pantalla apagada lo esconden sin ningún error. Esta línea deja
        escrito cuál de esas fue, para no tener que adivinarlo después.
        """
        try:
            p = self._panel
            visto = bool(p.occlusionState() & AppKit.NSWindowOcclusionStateVisible)
            if visto and p.isOnActiveSpace():
                return
            if not p.isOnActiveSpace() and not self._rehecho:
                self._rehacer("medio segundo después")
                return
            log.write(f"orbe: NO se ve ({self._state}) · nivel {p.level()} · "
                      f"en el escritorio activo {bool(p.isOnActiveSpace())} · "
                      f"tapado {not visto} · en pantalla {bool(p.isVisible())}")
        except Exception as exc:
            log.write(f"orbe: diagnóstico falló: {type(exc).__name__}: {exc}")

    def _rehacer(self, cuando: str) -> None:
        """El panel quedó en otro escritorio de macOS: se hace uno nuevo aquí.

        Está marcado para aparecer en todos los escritorios, y aun así el
        20/12/2026 el registro lo pilló dos veces fuera del activo («la bolita
        a veces se desaparece entre ventanas»). Una ventana recién creada nace
        en el escritorio activo, así que rehacerla no depende de saber por qué
        macOS la dejó atrás. Una sola vez por aparición.
        """
        self._rehecho = True
        viejo = self._panel
        try:
            self._montar_panel()
            self._origen = None
            self._recolocar()
            self._dibujar()
            self._panel.orderFrontRegardless()
            log.write(f"orbe: estaba en otro escritorio ({cuando}); lo rehice "
                      f"aquí · ahora en el activo {bool(self._panel.isOnActiveSpace())}")
        except Exception as exc:
            self._panel = viejo
            log.write(f"orbe: no pude rehacerlo: {type(exc).__name__}: {exc}")
            return
        try:
            viejo.orderOut_(None)
            viejo.close()
        except Exception:
            pass

    def _recolocar(self) -> None:
        """Abajo al centro de la pantalla donde está el ratón."""
        punto = AppKit.NSEvent.mouseLocation()
        pantalla = None
        for s in AppKit.NSScreen.screens() or []:
            if AppKit.NSPointInRect(punto, s.frame()):
                pantalla = s
                break
        if pantalla is None:
            pantalla = AppKit.NSScreen.mainScreen()
        if pantalla is None:
            return
        area = pantalla.visibleFrame()
        x = area.origin.x + (area.size.width - SIZE_PX) / 2
        y = area.origin.y + _MARGEN_INFERIOR
        # Si la pantalla es muy baja, que al menos no se salga por arriba.
        y = min(y, area.origin.y + area.size.height - SIZE_PX)
        self._escala = float(pantalla.backingScaleFactor() or 2.0)
        if (x, y) != self._origen:
            self._origen = (x, y)
            self._panel.setFrameOrigin_((x, y))
            self.last_move = (x, y, self._escala)
            log.write(f"orbe -> pantalla en ({x:.0f},{y:.0f}) escala {self._escala:.0f}")

    def _dibujar(self) -> None:
        n = int(round(SIZE_PX * self._escala))
        lienzo = _render(self._state, self._level, self._fase, self._escala, n)
        datos = lienzo.tobytes()
        proveedor = Quartz.CGDataProviderCreateWithCFData(
            NSData.dataWithBytes_length_(datos, len(datos)))
        # BGRA premultiplicado en memoria = 32 bits little-endian con el alfa
        # delante: el lienzo entra tal cual, sin convertir nada.
        imagen = Quartz.CGImageCreate(
            n, n, 8, 32, n * 4, self._espacio,
            Quartz.kCGBitmapByteOrder32Little | Quartz.kCGImageAlphaPremultipliedFirst,
            proveedor, None, False, Quartz.kCGRenderingIntentDefault)
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)    # sin fundidos
        self._capa.setContents_(imagen)
        Quartz.CATransaction.commit()

    def _destruir(self) -> None:
        try:
            if self._timer is not None:
                self._timer.invalidate()
                self._timer = None
            if self._panel is not None:
                self._panel.orderOut_(None)
                self._panel.close()
                self._panel = None
        except Exception:
            pass
