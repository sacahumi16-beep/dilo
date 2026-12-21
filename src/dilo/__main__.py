"""Dilo — dictado por voz para Windows y macOS.

Hotkey -> grabar -> ASR -> pulir -> inyectar. Esta máquina de estados es la
misma en los dos sistemas; lo que cambia (teclado, pegado, orbe, bandeja o
barra de menú, música) se elige abajo, una sola vez, según la plataforma.
"""

from __future__ import annotations

import argparse
import copy
import queue
import sys
import threading
import time

from .asr.openrouter_stt import OpenRouterSTT
from .audio.capture import (
    AudioCapture,
    describe_device,
    list_devices,
    resolve_candidates,
)
from .audio.encode import has_speech, limpiar_cjk, looks_hallucinated
from .audio.vad import FiltroSinPausas, FinSesion, Segmenter
from .asr.trozos import TranscripcionPorTrozos
from . import cuenta, log, media
from .config import Config, diferencias, empaquetado, load_config, project_root
from .context import window
from .eventos import Event, HotkeyEvent
from .format import commands, fechas as fmt_fechas, literales
from .format.gate import necesita_pulido
from .format.pipeline import Formatter
from .learn import corrections, dictionary, style
from .plataforma import ES_MAC
from .store import fallidos
from .store.db import Dictado, Store

if ES_MAC:
    from .mac import sistema as mac
    from .mac.barra import Tray
    from .mac.inyectar import TextInjector
    from .mac.medios import MediaController
    from .mac.orbe import Overlay
    from .mac.teclado import AtajoGlobal, HotkeyListener, pretty
else:
    from . import winapi as w
    from .hotkeys import AtajoGlobal, HotkeyListener, pretty
    from .output.inject import TextInjector
    from .output.overlay import Overlay
    from .output.tray import Tray
    MediaController = media.MediaController

# Dónde vive el icono de Dilo, para los mensajes.
_ICONO = "la barra de menú" if ES_MAC else "la bandeja"
_MIC_SISTEMA = "el del sistema" if ES_MAC else "el de Windows"

# Lo que Dilo aplica sin reiniciarse cuando config.toml cambia en disco: los
# ajustes de la ventana. Todo lo demás se lee una sola vez, al arrancar. Si se
# añade algo aquí, hay que aplicarlo en Dilo._aplicar_ajustes.
EN_CALIENTE = frozenset({
    ("hotkeys", "ptt"),
    ("audio", "device"),
    ("vad", "silence_ms"),
    ("format", "command_mode"),
    ("media", "pause_playback"),
    ("ui", "orb"),
    ("store", "aprender_correcciones"),
})


def _firma(ruta) -> tuple[int, int] | None:
    """(fecha de modificación en ns, tamaño) de un archivo; None si no está."""
    try:
        st = ruta.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _abrir(ruta, como_texto: bool = False) -> None:
    """Abre un archivo o carpeta con la aplicación por defecto del sistema."""
    if ES_MAC:
        mac.abrir(ruta, como_texto=como_texto)
        return
    import os
    try:
        os.startfile(str(ruta))
    except Exception as exc:
        log.write(f"no pude abrir {ruta}: {exc}")


def _lanzar_bat(nombre: str) -> None:
    import subprocess
    try:
        subprocess.Popen(["cmd.exe", "/c", "start", "", str(project_root() / nombre)],
                         cwd=str(project_root()))
    except Exception as exc:
        log.write(f"no pude lanzar {nombre}: {exc}")


def _abrir_ajustes() -> None:
    """La ventana de ajustes, esté o no empaquetado.

    Empaquetado no hay .bat que lanzar ni intérprete suelto: se relanza el
    propio .exe con una bandera. En desarrollo se sigue usando el .bat, que es
    lo que ya funcionaba y lo que el usuario tiene en el escritorio.
    """
    if ES_MAC:
        mac.lanzar_ajustes()
        return
    import subprocess
    if empaquetado():
        try:
            subprocess.Popen([sys.executable, "--ajustes"])
        except Exception as exc:
            log.write(f"no pude abrir los ajustes: {exc}")
        return
    _lanzar_bat("Ajustes.bat")


def beep(kind: str, enabled: bool) -> None:
    if not enabled:
        return
    if ES_MAC:
        from .mac.sonidos import pitido
        pitido(kind)
        return
    import winsound

    tones = {
        "start": (880, 60),
        "stop": (660, 50),
        "done": (1320, 70),
        "error": (300, 180),
        "abort": (440, 90),
    }
    freq, dur = tones.get(kind, (800, 60))
    try:
        winsound.Beep(freq, dur)
    except RuntimeError:
        pass


class Dilo:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.events: queue.Queue[HotkeyEvent] = queue.Queue()

        self._candidates = resolve_candidates(cfg.audio.device)
        self.capture = AudioCapture(
            sample_rate=cfg.audio.sample_rate,
            ring_seconds=cfg.audio.ring_seconds,
            device=self._candidates,
            mode=cfg.audio.mode,
            idle_close_s=cfg.audio.idle_close_s,
        )
        self.asr = OpenRouterSTT(
            api_key=cfg.openrouter.api_key,
            model=cfg.openrouter.stt_model,
            language=cfg.openrouter.language,
            timeout_s=cfg.openrouter.timeout_s,
            upload_mode=cfg.openrouter.upload_mode,
            codec=cfg.audio.codec,
            fallback_model=cfg.openrouter.fallback_model,
            hedge_s=cfg.openrouter.hedge_s,
            proveedores=cfg.openrouter.stt_proveedores,
            reintento_s=cfg.openrouter.reintento_s,
            reintento_hasta_s=cfg.openrouter.reintento_hasta_s,
        )
        self.formatter = (
            Formatter(
                api_key=cfg.openrouter.api_key,
                model=cfg.format.model,
                provider=cfg.format.provider,
                timeout_s=cfg.format.timeout_s,
                max_tokens=cfg.format.max_tokens,
                temperature=cfg.format.temperature,
                reasoning_effort=cfg.format.reasoning_effort,
            )
            if cfg.format.enabled and cfg.openrouter.api_key
            else None
        )
        self.injector = TextInjector(
            method=cfg.output.method,
            restore_clipboard_ms=cfg.output.restore_clipboard_ms,
            shift_paste_processes=cfg.output.shift_paste_processes,
        )
        self.store = Store() if cfg.store.enabled else None
        self.media = MediaController(enabled=cfg.media.pause_playback)
        self.orb = Overlay(
            enabled=cfg.ui.orb,
            level_source=lambda: self.capture.level,
        )
        self.listener = HotkeyListener(
            on_event=self.events.put,
            ptt=cfg.hotkeys.ptt,
            handsfree_key=cfg.hotkeys.handsfree_key,
            backend=cfg.hotkeys.backend,
            poll_ms=cfg.hotkeys.poll_ms,
        )

        self._t_start: float | None = None
        # Transcripción por trozos del dictado en curso (asr/trozos.py).
        self._trozos: TranscripcionPorTrozos | None = None
        self._handsfree = False
        self._session_cost = 0.0
        self._session_count = 0
        self._guard: threading.Timer | None = None
        # shutdown() puede entrar dos veces: por Ctrl+C y por el manejador de
        # cierre de consola. Cerrar dos veces revienta.
        self._shutdown_done = False
        self._ctx = window.WindowContext()
        self._segmenter: Segmenter | None = None
        # Cola SIN tope a propósito. Con tope, un put() bloqueado congelaría el
        # segmentador, su cursor dejaría de avanzar y el anillo daría la vuelta:
        # el audio desaparecería sin un solo error. El total está acotado por
        # la duración de la sesión, no por la cola.
        self._segments: queue.Queue = queue.Queue()
        self._segment_worker: threading.Thread | None = None
        self._ultimo = commands.Ultimo()
        # Vigilante de lo que corriges a mano; se crea en run(), con el
        # historial ya abierto.
        self._ediciones = None
        # Se compilan al arrancar, en start(). None = no sustituir nada.
        self._abreviaturas = None
        # Pega otra vez el último dictado (Alt+Shift+V por defecto).
        self.atajo_repegar = AtajoGlobal(
            cfg.hotkeys.repegar,
            lambda: threading.Thread(target=self._repegar, daemon=True).start())
        self._salir = threading.Event()
        # Dictados que se están transcribiendo o pegando ahora mismo; con
        # alguno en marcha no hay recarga de código (recarga.py).
        self._en_curso = 0
        self._en_curso_candado = threading.Lock()
        self._codigo_nuevo = False
        self._preparar_ajustes()
        acciones = {
            "Abrir Dilo": _abrir_ajustes,
            "Pegar de nuevo el último dictado": lambda: threading.Thread(
                target=self._repegar, daemon=True).start(),
            "Reintentar lo último que falló": self._reintentar_ultimo,
            "Editar diccionario": lambda: _abrir(project_root() / "diccionario.toml",
                                                 como_texto=True),
            "Ver gasto": lambda: _lanzar_bat("Ver gasto.bat"),
            "Ver registro": lambda: _abrir(project_root() / "dilo.log"),
            "-": lambda: None,
            "Abrir la carpeta de Dilo": lambda: _abrir(project_root()),
        }
        if ES_MAC:
            # Es un .bat de Windows. En Mac el gasto se ve en la ventana
            # (Cuenta), que es la misma información.
            del acciones["Ver gasto"]
        self.tray = Tray(
            titulo="Dilo · listo para dictar",
            acciones=acciones,
            al_salir=self._salir.set,
        ) if cfg.ui.tray else None

    # --- ciclo de vida ------------------------------------------------------

    def run(self) -> None:
        try:
            self.capture.start()   # en on_demand no abre nada todavía
        except Exception as exc:
            print(f"  No pude abrir el micrófono: {exc}")
            print("  Prueba `--list-devices` y pon el nombre en audio.device.")
            return
        try:
            self.listener.start()
        except OSError as exc:
            print(f"  El hook de teclado NO se pudo instalar: {exc}")
            print("  Suele ser un antivirus bloqueando SetWindowsHookEx.")
            print('  Prueba hotkeys.backend = "polling" en config.toml.')
            self.capture.stop()
            return
        # Cerrar la ventana con la X mataba el proceso sin limpiar: la música
        # se quedaba pausada. El registro no tenía ni una línea "fin".
        # (En Mac no hay consola que cerrar: las señales y el cierre de sesión
        # los atiende mac/app.py.)
        if not ES_MAC:
            w.on_console_close(self.shutdown)
        if self.store is not None:
            self.store.start()
            if self.store.error:
                print(f"  (historial desactivado: {self.store.error})")
                self.store = None

        # El diccionario se lee siempre, haya historial o no: las abreviaturas
        # son sustitución local y no dependen de SQLite para nada.
        terminos, snips, abrevs, err = dictionary.cargar()
        if err:
            print(f"  (diccionario.toml tiene un error: {err})")
        elif self.store is not None:
            dictionary.sincronizar(self.store, terminos, snips)
            print(f"  Diccionario: {len(terminos)} términos, "
                  f"{len(snips)} snippets")
        if self.cfg.format.abreviaturas:
            self._abreviaturas = literales.compilar(abrevs, aviso=log.write)
        self._ediciones = self._crear_vigilante()
        self.media.start()
        if self.tray is not None:
            self.tray.start()
            if self.tray.error:
                print(f"  ({_ICONO} no disponible: {self.tray.error})")
                self.tray = None
        if ES_MAC and self.listener.hook_error is not None and self.tray is not None:
            # Sin el permiso de Accesibilidad no llega ninguna tecla. macOS ya
            # mostró su aviso; este se queda en el Centro de notificaciones.
            self.tray.notificar(
                "Dilo necesita el permiso de Accesibilidad",
                "Ajustes del Sistema → Privacidad y seguridad → Accesibilidad → "
                "activa Dilo. Empieza a funcionar solo, sin reiniciar.",
                aviso=True)
        if ES_MAC and mac.ruta_bundle() is not None:
            # El aviso del micrófono, ya y no en el primer dictado.
            permiso = mac.microfono(pedir=True)
            log.write(f"micrófono: permiso {permiso}")
            if permiso == "no" and self.tray is not None:
                self.tray.notificar(
                    "Dilo no tiene permiso para el micrófono",
                    "Ajustes del Sistema → Privacidad y seguridad → Micrófono → "
                    "activa Dilo, y vuelve a abrir Dilo.",
                    aviso=True)
        self.orb.start()
        if self.orb.error:
            print(f"  (el orbe no se pudo crear: {self.orb.error})")
            log.write(f"orbe FALLÓ: {self.orb.error}")
        log.write(f"modelo={self.cfg.openrouter.stt_model} "
                  f"atajo={self.cfg.hotkeys.ptt} "
                  f"backends={self.listener.active_backends} "
                  f"micrófono={describe_device(self.capture.device)}")
        self.atajo_repegar.start()
        if self.atajo_repegar.error:
            print(f"  (atajo para pegar de nuevo desactivado: {self.atajo_repegar.error})")
            log.write(f"atajo repegar: {self.atajo_repegar.error}")
        # Lo que pasó de 7 días se va al arrancar; el resto espera en disco.
        try:
            borrados = fallidos.purgar()
            quedan = len(fallidos.pendientes())
            if borrados or quedan:
                log.write(f"fallidos: {quedan} por recuperar, {borrados} caducados")
            if quedan:
                print(f"  {quedan} dictado(s) sin transcribir: Ajustes → Fallidos")
        except Exception as exc:
            log.write(f"fallidos: no pude revisar la carpeta: {exc}")
        if not ES_MAC:
            # En Mac lo anota el propio event tap la primera vez que ve cada
            # tecla, sin un hilo sondeando el teclado.
            self._watch_raw_keys()
        self._vigilar_saldo()
        self._heartbeat()
        self._vigilar_archivos()
        self._segment_worker = threading.Thread(
            target=self._worker_segmentos, name="dilo-segmentos", daemon=True)
        self._segment_worker.start()
        threading.Thread(target=self.asr.warm, daemon=True).start()
        if self.formatter is not None:
            threading.Thread(target=self.formatter.warm, daemon=True).start()

        chord = pretty(self.cfg.hotkeys.ptt)
        hf = pretty(self.cfg.hotkeys.handsfree_key)
        print(f"  Dilo listo. Modelo: {self.cfg.openrouter.stt_model}")
        print(f"  Pulido: {self.cfg.format.model if self.formatter else 'desactivado'}")
        print(f"  Micrófono: {describe_device(self.capture.device)}")
        print(f"  Modo de micrófono: {self.cfg.audio.mode} "
              f"({len(self._candidates)} candidatos)")
        print(f"  Detección de teclas: {self.listener.active_backends}")
        if self.listener.hook_error is not None:
            if ES_MAC:
                print(f"  ({self.listener.hook_error})")
            else:
                print(f"  (el hook falló: {self.listener.hook_error} — "
                      f"sigo con polling, pero {chord}+{hf} escribirá un espacio)")
        print(f"\n  Mantener {chord}   -> dictar (push-to-talk)")
        print(f"  {chord}+{hf}        -> manos libres (toggle)")
        print("  Esc mientras graba    -> cancelar")
        print("  Ctrl+C aquí           -> salir\n")

        if self.tray is not None:
            if ES_MAC:
                print("  Icono en la barra de menú: clic para el menú y para salir.")
            else:
                print("  Icono en la bandeja: clic derecho para el menú y para salir.")

        try:
            while not self._salir.is_set():
                try:
                    ev = self.events.get(timeout=0.5)
                except queue.Empty:
                    ev = None
                if ev is not None:
                    try:
                        self._dispatch(ev)
                    except Exception as exc:
                        # Un evento malo no puede tumbar la app. Antes,
                        # cualquier excepción aquí salía del bucle y Dilo
                        # moría en silencio: el síntoma era "funcionó un rato
                        # y después nada".
                        import traceback
                        print(f"  ✕ error procesando {ev.kind.name}: "
                              f"{type(exc).__name__}: {exc}")
                        traceback.print_exc()
                        log.write(f"ERROR en {ev.kind.name}: {traceback.format_exc()}")
                        self._recover()
                # Entre un evento y el siguiente: lo que la ventana cambió en
                # config.toml. Aquí no se cruza con un dictado a medio atender.
                if self._ajustes_nuevos is not None or self._pendientes:
                    try:
                        self._aplicar_ajustes()
                    except Exception:
                        import traceback
                        log.write(f"ERROR aplicando ajustes: {traceback.format_exc()}")
                if self._codigo_nuevo and self._libre_para_reiniciar():
                    self._reiniciar_con_codigo_nuevo()
        except KeyboardInterrupt:
            print("\n  Saliendo...")
        finally:
            self.shutdown()

    def _watch_raw_keys(self) -> None:
        """Anota en el log la primera vez que cada tecla del atajo llega al SO.

        Hace al registro capaz de diagnosticarse solo: si el log queda sin
        dictados Y sin estas líneas, la tecla nunca llegó a Windows y no hay
        software que pueda detectarla. Si aparecen estas líneas pero no hay
        dictados, el fallo es de la lógica del atajo y es mío.
        """
        from .hotkeys import _KEY_VKS, _PRETTY

        spec = self.cfg.hotkeys.ptt
        parts = [k.strip().lower() for k in spec.split("+")]
        seen: set[str] = set()

        def watch():
            # Si se cambia la tecla desde la ventana, este vigilante se retira:
            # _cambiar_atajo arranca otro con la nueva.
            while self.cfg.hotkeys.ptt == spec:
                for name in parts:
                    if name not in seen and any(
                        w.is_key_down(vk) for vk in _KEY_VKS[name]
                    ):
                        seen.add(name)
                        log.write(f"tecla {_PRETTY.get(name, name)} vista por el "
                                  f"sistema (GetAsyncKeyState)")
                if len(seen) == len(parts):
                    return
                time.sleep(0.02)

        threading.Thread(target=watch, name="dilo-rawkeys", daemon=True).start()

    def _guardar_en_trastero(self, samples, ctx, motivo: str,
                             fallido_id: str | None = None) -> None:
        """Conserva en disco un dictado que no se pudo transcribir.

        Antes era un `deque` de tres en memoria: un reinicio o una racha de
        fallos lo perdía. Ahora va a `fallidos/` (ver store/fallidos.py) y se
        recupera desde la bandeja o desde Ajustes → Fallidos. Si lo que falló
        era ya un reintento, no se duplica: se anota otro intento.
        """
        try:
            if fallido_id:
                m = fallidos.meta(fallido_id) or {}
                fallidos.actualizar(fallido_id, error=motivo[:400],
                                    motivo=fallidos.motivo_legible(motivo),
                                    intentos=int(m.get("intentos", 0)) + 1)
            else:
                fallido_id = fallidos.guardar(
                    samples, self.cfg.audio.sample_rate,
                    app=ctx.process, titulo=ctx.title, error=motivo)
            log.write(f"fallidos: guardado {fallido_id} ({motivo[:120]})")
            if self.tray is not None:
                legible = fallidos.motivo_legible(motivo)
                self.tray.notificar(
                    "Un dictado no se pudo transcribir",
                    f"{legible}. Lo guardé: Ajustes → Fallidos, o "
                    f"«Reintentar» en este icono.", aviso=True)
        except Exception as exc:
            # Si ni el disco responde, al menos queda en el registro.
            log.write(f"fallidos: NO se pudo guardar el audio: {exc}")

    def _reintentar_ultimo(self) -> None:
        pend = fallidos.pendientes()
        if not pend:
            log.write("fallidos: no hay nada que reintentar")
            return
        m = pend[0]
        audio = fallidos.cargar(m["id"])
        if audio is None:
            log.write(f"fallidos: {m['id']} ya no está")
            return
        samples, _sr = audio
        print("  ↻ reintentando el último dictado que falló…")
        log.write(f"fallidos: reintentando {m['id']}")
        # Se escribe donde estés AHORA, que es donde quieres el texto.
        ctx = window.current()
        threading.Thread(
            target=lambda: self._transcribir_e_inyectar(samples, ctx,
                                                        fallido_id=m["id"]),
            daemon=True,
        ).start()

    def _repegar(self) -> None:
        """Pega otra vez el último dictado donde esté el cursor.

        Corre al pulsar el atajo, con Alt y Shift todavía abajo: si se pegara
        ya, la app recibiría Ctrl+Alt+Shift+V. Se espera a que se suelten.
        """
        texto = self._ultimo.texto
        if not texto and self.store is not None:
            fila = self.store.ultimo_dictado()
            texto = fila["final"] if fila is not None else ""
        if not texto:
            log.write("repegar: no hay ningún dictado todavía")
            beep("error", self.cfg.ui.beep)
            return
        if ES_MAC:
            # Las teclas que publica Dilo llevan sus modificadores puestos a
            # mano, así que basta con esperar a que sueltes ⌥⇧.
            from .mac.teclado import esperar_modificadores_sueltos
            esperar_modificadores_sueltos(1.5)
        else:
            fin = time.perf_counter() + 1.5
            mods = (w.VK_LMENU, w.VK_RMENU, w.VK_LSHIFT, w.VK_RSHIFT,
                    w.VK_LCONTROL, w.VK_RCONTROL, w.VK_LWIN, w.VK_RWIN)
            while any(w.is_key_down(v) for v in mods) and time.perf_counter() < fin:
                time.sleep(0.02)
            w.release_stuck_modifiers()
        out = texto + (" " if self.cfg.output.trailing_space else "")
        pegado = self.injector.inject(out)
        app = window.current().app
        if pegado and self._ediciones is not None:
            self._ediciones.pegado(texto, app)
        log.write(f'repegar: "{texto[:60]}" en {app or "?"}')

    def _tray_state(self, estado: str) -> None:
        """El icono de la bandeja refleja el mismo estado que el orbe.

        Importa cuando Dilo corre sin consola: es la única señal de que está
        vivo y de en qué anda.
        """
        if self.tray is not None:
            self.tray.set_state(estado)

    def _ejecutar_orden(self, instruccion: str, ctx) -> None:
        """Reescribe el último bloque en vez de escribir la orden.

        La reescritura se pide ANTES de borrar nada. Si falla, no se toca el
        texto que ya está en pantalla: la orden simplemente no surte efecto,
        que es infinitamente mejor que dejar a alguien sin su párrafo.
        """
        viejo = self._ultimo.texto
        print(f'  ⟳ orden: "{instruccion}"')
        with log.Timer("reescribir"):
            nuevo = commands.reescribir(self.formatter, viejo, instruccion)

        if not nuevo:
            self.orb.set_state("error", hold_s=1.5)
            beep("error", self.cfg.ui.beep)
            print("  ✕ no pude reescribir; dejo el texto como estaba")
            log.write("orden descartada: sin reemplazo válido, no se borró nada")
            return

        # GUARDIA DE FOCO. La reescritura tarda ~1 s, y en ese hueco el usuario
        # pudo cambiar de ventana. Borrar aquí a ciegas mandaría decenas de
        # retrocesos a una aplicación ajena y destruiría texto que no es
        # nuestro. Se comprueba justo antes de tocar nada.
        ahora = window.current()
        if ahora.process != ctx.process:
            self.orb.set_state("error", hold_s=1.5)
            beep("error", self.cfg.ui.beep)
            print(f"  ✕ cambiaste de {ctx.app or '?'} a {ahora.app or '?'}; "
                  "no reescribo para no borrar texto ajeno")
            log.write(f"orden cancelada: el foco paso de {ctx.process} a "
                      f"{ahora.process}; no se borro nada")
            return

        # A partir de aquí ya hay reemplazo en la mano y seguimos en la misma
        # ventana: ahora sí se puede borrar.
        cola = " " if self.cfg.output.trailing_space else ""
        if self._ediciones is not None:
            # Lo que se reescribe no lo corregiste tú: no hay nada que aprender.
            self._ediciones.olvidar_ultimo()
        self.injector.reemplazar(len(viejo) + len(cola), nuevo + cola)
        self._ultimo.guardar(nuevo, ctx.process)
        self.orb.set_state("done", hold_s=0.8)
        self._tray_state("idle")
        beep("done", self.cfg.ui.beep)
        print(f'  ✓ "{nuevo}"')
        log.write(f'reescrito en {ctx.app or "?"}: "{nuevo[:80]}"')

    def _aprender(self, crudo: str, final: str, app: str) -> None:
        """Mina el diff crudo/pulido y regenera la ficha de estilo si toca.

        Todo esto va en un hilo aparte: el texto ya está inyectado y la persona
        ya siguió con lo suyo. Aprender no puede costarle latencia a nadie.
        """
        def trabajar():
            try:
                for oido, correcto in corrections.extraer(crudo, final):
                    self.store.anotar_correccion(oido, correcto, app)
                promovidas = corrections.promover(self.store)
                for oido, correcto in promovidas:
                    log.write(f"aprendido: «{oido}» → «{correcto}»")
                    if self.cfg.ui.verbose:
                        print(f"  ↑ aprendí: «{oido}» → «{correcto}»")
                if style.toca_regenerar(self.store, app):
                    style.generar(self.store, self.formatter, app)
            except Exception as exc:
                log.write(f"aprendizaje: {type(exc).__name__}: {exc}")

        threading.Thread(target=trabajar, name="dilo-aprender",
                         daemon=True).start()

    def _recarga_activa(self) -> bool:
        """Solo en Mac y desde el repo: empaquetado el código no cambia, y en
        Windows falta el relanzador."""
        return ES_MAC and not empaquetado()

    def _revisar_codigo(self, estado: dict) -> None:
        """Una vuelta del vigilante sobre src/dilo (ver recarga.py)."""
        from . import recarga

        if self._codigo_nuevo:
            return
        firma = recarga.firma()
        ahora = time.monotonic()
        if "firma" not in estado:
            estado.update(firma=firma, cambio=None, fallida=None)
            return
        if firma != estado["firma"]:
            estado.update(firma=firma, cambio=ahora)
            return
        if estado["cambio"] is None or ahora - estado["cambio"] < recarga.QUIETO_S:
            return
        estado["cambio"] = None
        if firma == estado["fallida"]:
            return
        error = recarga.error_al_cargar()
        if error:
            estado["fallida"] = firma
            log.write(f"recarga: el código nuevo no carga ({error}); sigo con "
                      "el de antes hasta el próximo cambio")
            return
        log.write("recarga: código nuevo listo; me reinicio en cuanto no "
                  "estés dictando")
        self._codigo_nuevo = True

    def _libre_para_reiniciar(self) -> bool:
        return (self._t_start is None and not self._handsfree
                and self._segmenter is None and self._segments.empty()
                and self._en_curso == 0)

    def _reiniciar_con_codigo_nuevo(self) -> None:
        from . import recarga

        self._codigo_nuevo = False
        try:
            recarga.relanzar_al_morir()
        except Exception as exc:
            log.write(f"recarga: no pude dejar encargado el reinicio ({exc}); "
                      "sigo con el código de antes")
            return
        log.write("recarga: me reinicio para usar el código nuevo")
        self._salir.set()

    def _crear_vigilante(self):
        """Aprende de lo que corriges a mano (learn/ediciones.py).

        Solo en Mac: en Windows falta el lector del campo (UI Automation).
        Si algo falla aquí, Dilo dicta igual: solo no aprende de eso.
        """
        if not ES_MAC or self.store is None:
            return None
        try:
            from .learn.ediciones import Vigilante
            from .mac.campo import LectorCampos
            return Vigilante(LectorCampos(), self.store,
                             activo=self.cfg.store.aprender_correcciones,
                             al_aprender=self._aprendido_a_mano)
        except Exception as exc:
            log.write(f"ediciones: no arrancó ({type(exc).__name__}: {exc})")
            return None

    def _aprendido_a_mano(self, pares, promovidas) -> None:
        """Corre en el hilo del vigilante. Lo que pasa al diccionario se
        avisa: es la única señal de que esto funciona sin abrir el registro."""
        if self.cfg.ui.verbose:
            for oido, correcto in pares:
                print(f"  ✎ corregiste «{oido}» → «{correcto}»")
            for oido, correcto in promovidas:
                print(f"  ↑ aprendí: «{oido}» → «{correcto}»")
        if promovidas and self.tray is not None:
            nombres = ", ".join(f"«{c}»" for _o, c in promovidas)
            self.tray.notificar(f"Dilo aprendió {nombres}",
                                "La misma corrección se repitió; desde ahora lo "
                                "tiene en el diccionario. Si no era eso, "
                                "bórralo en Diccionario → Aprendidos.")

    def _vigilar_archivos(self, cada_s: float = 2.0) -> None:
        """Recarga lo que la ventana de ajustes cambia en disco.

        Así la ventana —que corre en OTRO proceso— puede modificar cosas sin
        reiniciar el dictado, y sin abrir ningún socket entre los dos. Un
        puerto en escucha dispararía el aviso del cortafuegos de Windows en el
        primer arranque, que en un producto es una pésima primera impresión.

          * `diccionario.toml` se recarga entero (si hay historial).
          * `config.toml`: los ajustes de la ventana (EN_CALIENTE) se aplican
            sin reiniciar, desde el bucle de eventos (`_aplicar_ajustes`). Lo
            demás queda anotado en el registro: se aplica al reiniciar.
        """
        ruta = dictionary.ruta()
        self._iniciar_vigilancia_config()

        def vigilar():
            anterior = ruta.stat().st_mtime if ruta.exists() else 0.0
            codigo: dict = {}
            while not self._shutdown_done:
                time.sleep(cada_s)
                try:
                    self._revisar_config()
                except Exception as exc:
                    log.write(f"vigilancia de config.toml: {exc}")
                if self._recarga_activa():
                    try:
                        self._revisar_codigo(codigo)
                    except Exception as exc:
                        log.write(f"recarga: {type(exc).__name__}: {exc}")
                if self.store is None:
                    continue
                try:
                    actual = ruta.stat().st_mtime if ruta.exists() else 0.0
                    if actual == anterior:
                        continue
                    anterior = actual
                    terminos, snips, abrevs, err = dictionary.cargar()
                    if err:
                        log.write(f"diccionario recargado con error: {err}")
                        continue
                    dictionary.sincronizar(self.store, terminos, snips)
                    if self.cfg.format.abreviaturas:
                        self._abreviaturas = literales.compilar(
                            abrevs, aviso=log.write)
                    log.write(f"diccionario recargado en caliente: "
                              f"{len(terminos)} términos, {len(snips)} snippets")
                    if self.cfg.ui.verbose:
                        print(f"  ↻ diccionario recargado: {len(terminos)} "
                              f"términos, {len(snips)} snippets")
                except Exception as exc:
                    log.write(f"vigilancia de archivos: {exc}")

        threading.Thread(target=vigilar, name="dilo-vigilar",
                         daemon=True).start()

    # --- ajustes en caliente ------------------------------------------------

    def _preparar_ajustes(self) -> None:
        """Estado de los ajustes en caliente (ver `_aplicar_ajustes`)."""
        # El vigilante deja aquí lo último leído de config.toml; el bucle de
        # eventos lo recoge. El candado solo protege ese traspaso.
        self._ajustes_candado = threading.Lock()
        self._ajustes_nuevos: Config | None = None
        # Tecla y micrófono que esperan a que termine el dictado en curso.
        # Solo los toca el bucle de eventos.
        self._pendientes: dict[str, str] = {}
        self._espera_anotada = False
        # Lo que el vigilante vio la última vez en disco.
        self._config_firma: tuple[int, int] | None = None
        self._config_visto: Config | None = None

    def _iniciar_vigilancia_config(self) -> None:
        """El punto de partida del vigilante: config.toml tal como está ahora.

        Se pasa además al bucle de eventos, que lo compara con lo que está
        corriendo: si la ventana guardó algo entre el arranque y este momento,
        se aplica ya en vez de perderse.
        """
        self._config_firma = _firma(project_root() / "config.toml")
        try:
            visto = load_config()
        except Exception as exc:
            log.write(f"config.toml no se pudo releer para vigilarlo: {exc}")
            self._config_visto = copy.deepcopy(self.cfg)
            return
        self._config_visto = visto
        with self._ajustes_candado:
            self._ajustes_nuevos = visto

    def _revisar_config(self) -> None:
        """Una vuelta del vigilante sobre config.toml (hilo del vigilante)."""
        firma = _firma(project_root() / "config.toml")
        if firma == self._config_firma:
            return
        if firma is not None and firma[1] == 0:
            # Recién vaciado para escribirlo: se mira en la siguiente vuelta.
            # Leído así, serían todos los valores por defecto.
            return
        self._config_firma = firma
        try:
            nuevo = load_config()
        except Exception as exc:
            log.write(f"config.toml cambió pero no se puede leer; sigo con lo "
                      f"de antes: {exc}")
            return
        antes, self._config_visto = self._config_visto, nuevo
        if antes is not None:
            # La llave viene de .env, no de config.toml.
            al_reiniciar = [f"{s}.{c}" for s, c in diferencias(antes, nuevo)
                            if (s, c) not in EN_CALIENTE
                            and (s, c) != ("openrouter", "api_key")]
            if al_reiniciar:
                log.write(f"config.toml: cambió {', '.join(al_reiniciar)}; eso "
                          "se aplica al reiniciar Dilo")
                if self.cfg.ui.verbose:
                    print(f"  ↻ config.toml: {', '.join(al_reiniciar)} se aplica "
                          "al reiniciar Dilo")
        with self._ajustes_candado:
            self._ajustes_nuevos = nuevo

    def _aplicar_ajustes(self) -> None:
        """Aplica lo que el vigilante encontró en config.toml.

        Corre en el bucle de eventos, entre un evento y el siguiente: nunca se
        cruza con un dictado que está empezando o terminando. Lo que solo se
        lee al usarlo (modo comando, pausa) y lo que se puede cambiar con un
        dictado en curso (orbe, música) se aplica en el acto. La tecla y el
        micrófono esperan a que no haya dictado en curso: cambiarlos a mitad
        cortaría la grabación o se perdería el soltar la tecla.

        Cada cambio se intenta una sola vez. Si falla, sigue lo anterior y se
        avisa en la bandeja (o la barra de menú); no se reintenta en cada vuelta.
        """
        t0 = time.perf_counter()
        with self._ajustes_candado:
            nuevo, self._ajustes_nuevos = self._ajustes_nuevos, None
        hechos: list[str] = []
        fallos: list[str] = []
        if nuevo is not None:
            self._aplicar_al_vuelo(nuevo, hechos, fallos)
            # Lo que está en disco manda: si la tecla vuelve a la de antes
            # antes de aplicarse, ya no queda nada pendiente.
            self._pendientes = {}
            if nuevo.hotkeys.ptt != self.cfg.hotkeys.ptt:
                self._pendientes["ptt"] = nuevo.hotkeys.ptt
            if nuevo.audio.device != self.cfg.audio.device:
                self._pendientes["device"] = nuevo.audio.device
            self._espera_anotada = False
        if self._pendientes:
            libre = (self._t_start is None and not self._handsfree
                     and self._segmenter is None)
            if libre:
                pendientes, self._pendientes = self._pendientes, {}
                if "ptt" in pendientes:
                    self._cambiar_atajo(pendientes["ptt"], hechos, fallos)
                if "device" in pendientes:
                    self._cambiar_microfono(pendientes["device"], hechos, fallos)
            elif not self._espera_anotada:
                self._espera_anotada = True
                log.write("ajustes: la tecla y el micrófono nuevos se aplican al "
                          "terminar el dictado en curso")
        if hechos or fallos:
            self._informar_ajustes(hechos, fallos,
                                   (time.perf_counter() - t0) * 1000)

    def _aplicar_al_vuelo(self, nuevo: Config, hechos: list[str],
                          fallos: list[str]) -> None:
        """Lo que se puede cambiar aunque estés dictando."""
        c = self.cfg
        si_no = lambda v: "sí" if v else "no"

        if nuevo.format.command_mode != c.format.command_mode:
            # Se lee en cada transcripción: basta con cambiarlo.
            c.format.command_mode = nuevo.format.command_mode
            hechos.append(f"modo comando: {si_no(c.format.command_mode)}")

        s = nuevo.vad.silence_ms
        if s != c.vad.silence_ms:
            # Se lee al encender manos libres. La invariante 4 manda: con
            # lead + tail >= silencio, los segmentos se solaparían.
            minimo = c.vad.lead_ms + c.vad.tail_ms
            if (isinstance(s, (int, float)) and not isinstance(s, bool)
                    and s > minimo):
                c.vad.silence_ms = s
                hechos.append(f"pausa que cierra una frase: {s} ms")
            else:
                fallos.append(f"la pausa de {s} ms es demasiado corta (tiene que "
                              f"pasar de {minimo} ms); sigue en "
                              f"{c.vad.silence_ms} ms")

        if nuevo.media.pause_playback != c.media.pause_playback:
            # Apagarla no deja nada en pausa: lo ya pausado se reanuda igual.
            self.media.activar(nuevo.media.pause_playback)
            c.media.pause_playback = nuevo.media.pause_playback
            hechos.append(f"pausar la música: {si_no(c.media.pause_playback)}")

        if nuevo.store.aprender_correcciones != c.store.aprender_correcciones:
            # Apagarlo suelta en el acto lo que se estaba vigilando.
            c.store.aprender_correcciones = nuevo.store.aprender_correcciones
            if self._ediciones is not None:
                self._ediciones.activar(c.store.aprender_correcciones)
            hechos.append("aprender de tus correcciones: "
                          f"{si_no(c.store.aprender_correcciones)}")

        if nuevo.ui.orb != c.ui.orb:
            self.orb.activar(nuevo.ui.orb)
            c.ui.orb = nuevo.ui.orb
            if c.ui.orb and self.orb.error:
                fallos.append(f"el orbe no se pudo crear ({self.orb.error})")
            else:
                hechos.append(f"orbe: {si_no(c.ui.orb)}")

    def _cambiar_atajo(self, ptt: str, hechos: list[str],
                       fallos: list[str]) -> None:
        """Cambia la tecla de dictar. Solo sin dictado en curso.

        El detector nuevo arranca ANTES de soltar el viejo. En Mac comparten
        el event tap, que así no se apaga entre medias; en Windows el nuevo
        instala su propio hook. Si el nuevo no arranca, el viejo ni se enteró.
        """
        hk = self.cfg.hotkeys
        nuevo = None
        try:
            nuevo = HotkeyListener(
                on_event=self.events.put,
                ptt=ptt,
                handsfree_key=hk.handsfree_key,
                backend=hk.backend,
                poll_ms=hk.poll_ms,
            )
            nuevo.start()
        except Exception as exc:
            # Una tecla que no existe, o en Windows un hook que no se instala:
            # la de antes sigue funcionando.
            if nuevo is not None:
                # Un hook que no arrancó a tiempo puede arrancar después: que
                # no avise de nada y se vaya, sin frenar el bucle.
                nuevo.silenciar()
                threading.Thread(target=nuevo.stop, name="dilo-atajo-fallido",
                                 daemon=True).start()
            motivo = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            fallos.append(f"la tecla «{ptt}» no sirve ({motivo}); sigue "
                          f"{pretty(hk.ptt)}")
            return
        viejo = self.listener
        viejo.silenciar()
        self.listener = nuevo
        # Sin dictado en curso, lo que quede en la cola solo puede venir del
        # atajo viejo (una pulsación de hace un instante), que ya no es el
        # atajo. Atendido después del cambio, empezaría una grabación cuyo
        # soltar ya nadie avisaría.
        self._vaciar_eventos()
        hk.ptt = ptt
        # Parar el viejo espera a sus hilos (en Windows, hasta 2 s): fuera del
        # bucle de eventos. Callado como está, ya no puede avisar de nada.
        threading.Thread(target=viejo.stop, name="dilo-atajo-viejo",
                         daemon=True).start()
        hechos.append(f"tecla para dictar: {pretty(ptt)}")
        if nuevo.hook_error is not None:
            log.write(f"atajo nuevo: {nuevo.hook_error}")
        if not ES_MAC:
            self._watch_raw_keys()

    def _vaciar_eventos(self) -> None:
        while True:
            try:
                self.events.get_nowait()
            except queue.Empty:
                return

    def _cambiar_microfono(self, nombre: str, hechos: list[str],
                           fallos: list[str]) -> None:
        """Cambia de micrófono. Solo sin dictado en curso."""
        antes = self.cfg.audio.device or _MIC_SISTEMA
        try:
            candidatos = resolve_candidates(nombre)
        except Exception as exc:
            # Por ejemplo, uno conectado después de arrancar Dilo: el sistema
            # de audio de este proceso todavía no lo conoce.
            log.write(f"micrófono «{nombre}»: {exc}")
            fallos.append(f"no encontré el micrófono «{nombre or _MIC_SISTEMA}»; "
                          f"sigue {antes} (si lo acabas de conectar, reinicia Dilo)")
            return
        try:
            self.capture.cambiar_candidatos(candidatos)
        except Exception as exc:
            # Solo en always_on, que lo abre en el acto. El siguiente dictado
            # lo vuelve a intentar.
            fallos.append(f"no pude abrir el micrófono «{nombre or _MIC_SISTEMA}» "
                          f"({str(exc).splitlines()[0]})")
        self._candidates = candidatos
        self.cfg.audio.device = nombre
        hechos.append(f"micrófono: {nombre or _MIC_SISTEMA}")

    def _informar_ajustes(self, hechos: list[str], fallos: list[str],
                          ms: float) -> None:
        if hechos:
            log.write(f"ajustes aplicados sin reiniciar en {ms:.0f} ms: "
                      + "; ".join(hechos))
            if self.cfg.ui.verbose:
                print("  ↻ ajustes aplicados: " + "; ".join(hechos))
        if not fallos:
            return
        for f in fallos:
            log.write(f"ajustes: NO aplicado: {f}")
            print(f"  ✕ ajuste no aplicado: {f}")
        if self.tray is not None:
            texto = "; ".join(fallos)
            self.tray.notificar("Dilo no pudo aplicar un ajuste",
                                texto[0].upper() + texto[1:] + ".", aviso=True)

    def _vigilar_saldo(self, cada_s: float = 1800.0) -> None:
        """Avisa en la bandeja cuando el saldo de OpenRouter va a acabarse.

        Sin esto el aviso llegaba como un dictado fallido con un 402, cuando ya
        habías hablado. Avisa una vez por cada bajada por debajo del umbral, no
        cada media hora.
        """
        if self.tray is None or not self.cfg.openrouter.api_key:
            return

        def vigilar():
            avisado = False
            time.sleep(90)       # que el arranque no compita con nada
            while not self._shutdown_done:
                s = cuenta.saldo(self.cfg.openrouter.api_key)
                if "error" not in s:
                    bajo = s["disponible"] < cuenta.UMBRAL_AVISO_USD
                    if bajo and not avisado and self.tray is not None:
                        self.tray.notificar(
                            "Te queda poco saldo en OpenRouter",
                            f"Quedan US${s['disponible']:.2f}. Recarga para "
                            f"que el dictado no falle.", aviso=True)
                        log.write(f"saldo bajo: US${s['disponible']:.2f}")
                    avisado = bajo
                time.sleep(cada_s)

        threading.Thread(target=vigilar, name="dilo-saldo", daemon=True).start()

    def _heartbeat(self, cada_s: float = 60.0) -> None:
        """Deja constancia periódica de que el proceso sigue vivo y vigilando.

        Un registro en silencio era ambiguo: no distinguía "estuviste seis
        minutos sin dictar" de "la app se murió". Con el latido, la ausencia de
        líneas pasa a significar algo concreto.

        Además detecta si el bucle de polling se está quedando corto: debería
        dar unas 5.000 vueltas por minuto a 12 ms. Muchas menos significa que
        el proceso está siendo frenado, y ahí sí se perderían pulsaciones.
        """
        esperadas = cada_s / (self.cfg.hotkeys.poll_ms / 1000.0)

        def latir_eventos():
            # En Mac no hay sondeo que vigilar: el tap atiende eventos. Lo que
            # dice algo aquí es cuántas teclas vio y cuántas veces macOS tuvo
            # que reactivarlo.
            while not self._shutdown_done:
                time.sleep(cada_s)
                if self._shutdown_done:
                    return
                log.write(
                    f"latido · vivo · {self.listener.active_backends} · "
                    f"{self.listener.keys_seen} teclas vistas · "
                    f"{self.listener.chords} acordes · "
                    f"{self._session_count} dictados · tap reactivado "
                    f"{getattr(self.listener, 'reactivaciones', 0)} veces"
                )

        if not getattr(self.listener, "sondea", True):
            threading.Thread(target=latir_eventos, name="dilo-latido",
                             daemon=True).start()
            return

        def latir():
            oyente = self.listener
            previo = oyente.polls
            while not self._shutdown_done:
                time.sleep(cada_s)
                if self._shutdown_done:
                    return
                if self.listener is not oyente:
                    # Se cambió la tecla desde la ventana: el detector es otro
                    # y cuenta desde cero. Este minuto no se juzga; si no,
                    # saldría una falsa alarma de polling lento.
                    oyente = self.listener
                    previo = oyente.polls
                    log.write(f"latido · vivo · atajo recién cambiado · "
                              f"{self._session_count} dictados")
                    continue
                ahora = oyente.polls
                vueltas = ahora - previo
                previo = ahora
                salud = vueltas / esperadas if esperadas else 1.0
                aviso = "  ATENCIÓN: el polling va lento" if salud < 0.5 else ""
                log.write(
                    f"latido · vivo · {vueltas} sondeos ({salud*100:.0f}% de lo "
                    f"esperado) · {oyente.chords} acordes · "
                    f"{self._session_count} dictados{aviso}"
                )

        threading.Thread(target=latir, name="dilo-latido", daemon=True).start()

    def _recover(self) -> None:
        """Vuelve a un estado limpio tras un error, sin reiniciar la app."""
        if self._guard is not None:
            self._guard.cancel()
        self._t_start = None
        self._soltar_trozos()
        # vaciar=True: un error en un evento ajeno (el orbe, media, un _begin
        # que falla) NO puede tirar frases que el usuario ya dijo.
        if self._segmenter is not None:
            self._parar_manos_libres(vaciar=True)
        self._handsfree = False
        self.listener.recording = False
        try:
            self.capture.close()
        except Exception:
            pass
        self.media.resume()
        self.orb.set_state("error", hold_s=1.5)

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self._guard is not None:
            self._guard.cancel()
        # Igual que en _recover: al cerrar se emite lo que quedara grabado, y
        # se espera a que la cola se vacíe antes de apagar nada.
        if self._segmenter is not None:
            self._parar_manos_libres(vaciar=True)
        fin = time.perf_counter() + 20.0
        while not self._segments.empty() and time.perf_counter() < fin:
            time.sleep(0.1)
        self._segments.put(None)
        # Reanudar antes de cerrar: si el usuario mata la app a mitad de un
        # dictado, no puede quedarse la música pausada para siempre.
        self.media.resume()
        time.sleep(0.15)
        self.media.stop()
        if self.tray is not None:
            self.tray.stop()
        self.orb.stop()
        self.atajo_repegar.stop()
        self.listener.stop()
        self.capture.stop()
        self.asr.close()
        if self.formatter is not None:
            self.formatter.close()
        if self._ediciones is not None:
            # Antes que el historial: aprende de lo que ya vio.
            self._ediciones.parar()
        if self.store is not None:
            self.store.stop()
        if self._session_count:
            print(
                f"  {self._session_count} dictados · "
                f"costo de la sesión ${self._session_cost:.4f}"
            )
        log.write(f"fin · {self._session_count} dictados · "
                  f"${self._session_cost:.4f}")
        if self._session_count == 0 and ES_MAC:
            log.write("DIAGNÓSTICO: no hubo ningún dictado en esta sesión. "
                      "Si tampoco aparece arriba una línea 'tecla ... vista por "
                      "el sistema', la tecla nunca llegó a Dilo: casi siempre "
                      "es el permiso de Accesibilidad. Si sí aparece pero no "
                      "hubo dictados, el fallo está en la lógica del atajo.")
        elif self._session_count == 0:
            log.write("DIAGNÓSTICO: no hubo ningún dictado en esta sesión. "
                      "Si tampoco aparece arriba una línea 'tecla ... vista por "
                      "el sistema', la tecla del atajo nunca llegó a Windows "
                      "(driver del teclado reasignándola). Si sí aparece pero "
                      "no hubo dictados, el fallo está en la lógica del atajo.")
        log.close()

    # --- máquina de estados -------------------------------------------------

    def _dispatch(self, ev: HotkeyEvent) -> None:
        if ev.kind is Event.PTT_DOWN:
            if not self._handsfree:
                self._begin()
        elif ev.kind is Event.PTT_UP:
            if self._handsfree:
                return
            if ev.held_s * 1000 < self.cfg.hotkeys.min_hold_ms:
                log.write(f"cancelado: toque de {ev.held_s * 1000:.0f} ms, "
                          "muy corto para dictar")
                self._cancel(quiet=True)
                return
            self._finish()
        elif ev.kind is Event.TOGGLE_HANDSFREE:
            if self._handsfree:
                self._parar_manos_libres()
            else:
                self._arrancar_manos_libres()
        elif ev.kind is Event.SONIDO_CONTINUO:
            if self._handsfree:
                self._parar_manos_libres(vaciar=False)
                beep("abort", self.cfg.ui.beep)
        elif ev.kind is Event.ABORT:
            log.write("cancelado: Esc")
            if self._handsfree:
                # Cancelación explícita del usuario: aquí SÍ se descarta.
                self._parar_manos_libres(vaciar=False)
            self._cancel()
        elif ev.kind is Event.PTT_CANCEL:
            # Mac: la Option del atajo era parte de otra combinación (⌥2 para
            # la @). Ni se transcribe ni suena. En manos libres no aplica: ahí
            # puedes escribir con Option sin cortar el dictado.
            if not self._handsfree:
                log.write("cancelado: el atajo iba con otra tecla (como ⌥2)")
                self._cancel(quiet=True)

    # --- manos libres -------------------------------------------------------

    def _arrancar_manos_libres(self) -> None:
        if self._segmenter is not None:
            return
        # PTT_DOWN ya pasó por _begin y dejó _t_start puesto y el guardia
        # armado. Hay que deshacer las dos cosas: si no, al apagar manos libres
        # _finish transcribiría TODA la sesión otra vez y la inyectaría
        # duplicada encima de los segmentos ya pegados.
        if self._guard is not None:
            self._guard.cancel()
            self._guard = None
        self._t_start = None
        # Manos libres trocea a su manera (vad.Segmenter) y pega cada frase.
        self._soltar_trozos()
        self._handsfree = True

        try:
            self.capture.ensure_open()
        except Exception as exc:
            print(f"  ✕ no pude abrir el micrófono: {exc}")
            self._handsfree = False
            return

        self.media.pause()
        self.listener.recording = True
        self._ctx = window.current()
        self.orb.set_state("recording")
        self._tray_state("recording")

        self._segmenter = Segmenter(
            self.capture,
            on_segment=self._segments.put,
            frame_ms=self.cfg.vad.frame_ms,
            silence_ms=self.cfg.vad.silence_ms,
            lead_ms=self.cfg.vad.lead_ms,
            tail_ms=self.cfg.vad.tail_ms,
            max_segment_s=self.cfg.vad.max_segment_s,
        )
        self._segmenter.start()
        log.write("manos libres: encendido")
        print(f"  ●● manos libres ACTIVO → {self._ctx.app or '?'}"
              f"   (vuelve a pulsar el atajo + Espacio para parar)")

    def _parar_manos_libres(self, vaciar: bool = True) -> None:
        self._handsfree = False
        seg, self._segmenter = self._segmenter, None
        if seg is not None:
            # vaciar=True emite lo que quedara grabado. Descartarlo por un
            # error ajeno sería perder texto que el usuario ya dijo.
            seg.stop(vaciar=vaciar)
            # Después de stop: el último segmento ya está en la cola, y la
            # marca va detrás. El worker suelta o tira lo que retenía.
            self._segments.put(FinSesion(vaciar=vaciar))
        self.listener.recording = False
        self.capture.release()
        self.media.resume()
        self.orb.set_state("idle")
        log.write(f"manos libres: apagado ({'vaciando' if vaciar else 'descartando'})")
        if self.cfg.ui.verbose:
            print("  ●● manos libres apagado")

    def _worker_segmentos(self) -> None:
        """Un solo hilo, en serie: así el orden de inyección queda garantizado
        por construcción y no por un buffer de reordenamiento."""
        filtro = FiltroSinPausas(self.cfg.vad.max_forzados_seguidos)
        # Tras detectar sonido continuo, lo que aún llegue de esa sesión se
        # tira: manos libres ya se está apagando.
        descartando = False
        while True:
            item = self._segments.get()
            if item is None:
                return
            if isinstance(item, FinSesion):
                lote = [] if descartando else filtro.fin_sesion(item.vaciar)
                descartando = False
                filtro.retenidos.clear()
            elif descartando:
                log.write(f"vad: segmento {item.indice} tirado (sonido continuo)")
                continue
            else:
                accion, lote = filtro.recibir(item)
                if accion == "retener":
                    log.write(f"vad: segmento {item.indice} retenido hasta "
                              f"ver si llega una pausa")
                    continue
                if accion == "continuo":
                    descartando = True
                    self._sonido_continuo(lote)
                    continue
            for seg in lote:
                try:
                    self._transcribir_e_inyectar(
                        seg.muestras, self._ctx, continua=seg.forzado
                    )
                except Exception as exc:
                    import traceback
                    log.write(f"segmento {seg.indice} falló: {traceback.format_exc()}")
                    print(f"  ✕ error en un segmento: {type(exc).__name__}: {exc}")

    def _sonido_continuo(self, lote) -> None:
        """Manos libres lleva demasiado sin una pausa: música o video.

        No se pega nada. El audio va a Fallidos por si de verdad era alguien
        leyendo en voz alta (se recupera desde la bandeja o Ajustes), y se
        apaga manos libres desde el hilo de eventos, que es quien lo manda.
        """
        import numpy as np
        segundos = sum(s.segundos for s in lote)
        log.write(f"manos libres: {segundos:.0f} s de sonido sin pausas "
                  f"({len(lote)} cortes seguidos), parece música; no pego nada")
        if self.cfg.ui.verbose:
            print(f"  ✕ {segundos:.0f} s sin una pausa: parece música o un video. "
                  f"Apago manos libres sin pegar nada.")
        try:
            ident = fallidos.guardar(
                np.concatenate([s.muestras for s in lote]),
                self.cfg.audio.sample_rate,
                app=self._ctx.process, titulo=self._ctx.title,
                error=fallidos.SONIDO_CONTINUO)
            log.write(f"fallidos: guardado {ident} (sonido continuo)")
        except Exception as exc:
            log.write(f"fallidos: NO se pudo guardar el audio: {exc}")
        self.events.put(HotkeyEvent(Event.SONIDO_CONTINUO))
        if self.tray is not None:
            self.tray.notificar(
                "Apagué el manos libres",
                f"Llevaba {segundos:.0f} s oyendo sonido sin pausas, como "
                f"música o un video, y no pegué nada. Si eras tú, está en "
                f"Ajustes → Fallidos.", aviso=True)

    def _begin(self) -> None:
        # Lo primero de todo: cuanto antes calle la música, menos entra al
        # micrófono. No bloquea, así que grabar arranca igual de rápido.
        self.media.pause()
        try:
            opened_ms = self.capture.ensure_open()
        except Exception as exc:
            print(f"  ✕ no pude abrir el micrófono: {exc}")
            log.write(f"abrir micrófono FALLÓ: {exc}")
            self.media.resume()
            self.orb.set_state("error", hold_s=2.0)
            self._tray_state("error")
            return
        # Mientras hablas, se toca la conexión con OpenRouter. Cuesta un GET
        # diminuto y descarta el socket rancio ANTES de que importe: el pico de
        # 30 s que se midió en producción llegó justo tras 15 minutos de
        # inactividad, la firma de una conexión keep-alive medio cerrada.
        # Va en un hilo aparte: nada puede retrasar el inicio de la grabación.
        threading.Thread(target=self.asr.warm, daemon=True).start()
        if self._ediciones is not None:
            # Electron tarda ~2 s en publicar su texto la primera vez: se le
            # pide ya, mientras hablas, y no al pegar (solo encola).
            self._ediciones.anticipar()

        log.write(f"grabando · micrófono {'reutilizado' if not opened_ms else f'abierto en {opened_ms:.0f} ms'}")
        self._t_start = self.capture.now()
        self._empezar_trozos(self._t_start)
        self.listener.recording = True
        self._ctx = window.current()
        self.orb.set_state("recording")
        self._tray_state("recording")
        beep("start", self.cfg.ui.beep)
        if self.cfg.ui.verbose:
            where = self._ctx.app or "?"
            mode = "manos libres" if self._handsfree else "push-to-talk"
            extra = f" · micrófono abierto en {opened_ms:.0f} ms" if opened_ms else ""
            print(f"  ● grabando ({mode}) → {where}{extra}")

        # Corte de seguridad: si nos pasamos del máximo, cerramos solos.
        if self._guard is not None:
            self._guard.cancel()
        self._guard = threading.Timer(
            self.cfg.audio.max_seconds, lambda: self.events.put(HotkeyEvent(Event.PTT_UP, held_s=999))
        )
        self._guard.daemon = True
        self._guard.start()

    def _empezar_trozos(self, t_start: float) -> None:
        self._soltar_trozos()
        if self.cfg.audio.trozos_min_s <= 0:
            return
        try:
            self._trozos = TranscripcionPorTrozos(
                self.capture,
                lambda m: self.asr.transcribe(m, self.cfg.audio.sample_rate),
                t_start, self.cfg.audio.preroll_ms,
                sample_rate=self.cfg.audio.sample_rate,
                min_trozo_s=self.cfg.audio.trozos_min_s,
                pausa_ms=self.cfg.audio.trozos_pausa_ms,
                frame_ms=self.cfg.vad.frame_ms,
            )
        except Exception as exc:
            # Sin trozos se transcribe entero al soltar, como siempre.
            log.write(f"trozos: no pude empezar ({type(exc).__name__}: {exc})")
            self._trozos = None

    def _soltar_trozos(self) -> None:
        trozos, self._trozos = self._trozos, None
        if trozos is not None:
            trozos.descartar()

    def _cancel(self, quiet: bool = False) -> None:
        self._soltar_trozos()
        if self._guard is not None:
            self._guard.cancel()
        self.capture.release()
        self.media.resume()
        self._t_start = None
        self.listener.recording = False
        self.orb.set_state("idle")
        if not quiet:
            beep("abort", self.cfg.ui.beep)
            if self.cfg.ui.verbose:
                print("  ✕ cancelado")

    def _finish(self) -> None:
        # Aqui es donde la persona deja de hablar. Todo lo que pase desde este
        # instante hasta que el ASR contesta es espera suya, incluido leer el
        # buffer y cerrar el microfono, que antes no los medía nadie.
        t_soltada = time.perf_counter()
        if self._guard is not None:
            self._guard.cancel()
        if self._t_start is None:
            return
        t_start, self._t_start = self._t_start, None
        self.listener.recording = False
        self.orb.set_state("processing")
        self._tray_state("processing")
        beep("stop", self.cfg.ui.beep)

        samples = self.capture.read_since(t_start, self.cfg.audio.preroll_ms)
        trozos, self._trozos = self._trozos, None
        if trozos is not None:
            try:
                trozos.cerrar(self.capture.total_samples)
            except Exception as exc:
                log.write(f"trozos: no pude cerrar ({type(exc).__name__}: {exc})")
                trozos.descartar()
                trozos = None
        self.capture.release()
        threading.Thread(
            target=self._process, args=(samples, t_soltada, trozos), daemon=True
        ).start()

    # --- trabajo pesado (fuera del hilo de eventos) -------------------------

    def _process(self, samples, t_soltada: float | None = None,
                 trozos: TranscripcionPorTrozos | None = None) -> None:
        # try/finally y no un resume por cada camino de salida: este método
        # tiene cinco returns distintos, y si uno se olvidara la música se
        # quedaría pausada para siempre.
        try:
            self._process_inner(samples, t_soltada, trozos)
        finally:
            self.media.resume()

    def _process_inner(self, samples, t_soltada: float | None = None,
                       trozos: TranscripcionPorTrozos | None = None) -> None:
        self._transcribir_e_inyectar(samples, self._ctx, t_soltada=t_soltada,
                                     trozos=trozos)

    def _transcribir_e_inyectar(self, *args, **kwargs) -> None:
        """Cuenta los dictados en marcha: con uno a medias no se recarga el
        código. El trabajo de verdad está en `_transcribir_e_inyectar_`."""
        with self._en_curso_candado:
            self._en_curso += 1
        try:
            self._transcribir_e_inyectar_(*args, **kwargs)
        finally:
            with self._en_curso_candado:
                self._en_curso -= 1

    def _transcribir_e_inyectar_(self, samples, ctx, continua: bool = False,
                                t_soltada: float | None = None,
                                fallido_id: str | None = None,
                                trozos: TranscripcionPorTrozos | None = None) -> None:
        """Camino único de audio a texto, compartido por push-to-talk y por
        cada segmento de manos libres.

        `continua=True` avisa de que el segmento se cortó por tiempo y la frase
        sigue: no hay que cerrarla con punto.
        """
        sr = self.cfg.audio.sample_rate
        seconds = len(samples) / sr
        if seconds < 0.35:
            self.orb.set_state("idle")
            if self.cfg.ui.verbose:
                print("  … demasiado corto, ignorado")
            return

        speech, detail = has_speech(samples)
        if not speech:
            if trozos is not None:
                trozos.descartar()
            self.orb.set_state("idle")
            log.write(f"descartado sin voz: {detail}")
            if self.cfg.ui.verbose:
                print(f"  … {detail}, no envío nada")
            return

        t0 = time.perf_counter()
        # Lo que se tardo en tener el audio listo para enviar. En manos libres
        # no hay tecla que soltar, asi que va a cero y no se inventa nada.
        ms_captura = (t0 - t_soltada) * 1000 if t_soltada is not None else 0.0
        try:
            with log.Timer(f"transcribir {seconds:.1f}s"):
                result = None
                if trozos is not None:
                    try:
                        result = trozos.resultado()
                    except Exception as exc:
                        # Un trozo falló: el audio entero, como siempre. Solo
                        # cuesta tiempo; el texto no se pierde.
                        log.write(f"trozos: falló un trozo ({_short_error(exc)}); "
                                  f"transcribo el audio entero")
                        result = None
                if result is None:
                    result = self.asr.transcribe(samples, sr)
        except Exception as exc:
            # LA INVARIANTE Nº1. Antes de esto, un fallo de red hacía `return` y
            # el audio se recolectaba: la persona había hablado treinta segundos
            # y no quedaba nada, ni forma de reintentar. Ahora se guarda en
            # memoria para poder recuperarlo desde la bandeja.
            self._guardar_en_trastero(samples, ctx, _short_error(exc), fallido_id)
            self.orb.set_state("error", hold_s=2.0)
            self._tray_state("error")
            beep("error", self.cfg.ui.beep)
            print(f"  ✕ error de transcripción: {_short_error(exc)}")
            print(f"     El audio quedó guardado: Ajustes → Fallidos, o {_ICONO} → «Reintentar»")
            return

        # Muletillas en chino («嗯。») pegadas a texto real. Va ANTES de todo
        # lo demás para que ni el Command Mode, ni el pulido, ni el
        # aprendizaje vean nunca esos caracteres.
        result.text, quitado = limpiar_cjk(result.text)
        if quitado:
            log.write(f"quitado del ASR: {quitado!r}")

        if not result.text:
            self.orb.set_state("idle")
            log.write("el modelo no devolvió texto")
            if self.cfg.ui.verbose:
                print("  … el modelo no devolvió texto")
            return

        # Última barrera contra alucinaciones: el modelo rellena el ruido con
        # muletillas de otros idiomas. Mejor no escribir nada que escribir
        # caracteres chinos en el documento de alguien.
        # Command Mode: «hazlo más corto» no se escribe, reescribe lo anterior.
        if (self.formatter is not None and self.cfg.format.command_mode
                and commands.es_orden(result.text, self._ultimo, ctx.process)):
            self._ejecutar_orden(result.text, ctx)
            return

        motivo = looks_hallucinated(result.text)
        if motivo:
            self.orb.set_state("idle")
            log.write(f"descartado por alucinación: {motivo}")
            if self.cfg.ui.verbose:
                print(f"  … descartado, parece alucinación: {motivo}")
            return

        text = result.text
        polish = None
        if self.formatter is not None:
            terminos = dictionary.para_prompt(
                self.store, ctx.process, result.text,
                self.cfg.store.max_terminos_prompt,
            )
            # El plazo va por LONGITUD del texto, no por lo que quede de un
            # presupuesto fijo. Medido contra el modelo real: 13 palabras se
            # pulen en 1,4-2,8 s y 168 palabras en 9,4-11,3 s. El tope fijo de
            # 2,5 s que había aquí condenaba a cualquier dictado largo a
            # perder el pulido entero; no se notaba solo porque el plazo no se
            # aplicaba de verdad (ver net.py: httpx lo reinicia con cada trozo).
            palabras = len(result.text.split())
            self.formatter.timeout_s = min(15.0, max(3.0, 2.0 + 0.07 * palabras))
            # ¿Hace falta pulir, o el transcript ya viene limpio?
            hace_falta, motivo = (True, "")
            if self.cfg.format.saltar_si_limpio:
                alias = [a for _t, al in (self.store.terminos(ctx.process)
                                          if self.store else [])
                         for a in al if not a.startswith("NOTA:")]
                hace_falta, motivo = necesita_pulido(result.text, alias)

            t_pul = time.perf_counter()
            if not hace_falta:
                log.write(f"pulido omitido: {motivo}")
                if self.cfg.ui.verbose:
                    print(f"  · pulido omitido ({motivo})")
                polish = None
                text = result.text
            else:
              with log.Timer("pulir"):
                polish = self.formatter.format(
                    result.text,
                    process=ctx.process,
                    title=ctx.title,
                    dictionary=terminos,
                    snippets=dictionary.snippets_para_prompt(self.store),
                    style_card=(self.store.style_card(ctx.process)
                                if self.store else ""),
                    continua=continua,
                )
              text = polish.text
            if polish is not None and polish.fell_back:
                # Nunca se pierde lo dictado: si el pulido falla, va el crudo.
                log.write(f"pulido descartado ({polish.fell_back}), uso el crudo")
                text = polish.text

        ms_pulido = (time.perf_counter() - t_pul) * 1000 if polish is not None else 0.0

        # Sustituciones literales del usuario («etcétera» -> «etc.»). Van
        # aquí, en local y en microsegundos, para no pagar una llamada de
        # red por un reemplazo que no admite excepciones.
        texto_llm = text
        text = literales.aplicar(text, self._abreviaturas)
        if self.cfg.format.fechas:
            text = fmt_fechas.aplicar(text, self.cfg.format.formato_fecha)
        # El diccionario declara «bro» en minuscula, que es como va en mitad de
        # frase, y el modelo lo copia literal tambien al abrir el dictado.
        text = literales.mayuscula_inicial(
            text, [t for t, _a in (self.store.terminos(ctx.process)
                                   if self.store else [])])
        out = text
        if self.cfg.output.trailing_space:
            out += " "
        t_iny = time.perf_counter()
        pegado = self.injector.inject(out)
        ms_inyectar = (time.perf_counter() - t_iny) * 1000
        if pegado and self._ediciones is not None:
            self._ediciones.pegado(text, ctx.process)
        self._ultimo.guardar(text, ctx.process)
        log.write(f'inyectado en {ctx.app or "?"}: "{text[:80]}"')
        if fallido_id:
            # Recuperado: se queda a la vista con su texto hasta que caduque,
            # por si hay que copiarlo otra vez.
            fallidos.actualizar(fallido_id, estado="recuperado", texto=text)
        self.orb.set_state("done", hold_s=0.8)
        self._tray_state("idle")
        beep("done", self.cfg.ui.beep)

        total = time.perf_counter() - t0
        self._session_count += 1
        cost_total = result.cost_usd or 0.0
        if polish is not None and polish.cost_usd:
            cost_total += polish.cost_usd
        self._session_cost += cost_total

        print(f'  ✓ "{text}"')
        if polish is not None and polish.changed and self.cfg.ui.verbose:
            print(f'    crudo: "{result.text}"')
        note = f" · pulido {polish.latency_s:.2f}s" if polish and not polish.fell_back else ""
        print(f"    {seconds:.1f}s audio · {total:.2f}s total{note} "
              f"· ${cost_total:.5f}")

        if self.store is not None:
            # El texto ANTERIOR a la sustitución local: si _aprender viera
            # «etc.» creería que lo corrigió el pulido y acabaría metiendo
            # un término al diccionario, que sí fuerza llamada de red.
            self._aprender(result.text, texto_llm, ctx.process)
            self.store.guardar_dictado(Dictado(
                crudo=result.text,
                final=text,
                app=ctx.process,
                titulo=ctx.title,
                audio_s=seconds,
                modelo_asr=result.model,
                modelo_pulido=(polish.model if polish else ""),
                costo_asr=result.cost_usd or 0.0,
                costo_pulido=(polish.cost_usd or 0.0) if polish else 0.0,
                latencia_s=total,
                t_captura_ms=ms_captura,
                t_encode_ms=result.encode_ms,
                t_asr_ms=result.latency_s * 1000 - result.encode_ms,
                t_pulido_ms=ms_pulido,
                t_inyectar_ms=ms_inyectar,
                # Lo que no cae en ninguna etapa: filtros, diccionario,
                # contexto. Si crece, es que algo local se esta comiendo tiempo.
                t_otros_ms=max(0.0, total * 1000 - result.latency_s * 1000
                               - ms_pulido - ms_inyectar),
            ))


def _short_error(exc: Exception) -> str:
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        body = exc.response.text[:300].replace("\n", " ")
        return f"HTTP {exc.response.status_code} — {body}"
    return f"{type(exc).__name__}: {exc}"


def debug_keys(cfg: Config) -> int:
    """Muestra en vivo lo que ve el hook, sin tocar audio ni red.

    Sirve para responder la primera pregunta cuando algo no funciona:
    ¿el acorde llega siquiera al programa?
    """
    if ES_MAC:
        from .mac.teclado import debug_teclas
        return debug_teclas(cfg.hotkeys.ptt, cfg.hotkeys.handsfree_key)

    import ctypes

    q: queue.Queue[HotkeyEvent] = queue.Queue()
    listener = HotkeyListener(
        on_event=q.put,
        ptt=cfg.hotkeys.ptt,
        handsfree_key=cfg.hotkeys.handsfree_key,
    )
    try:
        listener.start()
    except OSError as exc:
        print(f"\n  El hook de teclado NO se pudo instalar: {exc}")
        print("  Suele ser un antivirus o una política de seguridad bloqueando "
              "SetWindowsHookEx.\n")
        return 1

    # Espiamos TODAS las teclas, no solo el acorde. La diferencia entre "no
    # llega ninguna tecla" y "llegan teclas pero el acorde no" apunta a causas
    # totalmente distintas: en el primer caso otro programa tiene un hook antes
    # que el nuestro y se está tragando los eventos.
    names = {
        w.VK_LCONTROL: "Ctrl-izq", w.VK_RCONTROL: "Ctrl-der",
        w.VK_LWIN: "Win-izq", w.VK_RWIN: "Win-der",
        w.VK_LMENU: "Alt-izq", w.VK_RMENU: "Alt-der",
        w.VK_LSHIFT: "Shift-izq", w.VK_RSHIFT: "Shift-der",
        w.VK_SPACE: "Espacio", w.VK_ESCAPE: "Esc",
    }
    counters = {"total": 0, "mods": 0}
    original = listener._handle

    def spy(vk, is_down):
        counters["total"] += 1
        if vk in names:
            counters["mods"] += 1
            print(f"    tecla: {names[vk]:<10} {'abajo' if is_down else 'arriba':<6} "
                  f"(vk=0x{vk:02X})")
        return original(vk, is_down)

    listener._handle = spy

    admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    print(f"\n  Backends activos: {listener.active_backends}")
    print(f"  Acorde: {cfg.hotkeys.ptt} (+{cfg.hotkeys.handsfree_key} manos libres)")
    print(f"  Proceso elevado: {'sí' if admin else 'no'}")
    if listener.hook_error:
        print(f"  El hook falló: {listener.hook_error}")

    # Lector crudo de GetAsyncKeyState. Es la prueba definitiva: si mantienes
    # la tecla Win y esto NUNCA la marca, la tecla no está llegando a Windows
    # (Razer Synapse "Gaming Mode" desactiva la tecla Windows, por ejemplo) y
    # entonces no hay software que la pueda detectar.
    watched = {
        "Ctrl-izq": (w.VK_LCONTROL,), "Ctrl-der": (w.VK_RCONTROL,),
        "Win": (w.VK_LWIN, w.VK_RWIN), "BloqMayús": (w.VK_CAPITAL,),
        "Shift": (w.VK_LSHIFT, w.VK_RSHIFT), "Alt": (w.VK_LMENU, w.VK_RMENU),
    }
    raw_seen = {k: False for k in watched}

    def watch_raw():
        while True:
            for label, vks in watched.items():
                if any(w.is_key_down(vk) for vk in vks) and not raw_seen[label]:
                    raw_seen[label] = True
                    print(f"    [estado crudo] {label} SÍ llega a Windows")
            time.sleep(0.01)

    threading.Thread(target=watch_raw, daemon=True).start()

    print("\n  Presiona y suelta Ctrl y Win varias veces, juntas y por separado.")
    print("  Ctrl+C para salir.\n")
    try:
        while True:
            try:
                ev = q.get(timeout=1.0)
            except queue.Empty:
                continue
            extra = f"  (mantenido {ev.held_s*1000:.0f} ms)" if ev.held_s else ""
            ctx = window.current()
            print(f"  >>> {ev.kind.name}{extra}   [ventana: {ctx.process}]")
    except KeyboardInterrupt:
        pass
    finally:
        listener.stop()

    print(f"\n  Resumen del hook: {counters['total']} teclas vistas, "
          f"{counters['mods']} de ellas modificadores.")
    print("  Estado crudo (GetAsyncKeyState): " + " · ".join(
        f"{k} {'SÍ' if v else 'NUNCA'}" for k, v in raw_seen.items()))

    never = [k for k, v in raw_seen.items() if not v]
    if never:
        print(f"\n  >>> Estas teclas NUNCA llegaron al sistema: {', '.join(never)}")
        print("      Si presionaste alguna de ellas, el problema no es de este\n"
              "      programa: ningún software puede detectar una tecla que el\n"
              "      teclado no entrega.")
        print("      Causa típica: Razer Synapse en 'Gaming Mode' desactiva la\n"
              "      tecla Windows. Otros drivers y algunos teclados hacen igual.")
        print('      Arreglo: elige otra tecla en hotkeys.ptt (ej. "rctrl").')
    if counters["total"] == 0:
        print("\n  >>> Ninguna tecla llegó al hook, pero el estado crudo sí las ve.")
        print("      Otro programa tiene un hook antes que el nuestro y las")
        print("      consume. El backend 'polling' evita el problema:")
        print('      pon hotkeys.backend = "polling" en config.toml.')
    return 0


def main() -> int:
    # line_buffering: sin esto, cuando la salida va a un archivo o a un pipe
    # Python la almacena en buffer y no se ve nada hasta que el proceso muere.
    # utf-8: sin esto los acentos salen como mojibake fuera de la consola,
    # que es justo el texto que este programa produce.
    # Con pythonw.exe (sin consola) stdout y stderr son None, y cualquier
    # print() reventaría. Se redirigen a la nada: lo importante ya va al
    # registro en archivo.
    import os
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    # Antes de crear cualquier ventana: si no, el orbe sale borroso en
    # pantallas escaladas (la tuya está al 125 %). macOS ya escala solo.
    if not ES_MAC:
        w.set_dpi_awareness()

    parser = argparse.ArgumentParser(prog="dilo", description="Dictado por voz")
    parser.add_argument(
        "--list-devices", action="store_true", help="Lista los micrófonos disponibles"
    )
    parser.add_argument(
        "--debug-keys",
        action="store_true",
        help="Muestra los eventos del hotkey en vivo, sin audio ni red",
    )
    parser.add_argument("--model", help="Sobrescribe el modelo STT de la config")
    parser.add_argument(
        "--ajustes", action="store_true",
        help="Abre solo la ventana de ajustes (lo usa el icono de la bandeja)",
    )
    args = parser.parse_args()

    if args.ajustes:
        from .ui.settings import main as ajustes_main
        return ajustes_main()

    if args.list_devices:
        print(list_devices())
        return 0

    cfg = load_config()

    if args.debug_keys:
        return debug_keys(cfg)

    if ES_MAC and not cfg.openrouter.api_key and mac.ruta_bundle() is not None:
        # Primer arranque de Dilo.app: sin llave no hay consola donde pedirla,
        # así que se abre la ventana, que tiene el campo para pegarla. Al
        # conectarla, la ventana arranca el dictado sola.
        from .ui.settings import main as ajustes_main
        return ajustes_main()

    if not (mac.reclamar_instancia("dilo") if ES_MAC else w.claim_single_instance()):
        print(
            "\n  Ya hay otra instancia de Dilo corriendo.\n"
            "  Dos instancias dibujan dos orbes y ambas reaccionan al mismo\n"
            "  atajo, así que se dictaría dos veces y se pagaría dos veces.\n"
            "  Cierra la otra ventana (o la herramienta de prueba del orbe)\n"
            "  y vuelve a intentar.\n",
            file=sys.stderr,
        )
        return 1

    log_path = log.start()
    print(f"\n  Registro: {log_path}")

    # Sin consola (pythonw) un fallo no deja rastro en ninguna parte: el
    # proceso simplemente desaparece. Esta red lo escribe al registro.
    def _crash(tipo, valor, tb):
        import traceback
        log.write("FALLO NO CONTROLADO:\n"
                  + "".join(traceback.format_exception(tipo, valor, tb)))
        log.close()

    sys.excepthook = _crash
    threading.excepthook = lambda args: _crash(
        args.exc_type, args.exc_value, args.exc_traceback)
    if args.model:
        cfg.openrouter.stt_model = args.model

    if not cfg.openrouter.api_key:
        # Empaquetado no hay consola donde leer nada: un mensaje a stderr es un
        # doble clic que no hace absolutamente nada. Se abre la ventana de
        # ajustes, que ya tiene el campo para pegar la clave. Es además el
        # primer arranque de cualquiera que instale Dilo.
        if empaquetado():
            log.write("sin clave de API: abro los ajustes")
            from .ui.settings import main as ajustes_main
            return ajustes_main()
        print(
            "Falta OPENROUTER_API_KEY.\n"
            "Crea un archivo .env en la raíz del proyecto con:\n"
            "  OPENROUTER_API_KEY=sk-or-v1-...",
            file=sys.stderr,
        )
        return 1

    if ES_MAC:
        # La barra de menú y el orbe exigen el hilo principal: ahí corre
        # AppKit y el dictado va en un hilo propio (ver mac/app.py).
        from .mac.app import correr
        correr(Dilo(cfg))
        return 0
    Dilo(cfg).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

