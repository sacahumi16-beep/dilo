"""Aprender de lo que corriges a mano (learn/ediciones.py).

Con un campo falso que cambia cuando el reloj falso avanza: no se lee ninguna
app de verdad, ni se pulsa nada. Igual que en test_learning, lo importante es
que NO aprenda basura: un cambio de idea no es una palabra mal oída.
"""

import sys
import tempfile
from pathlib import Path

from dilo.learn import ediciones as ed
from dilo.store.db import Store

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def pares(antes_campo, pegado, despues):
    a = ed.analizar(antes_campo)
    region = ed.ubicar(pegado, a)
    assert region is not None, (antes_campo, pegado)
    return ed.pares_editados(a, region, ed.analizar(despues))


class Captura:
    def __init__(self, texto=None, motivo="", pid=7, cursor=None):
        self.texto, self.motivo, self.pid, self.cursor = texto, motivo, pid, cursor
        self.elemento = "campo"


class LectorFalso:
    """Un campo cuyo texto se programa por tiempos: {t: texto}."""

    def __init__(self, guion, ilegible_hasta=-1.0, reloj=None):
        self.guion = sorted(guion.items())
        self.ilegible_hasta = ilegible_hasta
        self.reloj = reloj
        self.preparadas = []
        self.restaurado = 0

    def _ahora(self):
        texto = None
        for t, valor in self.guion:
            if self.reloj.t >= t:
                texto = valor
        return texto

    def capturar(self, max_caracteres):
        if self.reloj.t < self.ilegible_hasta:
            return Captura(motivo="ilegible")
        texto = self._ahora()
        return Captura(texto=texto, cursor=len(texto or "")) if texto is not None else Captura(motivo="sin foco")

    def leer(self, elemento):
        return self._ahora()

    def preparar(self, pid):
        self.preparadas.append(pid)
        return True

    def preparar_frente(self):
        self.preparadas.append("frente")
        return True

    def restaurar(self):
        self.restaurado += 1


class Reloj:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def correr(vig, reloj, hasta, paso=0.25):
    vig.procesar_cola()
    while reloj.t < hasta:
        reloj.t = round(reloj.t + paso, 4)
        vig.revisar()


def main() -> int:
    print("\n  Pares sacados de lo que corriges")
    p = pares("Le pasé el jason a Samuel", "Le pasé el jason a Samuel",
              "Le pasé el JSON a Samuel")
    check("término mal oído: «jason» → «JSON»", p == [("jason", "JSON")], str(p))

    p = pares("Hola. Te escribo por lo de mañana", "Te escribo por lo de mañana",
              "Hola. Te escribo por lo de pasado mañana")
    check("añadir palabras no es corregir", p == [], str(p))

    p = pares("Nos vemos el lunes en la oficina", "Nos vemos el lunes en la oficina",
              "Nos vemos el martes en la oficina")
    check("«lunes» → «martes» es un cambio de idea, no se aprende", p == [], str(p))

    p = pares("Quiero hace el informe", "Quiero hace el informe",
              "Quiero hacer el informe")
    check("palabras comunes no se aprenden (gramática)", p == [], str(p))

    p = pares("Ya esta listo el archivo", "Ya esta listo el archivo",
              "Ya está listo el archivo")
    check("solo una tilde no se aprende", p == [], str(p))

    p = pares("Lo subí a github ayer", "Lo subí a github ayer",
              "Lo subí a GitHub ayer")
    check("mayúsculas de término sí: «github» → «GitHub»", p == [("github", "GitHub")], str(p))

    p = pares("Se lo dije a claude ayer", "Se lo dije a claude ayer",
              "Se lo dije a Claude ayer")
    check("nombre propio a mitad de frase: «claude» → «Claude»",
          p == [("claude", "Claude")], str(p))

    p = pares("hola mundo. listo", "listo", "hola mundo. Listo")
    check("mayúscula al empezar frase es ortografía, no se aprende", p == [], str(p))

    p = pares("Lo mandé por open rauter hoy", "Lo mandé por open rauter hoy",
              "Lo mandé por OpenRouter hoy")
    check("dos palabras que eran una: «open rauter» → «OpenRouter»",
          p == [("open rauter", "OpenRouter")], str(p))

    p = pares("Antes jason. Luego mi texto", "Luego mi texto",
              "Antes JSON. Luego mi texto")
    check("lo que corriges fuera del dictado no cuenta", p == [], str(p))

    p = pares("uno dos tres cuatro cinco seis siete ocho nueve diez",
              "uno dos tres cuatro cinco seis siete ocho nueve diez",
              "once doce trece catorce quince seis siete ocho nueve diez")
    check("reescribir medio texto no es corregir", p == [], str(p))

    a = ed.analizar("ok ok listo y ok")
    check("si lo pegado está dos veces, gana el del cursor",
          ed.ubicar("ok", a, cursor=5) == (1, 2) and ed.ubicar("ok", a) == (4, 5),
          f"{ed.ubicar('ok', a, cursor=5)} {ed.ubicar('ok', a)}")

    print("\n  El vigilante, con un campo y un reloj falsos")
    tmp = Path(tempfile.mkdtemp()) / "dilo.db"
    store = Store(ruta=tmp)
    store.start()
    aprendido = []

    def vigilante(guion, **kw):
        reloj = Reloj()
        lector = LectorFalso(guion, reloj=reloj, **{k: v for k, v in kw.items()})
        v = ed.Vigilante(lector, store, hilo=False, reloj=reloj,
                         al_aprender=lambda pa, pr: aprendido.append((pa, pr)))
        return v, lector, reloj

    # Chat: pegas, corriges y envías (el campo se vacía).
    v, _, reloj = vigilante({0.1: "Le pasé el jason ",
                             3.0: "Le pasé el JSO ",          # a medio escribir
                             3.1: "Le pasé el JSON ",
                             5.0: ""})                       # enviado
    v.pegado("Le pasé el jason", "Claude")
    correr(v, reloj, 8)
    check("en un chat aprende lo corregido antes de enviar",
          aprendido and aprendido[-1][0] == [("jason", "JSON")], str(aprendido))
    check("con una sola vez todavía no pasa al diccionario",
          aprendido and aprendido[-1][1] == [], str(aprendido))

    # La segunda vez, en otra app: se suman y madura.
    v, _, reloj = vigilante({0.1: "Mira el jason", 2.0: "Mira el JSON"})
    v.pegado("Mira el jason", "Notas")
    correr(v, reloj, ed.VIDA_S + 2)
    check("a la segunda corrección a mano pasa al diccionario",
          aprendido and aprendido[-1][1] == [("jason", "JSON")], str(aprendido[-1:]))
    terminos = dict(store.terminos())
    check("queda como término con su alias",
          "jason" in terminos.get("JSON", []), str(terminos))

    # Una palabra a medio escribir justo antes de enviar no cuenta.
    n = len(aprendido)
    v, _, reloj = vigilante({0.1: "Hablé con samuel ", 3.0: "Hablé con Samu", 3.1: ""})
    v.pegado("Hablé con samuel", "Claude")
    correr(v, reloj, 6)
    check("lo que no llegó a verse quieto no se aprende", len(aprendido) == n,
          str(aprendido[n:]))

    # Electron: la primera foto no se puede; se le pide el texto y se reintenta.
    v, lector, reloj = vigilante({0.0: "Vamos con blink"}, ilegible_hasta=0.3)
    v.pegado("Vamos con blink", "Claude")
    correr(v, reloj, 1.5)
    check("si el campo no se lee, se le pide el texto a la app una vez",
          lector.preparadas == [7], str(lector.preparadas))
    check("y luego sí se vigila", len(v._registros) == 1, str(len(v._registros)))
    v.olvidar_ultimo()
    v.procesar_cola()
    check("el modo comando lo suelta", not v._registros)

    # Al empezar a grabar ya se le pide el texto a la app del frente.
    v, lector, reloj = vigilante({0.0: "x"})
    v.anticipar()
    v.procesar_cola()
    check("al empezar a grabar se prepara la app del frente",
          lector.preparadas == ["frente"], str(lector.preparadas))

    # Apagado desde la ventana: no encola nada y suelta lo vigilado.
    v, lector, reloj = vigilante({0.0: "Algo jason"})
    v.pegado("Algo jason", "Claude")
    correr(v, reloj, 1)
    v.activar(False)
    v.pegado("otra cosa", "Claude")
    v.procesar_cola()
    check("al apagarlo deja de vigilar y devuelve la accesibilidad",
          not v._registros and not v._pendientes and lector.restaurado == 1)
    store.stop()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
