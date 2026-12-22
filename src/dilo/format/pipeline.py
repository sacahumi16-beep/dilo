"""Etapa 2: pulido del transcript con un LLM.

Principio de diseño: **nunca perder las palabras del usuario**. Si el modelo
falla, tarda demasiado o devuelve algo sospechoso, se inyecta el transcript
crudo. Un texto sin pulir es un inconveniente; un texto perdido es un fallo
grave, porque la persona ya habló y no va a repetirlo.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

import httpx

from .. import net

from .prompts import SYSTEM, build_user_message

BASE_URL = "https://openrouter.ai/api/v1"

# Un modelo que se sale del papel suele empezar así. Si aparece, descartamos su
# salida y nos quedamos con el transcript crudo.
_LEAKS = re.compile(
    r"^\s*(aquí (está|tienes)|here('s| is)|claro[,:]|por supuesto|"
    r"el texto (corregido|limpio)|texto corregido|corrección|sure[,:]|"
    r"i (can|will|would)|lo siento|as an ai)\b",
    re.IGNORECASE,
)


@dataclass
class Formatted:
    text: str
    raw: str
    changed: bool
    model: str = ""
    latency_s: float = 0.0
    cost_usd: float | None = None
    fell_back: str = ""          # motivo por el que se usó el crudo


# --- guardarraíl de pérdida de contenido ---------------------------------
#
# El pulido tiene permiso para *reescribir*, no para *borrar*. La única
# salvaguarda que había comparaba longitudes, y por eso se le colaba el fallo
# más caro: que el modelo se lleve por delante una palabra suelta con
# contenido. Medido en vivo contra el modelo real, con este mismo prompt, el
# pulido pierde «bro» del principio en 23 de 24 intentos (10 veces borrándolo
# y 13 cambiándolo por «Bruno»). Una palabra no mueve la longitud lo bastante
# como para disparar el 45 % de `_suspicious`, así que hay que mirar palabras.
#
# La comparación es por CONJUNTO, no por cuenta: el pulido tiene que poder
# quitar repeticiones («quiero quiero decir») sin que eso parezca pérdida.

_ACENTOS = str.maketrans("áéíóúüñçàèìòùâêîôûäëïö", "aeiouuncaeiouaeiouaeio")
_PALABRA = re.compile(r"[a-z0-9]+")
# Los apostrofos se quitan ANTES de trocear. Sin esto, poner el apostrofo
# —que es de las correcciones mas frecuentes en ingles— parecia una perdida:
# "dont" -> "don't" se rechazaba 4 de 4 veces porque [a-z0-9]+ parte la
# palabra en dos.
_APOS = re.compile(r"['’ʼ]")
_DIGITO = re.compile(r"\d")

# Palabras que el pulido SÍ puede borrar sin que sea pérdida: las muletillas de
# la regla 2 del prompt, las palabras funcionales (artículos, preposiciones,
# formas de ser/estar/haber) que bailan al corregir gramática, y las que se
# dictan como signo («punto», «coma»).
#
# La lista es deliberadamente asimétrica: sobrar aquí solo hace que se escape
# algún borrado; faltar hace que se rechacen pulidos buenos, que es lo que de
# verdad le duele al usuario. «no» NO está a propósito: borrarlo invierte el
# sentido de la frase, y ése es el peor fallo posible.
_SIN_CONTENIDO = frozenset("""
el la los las un una unos unas lo al del
yo tu el ella ellos ellas nosotros nosotras ustedes usted vos
me te se nos os le les mi mis tu tus su sus nuestro nuestra
este esta esto estos estas ese esa eso esos esas aquel aquella aquello
a ante bajo con contra de desde en entre hacia hasta para por segun sin sobre
tras durante mediante
y e o u ni que pero sino aunque porque pues si como cuando donde mientras
entonces asi ademas tambien tampoco
es son era eran fue fueron fuera fuese sea sean seria serian ser siendo sido
esta estan estaba estaban estoy estas estar estado
ha han he hemos habia habian haya hubo hay haber habria
va van voy vamos ir yendo iba
muy mas ya solo tan todo toda todos todas algo alguna alguno algun cada
otro otra otros otras mismo misma bastante demasiado menos
poco poca pocos pocas poquito poquita mucho mucha muchos muchas tanto tanta
eh ehh ehhh em bueno digamos aja ajam mmm mm um uh ah oh sabes
punto coma comillas parentesis guion aparte
# Las que se dictan COMO SIGNO (regla 8 del prompt, las mismas que
# gate._SIGNOS). El pulido las convierte en puntuacion y desaparecen por
# diseno: sin esto, «cuanto cuesta signo de interrogacion» -> «¿Cuanto
# cuesta?» se rechazaba el 100 % de las veces.
nueva linea renglon parrafo signo signos interrogacion exclamacion
admiracion abre abrir cierra cerrar comilla corchete raya seguido
# Muletillas que faltaban, incluida «osea» junta, que si esta en el filtro.
osea tipo vale venga onda plan nada ver etcetera
# Marcadores de discurso de este usuario, medidos sobre sus dictados:
# «Mira, literalmente...», «Listo, bro», «ahorita estaba probando».
# El pulido los quita con razon y sin ellos aqui se rechazaban
# pulidos buenos.
mira listo ahorita oye dale anda fijate
the an and or but if of to in on for with at by from as
is are was were be been being do does did doing done
have has had having i you he she it we they him her them us
my your his its our their this that these those
so then than there here what which who whom whose when where why how
all any some more most much many very just really quite well
like know mean yeah yep okay ok right
""".split())

# Números dictados en palabra: el modelo los pasa a cifra («veinte» -> «20»).
# Solo se perdonan si en la salida hay algún dígito.
_NUMEROS = frozenset("""
cero uno una dos tres cuatro cinco seis siete ocho nueve diez once doce trece
catorce quince dieciseis diecisiete dieciocho diecinueve veinte treinta
cuarenta cincuenta sesenta setenta ochenta noventa cien ciento mil millon
one two three four five six seven eight nine ten eleven twelve twenty thirty
""".split())

# Marcas de autocorrección hablada. La regla 3 del prompt manda quedarse solo
# con la versión final, así que ahí borrar contenido es legítimo: se perdona lo
# dicho justo antes de la marca, que es lo que la persona se está retractando.
# Marcas de dos palabras, con cuántas palabras de antes se perdonan. «más
# bien» perdona poco: también significa «más que nada» («es más bien caro»),
# y ahí no se retracta nada. «sobre cómo, o más bien sobre qué» necesita dos.
_MARCAS = {("mejor", "dicho"): 8, ("quiero", "decir"): 8,
           ("queria", "decir"): 8, ("o", "mejor"): 8, ("no", "espera"): 8,
           ("mas", "bien"): 3}
# Marcas de una palabra, con cuántas palabras de antes se perdonan. «digo»
# perdona menos: también es el verbo («digo que sí»), y ahí no se retracta
# nada. «no configure, digo, no confunda» solo necesita dos.
_MARCA_SUELTA = {"perdon": 8, "perdona": 8, "digo": 4}
_VENTANA = 8   # palabras retractadas que se perdonan antes de la marca
# Lo que remata una corrección justo después de la marca, y el pulido quita.
_REMATES = frozenset(["mejor", "bueno"])

# Pronombres que se pegan al verbo. El pulido los une al conjugar («poder ver»
# -> «poder verse»); sin esto una palabra de tres letras parecería borrada.
_CLITICOS = frozenset(("se", "me", "te", "le", "lo", "la", "les", "los",
                       "las", "nos")) | frozenset(
    a + b for a in ("se", "me", "te", "nos") for b in ("lo", "la", "los", "las"))

# Formato de las líneas que arma learn.dictionary.para_prompt.
_DIC_FORMAS = re.compile(r"^(.*?) \(se oye como: (.*?)\)$")
_SNIPPET = re.compile(r'^"(.*?)" significa: (.*)$', re.DOTALL)


def _normalizar(texto: str) -> str:
    """Minúsculas y sin tildes: «Página» y «pagina» son la misma palabra."""
    return _APOS.sub("", texto).lower().translate(_ACENTOS)


def _terminos_y_alias(dictionary: list[str] | None):
    """Saca (términos, [(alias, término)]) de las líneas del prompt.

    Va acoplado al formato de learn.dictionary.para_prompt, y a propósito no se
    cambió la firma de format() para recibirlos aparte: el diccionario ya viaja
    hasta aquí. Si ese formato cambiara, el parseo falla hacia el lado seguro —
    sin alias reconocidos el guardarraíl protege de más, nunca de menos.
    """
    terminos: set[str] = set()
    alias: list[tuple[str, str]] = []
    for linea in (dictionary or []):
        entrada = linea.split(" — ")[0].strip()   # la nota no interesa aquí
        m = _DIC_FORMAS.match(entrada)
        termino = _normalizar(m.group(1) if m else entrada)
        # Solo las palabras CON contenido del término quedan protegidas. Un
        # término de varias palabras como «voy a» metía «a» en el conjunto de
        # intocables, y entonces la corrección de toda la vida «a el archivo»
        # -> «al archivo» se contaba como pérdida y tiraba el pulido entero.
        terminos.update(w for w in _PALABRA.findall(termino)
                        if w not in _SIN_CONTENIDO)
        if m:
            for forma in m.group(2).split(","):
                forma = _normalizar(forma).strip()
                if forma:
                    alias.append((forma, termino))
    return terminos, alias


def _pares_snippet(snippets: list[str] | None) -> list[tuple[str, str]]:
    pares = []
    for linea in (snippets or []):
        m = _SNIPPET.match(linea.strip())
        if m:
            pares.append((_normalizar(m.group(1)), _normalizar(m.group(2))))
    return pares


@dataclass
class Formatted:
    text: str
    raw: str
    changed: bool
    model: str = ""
    latency_s: float = 0.0
    cost_usd: float | None = None
    fell_back: str = ""          # motivo por el que se usó el crudo


class Formatter:
    def __init__(
        self,
        api_key: str,
        model: str = "openai/gpt-oss-120b",
        provider: str = "",
        timeout_s: float = 12.0,
        max_tokens: int = 1200,
        temperature: float = 0.1,
        reasoning_effort: str = "low",
    ) -> None:
        self.model = model
        self.provider = provider
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.timeout_s = timeout_s
        self._client = httpx.Client(
            base_url=BASE_URL,
            http2=True,
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            headers={
                "Authorization": f"Bearer {api_key}",
                "HTTP-Referer": "https://github.com/local/dilo",
                "X-Title": "Dilo",
            },
        )

    def close(self) -> None:
        self._client.close()

    def warm(self) -> None:
        try:
            self._client.get("/models", params={"limit": 1})
        except Exception:
            pass

    def format(
        self,
        transcript: str,
        process: str = "",
        title: str = "",
        dictionary: list[str] | None = None,
        snippets: list[str] | None = None,
        style_card: str = "",
        continua: bool = False,
    ) -> Formatted:
        raw = transcript.strip()
        if not raw:
            return Formatted(text="", raw="", changed=False, fell_back="vacío")

        payload: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM},
                # Por nombre y no por posición: build_user_message ya tiene seis
                # parámetros, y meter uno nuevo en medio rompería el pulido en
                # silencio (el transcript pasaría a interpretarse como `process`).
                {"role": "user", "content": build_user_message(
                    transcript=raw,
                    process=process,
                    title=title,
                    dictionary=dictionary,
                    snippets=snippets,
                    style_card=style_card,
                    continua=continua,
                )},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if self.reasoning_effort:
            # El pulido no es una tarea de razonamiento: es reescritura guiada.
            # Dejar que el modelo delibere solo anade latencia y coste.
            payload["reasoning"] = {"effort": self.reasoning_effort}
        if self.provider:
            payload["provider"] = {"order": [self.provider],
                                   "allow_fallbacks": True}

        t0 = time.perf_counter()
        try:
            # net.post y no _client.post: el plazo de httpx se reinicia con
            # cada trozo, y con relleno de por medio no acota nada. Medido:
            # "pulir: ok en 43823 ms" con un presupuesto de 2,5 s.
            resp = net.post(self._client, "/chat/completions", json=payload,
                            plazo_s=self.timeout_s)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            return Formatted(raw, raw, False, self.model,
                             time.perf_counter() - t0,
                             fell_back=f"{type(exc).__name__}: {exc}")

        latency = time.perf_counter() - t0
        try:
            out = (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError):
            return Formatted(raw, raw, False, self.model, latency,
                             fell_back="respuesta sin contenido")

        cost = (data.get("usage") or {}).get("cost")
        model = data.get("model", self.model)

        # Se quitan los envoltorios ANTES de juzgar: si no, un preambulo dentro
        # de un bloque de codigo se escapa de _LEAKS y las comillas de mas
        # cuentan como longitud.
        out = self._tidy(out)
        reason = (self._suspicious(raw, out)
                  or self._perdio_contenido(raw, out, dictionary, snippets))
        if reason:
            return Formatted(raw, raw, False, model, latency, cost, reason)

        return Formatted(out, raw, out != raw, model, latency, cost)

    # --- salvaguardas --------------------------------------------------------

    @staticmethod
    def _suspicious(raw: str, out: str) -> str:
        """¿La salida traicionó el papel de corrector?

        Los tres modos de fallo reales: quedarse vacío, ponerse a conversar, o
        contestar el dictado en vez de limpiarlo (que se detecta porque el
        largo se dispara o se desploma).
        """
        if not out:
            return "salida vacía"
        if _LEAKS.match(out):
            return "el modelo se salió del papel"
        n_raw, n_out = len(raw), len(out)
        if n_out > max(80, n_raw * 2.2):
            return f"salida demasiado larga ({n_out} vs {n_raw})"
        if n_raw > 40 and n_out < n_raw * 0.45:
            return f"salida demasiado corta ({n_out} vs {n_raw})"
        return ""

    @staticmethod
    def _perdio_contenido(raw: str, out: str,
                          dictionary: list[str] | None = None,
                          snippets: list[str] | None = None) -> str:
        """¿Se quedó por el camino alguna palabra con contenido del crudo?

        El invariante del proyecto es que la persona nunca pierda lo que dijo.
        Puntuación, tildes y muletillas son del pulido; los sustantivos, los
        nombres propios y los ítems de una lista son suyos. Ante la duda gana
        el crudo, porque un texto sin pulir se lee y un texto mutilado engaña.
        """
        crudo_n, salida_n = _normalizar(raw), _normalizar(out)
        pal_crudo = _PALABRA.findall(crudo_n)
        pal_salida = _PALABRA.findall(salida_n)
        if not pal_crudo:
            return ""

        # Un arranque cortado no es contenido: en «qui quiero que revises» ese
        # «qui» es el tartamudeo que la regla 4 manda quitar. Se reconoce por
        # ser prefijo estricto de la palabra siguiente.
        pal_crudo = [p for k, p in enumerate(pal_crudo)
                     if not (k + 1 < len(pal_crudo)
                             and pal_crudo[k + 1] != p
                             and pal_crudo[k + 1].startswith(p))]

        exactas = set(pal_salida)
        raices = {p[:5] for p in pal_salida if len(p) >= 5}
        largas = [p for p in pal_salida if len(p) >= 4]

        def esta(p: str) -> bool:
            """¿Sobrevivió la palabra, aunque el pulido la haya retocado?

            Cuatro formas de sobrevivir, de más a menos estricta: igual; con la
            misma raíz de cinco letras (conjugar o quitar el plural,
            «aprendiendo» -> «aprendiera»); pegada a otra («entrega me lo» ->
            «entrégamelo»); o con un enclítico encima («ver» -> «verse»).
            Fuera de eso, las palabras de tres letras exigen coincidencia
            exacta: ahí viven los nombres cortos y las muletillas propias.
            """
            if p in exactas:
                return True
            if len(p) >= 5 and p[:5] in raices:
                return True
            if len(p) >= 4 and any(p in o or o in p for o in largas):
                return True
            return any(o.startswith(p) and o[len(p):] in _CLITICOS
                       for o in largas)

        terminos, alias = _terminos_y_alias(dictionary)
        exentas: set[str] = set()

        # Corregir una palabra mal oída es el trabajo del diccionario, no una
        # pérdida: se perdona el alias solo si el término correcto llegó a la
        # salida («Brow» -> «bro»). Si no llegó ninguno de los dos, se la comió.
        for forma, termino in alias:
            if forma in crudo_n and all(esta(p)
                                        for p in _PALABRA.findall(termino)):
                exentas.update(_PALABRA.findall(forma))

        # Un snippet cambia una frase entera por otra. Si la expansión está en
        # la salida, el disparador desapareció por diseño.
        for disparador, expansion in _pares_snippet(snippets):
            pal_exp = _PALABRA.findall(expansion)
            if pal_exp and any(p in exactas for p in pal_exp):
                exentas.update(_PALABRA.findall(disparador))

        # Autocorrección hablada (regla 3): lo retractado se borra a propósito.
        for i, p in enumerate(pal_crudo):
            tam, ventana = 0, _VENTANA
            if p in _MARCA_SUELTA:
                tam, ventana = 1, _MARCA_SUELTA[p]
            elif i + 1 < len(pal_crudo) and (p, pal_crudo[i + 1]) in _MARCAS:
                tam, ventana = 2, _MARCAS[(p, pal_crudo[i + 1])]
            if tam:
                # La marca también desaparece, y con ella el «no» que suele
                # precederla («el martes, no, perdón, el miércoles»).
                exentas.update(pal_crudo[max(0, i - ventana):i + tam])
                # «…el lunes, perdón, el martes mejor»: el «mejor» que remata
                # la corrección también sobra.
                exentas.update(p2 for p2 in pal_crudo[i + tam:i + tam + 6]
                               if p2 in _REMATES)

        for p in pal_crudo:
            if p in exentas or esta(p):
                continue
            # Un término del diccionario es intocable aunque parezca muletilla:
            # «bro» está ahí justamente porque el usuario lo dice a diario, y
            # es la palabra que hoy se pierde más veces.
            if p in _SIN_CONTENIDO and p not in terminos:
                continue
            if p in _NUMEROS and _DIGITO.search(salida_n):
                continue
            return f"el pulido perdió «{p}»"
        return ""

    @staticmethod
    def _tidy(text: str) -> str:
        """Quita envoltorios que algunos modelos añaden por costumbre."""
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            if len(lines) >= 3 and lines[-1].strip().startswith("```"):
                text = "\n".join(lines[1:-1]).strip()
        for open_q, close_q in (('"', '"'), ("«", "»"), ("“", "”")):
            if len(text) > 2 and text.startswith(open_q) and text.endswith(close_q):
                text = text[1:-1].strip()
        if text.startswith("<transcripcion>"):
            text = text.removeprefix("<transcripcion>").removesuffix(
                "</transcripcion>").strip()
        return text
