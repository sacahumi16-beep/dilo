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

        reason = self._suspicious(raw, out)
        if reason:
            return Formatted(raw, raw, False, model, latency, cost, reason)

        return Formatted(self._tidy(out), raw, out != raw, model, latency, cost)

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
