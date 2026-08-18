"""Command Mode: detección de órdenes y reescritura.

Lo crítico aquí no es que reescriba bien, sino que NO se dispare cuando el
usuario está dictando texto normal, y que NUNCA borre sin tener ya el
reemplazo en la mano.
"""

import sys

from dilo.config import load_config
from dilo.format import commands
from dilo.format.pipeline import Formatter

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


ORDENES = [
    "hazlo más corto",
    "ponlo en viñetas",
    "tradúcelo al inglés",
    "resúmelo",
    "acórtalo un poco",
    "make it shorter",
    "rewrite it more formally",
]

NO_ORDENES = [
    "hola, quería confirmar la reunión del martes",
    "le hice deploy al endpoint y el build falló",
    "hazlo más corto porque el cliente dijo que el documento que mandamos "
    "la semana pasada era demasiado largo y no lo leyó nadie",
    "el proyecto va bien y creo que vamos a terminar a tiempo",
]


def main():
    cfg = load_config()
    print()

    ultimo = commands.Ultimo()

    # --- sin bloque previo, nada es una orden ---
    check("sin nada dictado antes, no hay órdenes",
          not any(commands.es_orden(o, ultimo, "opera.exe") for o in ORDENES))

    ultimo.guardar("Este es un párrafo largo que quiero reescribir.", "opera.exe")

    for o in ORDENES:
        check(f"detecta la orden: «{o}»",
              commands.es_orden(o, ultimo, "opera.exe"))

    for t in NO_ORDENES:
        check(f"NO confunde con orden: «{t[:44]}…»",
              not commands.es_orden(t, ultimo, "opera.exe"))

    # --- no se cruza entre aplicaciones ---
    check("una orden en OTRA app no reescribe lo de la primera",
          not commands.es_orden("hazlo más corto", ultimo, "slack.exe"),
          "el bloque se pegó en opera.exe")

    # --- caduca ---
    ultimo.momento -= commands.VENTANA_S + 1
    check("pasada la ventana de tiempo ya no es una orden",
          not commands.es_orden("hazlo más corto", ultimo, "opera.exe"),
          f"la ventana es de {commands.VENTANA_S:.0f}s")

    # --- reescritura real ---
    if not cfg.openrouter.api_key:
        print("\n  (sin API key, me salto la reescritura real)\n")
        return 1 if failures else 0

    fmt = Formatter(api_key=cfg.openrouter.api_key, model=cfg.format.model,
                    provider=cfg.format.provider)
    fmt.warm()
    print()

    largo = ("Quería comentarte que el proyecto va avanzando bastante bien, "
             "aunque hemos tenido algunos retrasos con la integración del "
             "sistema de pagos, y creo que deberíamos hablarlo con calma en "
             "la reunión del jueves para decidir cómo seguimos.")

    corto = commands.reescribir(fmt, largo, "hazlo más corto")
    print(f"  original ({len(largo)} chars): {largo[:70]}…")
    print(f"  reescrito ({len(corto)} chars): {corto}")
    check("acortar de verdad acorta", 0 < len(corto) < len(largo), f"{len(corto)} vs {len(largo)}")
    check("no traduce al reescribir",
          "proyecto" in corto.lower() or "pagos" in corto.lower(), corto[:60])

    ingles = commands.reescribir(fmt, "El proyecto va bien.", "tradúcelo al inglés")
    print(f"  traducido: {ingles}")
    check("traduce solo cuando se lo piden explícitamente",
          "project" in ingles.lower(), ingles)

    fmt.close()
    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
