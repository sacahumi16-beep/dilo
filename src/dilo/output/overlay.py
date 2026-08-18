"""El orbe: indicador visual flotante de lo que está haciendo Dilo.

Sin esto no hay forma de saber si el dictado está corriendo. Un beep no basta:
no dice en qué estado estás ni si el micrófono te está oyendo.

Restricciones que definen el diseño:
  * `WS_EX_NOACTIVATE` es obligatorio. Si el orbe roba el foco se pierde el
    cursor de destino y el texto se pega en el lugar equivocado.
  * `WS_EX_TRANSPARENT` deja pasar los clics, para que no bloquee lo que hay
    debajo.
  * `UpdateLayeredWindow` con BGRA premultiplicado da bordes suaves de verdad,
    sin el recuadro gris que deja una ventana normal.

Los píxeles se pintan con numpy y se copian de un golpe al DIB; hacerlo con
llamadas GDI sería mucho más código para un resultado peor.
"""

from __future__ import annotations

import ctypes
import math
import threading
import time

import numpy as np

from .. import log
from .. import winapi as w

# El lienzo es fijo y suficientemente grande para el orbe a cualquier escala.
# Dibujar el orbe escalado DENTRO de un lienzo constante evita tener que
# recrear la ventana y el DIB cada vez que cambia de monitor.
SIZE_PX = 260
_BASE_DPI = 96
_MARGIN_BOTTOM = 130   # separación desde el borde inferior del área útil
_CLASS_NAME = "DiloOrbOverlay"

# (centro, halo) en RGB. El halo es el resplandor exterior.
_COLORS = {
    "idle":       ((150, 150, 160), (90, 90, 110)),
    "recording":  ((255, 138, 76),  (200, 70, 30)),
    "processing": ((130, 160, 255), (70, 90, 220)),
    "done":       ((110, 220, 150), (40, 160, 110)),
    "error":      ((255, 100, 90),  (200, 40, 40)),
}


def _render(state: str, level: float, phase: float, scale: float = 1.0) -> np.ndarray:
    """Devuelve un lienzo BGRA premultiplicado, top-down.

    `scale` viene del DPI del monitor: sin él, en una pantalla al 150 % el orbe
    se vería la mitad de grande que en una al 100 %.
    """
    n = SIZE_PX
    c = (n - 1) / 2.0
    yy, xx = np.ogrid[:n, :n]
    # Medimos la distancia en unidades sin escalar: así toda la geometría de
    # abajo se expresa una sola vez, en píxeles a 96 DPI.
    dist = np.sqrt((xx - c) ** 2 + (yy - c) ** 2) / max(scale, 0.1)

    core_rgb, halo_rgb = _COLORS.get(state, _COLORS["idle"])
    rgb = np.zeros((n, n, 3), dtype=np.float32)
    alpha = np.zeros((n, n), dtype=np.float32)

    # Núcleo: late suavemente y crece con el volumen de tu voz.
    pulse = 0.5 + 0.5 * math.sin(phase * 2.2)
    radius = 26.0 + 12.0 * level + (2.5 * pulse if state != "idle" else 0.0)
    edge = 1.6
    core_a = np.clip((radius - dist) / edge, 0.0, 1.0)

    # Halo: resplandor exterior con caída exponencial.
    halo_r = radius + 26.0 + 16.0 * level
    halo_a = np.clip((halo_r - dist) / (halo_r - radius + 1e-6), 0.0, 1.0) ** 2.4
    halo_a *= 0.42 + 0.16 * pulse

    for i in range(3):
        rgb[..., i] = halo_rgb[i] * halo_a + core_rgb[i] * core_a
    alpha = np.clip(halo_a + core_a, 0.0, 1.0)

    # Anillo de nivel: solo mientras grabamos, para que veas que te oye.
    if state == "recording" and level > 0.02:
        ring_r = 58.0
        ring = np.exp(-((dist - ring_r) ** 2) / (2 * 2.6 ** 2))
        ring *= min(1.0, level * 2.4)
        for i in range(3):
            rgb[..., i] += core_rgb[i] * ring
        alpha = np.clip(alpha + ring * 0.85, 0.0, 1.0)

    # Arco giratorio mientras se transcribe, para que no parezca colgado.
    if state == "processing":
        ang = (np.arctan2(yy - c, xx - c) - phase * 3.0) % (2 * math.pi)
        arc = np.exp(-((dist - 52.0) ** 2) / (2 * 3.0 ** 2))
        arc = arc * np.clip(1.0 - ang / 1.5, 0.0, 1.0)
        for i in range(3):
            rgb[..., i] += 255 * arc
        alpha = np.clip(alpha + arc, 0.0, 1.0)

    rgb = np.clip(rgb, 0, 255)
    out = np.zeros((n, n, 4), dtype=np.uint8)
    # Premultiplicado: cada canal de color va escalado por su propio alfa.
    out[..., 0] = (rgb[..., 2] * alpha).astype(np.uint8)  # B
    out[..., 1] = (rgb[..., 1] * alpha).astype(np.uint8)  # G
    out[..., 2] = (rgb[..., 0] * alpha).astype(np.uint8)  # R
    out[..., 3] = (alpha * 255).astype(np.uint8)
    return out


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
        # Callable que devuelve el nivel de entrada 0..1. Lo consulta el hilo
        # del orbe, así no hace falta que nadie le esté empujando datos.
        self.level_source = level_source
        self._state = "idle"
        self._level = 0.0
        self._scale = 1.0
        self._visible = False
        self._hide_at = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hwnd = None
        self.error: str | None = None
        self.last_move: tuple[int, int, float] | None = None
        self._ready = threading.Event()

    # --- API pública (hilo-segura) -----------------------------------------

    def start(self) -> None:
        if not self.enabled:
            return
        self._thread = threading.Thread(
            target=self._run, name="dilo-overlay", daemon=True
        )
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def set_state(self, state: str, hold_s: float = 0.0) -> None:
        """`hold_s` > 0 vuelve solo a oculto tras ese tiempo (para done/error)."""
        self._state = state
        self._visible = state != "idle"
        self._hide_at = (time.perf_counter() + hold_s) if hold_s else 0.0
        if state != "recording":
            self._level = 0.0

    def set_level(self, level: float) -> None:
        # Suavizado asimétrico: sube rápido para que reaccione a la voz, baja
        # lento para que no parpadee entre sílabas.
        k = 0.5 if level > self._level else 0.12
        self._level += (level - self._level) * k

    # --- hilo propio --------------------------------------------------------

    def _run(self) -> None:
        try:
            self._create_window()
        except Exception as exc:
            self.error = str(exc)
            self._ready.set()
            return
        self._ready.set()

        phase = 0.0
        msg = w.wintypes.MSG()
        last_drawn = None
        try:
            while not self._stop.is_set():
                while w.user32.PeekMessageW(
                    ctypes.byref(msg), None, 0, 0, w.PM_REMOVE
                ):
                    w.user32.TranslateMessage(ctypes.byref(msg))
                    w.user32.DispatchMessageW(ctypes.byref(msg))

                if self._hide_at and time.perf_counter() >= self._hide_at:
                    self._visible = False
                    self._state = "idle"
                    self._hide_at = 0.0

                if self._visible:
                    phase += self._interval
                    # En cada cuadro: si mueves el mouse a otra pantalla a
                    # mitad del dictado, el orbe se va contigo. Consultar la
                    # posición del cursor cuesta microsegundos, y solo se
                    # mueve la ventana cuando el destino cambia de verdad.
                    self._reposition(force=last_drawn is not True)
                    if self._state == "recording" and self.level_source is not None:
                        self.set_level(self.level_source())
                    self._draw(self._state, self._level, phase)
                    if last_drawn is not True:
                        w.user32.ShowWindow(self._hwnd, w.SW_SHOWNOACTIVATE)
                        last_drawn = True
                elif last_drawn is not False:
                    w.user32.ShowWindow(self._hwnd, w.SW_HIDE)
                    last_drawn = False

                time.sleep(self._interval)
        finally:
            self._destroy()

    def _create_window(self) -> None:
        self._wndproc = w.WNDPROC(
            lambda h, m, wp, lp: w.user32.DefWindowProcW(h, m, wp, lp)
        )
        cls = w.WNDCLASSW()
        cls.lpfnWndProc = self._wndproc
        cls.lpszClassName = _CLASS_NAME
        cls.hInstance = None
        # Si ya estaba registrada (reinicio en la misma sesión) seguimos igual.
        w.user32.RegisterClassW(ctypes.byref(cls))

        x, y, _ = self._target_position(self.follow)
        self._hwnd = w.user32.CreateWindowExW(
            w.WS_EX_LAYERED | w.WS_EX_TRANSPARENT | w.WS_EX_TOPMOST
            | w.WS_EX_NOACTIVATE | w.WS_EX_TOOLWINDOW,
            _CLASS_NAME, "Dilo", w.WS_POPUP,
            x, y, SIZE_PX, SIZE_PX, None, None, None, None,
        )
        if not self._hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

        self._screen_dc = w.user32.GetDC(None)
        self._mem_dc = w.gdi32.CreateCompatibleDC(self._screen_dc)

        bmi = w.BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(w.BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = SIZE_PX
        bmi.bmiHeader.biHeight = -SIZE_PX  # negativo = top-down, como numpy
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = w.BI_RGB

        self._bits = w.wintypes.LPVOID()
        self._bitmap = w.gdi32.CreateDIBSection(
            self._screen_dc, ctypes.byref(bmi), w.DIB_RGB_COLORS,
            ctypes.byref(self._bits), None, 0,
        )
        if not self._bitmap:
            raise ctypes.WinError(ctypes.get_last_error())
        self._old_bmp = w.gdi32.SelectObject(self._mem_dc, self._bitmap)
        self._pos = w.wintypes.POINT(x, y)
        self._size = w.SIZE(SIZE_PX, SIZE_PX)
        self._src = w.wintypes.POINT(0, 0)
        self._blend = w.BLENDFUNCTION(w.AC_SRC_OVER, 0, 255, w.AC_SRC_ALPHA)

    @staticmethod
    def _target_position(follow: str = "cursor") -> tuple[int, int, float]:
        """Abajo al centro del monitor donde el usuario está trabajando."""
        left, top, right, bottom, dpi = w.active_monitor_area(follow)
        scale = dpi / _BASE_DPI
        x = left + (right - left - SIZE_PX) // 2
        y = bottom - SIZE_PX - int(_MARGIN_BOTTOM * scale)
        # Si el monitor es muy bajo, al menos que no se salga por arriba.
        y = max(top, y)
        return x, y, scale

    def _reposition(self, force: bool = False) -> None:
        """Sigue al monitor activo. Se llama en CADA cuadro, no solo al aparecer.

        Reposicionar solo al mostrarse dejaba el orbe clavado si movías el mouse
        a otra pantalla a mitad del dictado, que es justo cuando estás mirando.

        `SetWindowPos` explícito además del `pptDst` de UpdateLayeredWindow: el
        pptDst por sí solo no reubica de forma fiable una ventana que cruza a un
        monitor con distinto DPI, que es exactamente este caso.
        """
        x, y, scale = self._target_position(self.follow)
        if not force and (x, y) == (self._pos.x, self._pos.y):
            return
        self._scale = scale
        self._pos = w.wintypes.POINT(x, y)
        if self._hwnd:
            w.user32.SetWindowPos(
                self._hwnd, w.HWND_TOPMOST, x, y, SIZE_PX, SIZE_PX,
                w.SWP_NOACTIVATE,
            )
        self.last_move = (x, y, scale)
        log.write(f"orbe -> monitor en ({x},{y}) escala {scale:.2f}")

    def _draw(self, state: str, level: float, phase: float) -> None:
        canvas = _render(state, level, phase, self._scale)
        ctypes.memmove(self._bits, canvas.ctypes.data, canvas.nbytes)
        w.user32.UpdateLayeredWindow(
            self._hwnd, self._screen_dc, ctypes.byref(self._pos),
            ctypes.byref(self._size), self._mem_dc, ctypes.byref(self._src),
            0, ctypes.byref(self._blend), w.ULW_ALPHA,
        )

    def _destroy(self) -> None:
        try:
            if getattr(self, "_bitmap", None):
                w.gdi32.SelectObject(self._mem_dc, self._old_bmp)
                w.gdi32.DeleteObject(self._bitmap)
            if getattr(self, "_mem_dc", None):
                w.gdi32.DeleteDC(self._mem_dc)
            if getattr(self, "_screen_dc", None):
                w.user32.ReleaseDC(None, self._screen_dc)
            if self._hwnd:
                w.user32.DestroyWindow(self._hwnd)
        except Exception:
            pass
