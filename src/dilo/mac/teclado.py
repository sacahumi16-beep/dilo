"""El atajo global en macOS: un event tap de Core Graphics.

Hace lo mismo que `hotkeys.py` de Windows, pero por eventos y no por sondeo.
En Windows había que leer el teclado cada 12 ms porque otro hook podía
tragarse el acorde. Aquí el event tap recibe cada tecla del sistema y no gasta
nada mientras no se toca el teclado, que en un portátil es batería.

**Permiso de Accesibilidad.** Un tap que puede tragarse teclas (el Espacio de
⌥+Espacio, el Esc que cancela) exige que autorices a Dilo en Ajustes del
Sistema → Privacidad y seguridad → Accesibilidad. Mientras no esté, el tap no
se puede crear: Dilo pide el permiso una vez y lo reintenta solo cada dos
segundos, así que al activarlo empieza a funcionar sin reiniciar nada.

**Option derecha** es el atajo por defecto: los MacBook no tienen Ctrl derecho.
Pero Option también escribe (⌥2 es la @ en el teclado español), así que si
mientras la mantienes pulsas otra tecla, se entiende que estabas escribiendo y
el dictado se descarta en silencio (`Event.PTT_CANCEL`).

Regla dura del callback: corre en el hilo del tap y, mientras tanto, el teclado
de toda la máquina espera; si tarda, macOS lo desactiva. Solo toca estado y
encola: nada de red, ni disco, ni esperas.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

import Quartz as Q

from .. import log
from ..eventos import Event, HotkeyEvent
from . import sistema
from .sistema import MARCA_DILO, TECLA_ESC, TECLA_ESPACIO

_ALT = Q.kCGEventFlagMaskAlternate
_CMD = Q.kCGEventFlagMaskCommand
_CTRL = Q.kCGEventFlagMaskControl
_SHIFT = Q.kCGEventFlagMaskShift
_FN = Q.kCGEventFlagMaskSecondaryFn
MASCARA_MODS = _ALT | _CMD | _CTRL | _SHIFT

# Modificadores: código de tecla -> (bit de ese lado, bit de la clase). Los
# bits de lado (NX_DEVICE*KEYMASK) son los que distinguen la Option derecha de
# la izquierda; el de clase dice si hay alguna de las dos.
_MODIFICADORES: dict[int, tuple[int, int]] = {
    59: (0x00000001, _CTRL),    # Control izquierda
    62: (0x00002000, _CTRL),    # Control derecha
    56: (0x00000002, _SHIFT),   # Shift izquierda
    60: (0x00000004, _SHIFT),   # Shift derecha
    55: (0x00000008, _CMD),     # Command izquierda
    54: (0x00000010, _CMD),     # Command derecha
    58: (0x00000020, _ALT),     # Option izquierda
    61: (0x00000040, _ALT),     # Option derecha
    63: (0, _FN),               # fn / 🌐 (solo tiene bit de clase)
}
_LADOS: dict[int, int] = {}
for _lado, _clase in _MODIFICADORES.values():
    _LADOS[_clase] = _LADOS.get(_clase, 0) | _lado

# Nombres de tecla -> códigos físicos. Los mismos nombres que en Windows
# («ralt», «rctrl», «rshift»), más los propios del Mac.
_TECLAS: dict[str, tuple[int, ...]] = {
    "ctrl": (59, 62), "lctrl": (59,), "rctrl": (62,),
    "alt": (58, 61), "lalt": (58,), "ralt": (61,),
    "shift": (56, 60), "lshift": (56,), "rshift": (60,),
    "cmd": (55, 54), "lcmd": (55,), "rcmd": (54,),
    "fn": (63,),
    "space": (TECLA_ESPACIO,),
}
_FUNCION = {1: 122, 2: 120, 3: 99, 4: 118, 5: 96, 6: 97, 7: 98, 8: 100,
            9: 101, 10: 109, 11: 103, 12: 111, 13: 105, 14: 107, 15: 113,
            16: 106, 17: 64, 18: 79, 19: 80, 20: 90}
for _i, _c in _FUNCION.items():
    _TECLAS[f"f{_i}"] = (_c,)

_ALIAS = {
    "opt": "alt", "option": "alt", "lopt": "lalt", "ropt": "ralt",
    "loption": "lalt", "roption": "ralt",
    "command": "cmd", "lcommand": "lcmd", "rcommand": "rcmd",
    # Un teclado de PC en un Mac: la tecla Windows hace de Command.
    "win": "cmd", "lwin": "lcmd", "rwin": "rcmd",
    "control": "ctrl", "lcontrol": "lctrl", "rcontrol": "rctrl",
    "globe": "fn",
}
_MODS = {"ctrl", "lctrl", "rctrl", "alt", "lalt", "ralt", "shift", "lshift",
         "rshift", "cmd", "lcmd", "rcmd", "fn"}
_SIN_EQUIVALENTE = {
    "capslock": "Bloq Mayús no sirve para mantenerla en macOS: el sistema solo "
                "avisa al encenderla y al apagarla, no al soltarla",
    "scrolllock": "los teclados de Mac no tienen Bloq Despl",
    "numlock": "los teclados de Mac no tienen Bloq Num",
    "pause": "los teclados de Mac no tienen Pausa",
    "apps": "los teclados de Mac no tienen tecla Menú",
    "insert": "los teclados de Mac no tienen Insert",
}

_PRETTY = {
    "ctrl": "Control", "lctrl": "Control izquierda", "rctrl": "Control derecha",
    "alt": "Option", "lalt": "Option izquierda", "ralt": "Option derecha",
    "shift": "Shift", "lshift": "Shift izquierda", "rshift": "Shift derecha",
    "cmd": "Command", "lcmd": "Command izquierda", "rcmd": "Command derecha",
    "fn": "fn", "space": "Espacio",
}

BACKENDS = ("auto", "hook", "polling")


def _canon(nombre: str) -> str:
    n = nombre.strip().lower()
    return _ALIAS.get(n, n)


def parse_chord(spec: str) -> list[str]:
    """«ralt», «rcmd», «ctrl+shift», «f13»... -> nombres canónicos."""
    keys = [_canon(p) for p in spec.split("+") if p.strip()]
    if not keys:
        raise ValueError("El atajo de push-to-talk no puede estar vacío")
    for k in keys:
        if k in _SIN_EQUIVALENTE:
            raise ValueError(f"{spec!r}: {_SIN_EQUIVALENTE[k]}. Usa \"ralt\" "
                             "(Option derecha) o \"rcmd\".")
    unknown = [k for k in keys if k not in _TECLAS]
    if unknown:
        raise ValueError(
            f"Tecla desconocida en {spec!r}: {unknown}.\n"
            f"Válidas en Mac: {', '.join(sorted(_TECLAS))}"
        )
    return keys


def pretty(spec: str) -> str:
    """Nombre legible del atajo, para mostrarlo en pantalla."""
    return "+".join(_PRETTY.get(_canon(k), k.strip().upper())
                    for k in spec.split("+") if k.strip())


def _mod_abajo(codigo: int, flags: int) -> bool:
    """¿Está pulsado este modificador según los flags de un evento?"""
    lado, clase = _MODIFICADORES[codigo]
    if not flags & clase:
        return False
    if not lado or flags & lado:
        return True
    # Está la clase pero no este lado. Si el teclado no informa de ningún lado
    # (algunos externos, el escritorio remoto) no hay forma de distinguir, y se
    # da por pulsado; si informa del otro lado, es el otro el que está abajo.
    return not flags & _LADOS[clase]


# --- el tap compartido -------------------------------------------------------

Oyente = Callable[[int, int, int, bool], bool]


class _Tap:
    """Un solo event tap para todo Dilo: el atajo de dictar y el de pegar de
    nuevo lo comparten, así cada tecla pasa por Python una vez y no dos.

    Vive en su propio hilo con su propio CFRunLoop.
    """

    def __init__(self) -> None:
        self._oyentes: tuple[Oyente, ...] = ()
        self._candado = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._bucle = None
        self._puerto = None
        self._parar = threading.Event()
        self.listo = threading.Event()
        self.activo = threading.Event()
        self.error: str | None = None
        # Diagnóstico, como los contadores del hook de Windows.
        self.eventos = 0
        self.reactivaciones = 0
        # Los modificadores que había en el último evento visto. Es la forma
        # de saber qué hay pulsado sin pedirle a macOS el estado del teclado.
        self.flags = 0

    def suscribir(self, fn: Oyente) -> None:
        with self._candado:
            if fn not in self._oyentes:
                self._oyentes = self._oyentes + (fn,)
            arrancar = self._hilo is None
            if arrancar:
                self._parar.clear()
                self.listo.clear()
                self._hilo = threading.Thread(target=self._correr,
                                              name="dilo-teclado", daemon=True)
        if arrancar:
            self._hilo.start()

    def desuscribir(self, fn: Oyente) -> None:
        with self._candado:
            # `!=` y no `is not`: `objeto._handle` crea un método ligado nuevo
            # en cada acceso, así que por identidad nunca coincidía y nadie
            # se desuscribía. Por igualdad, coincide el mismo método del mismo
            # objeto. Importa al cambiar de tecla: el detector viejo se iría
            # sin soltar el tap y seguiría tragándose teclas.
            self._oyentes = tuple(f for f in self._oyentes if f != fn)
            if self._oyentes or self._hilo is None:
                return
            hilo, self._hilo = self._hilo, None
        self._parar.set()
        if self._bucle is not None:
            Q.CFRunLoopStop(self._bucle)
        hilo.join(timeout=2.0)

    def _correr(self) -> None:
        mascara = (Q.CGEventMaskBit(Q.kCGEventKeyDown)
                   | Q.CGEventMaskBit(Q.kCGEventKeyUp)
                   | Q.CGEventMaskBit(Q.kCGEventFlagsChanged))
        preguntado = escucha_pedida = False
        while not self._parar.is_set():
            puerto = Q.CGEventTapCreate(
                Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap,
                Q.kCGEventTapOptionDefault, mascara, self._callback, None)
            if puerto is None:
                if not preguntado:
                    preguntado = True
                    # El aviso de macOS, con el botón que lleva a Ajustes.
                    sistema.accesibilidad(preguntar=True)
                    self.error = ("Falta el permiso de Accesibilidad: Ajustes del "
                                  "Sistema → Privacidad y seguridad → "
                                  "Accesibilidad → activa Dilo. Empieza a "
                                  "funcionar solo, sin reiniciar.")
                    log.write("teclado: sin permiso de Accesibilidad; lo pedí y "
                              "reintento cada 2 s")
                    self.listo.set()
                elif not escucha_pedida and sistema.accesibilidad():
                    # Accesibilidad ya está y el tap sigue sin crearse: a esta
                    # versión de macOS le falta además «Monitorización de
                    # entrada». Se pide una vez, con su propio aviso.
                    escucha_pedida = True
                    try:
                        Q.CGRequestListenEventAccess()
                    except Exception:
                        pass
                    self.error = ("Falta el permiso de Monitorización de entrada: "
                                  "Ajustes del Sistema → Privacidad y seguridad → "
                                  "Monitorización de entrada → activa Dilo.")
                    log.write("teclado: Accesibilidad concedida pero el tap no se "
                              "crea; pedí Monitorización de entrada")
                self._parar.wait(2.0)
                continue
            self._servir(puerto)
            if not self._parar.is_set():
                log.write("teclado: macOS cerró el event tap; lo vuelvo a crear")
                self._parar.wait(1.0)
        self.listo.set()

    def _servir(self, puerto) -> None:
        """Atiende el tap hasta que se pida parar o el puerto muera."""
        self._puerto = puerto
        self._bucle = Q.CFRunLoopGetCurrent()
        fuente = Q.CFMachPortCreateRunLoopSource(None, puerto, 0)
        Q.CFRunLoopAddSource(self._bucle, fuente, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(puerto, True)
        if self.error is not None:
            log.write("teclado: permiso de Accesibilidad concedido, atajo activo")
        self.error = None
        self.activo.set()
        self.listo.set()
        log.write("teclado: event tap activo")
        try:
            # Con plazo, para comprobar de vez en cuando que el puerto sigue
            # vivo: si macOS lo invalida, el bucle se quedaría sin fuentes y
            # volvería al instante, una y otra vez.
            while not self._parar.is_set() and Q.CFMachPortIsValid(puerto):
                Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 30.0, False)
        finally:
            self.activo.clear()
            Q.CGEventTapEnable(puerto, False)
            Q.CFRunLoopRemoveSource(self._bucle, fuente, Q.kCFRunLoopCommonModes)
            Q.CFMachPortInvalidate(puerto)
            self._puerto = None
            self._bucle = None

    def _callback(self, proxy, tipo, evento, refcon):
        try:
            if tipo in (Q.kCGEventTapDisabledByTimeout,
                        Q.kCGEventTapDisabledByUserInput):
                # macOS lo apaga si un callback tardó (o al entrar en un campo
                # de contraseña). Se vuelve a encender en el acto.
                if self._puerto is not None:
                    Q.CGEventTapEnable(self._puerto, True)
                self.reactivaciones += 1
                return evento
            # Lo que publica Dilo (el ⌘V del pegado) pasa sin procesarse.
            if Q.CGEventGetIntegerValueField(
                    evento, Q.kCGEventSourceUserData) == MARCA_DILO:
                return evento
            self.eventos += 1
            codigo = Q.CGEventGetIntegerValueField(evento, Q.kCGKeyboardEventKeycode)
            flags = Q.CGEventGetFlags(evento)
            self.flags = flags
            repite = (tipo == Q.kCGEventKeyDown and Q.CGEventGetIntegerValueField(
                evento, Q.kCGKeyboardEventAutorepeat) != 0)
            tragar = False
            for fn in self._oyentes:
                if fn(tipo, codigo, flags, repite):
                    tragar = True
            return None if tragar else evento
        except Exception:
            # Pase lo que pase, el teclado de la persona sigue funcionando.
            return evento


_TAP: _Tap | None = None


def _tap() -> _Tap:
    global _TAP
    if _TAP is None:
        _TAP = _Tap()
    return _TAP


def flags_actuales() -> int:
    """Los modificadores que el tap vio en el último evento (0 sin tap)."""
    return _TAP.flags if _TAP is not None and _TAP.activo.is_set() else 0


def esperar_modificadores_sueltos(max_s: float = 1.5) -> None:
    """Espera a que la persona suelte ⌥, ⇧, ⌘ y ⌃ (el atajo de pegar de
    nuevo se dispara con ellos todavía abajo)."""
    fin = time.perf_counter() + max_s
    while flags_actuales() & MASCARA_MODS and time.perf_counter() < fin:
        time.sleep(0.02)


# --- push-to-talk ---------------------------------------------------------------

class HotkeyListener:
    """La misma interfaz que el de Windows (`hotkeys.HotkeyListener`)."""

    def __init__(
        self,
        on_event: Callable[[HotkeyEvent], None],
        ptt: str = "ralt",
        handsfree_key: str = "space",
        backend: str = "auto",
        poll_ms: int = 12,
        neutralize_win: bool = True,
    ) -> None:
        if backend not in BACKENDS:
            raise ValueError(f"backend debe ser uno de {BACKENDS}, no {backend!r}")
        self._emit = on_event
        self._keys = parse_chord(ptt)
        self._codigos = {k: _TECLAS[k] for k in self._keys}
        # Teclas del atajo que no son modificadores (F13...): se las traga,
        # para que no disparen lo que tengan asignado.
        self._suprimir = {c for k in self._keys if k not in _MODS
                          for c in _TECLAS[k]}
        hf = (handsfree_key or "").strip().lower()
        if hf and hf != "space":
            raise ValueError(f"Tecla de manos libres no soportada: {handsfree_key!r}")
        self._hf = TECLA_ESPACIO if hf else None

        # En Mac solo hay un mecanismo (el tap); `backend` y `poll_ms` se
        # aceptan para que la misma config.toml sirva en los dos sistemas.
        self.backend = backend
        self.poll_ms = poll_ms

        self._abajo: set[int] = set()
        self._chord_active = False
        self._chord_t0 = 0.0
        self._consumed_by_extra = False
        # Teclas cuyo keyDown nos tragamos: su keyUp también se traga, para que
        # la app no reciba un «soltar» de algo que nunca vio pulsar.
        self._tragadas: set[int] = set()

        # Lo escribe el hilo del dictado, lo lee el tap. Un bool bajo el GIL.
        self.recording = False

        self.hook_error: BaseException | None = None
        # Diagnóstico, con los mismos nombres que en Windows. `polls` se queda
        # en 0: aquí no se sondea nada.
        self.keys_seen = 0
        self.polls = 0
        self.chords = 0
        self.sondea = False
        self.vistas: set[str] = set()
        self._tap = _tap()

    @property
    def active_backends(self) -> str:
        if self._tap.activo.is_set():
            return "event tap"
        return "event tap (esperando el permiso de Accesibilidad)"

    @property
    def reactivaciones(self) -> int:
        return self._tap.reactivaciones

    # --- ciclo de vida ------------------------------------------------------

    def start(self) -> None:
        """No lanza nunca: sin permiso de Accesibilidad el tap sigue
        intentándolo solo, y `hook_error` dice qué falta."""
        self._tap.suscribir(self._handle)
        if not self._tap.listo.wait(timeout=5.0):
            self.hook_error = RuntimeError("El event tap no arrancó (timeout)")
        elif self._tap.error:
            self.hook_error = RuntimeError(self._tap.error)

    def stop(self) -> None:
        self._tap.desuscribir(self._handle)

    def silenciar(self) -> None:
        """Deja de avisar de nada, desde ya. Al cambiar de tecla, Dilo suscribe
        el detector nuevo al tap antes de quitar el viejo (así el tap no se
        apaga entre medias) y calla el viejo para que no avisen los dos."""
        self._emit = lambda ev: None

    # --- eventos del tap (hilo del tap) ---------------------------------------

    def _handle(self, tipo: int, codigo: int, flags: int, repite: bool) -> bool:
        """Procesa una tecla vista por el tap. Devuelve True para tragársela."""
        self.keys_seen += 1
        if tipo == Q.kCGEventFlagsChanged:
            if codigo in _MODIFICADORES:
                self._marcar(codigo, _mod_abajo(codigo, flags))
            self._reconciliar(flags)
            # Un modificador nunca se traga: la app perdería la cuenta de
            # qué teclas tienes pulsadas.
            return False

        abajo = tipo == Q.kCGEventKeyDown
        self._reconciliar(flags)

        if not abajo and codigo in self._tragadas:
            self._tragadas.discard(codigo)
            return True

        # Esc cancela una grabación en curso.
        if codigo == TECLA_ESC and self.recording:
            if abajo:
                self._tragadas.add(codigo)
                if not repite:
                    self._emit(HotkeyEvent(Event.ABORT))
            return True

        # Espacio con el atajo pulsado: manos libres. Se traga siempre; si no,
        # ⌥+Espacio escribiría un espacio duro en la app.
        if self._hf is not None and codigo == self._hf and self._chord_active:
            if abajo:
                self._tragadas.add(codigo)
                if not repite:
                    self._consumed_by_extra = True
                    self._emit(HotkeyEvent(Event.TOGGLE_HANDSFREE))
            return True

        if codigo in self._suprimir:
            if not repite:
                self._marcar(codigo, abajo)
            return True

        # Cualquier otra tecla con el atajo pulsado: era una combinación
        # (⌥2 para la @), no un dictado.
        if abajo and self._chord_active and not self._consumed_by_extra:
            self._consumed_by_extra = True
            self._emit(HotkeyEvent(Event.PTT_CANCEL))
        return False

    def _marcar(self, codigo: int, abajo: bool) -> None:
        if abajo:
            self._abajo.add(codigo)
            self._anotar_vista(codigo)
        else:
            self._abajo.discard(codigo)
        self._set_chord(self._acorde())

    def _reconciliar(self, flags: int) -> None:
        """Cada evento trae el estado real de los modificadores. Si alguno que
        creíamos abajo ya no lo está (se soltó mientras macOS tenía el tap
        apagado), se suelta aquí y el dictado no se queda grabando."""
        sueltos = [c for c in self._abajo
                   if c in _MODIFICADORES and not _mod_abajo(c, flags)]
        if sueltos:
            self._abajo.difference_update(sueltos)
            self._set_chord(self._acorde())

    def _acorde(self) -> bool:
        return all(any(c in self._abajo for c in codigos)
                   for codigos in self._codigos.values())

    def _anotar_vista(self, codigo: int) -> None:
        """La primera vez que cada tecla del atajo llega, al registro. Es lo
        que en Windows hacía el vigilante de GetAsyncKeyState."""
        for nombre, codigos in self._codigos.items():
            if codigo in codigos and nombre not in self.vistas:
                self.vistas.add(nombre)
                # Escribir a disco aquí frenaría el teclado: va en un hilo.
                threading.Thread(
                    target=log.write, daemon=True,
                    args=(f"tecla {_PRETTY.get(nombre, nombre)} vista por el "
                          f"sistema (event tap)",)).start()

    # --- máquina de estados ---------------------------------------------------

    def _set_chord(self, chord: bool) -> None:
        if chord and not self._chord_active:
            self._chord_active = True
            self.chords += 1
            self._chord_t0 = time.perf_counter()
            self._consumed_by_extra = False
            self._emit(HotkeyEvent(Event.PTT_DOWN))
        elif not chord and self._chord_active:
            self._chord_active = False
            held = time.perf_counter() - self._chord_t0
            if not self._consumed_by_extra:
                self._emit(HotkeyEvent(Event.PTT_UP, held_s=held))
            self._consumed_by_extra = False


# --- atajo de una pulsación (pegar de nuevo) --------------------------------------

_MODS_ATAJO = {
    "alt": _ALT, "opt": _ALT, "option": _ALT,
    "shift": _SHIFT,
    "ctrl": _CTRL, "control": _CTRL,
    "cmd": _CMD, "command": _CMD, "win": _CMD,
}
# Posiciones ANSI (kVK_ANSI_*): la V está en el mismo sitio en el teclado
# español que en el estadounidense.
_LETRAS = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8,
    "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26,
    "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38,
    "k": 40, "n": 45, "m": 46,
}


def parse_atajo(spec: str) -> tuple[int, int]:
    """«alt+shift+v» -> (máscara de modificadores, código de tecla).

    Exige al menos un modificador y una tecla normal: un atajo de una sola
    letra se dispararía cada vez que alguien escribe.
    """
    partes = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    mods, tecla = 0, None
    for p in partes:
        if p in _MODS_ATAJO:
            mods |= _MODS_ATAJO[p]
        elif p in _LETRAS:
            tecla = _LETRAS[p]
        elif p in _TECLAS and _canon(p) not in _MODS:
            tecla = _TECLAS[p][0]
        else:
            raise ValueError(f"Tecla no soportada en el atajo: {p!r}")
    if not mods or tecla is None:
        raise ValueError(f"El atajo {spec!r} necesita un modificador y una tecla")
    return mods, tecla


class AtajoGlobal:
    """Un atajo de pulsar y soltar (⌥⇧V), sobre el mismo tap.

    La combinación se traga: no llega a la app (⌥⇧V escribiría «◊»). Si macOS
    no da el permiso, `error` lo dice y Dilo sigue sin este atajo.
    """

    def __init__(self, spec: str, al_pulsar: Callable[[], None]) -> None:
        self.spec = spec
        self._al_pulsar = al_pulsar
        self.error: str | None = None
        self._mods = 0
        self._tecla = -1
        self._tragando = False
        self._suscrito = False

    def start(self) -> None:
        if not self.spec:
            return
        try:
            self._mods, self._tecla = parse_atajo(self.spec)
        except ValueError as exc:
            self.error = str(exc)
            return
        tap = _tap()
        tap.suscribir(self._handle)
        self._suscrito = True
        tap.listo.wait(timeout=5.0)
        if tap.error:
            self.error = tap.error

    def _handle(self, tipo: int, codigo: int, flags: int, repite: bool) -> bool:
        if codigo != self._tecla or tipo == Q.kCGEventFlagsChanged:
            return False
        if tipo == Q.kCGEventKeyUp:
            if self._tragando:
                self._tragando = False
                return True
            return False
        if (flags & MASCARA_MODS) != self._mods:
            return False
        self._tragando = True
        if not repite:
            try:
                self._al_pulsar()
            except Exception:
                pass
        return True

    def stop(self) -> None:
        if self._suscrito:
            _tap().desuscribir(self._handle)
            self._suscrito = False


# --- diagnóstico ---------------------------------------------------------------

def debug_teclas(ptt: str, handsfree_key: str = "space") -> int:
    """`dilo --debug-keys` en Mac: muestra en vivo lo que ve el tap, sin tocar
    audio ni red. Responde la primera pregunta cuando algo no funciona: ¿la
    tecla llega siquiera al programa?"""
    import queue

    nombres = {cs[0]: _PRETTY[n] for n, cs in _TECLAS.items()
               if n in _PRETTY and len(cs) == 1}
    nombres[TECLA_ESC] = "Esc"
    q: queue.Queue[HotkeyEvent] = queue.Queue()
    listener = HotkeyListener(on_event=q.put, ptt=ptt, handsfree_key=handsfree_key)
    original = listener._handle

    def espiar(tipo, codigo, flags, repite):
        if codigo in nombres and not repite:
            if tipo == Q.kCGEventFlagsChanged:
                estado = "abajo" if _mod_abajo(codigo, flags) else "arriba"
            else:
                estado = "abajo" if tipo == Q.kCGEventKeyDown else "arriba"
            print(f"    tecla: {nombres[codigo]:<18} {estado:<6} "
                  f"(código {codigo}, flags 0x{flags:08X})")
        return original(tipo, codigo, flags, repite)

    listener._handle = espiar
    listener.start()
    print(f"\n  Detección: {listener.active_backends}")
    print(f"  Atajo: {pretty(ptt)} (+{handsfree_key} manos libres)")
    if listener.hook_error:
        print(f"  {listener.hook_error}")
    print("\n  Mantén y suelta el atajo varias veces. Ctrl+C para salir.\n")
    try:
        while True:
            try:
                ev = q.get(timeout=1.0)
            except queue.Empty:
                continue
            extra = f"  (mantenido {ev.held_s*1000:.0f} ms)" if ev.held_s else ""
            print(f"  >>> {ev.kind.name}{extra}   [app: {sistema.app_activa()[0]}]")
    except KeyboardInterrupt:
        pass
    finally:
        listener.stop()
    print(f"\n  Resumen: {listener.keys_seen} eventos vistos, "
          f"{listener.chords} acordes, {listener.reactivaciones} reactivaciones del tap.")
    if listener.keys_seen == 0:
        print("  >>> No llegó ninguna tecla: falta el permiso de Accesibilidad "
              "para la app desde la que corres esto.")
    return 0
