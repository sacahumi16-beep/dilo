"""¿La tecla del atajo llega según qué aplicación esté al frente?

Ni el hook ni el polling de Dilo dependen del foco, así que si la tecla deja de
detectarse al cambiar de aplicación, algo externo la está interceptando —
típicamente un driver de teclado con perfiles por aplicación (Razer Synapse,
Logitech G HUB, Corsair iCUE).

Uso:
    .venv\\Scripts\\python.exe tools\\diag_focus.py

Ve pasando por tus aplicaciones (Opera, Word, el Bloc de notas, el escritorio)
y en CADA UNA presiona la tecla del atajo un par de veces. Al final imprime en
cuáles llegó y en cuáles no. Todo queda también en diag_focus.log.
"""

from __future__ import annotations

import sys
import time
from collections import OrderedDict

from dilo import winapi as w
from dilo.config import load_config
from dilo.hotkeys import _KEY_VKS, pretty

DURACION = 90.0


def main() -> int:
    w.set_dpi_awareness()
    cfg = load_config()
    partes = [k.strip().lower() for k in cfg.hotkeys.ptt.split("+")]
    vks = [vk for name in partes for vk in _KEY_VKS[name]]

    salida = open("diag_focus.log", "w", encoding="utf-8-sig", buffering=1)

    def di(texto: str) -> None:
        print(texto, flush=True)
        salida.write(texto + "\n")

    di("")
    di(f"  Atajo vigilado: {pretty(cfg.hotkeys.ptt)}")
    di("")
    di("  INSTRUCCIONES")
    di("  1. Deja esta ventana en un lado de la pantalla (o en el otro monitor).")
    di("  2. Haz clic en otra aplicación: Opera, Word, el Bloc de notas...")
    di(f"  3. Presiona {pretty(cfg.hotkeys.ptt)} dos o tres veces ahí.")
    di("  4. Repite con varias aplicaciones distintas.")
    di("")
    di(f"  Tienes {DURACION:.0f} segundos. Ctrl+C para terminar antes.")
    di("")

    # app -> [veces que se vio la tecla, segundos con esa app al frente]
    apps: OrderedDict[str, list] = OrderedDict()
    anterior_app = ""
    tecla_antes = False
    fin = time.perf_counter() + DURACION

    try:
        while time.perf_counter() < fin:
            proceso, _titulo = w.foreground_window_info()
            app = proceso or "(escritorio)"
            if app not in apps:
                apps[app] = [0, 0.0]
            apps[app][1] += 0.02

            if app != anterior_app:
                di(f"    ── ahora al frente: {app}")
                anterior_app = app

            tecla = any(w.is_key_down(vk) for vk in vks)
            if tecla and not tecla_antes:
                apps[app][0] += 1
                di(f"        TECLA DETECTADA con {app} al frente "
                   f"(van {apps[app][0]})")
            tecla_antes = tecla
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass

    di("")
    di("  " + "=" * 58)
    di("  RESUMEN")
    di("  " + "=" * 58)
    di(f"  {'aplicación al frente':<34}{'pulsaciones':>12}{'segundos':>10}")
    di("  " + "-" * 58)

    sin_tecla = []
    for app, (veces, segundos) in apps.items():
        if segundos < 1.5:
            continue     # apps por las que solo se pasó de refilón
        di(f"  {app:<34}{veces:>12}{segundos:>9.0f}s")
        if veces == 0:
            sin_tecla.append(app)

    di("")
    con_tecla = [a for a, (v, s) in apps.items() if v > 0]
    if not con_tecla:
        di("  La tecla no llegó NUNCA, con ninguna aplicación.")
        di("  Revisa que sea la tecla correcta, o que el driver del teclado no")
        di("  la tenga reasignada globalmente.")
    elif sin_tecla:
        di("  >>> La tecla SÍ llega con unas aplicaciones y NO con otras:")
        di(f"      llega con:    {', '.join(con_tecla)}")
        di(f"      NO llega con: {', '.join(sin_tecla)}")
        di("")
        di("      Eso no lo puede causar Dilo: la detección lee el estado")
        di("      físico del teclado y no sabe qué ventana está activa.")
        di("      Es un driver con perfiles POR APLICACIÓN interceptándola.")
        di("      En Razer Synapse: quita el perfil de esas apps, o elige otra")
        di("      tecla en hotkeys.ptt (por ejemplo \"capslock\" o \"f13\").")
    else:
        di("  La tecla llegó con todas las aplicaciones probadas.")
        di("  Si aun así el dictado falla en alguna, el problema no es la")
        di("  detección sino la inyección del texto.")
    di("")
    salida.close()
    print("  Guardado en diag_focus.log\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
