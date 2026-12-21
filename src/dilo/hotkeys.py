"""Detección del hotkey global. Dos backends, porque uno solo no es confiable.

`RegisterHotKey` no sirve para nada de esto: no distingue mantener de pulsar, y
no captura un acorde formado solo por modificadores.

**hook** — `SetWindowsHookExW(WH_KEYBOARD_LL)`. Ve cada tecla y, sobre todo, puede
    *suprimirla*: es la única forma de que el Espacio de `Ctrl+Win+Space` no se
    escriba en la app destino. Su punto débil es que los hooks se encadenan: si
    otro programa (driver de teclado gaming, macros, PowerToys, overlays de
    juego) instaló el suyo después, puede consumir el acorde y nunca nos llega.

**polling** — `GetAsyncKeyState` cada ~12 ms. Lee el estado físico del teclado,
    así que funciona aunque otro hook esté suprimiendo los eventos. No puede
    suprimir nada, pero para detectar sí es a prueba de balas.

Por defecto (`auto`) se usan los dos y cada uno hace lo que mejor sabe: el
polling detecta, el hook solo suprime. Así una sola cosa maneja la máquina de
estados y no hay eventos duplicados ni carreras entre hilos.

Regla dura del callback del hook: corre en el hilo de mensajes de Windows con un
presupuesto de ~300 ms (`LowLevelHooksTimeout`) antes de que el sistema lo
desinstale. Solo toca estado y encola: nada de red, disco ni locks.
"""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Callable

from . import winapi as w
# Los eventos son comunes a Windows y macOS; se reexportan aquí para que
# `from .hotkeys import Event, HotkeyEvent` siga funcionando como siempre.
from .eventos import Event, HotkeyEvent  # noqa: F401


# Virtual keys por nombre. Las variantes l*/r* permiten atajos como "rctrl"
# (Ctrl derecho solo), que no chocan con ningún atajo de aplicación.
_KEY_VKS: dict[str, tuple[int, ...]] = {
    "ctrl": (w.VK_LCONTROL, w.VK_RCONTROL),
    "lctrl": (w.VK_LCONTROL,),
    "rctrl": (w.VK_RCONTROL,),
    "alt": (w.VK_LMENU, w.VK_RMENU),
    "lalt": (w.VK_LMENU,),
    "ralt": (w.VK_RMENU,),
    "shift": (w.VK_LSHIFT, w.VK_RSHIFT),
    "lshift": (w.VK_LSHIFT,),
    "rshift": (w.VK_RSHIFT,),
    "win": (w.VK_LWIN, w.VK_RWIN),
    "lwin": (w.VK_LWIN,),
    "rwin": (w.VK_RWIN,),
    "capslock": (w.VK_CAPITAL,),
    "scrolllock": (w.VK_SCROLL,),
    "numlock": (w.VK_NUMLOCK,),
    "pause": (w.VK_PAUSE,),
    "apps": (w.VK_APPS,),
    "insert": (w.VK_INSERT,),
    "space": (w.VK_SPACE,),
}
for _i in range(1, 25):
    _KEY_VKS[f"f{_i}"] = (w.VK_F1 + _i - 1,)

# El hook puede reportar la virtual key genérica en vez de la izquierda/derecha.
_GENERIC_VKS = {
    "ctrl": (w.VK_CONTROL,),
    "alt": (w.VK_MENU,),
    "shift": (w.VK_SHIFT,),
}

_MODIFIERS = {
    "ctrl", "lctrl", "rctrl", "alt", "lalt", "ralt",
    "shift", "lshift", "rshift", "win", "lwin", "rwin",
}

# Teclas que hay que tragarse mientras se usan como push-to-talk. CapsLock sin
# suprimir alternaría las mayúsculas en cada dictado; las de función y bloqueo
# dispararían lo que sea que tengan asignado.
_NEEDS_SUPPRESSION = set(_KEY_VKS) - _MODIFIERS

_EXTRA_KEYS = {"space": w.VK_SPACE}

BACKENDS = ("auto", "hook", "polling")


def parse_chord(spec: str) -> list[str]:
    """Acepta cualquier combinación de teclas, no solo modificadores.

    Ejemplos válidos: "ctrl+win", "capslock", "rctrl", "f13", "ctrl+shift".
    """
    keys = [p.strip().lower() for p in spec.split("+") if p.strip()]
    unknown = [k for k in keys if k not in _KEY_VKS]
    if unknown:
        raise ValueError(
            f"Tecla desconocida en {spec!r}: {unknown}.\n"
            f"Válidas: {', '.join(sorted(_KEY_VKS))}"
        )
    if not keys:
        raise ValueError("El atajo de push-to-talk no puede estar vacío")
    if "ctrl" in keys and "alt" in keys:
        raise ValueError(
            'No uses "ctrl+alt": en teclado español AltGr genera Ctrl+Alt, así '
            "que el dictado se dispararía cada vez que escribas @ o #. "
            'Usa "capslock", "rctrl" o "ctrl+shift".'
        )
    return keys


def _hook_vks(name: str) -> tuple[int, ...]:
    return _KEY_VKS[name] + _GENERIC_VKS.get(name, ())


_PRETTY = {
    "ctrl": "Ctrl", "lctrl": "Ctrl-izq", "rctrl": "Ctrl-der",
    "alt": "Alt", "lalt": "Alt-izq", "ralt": "Alt-der",
    "shift": "Shift", "lshift": "Shift-izq", "rshift": "Shift-der",
    "win": "Win", "lwin": "Win-izq", "rwin": "Win-der",
    "capslock": "BloqMayús", "scrolllock": "BloqDespl", "numlock": "BloqNum",
    "pause": "Pausa", "apps": "Menú", "insert": "Insert", "space": "Espacio",
}


def pretty(spec: str) -> str:
    """Nombre legible del atajo, para mostrarlo en pantalla."""
    return "+".join(
        _PRETTY.get(k, k.upper())
        for k in (p.strip().lower() for p in spec.split("+") if p.strip())
    )


class HotkeyListener:
    def __init__(
        self,
        on_event: Callable[[HotkeyEvent], None],
        ptt: str = "ctrl+win",
        handsfree_key: str = "space",
        backend: str = "auto",
        poll_ms: int = 12,
        neutralize_win: bool = True,
    ) -> None:
        if backend not in BACKENDS:
            raise ValueError(f"backend debe ser uno de {BACKENDS}, no {backend!r}")

        self._emit = on_event
        self._keys = parse_chord(ptt)
        self._uses_win = any(k in ("win", "lwin", "rwin") for k in self._keys)
        self._neutralize_win = neutralize_win and self._uses_win
        # Teclas no-modificadoras del atajo: hay que tragárselas para que
        # CapsLock no alterne mayúsculas ni F13 dispare lo que tenga asignado.
        self._suppress_vks = {
            vk
            for name in self._keys
            if name in _NEEDS_SUPPRESSION
            for vk in _hook_vks(name)
        }
        self._hf_vk = _EXTRA_KEYS.get(handsfree_key.strip().lower())
        if handsfree_key and self._hf_vk is None:
            raise ValueError(f"Tecla de manos libres no soportada: {handsfree_key!r}")

        self.backend = backend
        self._poll_interval = poll_ms / 1000.0
        self._want_hook = backend in ("auto", "hook")
        self._want_poll = backend in ("auto", "polling")
        # En "auto" el hook renuncia a detectar y solo suprime, para que la
        # máquina de estados tenga un único dueño.
        self._hook_detects = backend == "hook"

        self._down: dict[str, bool] = {k: False for k in self._keys}
        self._chord_active = False
        self._chord_t0 = 0.0
        self._consumed_by_extra = False

        # Lo escribe el hilo principal, lo leen los detectores. Un bool bajo el
        # GIL basta; un lock aquí sería peligroso (el hook no puede bloquear).
        self.recording = False

        self._hook = None
        self._hook_thread: threading.Thread | None = None
        self._poll_thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._error: BaseException | None = None
        self.hook_error: BaseException | None = None
        # Contadores de diagnóstico. Sin ellos, un registro en silencio es
        # ambiguo: no distingue "proceso vivo esperando" de "proceso muerto".
        self.keys_seen = 0        # eventos vistos por el hook
        self.polls = 0            # vueltas del bucle de polling
        self.chords = 0           # veces que se armó el acorde
        self._proc = w.HOOKPROC(self._callback)  # mantener viva la referencia

    @property
    def active_backends(self) -> str:
        parts = []
        if self._hook is not None:
            parts.append("hook" + ("" if self._hook_detects else " (solo supresión)"))
        if self._poll_thread is not None:
            parts.append("polling")
        return " + ".join(parts) if parts else "ninguno"

    # --- ciclo de vida ------------------------------------------------------

    def start(self) -> None:
        if self._want_hook:
            self._hook_thread = threading.Thread(
                target=self._run_hook, name="dilo-hook", daemon=True
            )
            self._hook_thread.start()
            if not self._ready.wait(timeout=5.0):
                self.hook_error = RuntimeError("El hook de teclado no arrancó (timeout)")
            elif self._error is not None:
                # Sin esto la excepción moriría dentro del hilo, start() volvería
                # normal, y la app parecería arrancar bien con ninguna tecla
                # funcionando y sin un solo mensaje de error.
                self.hook_error = self._error

            if self.hook_error is not None and not self._want_poll:
                raise self.hook_error

        if self._want_poll:
            self._poll_thread = threading.Thread(
                target=self._run_poll, name="dilo-poll", daemon=True
            )
            self._poll_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._tid:
            w.user32.PostThreadMessageW(self._tid, w.WM_QUIT, 0, 0)
        for t in (self._hook_thread, self._poll_thread):
            if t is not None:
                t.join(timeout=2.0)

    def silenciar(self) -> None:
        """Deja de avisar de nada, desde ya. Al cambiar de tecla, Dilo calla
        el detector viejo antes de pararlo, porque pararlo espera a sus hilos.
        No toca el callback: solo cambia a quién se avisa."""
        self._emit = lambda ev: None

    # --- backend: hook ------------------------------------------------------

    def _run_hook(self) -> None:
        self._tid = w.kernel32.GetCurrentThreadId()
        try:
            self._hook = w.user32.SetWindowsHookExW(
                w.WH_KEYBOARD_LL, self._proc, None, 0
            )
            if not self._hook:
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException as exc:
            self._error = exc
            self._ready.set()
            return
        self._ready.set()

        msg = w.wintypes.MSG()
        while w.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            w.user32.TranslateMessage(ctypes.byref(msg))
            w.user32.DispatchMessageW(ctypes.byref(msg))
        w.user32.UnhookWindowsHookEx(self._hook)
        self._hook = None

    def _callback(self, ncode: int, wparam: int, lparam: int) -> int:
        if ncode != w.HC_ACTION:
            return w.user32.CallNextHookEx(None, ncode, wparam, lparam)

        kb = ctypes.cast(lparam, ctypes.POINTER(w.KBDLLHOOKSTRUCT)).contents

        # Ignorar lo que inyectamos nosotros: si no, el neutralizador y el
        # Ctrl+V del pegado se reprocesan y corrompen el estado del acorde.
        if kb.dwExtraInfo == w.DILO_EXTRA_INFO:
            return w.user32.CallNextHookEx(None, ncode, wparam, lparam)

        vk = kb.vkCode
        is_down = wparam in (w.WM_KEYDOWN, w.WM_SYSKEYDOWN)
        is_up = wparam in (w.WM_KEYUP, w.WM_SYSKEYUP)
        if not (is_down or is_up):
            return w.user32.CallNextHookEx(None, ncode, wparam, lparam)

        self.keys_seen += 1
        if self._handle(vk, is_down):
            return 1
        return w.user32.CallNextHookEx(None, ncode, wparam, lparam)

    def _handle(self, vk: int, is_down: bool) -> bool:
        """Procesa una tecla vista por el hook. Devuelve True para suprimirla."""
        # Escape aborta una grabación en curso.
        if vk == w.VK_ESCAPE and self.recording:
            if is_down and self._hook_detects:
                self._emit(HotkeyEvent(Event.ABORT))
            return True

        # Tecla extra del acorde (manos libres). Se suprime SIEMPRE mientras el
        # acorde esté activo, detecte quien detecte: es el único motivo por el
        # que vale la pena tener el hook cuando el polling ya hace el trabajo.
        if self._hf_vk is not None and vk == self._hf_vk and self._chord_active:
            if is_down and self._hook_detects:
                self._consumed_by_extra = True
                self._emit(HotkeyEvent(Event.TOGGLE_HANDSFREE))
            return True

        name = None
        for key in self._keys:
            if vk in _hook_vks(key):
                name = key
                break

        # Las teclas no-modificadoras del atajo se suprimen siempre, detecte
        # quien detecte: es el único motivo de tener el hook cuando el polling
        # ya hace el trabajo.
        suppress = vk in self._suppress_vks

        if not self._hook_detects or name is None:
            return suppress

        self._down[name] = is_down
        self._set_chord(all(self._down.values()))
        return suppress

    # --- backend: polling ---------------------------------------------------

    def _run_poll(self) -> None:
        hf_prev = False
        esc_prev = False
        while not self._stop.is_set():
            self.polls += 1
            chord = all(
                any(w.is_key_down(vk) for vk in _KEY_VKS[key]) for key in self._keys
            )

            if self._hf_vk is not None:
                hf_now = w.is_key_down(self._hf_vk)
                if chord and hf_now and not hf_prev:
                    self._consumed_by_extra = True
                    self._emit(HotkeyEvent(Event.TOGGLE_HANDSFREE))
                hf_prev = hf_now

            if self.recording:
                esc_now = w.is_key_down(w.VK_ESCAPE)
                if esc_now and not esc_prev:
                    self._emit(HotkeyEvent(Event.ABORT))
                esc_prev = esc_now
            else:
                esc_prev = False

            self._set_chord(chord)
            time.sleep(self._poll_interval)

    # --- máquina de estados (un solo dueño a la vez) ------------------------

    def _set_chord(self, chord: bool) -> None:
        if chord and not self._chord_active:
            self._chord_active = True
            self.chords += 1
            self._chord_t0 = time.perf_counter()
            self._consumed_by_extra = False
            if self._neutralize_win:
                w.neutralize_start_menu()
            self._emit(HotkeyEvent(Event.PTT_DOWN))
        elif not chord and self._chord_active:
            self._chord_active = False
            held = time.perf_counter() - self._chord_t0
            if not self._consumed_by_extra:
                self._emit(HotkeyEvent(Event.PTT_UP, held_s=held))
            self._consumed_by_extra = False


# --- atajo de una pulsación ------------------------------------------------

_MODS = {"alt": 0x0001, "ctrl": 0x0002, "shift": 0x0004, "win": 0x0008}
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312


def parse_atajo(spec: str) -> tuple[int, int]:
    """«alt+shift+v» -> (modificadores, virtual key) para RegisterHotKey.

    Exige al menos un modificador y una tecla normal: un atajo de una sola
    letra se dispararía cada vez que alguien escribe.
    """
    partes = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    mods, vk = 0, 0
    for p in partes:
        if p in _MODS:
            mods |= _MODS[p]
        elif len(p) == 1 and p.isascii() and p.isalnum():
            vk = ord(p.upper())
        elif p in _KEY_VKS and p not in _MODS:
            vk = _KEY_VKS[p][0]
        else:
            raise ValueError(f"Tecla no soportada en el atajo: {p!r}")
    if not mods or not vk:
        raise ValueError(f"El atajo {spec!r} necesita un modificador y una tecla")
    if mods & _MODS["ctrl"] and mods & _MODS["alt"]:
        # En teclado español AltGr ES Ctrl+Alt: el atajo saltaría al escribir.
        raise ValueError("Ctrl+Alt choca con AltGr en el teclado español")
    return mods, vk


class AtajoGlobal:
    """Un atajo de pulsar y soltar (no de mantener), con `RegisterHotKey`.

    Aquí `RegisterHotKey` sí sirve: no hace falta saber cuánto se mantiene, y
    Windows se traga la combinación para que no llegue a la app. Vive en su
    propio hilo con su cola de mensajes, sin tocar el hook ni el polling del
    dictado. Si otra app ya tiene la combinación, `error` lo dice y Dilo sigue.
    """

    def __init__(self, spec: str, al_pulsar: Callable[[], None]) -> None:
        self.spec = spec
        self._al_pulsar = al_pulsar
        self._tid = 0
        self._hilo: threading.Thread | None = None
        self._listo = threading.Event()
        self.error: str | None = None

    def start(self) -> None:
        if not self.spec:
            return
        try:
            self._mods, self._vk = parse_atajo(self.spec)
        except ValueError as exc:
            self.error = str(exc)
            return
        self._hilo = threading.Thread(target=self._bucle, name="dilo-atajo", daemon=True)
        self._hilo.start()
        self._listo.wait(timeout=3.0)

    def _bucle(self) -> None:
        self._tid = w.kernel32.GetCurrentThreadId()
        if not w.user32.RegisterHotKey(None, 1, self._mods | _MOD_NOREPEAT, self._vk):
            self.error = (f"{pretty(self.spec)} ya lo usa otra aplicación "
                          f"(error {ctypes.get_last_error()})")
            self._listo.set()
            return
        self._listo.set()
        msg = w.wintypes.MSG()
        try:
            while w.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_HOTKEY:
                    try:
                        self._al_pulsar()
                    except Exception:
                        pass
        finally:
            w.user32.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        if self._tid:
            w.user32.PostThreadMessageW(self._tid, w.WM_QUIT, 0, 0)
        if self._hilo is not None:
            self._hilo.join(timeout=2.0)
