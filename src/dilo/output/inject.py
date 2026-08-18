"""Inyección del texto en la aplicación activa.

Método primario: portapapeles + Ctrl+V. Es instantáneo sin importar el largo.
Tecleado carácter por carácter como fallback, para campos que bloquean pegado.

Dos detalles que rompen esto si se ignoran:
  * Restaurar el portapapeles inmediatamente rompe el pegado. Varias apps leen
    el clipboard de forma asíncrona después de recibir el Ctrl+V, así que hay
    que darles unos cientos de milisegundos antes de devolver el contenido.
  * Si el usuario todavía tiene Ctrl físicamente presionado, el texto inyectado
    se convierte en una ráfaga de atajos en la app destino.
"""

from __future__ import annotations

import threading
import time

from .. import winapi as w


class TextInjector:
    def __init__(
        self,
        method: str = "clipboard",
        restore_clipboard_ms: int = 300,
        shift_paste_processes: list[str] | None = None,
    ) -> None:
        self.method = method
        self.restore_ms = restore_clipboard_ms
        self.shift_paste = {
            p.lower() for p in (shift_paste_processes or [])
        }

    def reemplazar(self, borrar: int, texto: str) -> bool:
        """Borra los últimos `borrar` caracteres y escribe `texto` en su lugar.

        Quien llama DEBE tener ya el texto de reemplazo en la mano antes de
        llamar aquí: borrar primero y descubrir después que no hay reemplazo
        deja a la persona sin su bloque.
        """
        if borrar > 0:
            w.release_stuck_modifiers()
            # Los retrocesos van en ráfagas: mandar 400 de golpe satura la cola
            # de entrada de algunas aplicaciones y se pierden.
            restantes = borrar
            while restantes > 0:
                lote = min(restantes, 40)
                w.send_inputs([
                    inp
                    for _ in range(lote)
                    for inp in (w._key_input(w.VK_BACK, up=False),
                                w._key_input(w.VK_BACK, up=True))
                ])
                restantes -= lote
                time.sleep(0.012)
            time.sleep(0.05)
        return self.inject(texto)

    def inject(self, text: str) -> bool:
        if not text:
            return False
        w.release_stuck_modifiers()
        if self.method == "sendinput":
            w.type_unicode(text)
            return True
        return self._paste(text)

    def _paste(self, text: str) -> bool:
        process, _ = w.foreground_window_info()
        needs_shift = process.lower() in self.shift_paste

        previous = w.get_clipboard_text()
        if not w.set_clipboard_text(text):
            # Si no pudimos tomar el portapapeles, tecleamos en vez de fallar.
            w.type_unicode(text)
            return True

        mods = (w.VK_LCONTROL, w.VK_LSHIFT) if needs_shift else (w.VK_LCONTROL,)
        # Pequeña pausa: algunas apps necesitan ver el portapapeles actualizado
        # antes de recibir el Ctrl+V.
        time.sleep(0.02)
        w.tap_key(w.VK_V, modifiers=mods)

        if previous is not None:
            threading.Timer(
                self.restore_ms / 1000.0, self._restore, args=(previous,)
            ).start()
        return True

    @staticmethod
    def _restore(previous: str) -> None:
        try:
            w.set_clipboard_text(previous)
        except Exception:
            pass
