"""Ruta 1: endpoint dedicado /api/v1/audio/transcriptions de OpenRouter.

Sin markup sobre la tarifa del proveedor, y `usage.cost` trae el costo real de
cada request (que es como resolvemos la ambigüedad de unidades del catálogo).

Limitación conocida: este endpoint NO acepta un parámetro de prompt/hotwords,
así que el sesgo por diccionario tiene que ocurrir en la etapa de pulido (o por
la ruta /chat/completions, ver openrouter_chat.py).
"""

from __future__ import annotations

import base64
import time

import httpx

from .. import net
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
    ) -> None:
        if not api_key:
            raise ValueError(
                "Falta OPENROUTER_API_KEY. Ponla en el archivo .env de la raíz."
            )
        self.model = model
        self.fallback_model = fallback_model
        self.language = language
        self.upload_mode = upload_mode
        self.codec = codec
        # Cliente persistente con HTTP/2: evita pagar el handshake TLS (~200 ms)
        # en cada dictado.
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
        """Abre la conexión TLS por adelantado para que el primer dictado no la pague."""
        try:
            self._client.get("/models", params={"limit": 1})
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

    def transcribe(self, samples: np.ndarray, sample_rate: int) -> Transcript:
        t0 = time.perf_counter()
        audio, ext, mime = encode(samples, sample_rate, self.codec)
        encode_ms = (time.perf_counter() - t0) * 1000
        segundos = len(samples) / sample_rate if sample_rate else 0.0
        r = self.transcribe_bytes(audio, ext, mime, plazo_s=self.plazo(segundos))
        r.encode_ms = encode_ms
        return r

    def transcribe_bytes(self, audio: bytes, ext: str, mime: str,
                         plazo_s: float | None = None) -> Transcript:
        """Transcribe audio ya codificado.

        Separado de `transcribe` para poder pasar directo lo que graba un
        navegador (webm/opus) sin decodificarlo a PCM primero.
        """
        t0 = time.perf_counter()
        try:
            data, model = self._call(self.model, audio, ext, mime, plazo_s)
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            # En las pruebas reales `whisper-large-v3` dio ReadTimeout, así que
            # un proveedor lento no puede tumbar el dictado.
            #
            # Los 4xx NO se reintentan a propósito: una key mala o un modelo mal
            # escrito son errores de configuración, y taparlos con el fallback
            # significaría pagar 10× de más sin enterarse.
            if not self.fallback_model or _is_client_error(exc):
                raise
            # Al respaldo se le da el plazo completo otra vez: si el
            # primero murio por un socket rancio, este empieza limpio.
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

    def _post_multipart(self, audio: bytes, ext: str, mime: str, model: str = "",
                        plazo_s: float | None = None) -> dict:
        fields = {"model": model or self.model}
        if self.language:
            fields["language"] = self.language
        resp = net.post(
            self._client, "/audio/transcriptions",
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
        resp = net.post(self._client, "/audio/transcriptions", json=payload,
                        plazo_s=plazo_s if plazo_s is not None else self.timeout_s)
        resp.raise_for_status()
        return resp.json()
