"""El respaldo no espera a que el principal se rinda.

De dónde sale esto: sobre 270 dictados reales, cuando contestaba el modelo
principal el ASR tardaba 1.986 ms de media, y cuando había que caer al
respaldo, 8.829 ms. El desglose lo explicaba entero — el tiempo era siempre
«plazo completo del principal + la segunda llamada»:

    audio 43,6 s · plazo 12,0 s · ASR real 15,8 s
    audio 28,6 s · plazo  9,7 s · ASR real 12,7 s

O sea que la espera se iba entera en un modelo que ya no iba a contestar.

Sin red: los modelos se sustituyen por funciones que tardan lo que se les diga.
Lo que se prueba es la coreografía, no OpenRouter.
"""

import sys
import threading
import time

sys.path.insert(0, "src")

import httpx

from dilo.asr.openrouter_stt import OpenRouterSTT

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def _respuesta(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "http://x"))


def falso(tiempos: dict, llamadas: list):
    """Sustituye a _call. `tiempos` mapea modelo -> segundos o excepción, o
    una lista de esos si el modelo se llama varias veces (el reintento)."""
    cerrojo = threading.Lock()

    def _call(self, modelo, audio, ext, mime, plazo_s=None):
        with cerrojo:
            llamadas.append(modelo)
            que = tiempos[modelo]
            if isinstance(que, list):
                que = que.pop(0)
        if isinstance(que, tuple):
            espera, exc = que
            time.sleep(espera)
            raise exc
        time.sleep(que)
        return {"text": f"soy {modelo}"}, modelo
    return _call


def asr(hedge_s=4.0, fallback="respaldo", reintento_s=0.0, reintento_hasta_s=8.0):
    a = OpenRouterSTT.__new__(OpenRouterSTT)
    a.model, a.fallback_model, a.hedge_s = "principal", fallback, hedge_s
    a.reintento_s, a.reintento_hasta_s = reintento_s, reintento_hasta_s
    a.proveedores = []
    return a


def correr(a, tiempos, audio_s=3.0):
    llamadas = []
    OpenRouterSTT._call = falso(tiempos, llamadas)
    t0 = time.perf_counter()
    try:
        r = a.transcribe_bytes(b"x", "flac", "audio/flac", plazo_s=10.0,
                               audio_s=audio_s)
        return r, time.perf_counter() - t0, llamadas, None
    except Exception as exc:
        return None, time.perf_counter() - t0, llamadas, exc


def conexiones_separadas():
    """El principal y el respaldo en vuelo a la vez NO comparten conexión.

    En producción, lanzar el respaldo por el mismo cliente HTTP/2 que tenía
    al principal esperando tumbó las dos peticiones en el mismo milisegundo
    (`ReadError [WinError 10035]`) en 20 de 64 respaldos. Aquí no hay red: se
    sustituye `net.post` y se mira qué cliente recibe cada petición.
    """
    from dilo import net

    usados, en_vuelo, choques = [], set(), []
    cerrojo = threading.Lock()

    def post_falso(cliente, url, *, plazo_s, data=None, **kw):
        with cerrojo:
            if id(cliente) in en_vuelo:
                choques.append(data["model"])
            en_vuelo.add(id(cliente))
            usados.append(id(cliente))
        time.sleep(2.0 if data["model"] == "principal" else 0.1)
        with cerrojo:
            en_vuelo.discard(id(cliente))
        return httpx.Response(200, json={"text": f"soy {data['model']}"},
                              request=httpx.Request("POST", "http://x"))

    original = net.post
    net.post = post_falso
    a = OpenRouterSTT(api_key="x", model="principal",
                      fallback_model="respaldo", hedge_s=0.2)
    try:
        r = a.transcribe_bytes(b"x", "flac", "audio/flac", plazo_s=5.0)
        check("respaldo adelantado: contesta el respaldo", r.model == "respaldo", r.model)
        check("principal y respaldo van por conexiones distintas",
              not choques and len(set(usados)) == 2, f"choques={choques}")
        time.sleep(2.0)   # que el perdedor termine y devuelva su cliente
        a.transcribe_bytes(b"x", "flac", "audio/flac", plazo_s=5.0)
        check("el dictado siguiente reutiliza una conexión caliente",
              usados[-1] in usados[:2],
              "reutilizada" if usados[-1] in usados[:2] else "estrenó otra")
    finally:
        net.post = original
        a.close()


def main():
    print()
    original = OpenRouterSTT._call
    try:
        # 1. El principal va rápido: el adelanto no debe llegar a dispararse.
        r, dur, llamadas, _ = correr(asr(hedge_s=0.5), {"principal": 0.05})
        check("principal rápido: una sola llamada", llamadas == ["principal"], str(llamadas))
        check("principal rápido: contesta él", r.model == "principal", r.model)
        check("principal rápido: no espera al umbral", dur < 0.4, f"{dur:.2f}s")

        # 2. El principal se duerme: el respaldo arranca al umbral y gana.
        r, dur, llamadas, _ = correr(
            asr(hedge_s=0.3), {"principal": 5.0, "respaldo": 0.2})
        check("principal lento: se lanzan los dos",
              sorted(llamadas) == ["principal", "respaldo"], str(llamadas))
        check("principal lento: contesta el respaldo", r.model == "respaldo", r.model)
        # Lo que importa: NO se esperan los 5 s del principal ni el plazo.
        check("principal lento: no aguanta al principal", dur < 1.2, f"{dur:.2f}s")

        # 3. Los dos en vuelo y el principal llega primero: gana el principal,
        #    que es el que escribe mejor español.
        r, dur, llamadas, _ = correr(
            asr(hedge_s=0.2), {"principal": 0.5, "respaldo": 3.0})
        check("si el principal llega primero, gana él", r.model == "principal", r.model)
        check("y no espera al respaldo", dur < 1.2, f"{dur:.2f}s")

        # 4. Un 4xx es error de configuración: NO se tapa con el respaldo.
        #    Taparlo significaría pagar el modelo caro para siempre sin verlo.
        r, dur, llamadas, exc = correr(
            asr(hedge_s=4.0),
            {"principal": (0.05, httpx.HTTPStatusError(
                "400", request=httpx.Request("POST", "http://x"),
                response=_respuesta(400)))})
        check("un 4xx del principal se propaga",
              isinstance(exc, httpx.HTTPStatusError), type(exc).__name__)
        check("y no llama al respaldo", llamadas == ["principal"], str(llamadas))

        # 5. Un 5xx sí es transitorio: se cae al respaldo.
        r, dur, llamadas, exc = correr(
            asr(hedge_s=4.0),
            {"principal": (0.05, httpx.HTTPStatusError(
                "503", request=httpx.Request("POST", "http://x"),
                response=_respuesta(503))),
             "respaldo": 0.05})
        check("un 5xx cae al respaldo", r is not None and r.model == "respaldo",
              str(exc) if exc else r.model)

        # 6. Si fallan los dos, se propaga el error en vez de devolver vacío.
        r, dur, llamadas, exc = correr(
            asr(hedge_s=0.2),
            {"principal": (1.0, httpx.ReadTimeout("lento")),
             "respaldo": (0.1, httpx.ReadTimeout("tambien"))})
        check("si fallan los dos, se propaga el error", exc is not None,
              type(exc).__name__ if exc else "devolvió algo")
        # Antes había una tercera llamada al respaldo después de que fallaran
        # los dos, y era la que se comía el 402 de saldo en vuelo.
        check("si fallan los dos, no hay tercera llamada",
              sorted(llamadas) == ["principal", "respaldo"], str(llamadas))

        # 7. Sin respaldo configurado, el comportamiento de siempre.
        r, dur, llamadas, _ = correr(asr(hedge_s=4.0, fallback=""), {"principal": 0.05})
        check("sin respaldo: una sola llamada", llamadas == ["principal"], str(llamadas))

        # 8. hedge_s = 0 desactiva el adelanto: se espera al principal.
        r, dur, llamadas, _ = correr(
            asr(hedge_s=0), {"principal": 0.4, "respaldo": 0.05})
        check("hedge_s=0 desactiva el adelanto", llamadas == ["principal"], str(llamadas))

        # 10. Reintento rápido: un dictado corto colgado se pide otra vez al
        #     MISMO modelo y gana la copia, sin esperar al respaldo.
        r, dur, llamadas, _ = correr(
            asr(hedge_s=1.0, reintento_s=0.2),
            {"principal": [3.0, 0.1], "respaldo": 0.05})
        check("corto colgado: se reintenta el mismo modelo y gana él",
              r is not None and r.model == "principal"
              and llamadas == ["principal", "principal"], str(llamadas))
        check("corto colgado: no espera al colgado ni al respaldo",
              dur < 0.6, f"{dur:.2f}s")

        # 11. Corto y rápido: el reintento ni se lanza (no cuesta nada).
        r, dur, llamadas, _ = correr(
            asr(hedge_s=1.0, reintento_s=0.2), {"principal": 0.05})
        check("corto rápido: una sola llamada", llamadas == ["principal"], str(llamadas))

        # 12. Largo: no hay reintento, solo el respaldo de siempre. Un audio
        #     largo tarda más de 1,8 s sin estar colgado.
        r, dur, llamadas, _ = correr(
            asr(hedge_s=0.5, reintento_s=0.2), {"principal": 0.35}, audio_s=20.0)
        check("largo: sin reintento aunque pase el umbral",
              llamadas == ["principal"], str(llamadas))

        # 13. Si se cuelgan el principal y su copia, el respaldo sigue ahí.
        r, dur, llamadas, _ = correr(
            asr(hedge_s=0.5, reintento_s=0.2),
            {"principal": [3.0, 3.0], "respaldo": 0.1})
        check("corto con las dos copias colgadas: entra el respaldo",
              r is not None and r.model == "respaldo"
              and sorted(llamadas) == ["principal", "principal", "respaldo"],
              str(llamadas))
        check("y llega a tiempo", dur < 1.0, f"{dur:.2f}s")

        # 14. Un 5xx temprano en un corto: primero el mismo modelo otra vez
        #     (mejor español), no el respaldo.
        r, dur, llamadas, _ = correr(
            asr(hedge_s=4.0, reintento_s=1.8),
            {"principal": [(0.05, httpx.HTTPStatusError(
                "503", request=httpx.Request("POST", "http://x"),
                response=_respuesta(503))), 0.05], "respaldo": 0.05})
        check("5xx en un corto: se reintenta el principal antes que el respaldo",
              r is not None and r.model == "principal", str(llamadas))

        # 15. La preferencia de proveedor va solo al principal.
        a = asr(); a.proveedores = ["PrimeIntellect"]
        check("proveedor preferido para el principal",
              a._proveedor("principal") == {"order": ["PrimeIntellect"],
                                            "allow_fallbacks": True})
        check("el respaldo no lleva proveedor (es de otra casa)",
              a._proveedor("respaldo") is None)

        # 9. No se quedan hilos sueltos que hagan que el programa no cierre.
        vivos = [t for t in threading.enumerate() if t.daemon is False
                 and t is not threading.main_thread()]
        check("no deja hilos no-demonio colgados", not vivos, str(vivos))
    finally:
        OpenRouterSTT._call = original

    conexiones_separadas()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
