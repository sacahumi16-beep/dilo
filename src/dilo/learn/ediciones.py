"""Aprender de lo que corriges a mano después de dictar.

Cuando Dilo pega un dictado, toma una foto del campo donde lo pegó. Durante un
par de minutos lo relee. Si cambiaste una palabra del dictado por otra que
suena parecido («jason» por «JSON», «cloud» por «Claude»), es un término mal
oído y se anota. A la segunda vez que corriges lo mismo, pasa al diccionario.

Lo delicado es no confundir una corrección con un cambio de idea. Cambiar
«lunes» por «martes» no es que el reconocedor se equivocara: cambiaste lo que
querías decir. Por eso se exige parecido, se ignoran tildes y flexiones (eso es
gramática), se ignoran las palabras más comunes (un alias «para» → «pero»
estropearía todos los dictados) y, si cambiaste medio texto, es reescritura.

En un chat, al enviar el campo se vacía. Por eso se compara con la última
versión que se vio quieta (leída dos veces igual), no con la de ese instante:
la palabra a medio escribir no cuenta.

El texto del campo vive solo en memoria mientras se vigila. Se guardan
únicamente los pares de palabras. El lector depende del sistema
(`mac/campo.py`); en Windows todavía no hay.
"""

from __future__ import annotations

import difflib
import queue
import threading
import time
from dataclasses import dataclass, field

from .. import log
from . import corrections
from .corrections import (_PALABRA, _RELLENO, _parecidas, _plano,
                          _solo_flexion)

# Cuánto se vigila cada dictado, y cada cuánto se relee: rápido al principio,
# que es cuando se corrige. En un chat se corrige y se envía en un segundo:
# una versión cuenta si se ve igual en dos lecturas, así que basta con que
# la corrección dure un cuarto de segundo en pantalla antes del Enter.
VIDA_S = 120.0
RAPIDO_S = 0.25
RAPIDO_DURANTE_S = 20.0
LENTO_S = 1.5
# Cuándo se intenta la foto de «antes», contando desde que se pegó. La app
# tarda un poco en procesar el ⌘V; Electron, más la primera vez.
INTENTOS_S = (0.25, 0.6, 1.2, 2.5)
MAX_REGISTROS = 8
MAX_CARACTERES = 50_000
MAX_PARES = 5
# Lecturas fallidas seguidas para dar el campo por cerrado.
MAX_FALLOS = 3

# Palabras tan frecuentes que como alias harían daño: «hacer (se oye como:
# hace)» haría que el pulido cambiara «hace» en todos los dictados. Además
# corregir entre ellas casi siempre es gramática o un cambio de idea.
_COMUNES = frozenset("""
a al ante bajo con contra de del desde durante en entre hacia hasta para por
segun sin sobre tras el la los las lo un una unos unas y e ni o u pero sino
que porque por que pues como cuando donde adonde mientras si aunque ya mas
muy tan tanto mucho mucha muchos muchas poco poca pocos pocas todo toda todos
todas nada algo alguien nadie alguno alguna algunos algunas ninguno ninguna
otro otra otros otras mismo misma mismos mismas este esta estos estas ese esa
esos esas aquel aquella esto eso aquello yo tu ella ello nosotros nosotras
ellos ellas usted ustedes me te se nos le les mi mis tus su sus nuestro
nuestra nuestros nuestras conmigo contigo aqui ahi alli aca alla hoy ayer
manana ahora antes despues luego siempre nunca tambien tampoco solo bien mal
asi todavia aun casi quiza quizas cual cuales quien quienes cuanto cuanta
cuantos cuantas no vez veces cosa cosas dia dias ano anos tiempo parte forma
manera caso vida mundo gente persona personas hora horas momento lugar
trabajo casa problema ejemplo tema punto verdad idea grande gran bueno buena
buenos buenas nuevo nueva primero primera ultimo ultima mejor peor mayor menor
cada tal tipo medio varios varias demas sobretodo talvez
ser es son era eran fue fueron sea sean siendo sido soy eres somos estar
estan estaba estaban estoy estamos estado estuvo haber ha han he has hemos
habia habian hay hubo haya tener tiene tienen tengo tienes tenemos tenia tuvo
hacer hace hacen hago haces hacemos hizo hecho haciendo ir va van voy vas
vamos iba poder puede pueden puedo puedes podemos podia pudo decir dice dicen
digo dijo ver ve ven veo vio visto dar da dan doy dio saber sabe sabes querer
quiere quiero quieres llegar pasar pasa paso deber debe debo poner pone puso
parecer parece quedar queda creer creo cree hablar llevar dejar deja seguir
sigue encontrar llamar venir viene pensar pienso salir volver tomar conocer
vivir sentir tratar mirar contar empezar esperar buscar entrar trabajar
escribir perder entender pedir recibir recordar terminar usar necesitar
cambiar abrir crear leer
the of and to in is it you that he was for on are with as his they be at one
have this from or had by word but what some we can out other were all there
when up use your how said an each she which do their time if will way about
many then them would write like so these her long make thing see him two has
look more day could go come did my no most who over know than call first
people may down side been now find any new work part take get place made
where after back only our just good me us very also here well not yes should
need want does really think going
""".split())


@dataclass
class Texto:
    """Un texto partido en palabras, con dónde empieza cada una."""
    texto: str
    palabras: list[str]
    pos: list[int]
    plano: list[str]


def analizar(texto: str) -> Texto:
    ms = list(_PALABRA.finditer(texto))
    pal = [m.group() for m in ms]
    return Texto(texto, pal, [m.start() for m in ms], [_plano(p) for p in pal])


def ubicar(pegado: str, campo: Texto, cursor: int | None = None) -> tuple[int, int] | None:
    """Dónde quedaron, contadas en palabras de `campo`, las del dictado.

    Si el mismo texto está varias veces, gana el que termina más cerca del
    cursor (justo después de pegar, el cursor queda al final de lo pegado).
    """
    p = [_plano(x) for x in _PALABRA.findall(pegado)]
    m = len(p)
    if not m:
        return None
    t = campo.plano
    candidatos = [i for i in range(len(t) - m + 1)
                  if t[i] == p[0] and t[i:i + m] == p]
    if not candidatos:
        return None
    if cursor is None:
        i = candidatos[-1]
    else:
        def fin(i):
            return campo.pos[i + m - 1] + len(campo.palabras[i + m - 1])
        i = min(candidatos, key=lambda i: abs(cursor - fin(i)))
    return i, i + m


def alinear(a: Texto, b: Texto) -> list[tuple[str, int, int, int, int]] | None:
    """Opcodes de difflib palabra a palabra. Lo común del principio y del final
    se recorta antes: en el caso normal solo queda lo que tocaste. None si lo
    que cambió es tan grande que compararlo saldría caro."""
    x, y = a.plano, b.plano
    n, m = len(x), len(y)
    p = 0
    while p < n and p < m and x[p] == y[p]:
        p += 1
    s = 0
    while s < n - p and s < m - p and x[n - 1 - s] == y[m - 1 - s]:
        s += 1
    if (n - p - s) * (m - p - s) > 4_000_000:
        return None
    ops = [("equal", 0, p, 0, p)] if p else []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, x[p:n - s], y[p:m - s], autojunk=False).get_opcodes():
        ops.append((tag, i1 + p, i2 + p, j1 + p, j2 + p))
    if s:
        ops.append(("equal", n - s, n, m - s, m))
    return ops


def sigue_ahi(ops, region: tuple[int, int]) -> bool:
    """¿Sigue en el campo al menos la mitad de lo dictado (igual o cambiado)?
    Si no, el campo se vació (mensaje enviado) o se borró el dictado."""
    ws, we = region
    vivas = sum(max(0, min(i2, we) - max(i1, ws))
                for tag, i1, i2, _j1, _j2 in ops if tag in ("equal", "replace"))
    return vivas * 2 >= (we - ws)


def _inicio_de_frase(t: Texto, j: int) -> bool:
    k = t.pos[j] - 1
    while k >= 0 and t.texto[k] in " \t\"'«“(":
        k -= 1
    return k < 0 or t.texto[k] in ".!?¡¿…\n\r"


def _es_correccion(oido: str, correcto: str) -> bool:
    po, pc = _plano(oido), _plano(correcto)
    if po == pc:
        return False                 # solo tildes o mayúsculas: se mira aparte
    if po in _RELLENO or pc in _RELLENO or po in _COMUNES or pc in _COMUNES:
        return False
    if len(oido) < 3 or len(correcto) < 3:
        return False
    if _solo_flexion(oido, correcto):
        return False                 # plural o conjugación: gramática
    return _parecidas(oido, correcto, minimo=0.5)


def _mayusculas_de_termino(oido: str, correcto: str, despues: Texto, j: int) -> bool:
    """«github» → «GitHub», «json» → «JSON», «claude» → «Claude» a mitad de
    frase. Solo hacia mayúsculas, y solo si son de término: subir la inicial al
    empezar una frase es ortografía, no vocabulario."""
    if oido.lower() != correcto.lower() or oido == correcto:
        return False                 # cambió otra letra o una tilde
    if _plano(correcto) in _COMUNES or _plano(correcto) in _RELLENO:
        return False
    if correcto[1:] != correcto[1:].lower():
        return len(correcto) >= 2    # mayúscula por dentro (iPhone) o sigla
    return (correcto[:1].isupper() and not oido[:1].isupper()
            and len(correcto) >= 3 and not _inicio_de_frase(despues, j))


def pares_editados(antes: Texto, region: tuple[int, int], despues: Texto,
                   ops=None) -> list[tuple[str, str]]:
    """Pares (lo que Dilo pegó, cómo lo dejaste) dentro de lo dictado."""
    ops = ops if ops is not None else alinear(antes, despues)
    if not ops:
        return []
    ws, we = region
    pares: list[tuple[str, str]] = []
    mayus: list[tuple[str, str]] = []
    tocadas = 0
    for tag, i1, i2, j1, j2 in ops:
        if i2 <= ws or i1 >= we:
            continue                 # fuera del dictado: no es nuestro
        if tag == "equal":
            for k in range(max(i1, ws), min(i2, we)):
                o, c = antes.palabras[k], despues.palabras[j1 + k - i1]
                if _mayusculas_de_termino(o, c, despues, j1 + k - i1):
                    mayus.append((o, c))
            continue
        tocadas += min(i2, we) - max(i1, ws)
        if tag != "replace" or i1 < ws or i2 > we:
            continue                 # borrado, o un cambio que se sale del dictado
        na, nb = i2 - i1, j2 - j1
        if na == nb:
            for o, c in zip(antes.palabras[i1:i2], despues.palabras[j1:j2]):
                if _es_correccion(o, c):
                    pares.append((o, c))
        elif nb == 1 and 2 <= na <= 3:
            # «open rauter» → «OpenRouter»: el reconocedor separó lo que va
            # junto. El alias es la frase entera, tal como se dictó.
            c = despues.palabras[j1]
            unido = "".join(antes.palabras[i1:i2])
            if (len(c) >= 4 and _plano(c) not in _COMUNES
                    and _plano(unido) not in _COMUNES
                    and _parecidas(unido, c, minimo=0.7)):
                pares.append((" ".join(antes.palabras[i1:i2]), c))
    if tocadas > max(3, (we - ws) * 0.4):
        return []                    # reescritura, no corrección
    if len(mayus) > 2:
        mayus = []                   # pasaste una frase a mayúsculas: estilo
    todos = pares + mayus
    return todos if len(todos) <= MAX_PARES else []


@dataclass
class _Pendiente:
    texto: str
    app: str
    t: float
    intentos: int = 0
    preparado: bool = False


@dataclass
class _Registro:
    elemento: object
    app: str
    antes: Texto
    region: tuple[int, int]
    t0: float
    proxima: float
    visto: Texto = field(default=None)    # lo último leído
    estable: Texto = field(default=None)  # lo último leído dos veces igual
    fallos: int = 0


class Vigilante:
    """Vigila los últimos dictados pegados y aprende de lo que corriges.

    `pegado()` solo encola: lo llama el hilo que acaba de pegar, que no puede
    esperar a nadie. Todo lo demás pasa en el hilo «dilo-ediciones».
    """

    def __init__(self, lector, store, activo: bool = True, al_aprender=None,
                 reloj=time.monotonic, hilo: bool = True) -> None:
        self._lector = lector
        self._store = store
        self._activo = bool(activo)
        self._al_aprender = al_aprender
        self._reloj = reloj
        self._con_hilo = hilo
        self._cola: queue.Queue = queue.Queue()
        self._pendientes: list[_Pendiente] = []
        self._registros: list[_Registro] = []
        self._avisadas: set[tuple[str, str]] = set()
        self._hilo: threading.Thread | None = None
        self._arranque = threading.Lock()

    # --- desde otros hilos ------------------------------------------------------

    @property
    def activo(self) -> bool:
        return self._activo and self._lector is not None and self._store is not None

    def pegado(self, texto: str, app: str) -> None:
        if not self.activo or not _PALABRA.search(texto or ""):
            return
        self._cola.put(("pegado", texto, app or "", self._reloj()))
        self._arrancar()

    def anticipar(self) -> None:
        """Empezó un dictado: que la app del frente vaya preparando su texto."""
        if self.activo:
            self._cola.put(("anticipar",))
            self._arrancar()

    def olvidar_ultimo(self) -> None:
        """Lo último pegado se va a reescribir (modo comando): no se vigila."""
        self._cola.put(("olvidar",))

    def activar(self, si: bool) -> None:
        self._activo = bool(si)
        if not si:
            self._cola.put(("apagar",))

    def parar(self) -> None:
        """Al cerrar Dilo: aprende de lo que ya se vio y deja las apps como
        estaban."""
        if self._hilo is not None:
            self._cola.put(None)
            self._hilo.join(timeout=3.0)
        try:
            self.procesar_cola()
            for r in list(self._registros):
                self._cerrar(r)
        except Exception as exc:
            log.write(f"ediciones: {type(exc).__name__}: {exc}")
        self._pendientes.clear()
        if self._lector is not None:
            self._lector.restaurar()

    def _arrancar(self) -> None:
        if not self._con_hilo:
            return
        with self._arranque:
            if self._hilo is None:
                self._hilo = threading.Thread(target=self._bucle,
                                              name="dilo-ediciones", daemon=True)
                self._hilo.start()

    # --- hilo del vigilante -------------------------------------------------------

    def _bucle(self) -> None:
        while True:
            try:
                msg = self._cola.get(timeout=self._espera())
            except queue.Empty:
                msg = ()
            if msg is None:
                return
            try:
                if msg:
                    self._mensaje(msg)
                self.procesar_cola()
                self.revisar()
            except Exception as exc:
                log.write(f"ediciones: {type(exc).__name__}: {exc}")

    def _espera(self) -> float | None:
        citas = [p.t + INTENTOS_S[p.intentos] for p in self._pendientes]
        citas += [r.proxima for r in self._registros]
        if not citas:
            return None
        return max(0.01, min(citas) - self._reloj())

    def procesar_cola(self) -> None:
        while True:
            try:
                msg = self._cola.get_nowait()
            except queue.Empty:
                return
            if msg:
                self._mensaje(msg)

    def _mensaje(self, msg) -> None:
        if msg[0] == "pegado":
            _, texto, app, t = msg
            if self.activo:
                self._pendientes.append(_Pendiente(texto, app, t))
        elif msg[0] == "anticipar":
            preparar = getattr(self._lector, "preparar_frente", None)
            if preparar is not None:
                preparar()
        elif msg[0] == "olvidar":
            if self._pendientes:
                self._pendientes.pop()
            elif self._registros:
                self._registros.pop()
        elif msg[0] == "apagar":
            self._pendientes.clear()
            self._registros.clear()
            self._lector.restaurar()

    def revisar(self, ahora: float | None = None) -> None:
        ahora = self._reloj() if ahora is None else ahora
        for p in list(self._pendientes):
            if ahora >= p.t + INTENTOS_S[p.intentos]:
                self._capturar(p, ahora)
        for r in list(self._registros):
            if ahora >= r.proxima:
                self._mirar(r, ahora)

    def _capturar(self, p: _Pendiente, ahora: float) -> None:
        cap = self._lector.capturar(MAX_CARACTERES)
        p.intentos += 1
        if cap.texto is not None:
            campo = analizar(cap.texto)
            region = ubicar(p.texto, campo, cap.cursor)
            if region is not None:
                self._pendientes.remove(p)
                self._registros.append(_Registro(
                    cap.elemento, p.app, campo, region, ahora,
                    ahora + RAPIDO_S, visto=campo, estable=campo))
                while len(self._registros) > MAX_REGISTROS:
                    self._cerrar(self._registros[0])
                if (p.app, "ok") not in self._avisadas:
                    # Una vez por app: la prueba de que ahí sí se lee el campo.
                    self._avisadas.add((p.app, "ok"))
                    log.write(f"ediciones: en {p.app or '?'} sí veo el campo; "
                              "vigilo lo que corrijas")
                return
            motivo = "no encontré lo pegado en el campo"
        else:
            motivo = cap.motivo
            if motivo == "ilegible" and not p.preparado:
                p.preparado = True
                self._lector.preparar(cap.pid)
        definitivo = motivo in ("contraseña", "terminal", "largo")
        if definitivo or p.intentos >= len(INTENTOS_S):
            self._pendientes.remove(p)
            if (p.app, motivo) not in self._avisadas:
                self._avisadas.add((p.app, motivo))
                log.write(f"ediciones: en {p.app or '?'} no puedo ver el campo "
                          f"({motivo}); ahí no aprendo de tus correcciones")

    def _mirar(self, r: _Registro, ahora: float) -> None:
        texto = self._lector.leer(r.elemento)
        if texto is None:
            r.fallos += 1
            if r.fallos >= MAX_FALLOS:
                self._cerrar(r)
            else:
                r.proxima = ahora + RAPIDO_S
            return
        r.fallos = 0
        if texto == r.visto.texto:
            r.estable = r.visto
        else:
            nuevo = analizar(texto)
            ops = alinear(r.antes, nuevo)
            if ops is None or not sigue_ahi(ops, r.region):
                self._cerrar(r)
                return
            r.visto = nuevo
        edad = ahora - r.t0
        if edad >= VIDA_S:
            self._cerrar(r)
            return
        r.proxima = ahora + (RAPIDO_S if edad < RAPIDO_DURANTE_S else LENTO_S)

    def _cerrar(self, r: _Registro) -> None:
        if r in self._registros:
            self._registros.remove(r)
        if r.estable.texto == r.antes.texto:
            return
        pares = pares_editados(r.antes, r.region, r.estable)
        if pares:
            self._aprender(pares, r.app)

    def _aprender(self, pares: list[tuple[str, str]], app: str) -> None:
        for oido, correcto in pares:
            log.write(f"ediciones: en {app or '?'} corregiste «{oido}» → «{correcto}»")
            self._store.anotar_correccion_manual(oido, correcto, app)
        promovidas = corrections.promover(self._store)
        for oido, correcto in promovidas:
            log.write(f"aprendido: «{oido}» → «{correcto}»")
        if self._al_aprender is not None:
            try:
                self._al_aprender(pares, promovidas)
            except Exception as exc:
                log.write(f"ediciones: aviso de lo aprendido: {exc}")
