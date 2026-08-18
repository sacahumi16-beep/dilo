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

    def transcribe(self, samples: np.ndarray, sample_rate: int) -> Transcript:
        audio, ext, mime = encode(samples, sample_rate, self.codec)
        return self.transcribe_bytes(audio, ext, mime)

    def transcribe_bytes(self, audio: bytes, ext: str, mime: str) -> Transcript:
        """Transcribe audio ya codificado.

        Separado de `transcribe` para poder pasar directo lo que graba un
        navegador (webm/opus) sin decodificarlo a PCM primero.
        """
        t0 = time.perf_counter()
        try:
            data, model = self._call(self.model, audio, ext, mime)
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            # En las pruebas reales `whisper-large-v3` dio ReadTimeout, así que
            # un proveedor lento no puede tumbar el dictado.
            #
            # Los 4xx NO se reintentan a propósito: una key mala o un modelo mal
            # escrito son errores de configuración, y taparlos con el fallback
            # significaría pagar 10× de más sin enterarse.
            if not self.fallback_model or _is_client_error(exc):
                raise
            data, model = self._call(self.fallback_model, audio, ext, mime)

        latency = time.perf_counter() - t0
        usage = data.get("usage") or {}
        return Transcript(
            text=(data.get("text") or "").strip(),
            model=model,
            cost_usd=usage.get("cost"),
            latency_s=latency,
            raw_usage=usage,
        )

    def _call(self, model: str, audio: bytes, ext: str, mime: str) -> tuple[dict, str]:
        if self.upload_mode == "multipart":
            try:
                return self._post_multipart(audio, ext, mime, model), model
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (400, 404, 415, 422):
                    raise
                # Algunos modelos solo aceptan la ruta JSON. Pero un 400 también
                # lo devuelve un nombre de modelo inválido, y ahí el transporte
                # no tiene la culpa: solo nos quedamos en JSON si JSON sí sirvió.
                try:
                    data = self._post_json(audio, ext, model)
                except httpx.HTTPStatusError:
                    raise exc from None
                self.upload_mode = "json"
                return data, model
        return self._post_json(audio, ext, model), model

    def _post_multipart(self, audio: bytes, ext: str, mime: str, model: str = "") -> dict:
        fields = {"model": model or self.model}
        if self.language:
            fields["language"] = self.language
        resp = self._client.post(
            "/audio/transcriptions",
            data=fields,
            files={"file": (f"audio.{ext}", audio, mime)},
        )
        resp.raise_for_status()
        return resp.json()

    def _post_json(self, audio: bytes, ext: str, model: str = "") -> dict:
        payload: dict = {
            "model": model or self.model,
            "input_audio": {
                "data": base64.b64encode(audio).decode("ascii"),
                "format": ext,
            },
        }
        if self.language:
            payload["language"] = self.language
        resp = self._client.post("/audio/transcriptions", json=payload)
        resp.raise_for_status()
        return resp.json()
