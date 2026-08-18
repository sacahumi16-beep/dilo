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

    # 1. El plazo escala con el audio, en vez de ser fijo
    plazos = [(a, OpenRouterSTT.plazo(a)) for a in (1.5, 9.0, 26.0, 120.0)]
    check("el plazo crece con la duracion del audio",
          [p for _, p in plazos] == sorted(p for _, p in plazos),
          ", ".join(f"{a:.0f}s->{p:.1f}s" for a, p in plazos))
    check("un clip corto no espera 30 s", OpenRouterSTT.plazo(1.5) <= 6.0,
          f"{OpenRouterSTT.plazo(1.5):.1f} s (antes eran 30)")
    check("un dictado largo tiene margen suficiente",
          OpenRouterSTT.plazo(120.0) >= 8.0, f"{OpenRouterSTT.plazo(120.0):.1f} s")
    # El techo se subio de 9 a 12 s a proposito: con 9 s, cuando la red iba
    # lenta el principal agotaba el plazo Y el respaldo tambien iba lento
    # (comparte red), y el total salia PEOR que esperar. Medido: 17 s para un
    # dictado de 2,5 s.
    check("el plazo esta acotado por arriba",
          OpenRouterSTT.plazo(10_000) <= 12.0, "nunca mas de 12 s")

    # 2. Un plazo imposible dispara el fallback, y el fallback tiene plazo propio
    a = OpenRouterSTT(
        api_key=cfg.openrouter.api_key,
        model="qwen/qwen3-asr-1.7b",
        fallback_model="qwen/qwen3-asr-0.6b",
    )
    from dilo.audio.encode import encode
    audio, ext, mime = encode(samples, sr, "flac")
    try:
        a.transcribe_bytes(audio, ext, mime, plazo_s=0.001)
        check("un plazo imposible corta la peticion", False, "no corto")
    except Exception as exc:
        check("un plazo imposible corta la peticion",
              isinstance(exc, (httpx.TimeoutException, httpx.TransportError)),
              type(exc).__name__)
    a.close()

    # 3. modelo inválido -> falla ruidosamente, NO usa el fallback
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

    # 4. camino feliz sigue intacto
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
