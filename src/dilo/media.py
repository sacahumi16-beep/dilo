"""Pausa la reproducción del sistema mientras dictas.

Usa las Global System Media Transport Controls de Windows: la misma API detrás
del panel de reproducción que sale al subir el volumen. Funciona con Spotify,
YouTube en el navegador, VLC, Windows Media Player y cualquier app que publique
una sesión de medios.

Dos reglas que evitan comportamientos molestos:

  * **Solo se reanuda lo que nosotros pausamos.** Si ya tenías la música en
    pausa, al terminar el dictado sigue en pausa. Nunca se arranca música que
    no estaba sonando.
  * **Nada bloquea el dictado.** Las llamadas WinRT viven en su propio hilo con
    su propio bucle de eventos; grabar arranca de inmediato aunque pausar tarde.

Limitación conocida: el audio sin sesión de medios (juegos, algunos reproductores
embebidos) no es controlable por esta vía. Windows no ofrece forma de pausarlo.
"""

from __future__ import annotations

import asyncio
import threading
import time

from . import log

_AVAILABLE = True
try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _Manager,
    )
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as _Status,
    )
except Exception:  # pragma: no cover - depende del entorno
    _AVAILABLE = False
    _Manager = None
    _Status = None


def available() -> bool:
    return _AVAILABLE


class MediaController:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled and _AVAILABLE
        self.paused_apps: list[str] = []
        self.last_ms = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._manager = None
        self._lock = threading.Lock()
        # Serializa pausar y reanudar DENTRO del bucle de eventos. Sin esto hay
        # una carrera real: en un dictado corto, `resume` empieza mientras
        # `pause` sigue esperando a `try_pause_async`, no encuentra nada que
        # reanudar, y cuando el pause termina la música queda parada para
        # siempre. Un lock de threading no sirve aquí: bloquearía el bucle.
        self._gate: asyncio.Lock | None = None
        self.last_sessions: list[tuple[str, str]] = []

    # --- ciclo de vida ------------------------------------------------------

    def start(self) -> None:
        if not self.enabled:
            return
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._gate = asyncio.Lock()
            ready.set()
            self._loop.run_forever()

        self._thread = threading.Thread(target=run, name="dilo-media", daemon=True)
        self._thread.start()
        ready.wait(timeout=3.0)
        # Pedir el manager por adelantado: la primera llamada tarda bastante y
        # no queremos pagarla en el primer dictado.
        self._submit(self._get_manager())

    def stop(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def activar(self, si: bool) -> None:
        """Encender o apagar la pausa con Dilo en marcha (desde la ventana).

        Apagarla solo impide pausar lo siguiente: lo que Dilo ya pausó se
        sigue reanudando al terminar el dictado (ver `resume`).
        """
        self.enabled = si and _AVAILABLE
        if self.enabled and self._loop is None:
            self.start()

    def _submit(self, coro):
        if self._loop is None:
            return None
        try:
            return asyncio.run_coroutine_threadsafe(coro, self._loop)
        except Exception:
            return None

    async def _get_manager(self):
        if self._manager is None:
            self._manager = await _Manager.request_async()
        return self._manager

    # --- API pública (no bloquea) -------------------------------------------

    def pause(self) -> None:
        """Pausa lo que esté sonando. Devuelve de inmediato."""
        if not self.enabled:
            return
        self._submit(self._pause())

    def resume(self) -> None:
        """Reanuda únicamente lo que este programa pausó.

        No mira `enabled`: si la pausa se apagó desde la ventana a mitad de un
        dictado, lo que ya estaba pausado se reanuda igual. Sin el bucle en
        marcha no hay nada que reanudar.
        """
        if self._loop is None:
            return
        self._submit(self._resume())

    # --- implementación -----------------------------------------------------

    async def _pause(self) -> None:
        async with self._gate:
            await self._pause_locked()

    async def _pause_locked(self) -> None:
        t0 = time.perf_counter()
        try:
            mgr = await self._get_manager()
            sessions = list(mgr.get_sessions())
        except Exception as exc:
            log.write(f"media: no pude listar sesiones — {exc}")
            return

        seen: list[tuple[str, str]] = []
        paused: list[str] = []
        for session in sessions:
            try:
                info = session.get_playback_info()
                app = session.source_app_user_model_id
                status = getattr(info.playback_status, "name",
                                 str(info.playback_status))
                seen.append((app, status))
                if info.playback_status != _Status.PLAYING:
                    continue
                if not info.controls.is_pause_enabled:
                    log.write(f"media: {app} suena pero no deja pausar")
                    continue
                if await session.try_pause_async():
                    paused.append(app)
                    await self._settle(session, _Status.PAUSED)
                else:
                    log.write(f"media: {app} rechazó la pausa")
            except Exception as exc:
                log.write(f"media: fallo con una sesión — {exc}")
                continue

        self.last_sessions = seen
        with self._lock:
            # Si ya había algo pausado por un dictado anterior sin reanudar,
            # se conserva para no perderlo de vista.
            for app in paused:
                if app not in self.paused_apps:
                    self.paused_apps.append(app)
        self.last_ms = (time.perf_counter() - t0) * 1000
        if paused:
            log.write(f"media: pausado {', '.join(paused)} "
                      f"en {self.last_ms:.0f} ms")
        else:
            log.write(f"media: nada que pausar · sesiones vistas: "
                      f"{seen or 'ninguna'}")

    @staticmethod
    async def _settle(session, target, timeout: float = 0.6) -> bool:
        """Espera a que la sesión refleje el estado pedido.

        `try_pause_async` confirma que el comando salió, no que el reproductor
        ya lo aplicó. Esperar aquí (dentro del lock) hace que un `resume`
        posterior vea un estado coherente.
        """
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            try:
                if session.get_playback_info().playback_status == target:
                    return True
            except Exception:
                return False
            await asyncio.sleep(0.03)
        return False

    async def _resume(self) -> None:
        # El lock garantiza que un pause en vuelo termine antes de intentar
        # reanudar, que es exactamente la carrera que dejaba la música muda.
        async with self._gate:
            await self._resume_locked()

    async def _resume_locked(self) -> None:
        with self._lock:
            targets = list(self.paused_apps)
            self.paused_apps.clear()
        if not targets:
            return

        try:
            mgr = await self._get_manager()
            sessions = list(mgr.get_sessions())
        except Exception as exc:
            log.write(f"media: no pude reanudar — {exc}")
            return

        resumed: list[str] = []
        for session in sessions:
            try:
                app = session.source_app_user_model_id
                if app not in targets:
                    continue
                # A propósito NO se consulta playback_status aquí. El estado
                # de la sesión va por detrás del comando: tras un try_pause
                # exitoso, Spotify sigue reportando PLAYING un rato. Fiarse de
                # eso hacía que resume concluyera "ya suena, no toco nada" y
                # dejara la música muda. La garantía de no reanudar lo que
                # pausó el usuario viene de `targets`, no del estado.
                if await session.try_play_async():
                    resumed.append(app)
            except Exception:
                continue

        if resumed:
            log.write(f"media: reanudado {', '.join(resumed)}")

    # --- diagnóstico --------------------------------------------------------

    async def _describe(self) -> list[tuple[str, str]]:
        mgr = await self._get_manager()
        out = []
        for s in mgr.get_sessions():
            info = s.get_playback_info()
            status = info.playback_status
            name = getattr(status, "name", str(status))
            out.append((s.source_app_user_model_id, name))
        return out

    def describe(self, timeout: float = 3.0) -> list[tuple[str, str]]:
        fut = self._submit(self._describe())
        if fut is None:
            return []
        try:
            return fut.result(timeout=timeout)
        except Exception:
            return []
