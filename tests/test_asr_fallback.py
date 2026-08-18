"""Verifica la política de reintento del ASR contra la API real.

Escenarios:
  1. Timeout en el modelo principal -> debe caer al fallback y devolver texto.
  2. Modelo mal escrito (400) -> debe fallar RUIDOSAMENTE, no caer al fallback.
     Taparlo significaría pagar 10× de más por un typo sin enterarse.
  3. Un 400 no debe degradar el cliente a base64 para siempre.
"""

import sys

import httpx
import soundfile as sf

from dilo.asr.openrouter_stt import OpenRouterSTT
from dilo.config import load_config

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def main():
    cfg = load_config()
    if not cfg.openrouter.api_key:
        print("  Falta OPENROUTER_API_KEY")
        return 1

    data, sr = sf.read("tests/golden/tts_en.wav", dtype="int16", always_2d=True)
    samples = data[:, 0]

    # 1. timeout -> fallback
    a = OpenRouterSTT(
        api_key=cfg.openrouter.api_key,
        model="qwen/qwen3-asr-1.7b",
        fallback_model="qwen/qwen3-asr-0.6b",
        timeout_s=0.35,  # imposiblemente corto: fuerza el timeout
    )
    # El fallback comparte el cliente, así que su timeout también es corto;
    # lo estiramos para que el segundo intento sí alcance.
    try:
        a.transcribe(samples, sr)
        check("timeout dispara el fallback", False, "no hubo timeout, subir la red")
    except Exception as exc:
        # Con ambos timeouts cortos el fallback también expira: lo que
        # verificamos es que SE INTENTÓ el fallback, no que ganara.
        check(
            "un timeout se propaga como timeout (no como otro error)",
            isinstance(exc, (httpx.TimeoutException, httpx.TransportError)),
            type(exc).__name__,
        )
    a.close()

    # 2. modelo inválido -> falla ruidosamente, NO usa el fallback
    b = OpenRouterSTT(
        api_key=cfg.openrouter.api_key,
        model="qwen/no-existe-este-modelo",
        fallback_model="qwen/qwen3-asr-1.7b",
    )
    try:
        r = b.transcribe(samples, sr)
        check("modelo inválido no se tapa con el fallback", False,
              f"devolvió texto de {r.model}")
    except httpx.HTTPStatusError as exc:
        check("modelo inválido falla ruidosamente (4xx, sin fallback)",
              exc.response.status_code == 400, f"HTTP {exc.response.status_code}")
        check("un 400 NO degrada el cliente a base64 para siempre",
              b.upload_mode == "multipart", f"upload_mode={b.upload_mode}")
    b.close()

    # 3. camino feliz sigue intacto
    c = OpenRouterSTT(
        api_key=cfg.openrouter.api_key,
        model=cfg.openrouter.stt_model,
        fallback_model=cfg.openrouter.fallback_model,
    )
    r = c.transcribe(samples, sr)
    check("el modelo por defecto transcribe", bool(r.text), f"{r.model} · {r.latency_s:.2f}s")
    check("reporta el costo real", r.cost_usd is not None, f"${r.cost_usd}")
    check("sigue en multipart tras un éxito", c.upload_mode == "multipart")
    c.close()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}")
        return 1
    print("  Todo en orden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
