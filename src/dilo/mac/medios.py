"""Pausa la música mientras dictas, en macOS.

En Windows hay una API del sistema para todo lo que suena (`media.py`). En
macOS la equivalente quedó cerrada a apps de terceros desde macOS 15.4, así
que aquí se habla con cada reproductor por AppleScript: **Spotify y Música**.
YouTube en el navegador no se puede pausar por esta vía.

Las mismas dos reglas que en Windows:

  * **Solo se reanuda lo que nosotros pausamos.** Si ya tenías la música en
    pausa, al terminar el dictado sigue en pausa. Nunca se arranca música que
    no estaba sonando, y nunca se abre un reproductor que estaba cerrado.
  * **Nada bloquea el dictado.** Pausar y reanudar van a una cola con un solo
    hilo, en orden: así un dictado cortísimo no puede reanudar antes de que la
    pausa termine (la carrera que en Windows dejaba la música parada).

La primera vez macOS pregunta si Dilo puede controlar Spotify (o Música). Si
dices que no, Dilo lo anota y no vuelve a intentarlo hasta reiniciarse.
"""

from __future__ import annotations

import queue
import subprocess
import threading
import time

from .. import log

# (nombre para el registro, identificador de la app)
REPRODUCTORES = (("Spotify", "com.spotify.client"), ("Música", "com.apple.Music"))

_NEGADO = "-1743"      # errAEEventNotPermitted: la persona dijo que no
_NADA = object()       # la cola no trajo nada en el plazo


def available() -> bool:
    return True


def _corriendo(ident: str) -> bool:
    """Sin esto, `tell application` ABRIRÍA el reproductor si está cerrado."""
    try:
        import AppKit

        return bool(AppKit.NSRunningApplication
                    .runningApplicationsWithBundleIdentifier_(ident))
    except Exception:
        return False


def _osascript(lineas: list[str], plazo: float = 30.0) -> tuple[str, str]:
    cmd = ["osascript"]
    for linea in lineas:
        cmd += ["-e", linea]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=plazo)
    return r.stdout.strip(), r.stderr.strip()


class MediaController:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.paused_apps: list[str] = []
        self.last_ms = 0.0
        self.last_sessions: list[tuple[str, str]] = []
        self._cola: queue.Queue = queue.Queue()
        self._hilo: threading.Thread | None = None
        self._negados: set[str] = set()
        self._pausados: list[tuple[str, str]] = []
        # Un dictado que se corta al instante (⌥2 para la @, un toque sin
        # querer) manda pausar y reanudar casi a la vez: si «reanudar» llega
        # dentro de este plazo, la música ni se toca.
        self.espera_pausa_s = 0.2
        # Spotify tarda en dar por hecha una pausa. Si se le pide seguir justo
        # después, todavía no está en pausa, no hace caso y la música se queda
        # parada. Pasó en la primera prueba en vivo, con ⌥2.
        self.margen_reanudar_s = 0.8
        self._t_pausa = 0.0

    # --- ciclo de vida ------------------------------------------------------

    def start(self) -> None:
        if not self.enabled:
            return
        self._hilo = threading.Thread(target=self._trabajar, name="dilo-media",
                                      daemon=True)
        self._hilo.start()

    def stop(self) -> None:
        if self._hilo is not None:
            self._cola.put(None)
            self._hilo.join(timeout=5.0)
            self._hilo = None

    def activar(self, si: bool) -> None:
        """Encender o apagar la pausa con Dilo en marcha (desde la ventana).

        Apagarla solo impide pausar lo siguiente: lo que Dilo ya pausó se
        sigue reanudando al terminar el dictado (ver `resume`).
        """
        self.enabled = si
        if si and self._hilo is None:
            self.start()

    def pause(self) -> None:
        if self.enabled and self._hilo is not None:
            self._cola.put("pausar")

    def resume(self) -> None:
        # Sin mirar `enabled`: si la pausa se apagó a mitad de un dictado, lo
        # que ya estaba pausado se reanuda igual.
        if self._hilo is not None:
            self._cola.put("reanudar")

    def describe(self, timeout: float = 3.0) -> list[tuple[str, str]]:
        """Qué reproductores hay abiertos y en qué estado (para diagnóstico)."""
        out = []
        for nombre, ident in REPRODUCTORES:
            if not _corriendo(ident):
                continue
            try:
                estado, err = _osascript(
                    [f'tell application id "{ident}" to return player state as text'],
                    plazo=timeout)
                out.append((nombre, estado or err))
            except Exception as exc:
                out.append((nombre, f"error: {exc}"))
        self.last_sessions = out
        return out

    # --- el hilo de la cola ----------------------------------------------------

    def _trabajar(self) -> None:
        pendiente = _NADA
        while True:
            if pendiente is _NADA:
                orden = self._cola.get()
            else:
                orden, pendiente = pendiente, _NADA
            if orden is None:
                return
            if orden == "pausar":
                try:
                    siguiente = self._cola.get(timeout=self.espera_pausa_s)
                except queue.Empty:
                    siguiente = _NADA
                if siguiente is None:       # se está cerrando: no se pausa
                    return
                if siguiente == "reanudar":
                    # Esta pausa sobra. Pero si sigue pausado algo de una
                    # pausa anterior (el atajo y luego manos libres), ese
                    # «reanudar» le toca a ella y no se puede perder.
                    if self._pausados:
                        pendiente = "reanudar"
                    continue
                pendiente = siguiente
            try:
                if orden == "pausar":
                    self._pausar()
                else:
                    self._reanudar()
            except Exception as exc:
                log.write(f"media: {orden} falló: {type(exc).__name__}: {exc}")

    def _pausar(self) -> None:
        t0 = time.perf_counter()
        for nombre, ident in REPRODUCTORES:
            if ident in self._negados or not _corriendo(ident):
                continue
            if any(i == ident for _n, i in self._pausados):
                continue
            salida, err = _osascript([
                f'tell application id "{ident}"',
                "if player state is playing then",
                "pause",
                'return "pausado"',
                "end if",
                "end tell",
                'return ""',
            ])
            if salida == "pausado":
                self._pausados.append((nombre, ident))
                self._t_pausa = time.monotonic()
            elif _NEGADO in err:
                self._negados.add(ident)
                log.write(f"media: macOS no deja a Dilo controlar {nombre} "
                          "(Ajustes del Sistema → Privacidad y seguridad → "
                          "Automatización)")
            elif err:
                log.write(f"media: {nombre}: {err[:160]}")
        self.paused_apps = [n for n, _i in self._pausados]
        self.last_ms = (time.perf_counter() - t0) * 1000

    def _reanudar(self) -> None:
        pausados, self._pausados = self._pausados, []
        self.paused_apps = []
        if not pausados:
            return
        espera = self._t_pausa + self.margen_reanudar_s - time.monotonic()
        if espera > 0:
            time.sleep(espera)
        for nombre, ident in pausados:
            if not _corriendo(ident):
                continue
            # Solo si sigue en pausa: si mientras dictabas le diste a otra
            # canción, o lo paraste tú, no se toca.
            _salida, err = _osascript([
                f'tell application id "{ident}"',
                "if player state is paused then play",
                "end tell",
            ])
            if err:
                log.write(f"media: no pude reanudar {nombre}: {err[:160]}")
