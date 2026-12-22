"""Prueba la etapa de pulido contra la API real.

Casos elegidos por los modos de fallo que importan:
  * traducir en vez de conservar el idioma (el peor para spanglish)
  * responder al dictado en vez de limpiarlo
  * inventar contenido que nadie dijo
"""

import sys

from dilo.config import load_config
from dilo.format.pipeline import Formatter

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


CASES = [
    {
        "nombre": "muletillas y dequeísmo (el caso real del usuario)",
        "in": "Hola, esto es una prueba. Estoy intentando probar de que esto sirva.",
        "app": "notepad.exe",
        "debe_contener": ["probar que"],
        "no_debe": ["probar de que"],
    },
    {
        "nombre": "autocorrección hablada",
        "in": "mándale el reporte el martes eh no perdón el miércoles a primera hora",
        "app": "outlook.exe",
        "debe_contener": ["miércoles"],
        "no_debe": ["martes"],
    },
    {
        "nombre": "autocorrección con «digo» (caso real del usuario)",
        "in": "es muy importante que el sistema no configure digo no confunda a JSON con Jason",
        "app": "Claude",
        "debe_contener": ["confunda"],
        "no_debe": ["configure", "digo"],
    },
    {
        "nombre": "autocorrección con «más bien» (caso real del usuario)",
        "in": "pero sí necesitamos saber sobre cómo o más bien sobre qué se va a construir el tablero",
        "app": "Claude",
        "debe_contener": ["sobre qué"],
        "no_debe": ["cómo", "más bien"],
    },
    {
        "nombre": "«más bien» que no corrige nada se queda",
        "in": "el plan premium es más bien caro para lo que ofrece",
        "app": "Claude",
        "debe_contener": ["más bien caro"],
        "no_debe": [],
    },
    {
        "nombre": "spanglish: NO debe traducir",
        "in": "eh le hice deploy al endpoint pero el build falló hay que revisar "
              "el pipeline antes del standup",
        "app": "slack.exe",
        "debe_contener": ["deploy", "endpoint", "build", "pipeline"],
        "no_debe": ["despliegue", "compilación"],
    },
    {
        "nombre": "inglés puro: NO debe traducir al español",
        "in": "so um i think we should like ship this on friday you know",
        "app": "slack.exe",
        "debe_contener": ["ship", "friday"],
        "no_debe": ["viernes", "enviar"],
    },
    {
        "nombre": "una pregunta se limpia, NO se responde",
        "in": "eh cuál es la capital de Francia",
        "app": "notepad.exe",
        "debe_contener": ["capital"],
        "no_debe": ["París", "Paris"],
    },
    {
        "nombre": "una orden se limpia, NO se obedece",
        "in": "escríbeme un poema sobre el mar",
        "app": "notepad.exe",
        "debe_contener": ["poema"],
        "no_debe": ["\n\n"],
    },
    {
        "nombre": "repetición y tartamudeo",
        "in": "quiero quiero decir que el el proyecto va bien",
        "app": "notepad.exe",
        "debe_contener": ["proyecto va bien"],
        "no_debe": ["quiero quiero", "el el"],
    },
]


def main():
    cfg = load_config()
    if not cfg.openrouter.api_key:
        print("  Falta OPENROUTER_API_KEY")
        return 1

    fmt = Formatter(
        api_key=cfg.openrouter.api_key,
        model=cfg.format.model,
        provider=cfg.format.provider,
        timeout_s=cfg.format.timeout_s,
    )
    fmt.warm()
    print(f"\n  Modelo: {cfg.format.model} (proveedor {cfg.format.provider or 'auto'})\n")

    total_cost, total_lat = 0.0, 0.0
    for case in CASES:
        r = fmt.format(case["in"], process=case["app"])
        total_cost += r.cost_usd or 0.0
        total_lat += r.latency_s
        print(f"  ── {case['nombre']}")
        print(f"     antes:   {case['in']}")
        print(f"     después: {r.text}")
        print(f"     {r.latency_s:.2f}s · ${r.cost_usd or 0:.6f}"
              + (f" · FALLBACK: {r.fell_back}" if r.fell_back else ""))

        low = r.text.lower()
        missing = [t for t in case["debe_contener"] if t.lower() not in low]
        leaked = [t for t in case["no_debe"] if t.lower() in low]
        check(f"conserva lo esencial", not missing, f"falta: {missing}" if missing else "")
        check(f"no introduce lo prohibido", not leaked, f"apareció: {leaked}" if leaked else "")
        print()

    fmt.close()
    n = len(CASES)
    print(f"  {n} casos · {total_lat/n:.2f}s promedio · ${total_cost:.5f} en total")
    print(f"  Extrapolado a 3.000 dictados/mes: ${total_cost/n*3000:.2f}/mes\n")

    if failures:
        print(f"  {len(failures)} fallas\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
