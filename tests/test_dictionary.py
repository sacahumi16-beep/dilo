"""El diccionario y los snippets contra la API real.

Lo que se verifica es que el término mal oído se corrija y que el snippet se
expanda, sin que el modelo empiece a meter términos que nadie dijo.
"""

import sys
import tempfile
from pathlib import Path

from dilo import log
from dilo.config import load_config
from dilo.format.pipeline import Formatter
from dilo.learn import dictionary
from dilo.store.db import Store

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


TOML = '''
[[termino]]
escribe = "Etxeberria"
suena = ["echeberria", "echeverria", "ahumado"]

[[termino]]
escribe = "OpenRouter"
suena = ["open router", "openrauter"]

[[termino]]
escribe = "DataForge"
suena = ["data forge", "dataforge"]

[[snippet]]
digo = "mi correo"
escribe = "ana.perez@ejemplo.com"
'''

CASOS = [
    {
        "nombre": "corrige un apellido mal oído",
        "in": "hola soy samuel echeberria y quería confirmar la reunión",
        "debe": ["Etxeberria"],
        "no_debe": ["echeberria"],
    },
    {
        "nombre": "corrige un nombre de producto",
        "in": "le mandé el request a open router y me devolvió un error",
        "debe": ["OpenRouter"],
        "no_debe": ["open router"],
    },
    {
        "nombre": "expande un snippet",
        "in": "escríbele y ponle ahí mi correo para que me contacte",
        "debe": ["ana.perez@ejemplo.com"],
        "no_debe": [],
    },
    {
        "nombre": "NO mete términos del diccionario que nadie dijo",
        "in": "hoy hace buen día y voy a salir a caminar un rato",
        "debe": ["caminar"],
        "no_debe": ["Etxeberria", "OpenRouter", "DataForge", "@gmail.com"],
    },
]


def main():
    cfg = load_config()
    if not cfg.openrouter.api_key:
        print("  Falta OPENROUTER_API_KEY")
        return 1

    log.start("test_dict.log")
    tmp = Path(tempfile.mkdtemp()) / "dilo.db"
    store = Store(ruta=tmp)
    store.start()

    # Cargamos un diccionario controlado, sin tocar el del usuario.
    datos = __import__("tomllib").loads(TOML)
    terminos = [dictionary.Termino(t["escribe"], t.get("suena", []))
                for t in datos["termino"]]
    snips = [dictionary.Snippet(s["digo"], s["escribe"])
             for s in datos["snippet"]]
    dictionary.sincronizar(store, terminos, snips)
    check("el diccionario se sincroniza a la base",
          len(store.terminos()) == 3, f"{len(store.terminos())} términos")

    fmt = Formatter(
        api_key=cfg.openrouter.api_key,
        model=cfg.format.model,
        provider=cfg.format.provider,
        timeout_s=cfg.format.timeout_s,
    )
    fmt.warm()
    print(f"\n  Modelo: {cfg.format.model}\n")

    for caso in CASOS:
        seleccion = dictionary.para_prompt(store, "notepad.exe", caso["in"])
        r = fmt.format(
            caso["in"], process="notepad.exe",
            dictionary=seleccion,
            snippets=dictionary.snippets_para_prompt(store),
        )
        print(f"  ── {caso['nombre']}")
        print(f"     antes:   {caso['in']}")
        print(f"     después: {r.text}")
        print(f"     {r.latency_s:.2f}s · ${r.cost_usd or 0:.6f}"
              + (f" · FALLBACK: {r.fell_back}" if r.fell_back else ""))

        falta = [t for t in caso["debe"] if t.lower() not in r.text.lower()]
        sobra = [t for t in caso["no_debe"] if t.lower() in r.text.lower()]
        check("aplica lo que debe", not falta, f"falta: {falta}" if falta else "")
        check("no mete lo que no debe", not sobra, f"apareció: {sobra}" if sobra else "")
        print()

    fmt.close()
    store.stop()
    log.close()
    Path("test_dict.log").unlink(missing_ok=True)

    if failures:
        print(f"  {len(failures)} fallas\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
