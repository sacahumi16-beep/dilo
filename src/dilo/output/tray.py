"""Icono en la bandeja del sistema.

Sin esto había que dejar una ventana de consola abierta todo el día para que
el dictado funcionara, que es una carencia de producto: nadie deja una consola
negra ocupando la barra de tareas.

Con el icono, Dilo puede correr sin ventana (`pythonw.exe`) y aun así se ve que
está vivo y se puede cerrar. El icono cambia de color según el estado, igual
que el orbe, así que también sirve de indicador cuando el orbe no está visible.

Todo por ctypes: Shell_NotifyIconW sobre una ventana de solo mensajes.
"""

from __future__ import annotations

import ctypes
import threading
from typing import Callable

import numpy as np

from .. import log
from .. import winapi as w

_CLASE = "DiloTrayWindow"
_LADO = 32

# (centro, borde) en RGB, a juego con los estados del orbe.
_COLORES = {
    "idle": ((150, 152, 160), (95, 97, 110)),
    "recording": ((255, 138, 76), (200, 70, 30)),
    "processing": ((130, 160, 255), (70, 90, 220)),
    "done": ((110, 220, 150), (40, 160, 110)),
    "error": ((255, 100, 90), (200, 40, 40)),
}


def _crear_icono(estado: str) -> int:
    """Dibuja un círculo relleno y lo convierte en HICON."""
    centro, borde = _COLORES.get(estado, _COLORES["idle"])
    n = _LADO
    c = (n - 1) / 2.0
    yy, xx = np.ogrid[:n, :n]
    dist = np.sqrt((xx - c) ** 2 + (yy - c) ** 2)

    radio = n * 0.42
    alpha = np.clip((radio - dist) / 1.5, 0.0, 1.0)
    anillo = np.clip((dist - (radio - 3.0)) / 2.0, 0.0, 1.0) * alpha

    rgba = np.zeros((n, n, 4), dtype=np.uint8)
    for i in range(3):
        canal = centro[i] * (1 - anillo) + borde[i] * anillo
        rgba[..., 2 - i] = (canal * alpha).astype(np.uint8)   # BGRA premultiplicado
    rgba[..., 3] = (alpha * 255).astype(np.uint8)

    screen_dc = w.user32.GetDC(None)
    try:
        bmi = w.BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(w.BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = n
        bmi.bmiHeader.biHeight = -n          # top-down, como numpy
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = w.BI_RGB
        bits = w.wintypes.LPVOID()
        color = w.gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi),
                                         w.DIB_RGB_COLORS, ctypes.byref(bits),
                                         None, 0)
        if not color:
            return 0
        ctypes.memmove(bits, rgba.ctypes.data, rgba.nbytes)
        # La máscara se ignora con un bitmap de 32 bits con alfa, pero
        # CreateIconIndirect la exige igual.
        mask = w.gdi32.CreateBitmap(n, n, 1, 1, None)
        info = w.ICONINFO(fIcon=True, xHotspot=0, yHotspot=0,
                          hbmMask=mask, hbmColor=color)
        icono = w.user32.CreateIconIndirect(ctypes.byref(info))
        w.gdi32.DeleteObject(color)
        w.gdi32.DeleteObject(mask)
        return icono
    finally:
        w.user32.ReleaseDC(None, screen_dc)


NIF_INFO = 0x10
NIIF_INFO = 0x1
NIIF_WARNING = 0x2


class Tray:
    def __init__(self, titulo: str = "Dilo", acciones: dict[str, Callable] | None = None,
                 al_salir: Callable | None = None) -> None:
        self.titulo = titulo
        # dict ordenado: texto del menú -> función. "-" mete un separador.
        self.acciones = acciones or {}
        self.al_salir = al_salir
        self.error: str | None = None
        self._hwnd = None
        self._icono = 0
        self._estado = "idle"
        self._hilo: threading.Thread | None = None
        self._listo = threading.Event()
        self._nid: w.NOTIFYICONDATAW | None = None
        self._ids: dict[int, Callable] = {}

    # --- API pública --------------------------------------------------------

    def start(self) -> None:
        self._hilo = threading.Thread(target=self._run, name="dilo-tray",
                                      daemon=True)
        self._hilo.start()
        self._listo.wait(timeout=3.0)

    def stop(self) -> None:
        if self._hwnd:
            w.user32.PostMessageW(self._hwnd, w.WM_DESTROY, 0, 0)
        if self._hilo is not None:
            self._hilo.join(timeout=2.0)

    def set_state(self, estado: str) -> None:
        if estado == self._estado or not self._nid:
            return
        self._estado = estado
        nuevo = _crear_icono(estado)
        if not nuevo:
            return
        viejo, self._icono = self._icono, nuevo
        self._nid.uFlags = w.NIF_ICON
        self._nid.hIcon = nuevo
        w.shell32.Shell_NotifyIconW(w.NIM_MODIFY, ctypes.byref(self._nid))
        if viejo:
            w.user32.DestroyIcon(viejo)

    def set_tip(self, texto: str) -> None:
        if not self._nid:
            return
        self._nid.uFlags = w.NIF_TIP
        self._nid.szTip = texto[:127]
        w.shell32.Shell_NotifyIconW(w.NIM_MODIFY, ctypes.byref(self._nid))

    def notificar(self, titulo: str, texto: str, aviso: bool = False) -> None:
        """Globo de Windows junto al icono (centro de notificaciones en 11).

        Para avisos que no pueden esperar a que abras Ajustes: un dictado que
        no se pudo transcribir o el saldo a punto de acabarse.
        """
        if not self._nid:
            return
        self._nid.uFlags = NIF_INFO
        self._nid.szInfoTitle = titulo[:63]
        self._nid.szInfo = texto[:255]
        self._nid.dwInfoFlags = NIIF_WARNING if aviso else NIIF_INFO
        w.shell32.Shell_NotifyIconW(w.NIM_MODIFY, ctypes.byref(self._nid))

    # --- hilo propio --------------------------------------------------------

    def _run(self) -> None:
        try:
            self._crear()
        except Exception as exc:
            self.error = str(exc)
            self._listo.set()
            return
        self._listo.set()

        msg = w.wintypes.MSG()
        while w.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            w.user32.TranslateMessage(ctypes.byref(msg))
            w.user32.DispatchMessageW(ctypes.byref(msg))
        self._destruir()

    def _crear(self) -> None:
        self._wndproc = w.WNDPROC(self._proc)
        cls = w.WNDCLASSW()
        cls.lpfnWndProc = self._wndproc
        cls.lpszClassName = _CLASE
        w.user32.RegisterClassW(ctypes.byref(cls))

        # Ventana de solo mensajes: no se dibuja, no sale en la barra, solo
        # recibe los eventos del icono.
        self._hwnd = w.user32.CreateWindowExW(
            0, _CLASE, "Dilo", 0, 0, 0, 0, 0,
            w.wintypes.HWND(w.HWND_MESSAGE), None, None, None,
        )
        if not self._hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

        self._icono = _crear_icono("idle")
        nid = w.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(w.NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = w.NIF_MESSAGE | w.NIF_ICON | w.NIF_TIP
        nid.uCallbackMessage = w.WM_TRAYICON
        nid.hIcon = self._icono
        nid.szTip = self.titulo[:127]
        if not w.shell32.Shell_NotifyIconW(w.NIM_ADD, ctypes.byref(nid)):
            raise ctypes.WinError(ctypes.get_last_error())
        self._nid = nid
        log.write("bandeja: icono añadido")

    def _destruir(self) -> None:
        if self._nid:
            w.shell32.Shell_NotifyIconW(w.NIM_DELETE, ctypes.byref(self._nid))
            self._nid = None
        if self._icono:
            w.user32.DestroyIcon(self._icono)
            self._icono = 0

    def _proc(self, hwnd, msg, wparam, lparam):
        if msg == w.WM_TRAYICON:
            evento = lparam & 0xFFFF
            if evento in (w.WM_RBUTTONUP, w.WM_LBUTTONUP):
                self._menu()
            return 0
        if msg == w.WM_COMMAND:
            fn = self._ids.get(wparam & 0xFFFF)
            if fn is not None:
                threading.Thread(target=fn, daemon=True).start()
            return 0
        if msg == w.WM_DESTROY:
            w.user32.PostQuitMessage(0)
            return 0
        return w.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _menu(self) -> None:
        menu = w.user32.CreatePopupMenu()
        self._ids = {}
        siguiente = 1000
        for texto, fn in self.acciones.items():
            if texto == "-":
                w.user32.AppendMenuW(menu, w.MF_SEPARATOR, 0, None)
                continue
            self._ids[siguiente] = fn
            w.user32.AppendMenuW(menu, w.MF_STRING, siguiente, texto)
            siguiente += 1
        w.user32.AppendMenuW(menu, w.MF_SEPARATOR, 0, None)
        salir_id = siguiente
        w.user32.AppendMenuW(menu, w.MF_STRING, salir_id, "Salir de Dilo")

        pt = w.wintypes.POINT()
        w.user32.GetCursorPos(ctypes.byref(pt))
        # Sin esto el menú se queda pegado en pantalla al hacer clic fuera:
        # es un requisito documentado de TrackPopupMenu desde una bandeja.
        w.user32.SetForegroundWindow(self._hwnd)
        elegido = w.user32.TrackPopupMenu(
            menu, w.TPM_RIGHTBUTTON | w.TPM_RETURNCMD,
            pt.x, pt.y, 0, self._hwnd, None,
        )
        w.user32.DestroyMenu(menu)

        if elegido == salir_id:
            if self.al_salir is not None:
                threading.Thread(target=self.al_salir, daemon=True).start()
        elif elegido in self._ids:
            threading.Thread(target=self._ids[elegido], daemon=True).start()
