"""Ruta 1: endpoint dedicado /api/v1/audio/transcriptions de OpenRouter.

Sin markup sobre la tarifa del proveedor, y `usage.cost` trae el costo real de
cada request (que es como resolvemos la ambigüedad de unidades del catálogo).

Limitación conocida: este endpoint NO acepta un parámetro de prompt/hotwords,
así que el sesgo por diccionario tiene que ocurrir en la etapa de pulido (o por
la ruta /chat/completions, ver openrouter_chat.py).
"""

from __future__ import annotations

import base64
import contextlib
import json
import time

import queue
import threading

import httpx

from .. import log, net
import numpy as np

from ..audio.encode import encode
from .base import Transcript

BASE_URL = "https://openrouter.ai/api/v1"


def _is_client_error(exc: Exception) -> bool:
    """Un 4xx es culpa nuestra (key mala, request mal armado): no reintentar."""
    return (
        isinstance(exc, httpx.HTTPStatusError)
        and 400 <= exc.response.status_code < 500
    )


class OpenRouterSTT:
    def __init__(
        self,
        api_key: str,
        model: str,
        language: str = "",
        timeout_s: float = 30.0,
        upload_mode: str = "multipart",
        codec: str = "flac",
        fallback_model: str = "",
        hedge_s: float = 4.0,
        proveedores: list[str] | tuple[str, ...] = (),
        reintento_s: float = 0.0,
        reintento_hasta_s: float = 8.0,
    ) -> None:
        if not api_key:
            raise ValueError(
                "Falta OPENROUTER_API_KEY. Ponla en el archivo .env de la raíz."
            )
        self.model = model
        self.fallback_model = fallback_model
        # A los cuantos segundos sin respuesta se lanza el respaldo en
        # paralelo. 0 lo desactiva y se vuelve al comportamiento de antes.
        self.hedge_s = hedge_s
        # Proveedores del principal en orden (config.stt_proveedores) y el
        # reintento rápido de los dictados cortos (config.reintento_s).
        self.proveedores = [p for p in proveedores if p]
        self.reintento_s = reintento_s
        self.reintento_hasta_s = reintento_hasta_s
        self.language = language
        self.upload_mode = upload_mode
        self.codec = codec
        self.timeout_s = timeout_s
        self._api_key = api_key
        # Clientes persistentes con HTTP/2 (evitan pagar el handshake TLS,
        # ~200 ms, en cada dictado), pero NUNCA uno compartido entre dos
        # peticiones a la vez. Ver `_prestar`.
        self._libres: list[httpx.Client] = []
        self._todos: list[httpx.Client] = []
        self._cerrojo = threading.Lock()

    def _nuevo_cliente(self) -> httpx.Client:
        return httpx.Client(
            base_url=BASE_URL,
            http2=True,
            timeout=httpx.Timeout(self.timeout_s, connect=10.0),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "HTTP-Referer": "https://github.com/local/dilo",
                "X-Title": "Dilo",
            },
        )

    @contextlib.contextmanager
    def _prestar(self):
        """Un cliente para una sola petición en vuelo.

        Antes había un único cliente HTTP/2 y el respaldo adelantado se
        lanzaba desde otro hilo por la MISMA conexión. En producción eso
        tumbaba las dos peticiones a la vez: 20 de 64 respaldos murieron con
        `ReadError [WinError 10035]` entre 90 y 170 ms después de lanzarse,
        siempre los dos en el mismo milisegundo. El respaldo que debía salvar
        el dictado era el que lo mataba.

        Cada petición se lleva un cliente propio. Al terminar lo devuelve y el
        siguiente dictado lo reutiliza ya caliente. El perdedor del respaldo,
        que no se cancela, sigue con el suyo sin estorbar al dictado siguiente.
        """
        with self._cerrojo:
            if self._libres:
                cliente = self._libres.pop()
            else:
                cliente = self._nuevo_cliente()
                self._todos.append(cliente)
        sano = False
        try:
            yield cliente
            sano = True
        finally:
            with self._cerrojo:
                if sano:
                    self._libres.append(cliente)
                else:
                    # Tras un error de red la conexión puede haber quedado
                    # rota: mejor estrenar una que heredar el cadáver.
                    self._todos.remove(cliente)
                    try:
                        cliente.close()
                    except Exception:                          # noqa: BLE001
                        pass

    def close(self) -> None:
        with self._cerrojo:
            todos, self._todos, self._libres = self._todos, [], []
        for cliente in todos:
            cliente.close()

    def warm(self) -> None:
        """Abre la conexión TLS por adelantado para que el primer dictado no la pague."""
        try:
            with self._prestar() as cliente:
                cliente.get("/models", params={"limit": 1})
        except Exception:
            pass

    # --- transcripción ------------------------------------------------------

    @staticmethod
    def plazo(audio_s: float) -> float:
        """Cuánto esperar antes de rendirse, según lo que dure el audio.

        Un plazo fijo es el error de fondo: 30 s son 25 veces lo que tarda un
        clip de segundo y medio, y solo 6 veces lo que tarda uno de 26 s.

        Pero el primer intento se pasó de agresivo y salió el tiro por la
        culata. Medido en producción con 3,5-9 s: cuando la red va lenta, el
        modelo principal agota el plazo Y EL RESPALDO TAMBIÉN VA LENTO, porque
        comparte la misma red. Un dictado de 2,5 s acabó tardando 17 s
        (plazo + respaldo lento) cuando esperar al principal habría costado
        menos. Cortar pronto solo ayuda si el respaldo es rápido, y no lo es
        cuando el problema es la red entera.

        Estos números dejan margen para una red mala sin llegar a la espera
        absurda de medio minuto.
        """
        return min(12.0, max(5.0, 4.0 + 0.2 * audio_s))

    def _con_respaldo_adelantado(self, audio: bytes, ext: str, mime: str,
                                 plazo_s: float | None,
                                 audio_s: float | None = None):
        """Llama al principal y, si tarda, lanza más intentos en paralelo.

        Hay dos escalones, y gana el primero que conteste bien:

        1. Reintento rápido (solo dictados de hasta `reintento_hasta_s`): a
           los `reintento_s` sin respuesta se pide el MISMO audio al MISMO
           modelo por otra conexión. Un clip corto tarda ~1 s; si a los 1,8 s
           no contestó, esa petición casi seguro se quedó colgada en un
           proveedor, y la nueva sale por otro camino. Como es el mismo
           modelo no hay ruleta de calidad.
        2. Respaldo (`hedge_s`): el otro modelo, que escribe peor español
           pero no comparte proveedor con el principal.

        Devuelve (datos, modelo). Si el principal falla con un 4xx se propaga
        tal cual: una clave mala o un modelo mal escrito son errores de
        configuración, y taparlos con el respaldo es pagar de más sin
        enterarse.

        No se cancela al perdedor: httpx no cancela una petición en vuelo, así
        que termina sola y su respuesta se tira. Son céntimos y ahorra segundos.

        Los hilos son DEMONIO y se crean a mano en vez de con un
        ThreadPoolExecutor. No es un capricho: los hilos de un executor no son
        demonio y `concurrent.futures` registra un atexit que los espera, así
        que una petición colgada impediría cerrar Dilo desde la bandeja hasta
        que el servidor contestara. La prueba lo cazó.
        """
        # (a los cuántos segundos, modelo, por qué) de cada intento extra.
        escalones: list[tuple[float, str, str]] = []
        if (self.reintento_s and audio_s is not None
                and audio_s <= self.reintento_hasta_s
                and (not self.hedge_s or self.reintento_s < self.hedge_s)):
            escalones.append((self.reintento_s, self.model, "reintento"))
        if self.fallback_model and self.hedge_s:
            escalones.append((self.hedge_s, self.fallback_model, "respaldo"))
        if not escalones:
            return self._call(self.model, audio, ext, mime, plazo_s)

        resultados: queue.Queue = queue.Queue()

        def lanzar(modelo: str) -> None:
            def correr() -> None:
                try:
                    resultados.put((modelo, self._call(modelo, audio, ext, mime,
                                                       plazo_s), None))
                except Exception as exc:                       # noqa: BLE001
                    resultados.put((modelo, None, exc))
            threading.Thread(target=correr, daemon=True,
                             name=f"dilo-asr-{modelo}").start()

        def siguiente(motivo_log: str) -> None:
            nonlocal pendientes
            _, modelo, tipo = escalones.pop(0)
            if tipo == "reintento":
                log.write(f"ASR: {self.model} {motivo_log}, se lo pido otra vez")
            else:
                log.write(f"ASR: {self.model} {motivo_log}, lanzo "
                          f"{self.fallback_model} en paralelo")
            lanzar(modelo)
            pendientes += 1

        t0 = time.perf_counter()
        lanzar(self.model)
        pendientes, primer_error = 1, None

        while pendientes:
            # Hasta el próximo escalón; sin escalones, al que sea (cada
            # llamada trae su propio plazo, así que no es infinito).
            espera = (max(0.0, t0 + escalones[0][0] - time.perf_counter())
                      if escalones else None)
            try:
                modelo, datos, exc = resultados.get(timeout=espera)
            except queue.Empty:
                siguiente(f"lleva {escalones[0][0]:.1f} s sin contestar")
                continue

            pendientes -= 1
            if exc is None:
                return datos
            if modelo == self.model and _is_client_error(exc):
                raise exc
            log.write(f"ASR: {modelo} falló ({type(exc).__name__}: "
                      f"{str(exc)[:80]})")
            primer_error = primer_error or exc
            # Se cayó antes del próximo escalón: no tiene sentido esperarlo.
            if escalones:
                siguiente("falló")

        raise primer_error or RuntimeError("ningún modelo contestó")

    def transcribe(self, samples: np.ndarray, sample_rate: int) -> Transcript:
        t0 = time.perf_counter()
        audio, ext, mime = encode(samples, sample_rate, self.codec)
        encode_ms = (time.perf_counter() - t0) * 1000
        segundos = len(samples) / sample_rate if sample_rate else 0.0
        r = self.transcribe_bytes(audio, ext, mime, plazo_s=self.plazo(segundos),
                                  audio_s=segundos)
        r.encode_ms = encode_ms
        return r

    def transcribe_bytes(self, audio: bytes, ext: str, mime: str,
                         plazo_s: float | None = None,
                         audio_s: float | None = None) -> Transcript:
        """Transcribe audio ya codificado.

        Separado de `transcribe` para poder pasar directo lo que graba un
        navegador (webm/opus) sin decodificarlo a PCM primero.

        El respaldo NO espera a que el principal se rinda. Medido sobre 270
        dictados reales: cuando contesta el principal el ASR tarda 1.986 ms de
        media, y cuando hay que caer al respaldo, 8.829 ms. El desglose lo
        explica entero — el tiempo del respaldo era siempre «plazo completo del
        principal + la segunda llamada»:

            audio 43,6 s · plazo 12,0 s · ASR real 15,8 s
            audio 28,6 s · plazo  9,7 s · ASR real 12,7 s

        O sea que la espera se iba en un modelo que ya no iba a contestar. Ahora
        el respaldo arranca a los `hedge_s` segundos y gana el que llegue
        primero. Cuando el principal va bien —el 85 % de las veces— no se lanza
        nada de más y no cuesta ni un céntimo.
        """
        t0 = time.perf_counter()
        try:
            data, model = self._con_respaldo_adelantado(audio, ext, mime, plazo_s,
                                                        audio_s)
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            # En las pruebas reales `whisper-large-v3` dio ReadTimeout, así que
            # un proveedor lento no puede tumbar el dictado.
            #
            # Los 4xx NO se reintentan a propósito: una key mala o un modelo mal
            # escrito son errores de configuración, y taparlos con el fallback
            # significaría pagar 10× de más sin enterarse.
            #
            # Con el respaldo adelantado activo, cuando llega aquí el respaldo
            # YA se intentó dentro de `_con_respaldo_adelantado`. Llamarlo otra
            # vez era una tercera petición, y en producción era justo la que
            # se comía el 402 de OpenRouter: las dos anteriores seguían
            # contando como «en vuelo» contra el saldo.
            if (not self.fallback_model or self.hedge_s
                    or _is_client_error(exc)):
                raise
            log.write(f"ASR: {self.model} falló tras "
                      f"{(time.perf_counter() - t0) * 1000:.0f} ms "
                      f"({type(exc).__name__}: {str(exc)[:90]}); voy al respaldo")
            data, model = self._call(self.fallback_model, audio, ext, mime, plazo_s)

        latency = time.perf_counter() - t0
        usage = data.get("usage") or {}
        return Transcript(
            text=(data.get("text") or "").strip(),
            model=model,
            cost_usd=usage.get("cost"),
            latency_s=latency,
            raw_usage=usage,
        )

    def _call(self, model: str, audio: bytes, ext: str, mime: str,
              plazo_s: float | None = None) -> tuple[dict, str]:
        if self.upload_mode == "multipart":
            try:
                return self._post_multipart(audio, ext, mime, model, plazo_s), model
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (400, 404, 415, 422):
                    raise
                # Algunos modelos solo aceptan la ruta JSON. Pero un 400 también
                # lo devuelve un nombre de modelo inválido, y ahí el transporte
                # no tiene la culpa: solo nos quedamos en JSON si JSON sí sirvió.
                try:
                    data = self._post_json(audio, ext, model, plazo_s)
                except httpx.HTTPStatusError:
                    raise exc from None
                self.upload_mode = "json"
                return data, model
        return self._post_json(audio, ext, model, plazo_s), model

    def _proveedor(self, model: str) -> dict | None:
        """Preferencia de proveedor, solo para el principal (el respaldo es de
        otra casa). allow_fallbacks: si el preferido está caído, OpenRouter
        pasa al siguiente en vez de fallar el dictado."""
        if model != self.model or not self.proveedores:
            return None
        return {"order": list(self.proveedores), "allow_fallbacks": True}

    def _post_multipart(self, audio: bytes, ext: str, mime: str, model: str = "",
                        plazo_s: float | None = None) -> dict:
        fields = {"model": model or self.model}
        if self.language:
            fields["language"] = self.language
        proveedor = self._proveedor(model or self.model)
        if proveedor:
            fields["provider"] = json.dumps(proveedor)
        with self._prestar() as cliente:
            resp = net.post(
                cliente, "/audio/transcriptions",
                data=fields,
                files={"file": (f"audio.{ext}", audio, mime)},
                plazo_s=plazo_s if plazo_s is not None else self.timeout_s,
            )
        resp.raise_for_status()
        return resp.json()

    def _post_json(self, audio: bytes, ext: str, model: str = "",
                   plazo_s: float | None = None) -> dict:
        payload: dict = {
            "model": model or self.model,
            "input_audio": {
                "data": base64.b64encode(audio).decode("ascii"),
                "format": ext,
            },
        }
        if self.language:
            payload["language"] = self.language
        proveedor = self._proveedor(model or self.model)
        if proveedor:
            payload["provider"] = proveedor
        with self._prestar() as cliente:
            resp = net.post(cliente, "/audio/transcriptions", json=payload,
                            plazo_s=plazo_s if plazo_s is not None else self.timeout_s)
        resp.raise_for_status()
        return resp.json()
