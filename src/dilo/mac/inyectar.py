"""Inyección del texto en la app activa, en macOS.

Mismo contrato que `output/inject.py` de Windows: portapapeles + ⌘V como
método principal (instantáneo sin importar el largo) y tecleo carácter a
carácter para campos que bloquean el pegado.

Diferencias con Windows, todas a favor:
  * Se guarda y se devuelve el portapapeles ENTERO (también imágenes y
    archivos), y solo si nadie lo cambió entretanto.
  * El dictado va marcado como transitorio: los gestores de portapapeles no lo
    meten en su historial.
  * ⌘V sirve en todas las apps, terminales incluidas: no hay lista de
    procesos que necesiten otro atajo.
  * Los eventos llevan los modificadores puestos a mano, así que una tecla
    que sigas pulsando no convierte el texto en una ráfaga de atajos.
"""

from __future__ import annotations

import threading
import time

from .. import log
from . import sistema


class TextInjector:
    def __init__(
        self,
        method: str = "clipboard",
        restore_clipboard_ms: int = 300,
        shift_paste_processes: list[str] | None = None,
    ) -> None:
        self.method = method
        self.restore_ms = restore_clipboard_ms
        # Se acepta por compatibilidad con la configuración de Windows; en Mac
        # no hace falta: ⌘V pega en todas partes.
        self.shift_paste: set[str] = set()
        self._avisado = False

    def reemplazar(self, borrar: int, texto: str) -> bool:
        """Borra los últimos `borrar` caracteres y escribe `texto` en su lugar.

        Quien llama DEBE tener ya el texto de reemplazo en la mano antes de
        llamar aquí: borrar primero y descubrir después que no hay reemplazo
        deja a la persona sin su bloque.
        """
        if borrar > 0 and self._permitido(texto):
            sistema.borrar_atras(borrar)
            time.sleep(0.05)
        return self.inject(texto)

    def inject(self, text: str) -> bool:
        if not text:
            return False
        if not self._permitido(text):
            return False
        if self.method == "sendinput":
            sistema.escribir(text)
            return True
        return self._paste(text)

    def _permitido(self, text: str) -> bool:
        """Sin el permiso de Accesibilidad, macOS descarta en silencio las
        teclas que publica Dilo. El texto no se pierde: queda en el
        portapapeles para pegarlo a mano (y en el historial)."""
        if sistema.accesibilidad():
            return True
        sistema.poner_texto(text, transitorio=False)
        if not self._avisado:
            self._avisado = True
            log.write("pegar: falta el permiso de Accesibilidad; dejo el texto "
                      "en el portapapeles para pegarlo con ⌘V")
        return False

    def _paste(self, text: str) -> bool:
        previo, secreto = sistema.tomar_portapapeles()
        cambio = sistema.poner_texto(text)
        if cambio is None:
            # Si no pudimos tomar el portapapeles, tecleamos en vez de fallar.
            sistema.escribir(text)
            return True
        # Pequeña pausa: algunas apps necesitan ver el portapapeles
        # actualizado antes de recibir el ⌘V.
        time.sleep(0.02)
        sistema.pegar()
        # Restaurar enseguida rompe el pegado: varias apps leen el
        # portapapeles un poco después de recibir el ⌘V.
        if previo or secreto:
            threading.Timer(self.restore_ms / 1000.0,
                            sistema.restaurar_portapapeles,
                            args=(previo, cambio)).start()
        return True
