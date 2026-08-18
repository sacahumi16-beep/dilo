"""¿La inyección de texto funciona en OTRAS aplicaciones?

Hasta ahora todas las dictaciones exitosas conocidas fueron hacia la propia
consola de Dilo. Esto prueba el pegado contra la aplicación que tú elijas.

No intenta robar el foco (Windows lo bloquea desde un proceso en segundo
plano). Te da unos segundos para que hagas clic tú donde quieras probar, que
es exactamente la condición real del dictado.

    .venv\\Scripts\\python.exe tools\\diag_inject.py
"""

from __future__ import annotations

import sys
import time

from dilo import winapi as w
from dilo.config import load_config
from dilo.output.inject import TextInjector

TEXTO = "PRUEBA DILO: acentos áéíóú, eñe ñ, signos ¿? ¡! · 12345"


def cuenta(segundos: float, etiqueta: str) -> None:
    fin = time.perf_counter() + segundos
    vivo = sys.stdout.isatty()
    while time.perf_counter() < fin:
        restante = fin - time.perf_counter()
        if vivo:
            proc, _ = w.foreground_window_info()
            print(f"    {etiqueta} {restante:3.0f}s   (al frente: {proc:<28})",
                  end="\r", flush=True)
        time.sleep(0.1)
    if vivo:
        print(" " * 78, end="\r")


def main() -> int:
    w.set_dpi_awareness()
    cfg = load_config()

    print("\n  === Prueba de inyección de texto ===\n")
    print("  Método configurado:", cfg.output.method)
    print("  Apps que usan Ctrl+Shift+V:",
          ", ".join(cfg.output.shift_paste_processes))
    print()
    print("  AHORA: haz clic en la aplicación donde quieras probar y pon el")
    print("  cursor en un campo de texto (Opera, WhatsApp, Word, el Bloc de")
    print("  notas...). Tienes 8 segundos.\n")

    cuenta(8.0, "esperando...")

    proceso, titulo = w.foreground_window_info()
    print(f"  Aplicación destino: {proceso}")
    print(f"  Ventana:            {titulo[:60]}")

    usa_shift = proceso.lower() in {p.lower() for p in cfg.output.shift_paste_processes}
    print(f"  Atajo de pegado:    {'Ctrl+Shift+V' if usa_shift else 'Ctrl+V'}")

    previo = w.get_clipboard_text()
    print(f"  Portapapeles antes: {(previo or '(vacío)')[:44]!r}")

    modificadores = [
        nombre for nombre, vk in (
            ("Ctrl-izq", w.VK_LCONTROL), ("Ctrl-der", w.VK_RCONTROL),
            ("Shift-izq", w.VK_LSHIFT), ("Shift-der", w.VK_RSHIFT),
            ("Alt-izq", w.VK_LMENU), ("Alt-der", w.VK_RMENU),
            ("Win-izq", w.VK_LWIN), ("Win-der", w.VK_RWIN),
        ) if w.is_key_down(vk)
    ]
    print(f"  Modificadores abajo justo antes: {modificadores or 'ninguno'}")

    print("\n  Inyectando...\n")
    inyector = TextInjector(
        method=cfg.output.method,
        restore_clipboard_ms=cfg.output.restore_clipboard_ms,
        shift_paste_processes=cfg.output.shift_paste_processes,
    )
    t0 = time.perf_counter()
    ok = inyector.inject(TEXTO)
    ms = (time.perf_counter() - t0) * 1000

    despues = w.get_clipboard_text()
    print(f"  inject() devolvió:   {ok}  en {ms:.0f} ms")
    print(f"  Portapapeles ahora:  {(despues or '(vacío)')[:44]!r}")
    print(f"  ¿Se puso el texto?:  {despues == TEXTO}")

    # Dar tiempo a que el temporizador de restauración haga lo suyo.
    time.sleep(cfg.output.restore_clipboard_ms / 1000 + 0.6)
    restaurado = w.get_clipboard_text()
    print(f"  Tras restaurar:      {(restaurado or '(vacío)')[:44]!r}")
    if previo is not None:
        print(f"  ¿Volvió a lo tuyo?:  {restaurado == previo}")

    print()
    print("  " + "=" * 60)
    print("  MIRA LA APLICACIÓN DONDE HICISTE CLIC.")
    print(f"  ¿Apareció este texto?  {TEXTO}")
    print("  " + "=" * 60)
    print()
    print("  Si NO apareció, copia todo lo de arriba y pégaselo a Claude:")
    print("  dice exactamente en qué paso se rompió.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
