"""Guardar el diccionario desde la ventana no borra lo que la ventana no muestra.

El fallo que esto cubre: la ventana reescribía `diccionario.toml` entero con
solo `escribe` y `suena`. Guardar una vez borraba las notas («bro» no es
«Bruno»), el campo `app`, todas las abreviaturas y cada comentario.

También cubre «Borrar» y «No aprender esto» de lo aprendido, y que un rechazo
bloquee la corrección en TODAS las apps. Sin red y sin tocar los datos reales.
"""

import sqlite3
import sys
import tempfile
import tomllib
from pathlib import Path

sys.path.insert(0, "src")

from dilo.learn import corrections, dictionary
from dilo.store.db import Store
from dilo.ui import settings

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


EJEMPLO = '''\
# Diccionario personal de Dilo
#
# Un comentario de cabecera que tiene que sobrevivir.

[[termino]]
escribe = "OpenRouter"
suena = ["open router", "openrauter"]

# Por qué «bro» y no «Bruno»: explicación que no se puede perder.
[[termino]]
escribe = "bro"
suena = ["Bruno", "Buro"]
nota = "muletilla; si lleva apellido es un nombre real"

[[termino]]
escribe = "PostgreSQL"
suena = ["post gres"]
app = "code.exe"

[[snippet]]
digo = "mi correo"
escribe = "yo@ejemplo.com"

# ABREVIATURAS: no las edita la ventana.
[[abreviatura]]
digo    = "etcétera"
escribe = "etc."
no_tras = ["largo"]
'''


def archivo(texto=EJEMPLO) -> Path:
    p = Path(tempfile.mkdtemp()) / "diccionario.toml"
    p.write_text(texto, encoding="utf-8")
    return p


def ida_y_vuelta(p, cambiar=None):
    """Lo que hace la ventana: leer, (tocar), devolver."""
    e = dictionary.entradas_editables(p)
    if cambiar:
        cambiar(e)
    dictionary.guardar_desde_ui(e["terminos"], e["snippets"], p)
    return p.read_text(encoding="utf-8")


def main():
    print()
    # 1. Guardar sin cambiar nada deja el archivo idéntico, byte a byte.
    p = archivo()
    check("guardar sin cambios deja el archivo idéntico",
          ida_y_vuelta(p) == EJEMPLO)

    # 2. La ventana recibe la nota y el app.
    e = dictionary.entradas_editables(archivo())
    bro = [t for t in e["terminos"] if t["escribe"] == "bro"][0]
    check("la ventana recibe la nota", bro["nota"].startswith("muletilla"), bro["nota"])
    check("la ventana recibe el app",
          any(t["app"] == "code.exe" for t in e["terminos"]))

    # 3. Editar un término conserva todo lo demás.
    def editar(e):
        for t in e["terminos"]:
            if t["escribe"] == "OpenRouter":
                t["suena"].append("open ruter")
    texto = ida_y_vuelta(p := archivo(), editar)
    datos = tomllib.loads(texto)
    check("el cambio se guarda", "open ruter" in datos["termino"][0]["suena"])
    check("la nota de otro término sobrevive", "nota = " in texto)
    check("el app sobrevive", 'app = "code.exe"' in texto)
    check("la abreviatura sobrevive con su no_tras",
          datos.get("abreviatura") == [{"digo": "etcétera", "escribe": "etc.",
                                        "no_tras": ["largo"]}])
    check("los comentarios sobreviven",
          "explicación que no se puede perder" in texto
          and "Un comentario de cabecera" in texto
          and "# ABREVIATURAS" in texto)
    check("lo que no se tocó sale byte a byte igual",
          'escribe = "bro"\nsuena = ["Bruno", "Buro"]\n' in texto)

    # 4. Editar la nota desde la ventana.
    def nota(e):
        for t in e["terminos"]:
            if t["escribe"] == "bro":
                t["nota"] = "nota nueva"
    texto = ida_y_vuelta(archivo(), nota)
    check("se puede cambiar la nota",
          [t.get("nota") for t in tomllib.loads(texto)["termino"]
           if t["escribe"] == "bro"] == ["nota nueva"])

    # 5. Borrar un término quita su tabla pero no su comentario.
    def borrar(e):
        e["terminos"] = [t for t in e["terminos"] if t["escribe"] != "bro"]
    texto = ida_y_vuelta(archivo(), borrar)
    escritos = [t["escribe"] for t in tomllib.loads(texto)["termino"]]
    check("borrar quita el término", "bro" not in escritos, str(escritos))
    check("borrar no se lleva los otros", escritos == ["OpenRouter", "PostgreSQL"])
    check("el comentario del borrado se queda",
          "explicación que no se puede perder" in texto)

    # 6. Un término nuevo va con los términos, antes de los snippets.
    def nuevo(e):
        e["terminos"].append({"escribe": "Blinq", "suena": ["blink"], "nota": ""})
    texto = ida_y_vuelta(archivo(), nuevo)
    check("el término nuevo se añade",
          tomllib.loads(texto)["termino"][-1] == {"escribe": "Blinq", "suena": ["blink"]})
    check("y queda antes de los snippets",
          texto.index('"Blinq"') < texto.index("[[snippet]]"))

    # 7. Un id que no existe es un término nuevo, no un desastre.
    e = dictionary.entradas_editables(p := archivo())
    e["terminos"].append({"id": 99, "escribe": "Raro"})
    dictionary.guardar_desde_ui(e["terminos"], e["snippets"], p)
    check("un id desconocido se trata como nuevo",
          "Raro" in [t["escribe"] for t in tomllib.loads(p.read_text("utf-8"))["termino"]])

    # 8. Se guarda una copia de lo anterior.
    p = archivo()
    ida_y_vuelta(p, borrar)
    check("deja copia de lo anterior en .bak",
          p.with_suffix(".toml.bak").read_text("utf-8") == EJEMPLO)

    # 9. Una entrada con comillas y saltos de línea no rompe el TOML.
    def raro(e):
        e["terminos"][0]["nota"] = 'dice "hola"\ny se va'
    texto = ida_y_vuelta(archivo(), raro)
    check("comillas y saltos de línea quedan en TOML válido",
          tomllib.loads(texto)["termino"][0]["nota"] == 'dice "hola"\ny se va')

    # 10. El diccionario real de esta carpeta sobrevive a un guardado sin cambios.
    real = Path("diccionario.toml")
    if real.exists():
        copia = archivo(real.read_text(encoding="utf-8"))
        check("el diccionario real queda idéntico tras guardar sin cambios",
              ida_y_vuelta(copia) == real.read_text(encoding="utf-8"))

    # --- lo aprendido ---
    print()
    tmp = Path(tempfile.mkdtemp()) / "dilo.db"
    store = Store(ruta=tmp)
    store.start()
    for _ in range(3):
        store._anotar_correccion("Claudio", "Claude", "claude.exe")
    corrections.promover(store)
    settings.ruta_db = lambda: tmp           # la ventana apunta a la base de prueba
    api = settings.Api()
    check("lo aprendido aparece en la ventana",
          [a["escribe"] for a in api._aprendidos()] == ["Claude"])

    r = api.olvidar_aprendido("Claude", bloquear=True)
    check("«No aprender esto» responde bien", r.get("ok"), r.get("error", ""))
    check("y el término desaparece", api._aprendidos() == [])
    # La misma corrección en OTRA app no puede volver a aprenderlo.
    for _ in range(3):
        store._anotar_correccion("Claudio", "Claude", "opera.exe")
    check("un rechazo bloquea el par en todas las apps",
          corrections.promover(store) == [])

    for _ in range(3):
        store._anotar_correccion("ahorita", "ahora", "claude.exe")
    corrections.promover(store)
    r = api.olvidar_aprendido("ahora", bloquear=False)
    check("«Borrar» responde bien", r.get("ok"), r.get("error", ""))
    fila = sqlite3.connect(tmp).execute(
        "SELECT veces, promovida FROM correcciones WHERE oido='ahorita'").fetchone()
    check("«Borrar» pone la cuenta a cero para no reaprender al instante",
          tuple(fila) == (0, 0), str(fila))
    check("borrar algo que no es aprendido avisa",
          "error" in api.olvidar_aprendido("NoExiste"))
    store.stop()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
