"""Ajustes en caliente: lo que la ventana guarda en config.toml, Dilo lo aplica
sin reiniciarse.

Sin micrófono, sin teclas y sin red. El detector de teclas, la captura, el
orbe, la música y la bandeja son dobles que anotan lo que se les pide, y
config.toml vive en una carpeta temporal. Se prueba la lógica del núcleo: qué
se aplica al vuelo, qué espera a que termine el dictado, qué pasa si algo no
sirve, y que la ventana y el núcleo se entienden a través del disco.
"""

import copy
import queue
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, "src")

import dilo.__main__ as nucleo
from dilo import config, log
from dilo.config import Config, diferencias, load_config
from dilo.eventos import Event, HotkeyEvent
from dilo.plataforma import ES_MAC
from dilo.ui import settings

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


class OyenteFalso:
    """Hace de HotkeyListener: anota en vez de escuchar el teclado.

    «nada» no es una tecla (falla al crearlo); con «sin-hook» se crea pero no
    arranca, como un hook de Windows que tarda más de la cuenta.
    """

    creados = []

    def __init__(self, on_event, ptt, handsfree_key="space", backend="auto", poll_ms=12):
        if ptt == "nada":
            raise ValueError("Tecla desconocida en 'nada': ['nada'].\nVálidas: ...")
        OyenteFalso.creados.append(self)
        self._emit = on_event
        self.ptt = ptt
        self.iniciado = self.callado = False
        self.parado = threading.Event()
        self.recording = False
        self.hook_error = None
        self.polls = self.chords = self.keys_seen = 0

    def start(self):
        if self.ptt == "sin-hook":
            raise RuntimeError("El hook de teclado no arrancó (timeout)")
        self.iniciado = True

    def stop(self):
        self.parado.set()

    def silenciar(self):
        self.callado = True
        self._emit = lambda ev: None


class CapturaFalsa:
    def __init__(self):
        self.cambios = []
        self.device = 1

    def cambiar_candidatos(self, candidatos):
        self.cambios.append(list(candidatos))
        self.device = candidatos[0]


class Interruptor:
    """Hace de orbe y de música: solo importa que se les pida activar."""

    def __init__(self, enabled):
        self.enabled = enabled
        self.llamadas = []
        self.error = None

    def activar(self, si):
        self.llamadas.append(si)
        self.enabled = si


class BandejaFalsa:
    def __init__(self):
        self.avisos = []

    def notificar(self, titulo, texto, aviso=False):
        self.avisos.append((titulo, texto, aviso))


def dilo_falso(cfg):
    """Un Dilo sin __init__: nada de micrófono, teclado, red ni ventanas."""
    cfg.ui.verbose = False
    d = nucleo.Dilo.__new__(nucleo.Dilo)
    d.cfg = cfg
    d.events = queue.Queue()
    d.listener = OyenteFalso(d.events.put, cfg.hotkeys.ptt)
    d.capture = CapturaFalsa()
    d._candidates = [1]
    d.orb = Interruptor(cfg.ui.orb)
    d.media = Interruptor(cfg.media.pause_playback)
    d.tray = BandejaFalsa()
    d._t_start = None
    d._handsfree = False
    d._segmenter = None
    d._shutdown_done = False
    d._session_count = 0
    d._watch_raw_keys = lambda: None      # en Windows leería el teclado
    d._preparar_ajustes()
    return d


def main():
    tmp = Path(tempfile.mkdtemp())
    # Todo lo que lee o escribe config.toml (el núcleo y la ventana) va a la
    # carpeta temporal, con la plantilla de verdad.
    config.carpeta_datos = lambda: tmp
    (tmp / "config.example.toml").write_text(
        Path("config.example.toml").read_text(encoding="utf-8"), encoding="utf-8")
    lineas = []
    log.write = lineas.append
    nucleo.HotkeyListener = OyenteFalso
    mics = {"": [1], "USB": [7, 8]}

    def resolver(nombre):
        if nombre not in mics:
            raise ValueError(f"No encontré un micrófono que contenga {nombre!r}")
        return mics[nombre]

    nucleo.resolve_candidates = resolver

    # --- qué cambió ---
    print("\n  Qué cambió en config.toml")
    a, b = Config(), Config()
    b.hotkeys.ptt, b.openrouter.stt_model = "f13", "otro/modelo"
    check("ve las claves que cambiaron",
          sorted(diferencias(a, b)) == [("hotkeys", "ptt"), ("openrouter", "stt_model")],
          str(diferencias(a, b)))
    check("sin cambios, nada", diferencias(a, Config()) == [])

    # --- con un dictado en curso ---
    print("\n  Con un dictado en curso")
    d = dilo_falso(load_config())
    viejo = d.listener
    d._t_start = 12.5                    # grabando
    n = copy.deepcopy(d.cfg)
    n.format.command_mode = False
    n.vad.silence_ms = 1200
    n.ui.orb = False
    n.media.pause_playback = False
    n.hotkeys.ptt = "f13"
    n.audio.device = "USB"
    d._ajustes_nuevos = n
    d._aplicar_ajustes()
    check("el modo comando cambia ya", d.cfg.format.command_mode is False)
    check("la pausa cambia ya", d.cfg.vad.silence_ms == 1200)
    check("el orbe se apaga ya", d.orb.llamadas == [False] and d.cfg.ui.orb is False)
    check("la música deja de pausarse ya",
          d.media.llamadas == [False] and d.cfg.media.pause_playback is False)
    check("la tecla espera a que termines",
          d.listener is viejo and not viejo.callado and d.cfg.hotkeys.ptt != "f13")
    check("el micrófono también", d.capture.cambios == [] and d.cfg.audio.device == "")
    d._aplicar_ajustes()                 # otra vuelta del bucle, aún grabando
    check("lo que ya se aplicó no se repite",
          d.orb.llamadas == [False] and d.media.llamadas == [False])
    check("la espera se anota una sola vez",
          sum("al terminar el dictado en curso" in l for l in lineas) == 1)

    # --- al terminar ---
    print("\n  Al terminar el dictado")
    d.events.put(HotkeyEvent(Event.PTT_DOWN))    # del atajo viejo, sin atender
    d._t_start = None
    d._aplicar_ajustes()
    nuevo = d.listener
    check("entra la tecla nueva",
          nuevo is not viejo and nuevo.ptt == "f13" and nuevo.iniciado
          and d.cfg.hotkeys.ptt == "f13")
    check("el detector viejo se calla y se para", viejo.callado and viejo.parado.wait(2.0))
    check("lo que alcanzó a avisar el viejo se descarta", d.events.empty())
    nuevo._emit(HotkeyEvent(Event.PTT_DOWN))
    check("el nuevo sí avisa al bucle", d.events.qsize() == 1)
    d._vaciar_eventos()
    check("entra el micrófono nuevo",
          d.capture.cambios == [[7, 8]] and d.cfg.audio.device == "USB"
          and d._candidates == [7, 8])
    check("no queda nada pendiente", not d._pendientes and d._ajustes_nuevos is None)
    check("sin avisos de error", d.tray.avisos == [], str(d.tray.avisos))
    check("queda en el registro",
          any("ajustes aplicados sin reiniciar" in l and "F13" in l for l in lineas),
          " | ".join(l for l in lineas if "ajustes" in l)[:200])

    # --- manos libres también es un dictado en curso ---
    print("\n  Manos libres")
    n = copy.deepcopy(d.cfg)
    n.hotkeys.ptt = "rshift"
    d._handsfree = True
    d._ajustes_nuevos = n
    d._aplicar_ajustes()
    check("con manos libres encendido, la tecla espera", d.cfg.hotkeys.ptt == "f13")
    d._handsfree = False
    d._aplicar_ajustes()
    check("al apagarlo, entra", d.cfg.hotkeys.ptt == "rshift")

    # --- lo último en disco manda ---
    print("\n  Lo último que hay en disco manda")
    d._t_start = 1.0
    n = copy.deepcopy(d.cfg)
    n.hotkeys.ptt = "f14"
    d._ajustes_nuevos = n
    d._aplicar_ajustes()
    d._ajustes_nuevos = copy.deepcopy(d.cfg)      # y vuelve a la de antes
    d._aplicar_ajustes()
    previo = d.listener
    d._t_start = None
    d._aplicar_ajustes()
    check("si la tecla vuelve a la de antes, no se cambia nada",
          d.listener is previo and d.cfg.hotkeys.ptt == "rshift")

    # --- si algo no sirve ---
    print("\n  Si algo no sirve, sigue lo de antes")
    antes = d.listener
    n = copy.deepcopy(d.cfg)
    n.hotkeys.ptt = "nada"
    n.audio.device = "Micrófono que no existe"
    n.vad.silence_ms = 500                   # lead 250 + tail 300 = 550
    d._ajustes_nuevos = n
    d._aplicar_ajustes()
    check("una tecla que no existe: sigue la de antes",
          d.listener is antes and not antes.callado and d.cfg.hotkeys.ptt == "rshift")
    check("un micrófono que no está: sigue el de antes",
          d.capture.cambios == [[7, 8]] and d.cfg.audio.device == "USB")
    check("una pausa que solaparía segmentos: sigue la de antes",
          d.cfg.vad.silence_ms == 1200)
    check("avisa una vez, como aviso, con los tres motivos",
          len(d.tray.avisos) == 1 and d.tray.avisos[0][2]
          and all(x in d.tray.avisos[0][1] for x in ("nada", "500", "no existe")),
          str(d.tray.avisos))
    d._aplicar_ajustes()
    check("y no lo reintenta en cada vuelta del bucle", len(d.tray.avisos) == 1)
    n = copy.deepcopy(d.cfg)
    n.hotkeys.ptt = "sin-hook"
    d._ajustes_nuevos = n
    d._aplicar_ajustes()
    fallido = OyenteFalso.creados[-1]
    check("un detector que no arranca se calla y se para; sigue el de antes",
          fallido.ptt == "sin-hook" and fallido.callado
          and fallido.parado.wait(1.0) and d.listener is antes
          and not antes.callado and d.cfg.hotkeys.ptt == "rshift")

    # --- de la ventana al núcleo, por el disco ---
    print("\n  De la ventana al núcleo, por config.toml")
    d = dilo_falso(load_config())            # todavía sin config.toml: la plantilla
    inicial = d.listener
    d._iniciar_vigilancia_config()
    d._aplicar_ajustes()
    check("al empezar a vigilar no cambia nada",
          d.listener is inicial and d.orb.llamadas == [] and d.media.llamadas == []
          and d.tray.avisos == [])
    vivo = settings.Api._dilo_corriendo
    settings.Api._dilo_corriendo = staticmethod(lambda: (True, 4242))
    try:
        r = settings.Api().guardar_ajustes({
            "ptt": "f13", "device": "", "silence_ms": 700,
            "pause_playback": True, "orb": False, "command_mode": False})
    finally:
        settings.Api._dilo_corriendo = vivo
    check("la ventana guarda y sabe que Dilo corre",
          r.get("ok") is True and r.get("corriendo") is True, str(r))
    check("no deja el archivo temporal", not (tmp / "config.toml.tmp").exists())
    d._revisar_config()
    d._aplicar_ajustes()
    check("el núcleo lo ve y lo aplica",
          d.cfg.hotkeys.ptt == "f13" and d.cfg.vad.silence_ms == 700
          and d.cfg.ui.orb is False and d.cfg.format.command_mode is False
          and d.listener is not inicial)
    check("lo que no cambió no se toca", d.media.llamadas == [] and d.capture.cambios == [])
    d._revisar_config()
    check("sin cambios en disco, no vuelve a leer", d._ajustes_nuevos is None)

    # --- lo que no es de la ventana ---
    print("\n  Lo que no es de la ventana")
    cfg_p = tmp / "config.toml"
    bueno = cfg_p.read_text(encoding="utf-8")
    cfg_p.write_text(settings._sustituir_clave(bueno, "stt_model", "otro/modelo-asr"),
                     encoding="utf-8")
    d._revisar_config()
    d._aplicar_ajustes()
    check("se anota que se aplica al reiniciar",
          any("openrouter.stt_model" in l and "reiniciar" in l for l in lineas))
    check("y no se aplica", d.cfg.openrouter.stt_model != "otro/modelo-asr")

    # --- archivos a medio escribir o rotos ---
    print("\n  Archivos a medio escribir o rotos")
    bueno = cfg_p.read_text(encoding="utf-8")
    cfg_p.write_text("", encoding="utf-8")
    d._revisar_config()
    check("vacío (a medio escribir): espera a la siguiente vuelta",
          d._ajustes_nuevos is None and d.cfg.hotkeys.ptt == "f13")
    cfg_p.write_text(bueno + "\n[roto\n", encoding="utf-8")
    d._revisar_config()
    check("roto: sigue lo de antes y lo anota",
          d._ajustes_nuevos is None and any("no se puede leer" in l for l in lineas))
    cfg_p.write_text(settings._sustituir_clave(bueno, "orb", True), encoding="utf-8")
    d._revisar_config()
    d._aplicar_ajustes()
    check("arreglado, se aplica", d.cfg.ui.orb is True and d.orb.llamadas == [False, True])

    # --- la ventana con Dilo apagado ---
    vivo = settings.Api._dilo_corriendo
    settings.Api._dilo_corriendo = staticmethod(lambda: (False, 0))
    try:
        r = settings.Api().guardar_ajustes({"orb": True})
    finally:
        settings.Api._dilo_corriendo = vivo
    check("con Dilo apagado, la ventana lo sabe", r.get("ok") is True
          and r.get("corriendo") is False, str(r))

    # --- las piezas de este sistema ---
    print("\n  Las piezas de este sistema")
    eventos = []
    if ES_MAC:
        from dilo.mac.teclado import HotkeyListener as Detector
        h = Detector(on_event=eventos.append, ptt="ralt")
    else:
        from dilo.hotkeys import HotkeyListener as Detector
        h = Detector(on_event=eventos.append, ptt="rctrl")
    # Sin arrancarlo: no se instala ningún hook ni event tap.
    h._set_chord(True)
    h._set_chord(False)
    check("el detector avisa", [e.kind for e in eventos] == [Event.PTT_DOWN, Event.PTT_UP])
    h.silenciar()
    eventos.clear()
    h._set_chord(True)
    h._set_chord(False)
    check("callado, ya no avisa de nada", eventos == [])

    if ES_MAC:
        # El cambio de tecla en Mac: el detector nuevo se suscribe al tap y el
        # viejo se va. Un tap de mentira, con el hilo ya terminado, para no
        # crear el event tap de verdad (pediría permisos a la terminal).
        from dilo.mac import teclado
        tap = teclado._Tap()
        tap._hilo = threading.Thread(target=lambda: None)
        tap._hilo.start()
        tap._hilo.join()
        tap.listo.set()
        viejo_d = Detector(on_event=eventos.append, ptt="ralt")
        nuevo_d = Detector(on_event=eventos.append, ptt="rcmd")
        viejo_d._tap = nuevo_d._tap = tap
        viejo_d.start()
        nuevo_d.start()
        check("los dos detectores comparten el tap", len(tap._oyentes) == 2)
        viejo_d.stop()
        check("al pararlo, el viejo suelta el tap y el nuevo sigue",
              tap._oyentes == (nuevo_d._handle,) and tap._hilo is not None)
        nuevo_d.stop()
        check("sin nadie suscrito, el tap se apaga",
              tap._oyentes == () and tap._hilo is None)

    from dilo.audio.capture import AudioCapture
    cap = AudioCapture(device=[990], mode="on_demand")     # no existe: no se abre nada
    cap.cambiar_candidatos([991, 992])
    check("la captura cambia de micrófono sin abrir ninguno",
          cap.candidates == [991, 992] and cap.device == 991 and not cap.is_open)

    if ES_MAC:
        from dilo.mac.orbe import Overlay
        from dilo.mac.medios import MediaController
        m = MediaController(enabled=True)
        m._hilo = threading.current_thread()   # como si estuviera en marcha, sin AppleScript
        m.activar(False)
        m.pause()
        check("música apagada: ya no pausa", m._cola.empty())
        m.resume()
        check("pero reanuda lo que ya había pausado", m._cola.get_nowait() == "reanudar")
        m2 = MediaController(enabled=False)
        m2.activar(False)
        m2.resume()
        check("nunca encendida: no hace nada", m2._hilo is None and m2._cola.empty())
    else:
        import asyncio
        from dilo import media
        from dilo.output.overlay import Overlay
        m = media.MediaController(enabled=False)
        m.resume()
        check("nunca encendida: no hace nada", m._loop is None)
        bucle = asyncio.new_event_loop()
        threading.Thread(target=bucle.run_forever, daemon=True).start()
        m._loop, m._gate, m.enabled = bucle, asyncio.Lock(), True
        m.activar(False)
        # Una app inventada: nunca coincide con nada que esté sonando de verdad.
        m.paused_apps = ["Dilo.Prueba.NoExiste"]
        m.resume()
        fin = time.time() + 3
        while m.paused_apps and time.time() < fin:
            time.sleep(0.02)
        check("música apagada: reanuda lo que ya había pausado", m.paused_apps == [])
        bucle.call_soon_threadsafe(bucle.stop)

    o = Overlay(enabled=False)
    o.activar(False)
    check("orbe nunca encendido: apagarlo no crea nada",
          o.enabled is False and not o._ready.is_set())

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
