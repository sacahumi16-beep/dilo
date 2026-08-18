"""Compara modelos STT de OpenRouter con tu voz y tu micrófono.

Graba un clip (o toma uno existente), lo manda a varios modelos y reporta
texto, latencia y **costo real leído de `usage.cost`** — que es como resolvemos
la ambigüedad de unidades del catálogo de OpenRouter (unos modelos cobran por
segundo, otros por minuto, otros por token, y la API no declara cuál).

Uso:
    python tools/bench_stt.py --record 8
    python tools/bench_stt.py --file grabacion.wav
    python tools/bench_stt.py --record 8 --models qwen/qwen3-asr-1.7b,openai/gpt-transcribe
"""

from __future__ import annotations

import argparse
import sys
import time

import numpy as np
import soundfile as sf

from dilo.asr.openrouter_stt import OpenRouterSTT
from dilo.audio.capture import AudioCapture, resolve_device
from dilo.audio.encode import rms_dbfs
from dilo.config import load_config

DEFAULT_MODELS = [
    "qwen/qwen3-asr-1.7b",
    "openai/whisper-large-v3-turbo",
    "openai/whisper-large-v3",
    "mistralai/voxtral-mini-transcribe",
    "openai/gpt-transcribe",
    "deepgram/nova-3",
]


def record(cfg, seconds: float) -> np.ndarray:
    cap = AudioCapture(
        sample_rate=cfg.audio.sample_rate,
        ring_seconds=cfg.audio.ring_seconds,
        device=resolve_device(cfg.audio.device),
    )
    cap.start()
    time.sleep(0.4)
    print(f"\n  Habla ahora ({seconds:.0f}s). Prueba mezclando español e inglés.\n")
    t0 = cap.now()
    for i in range(int(seconds), 0, -1):
        print(f"    {i}...", end="\r", flush=True)
        time.sleep(1.0)
    print("    listo.      \n")
    samples = cap.read_since(t0, cfg.audio.preroll_ms)
    cap.stop()
    return samples


def load_file(path: str, target_sr: int) -> np.ndarray:
    data, sr = sf.read(path, dtype="int16", always_2d=True)
    mono = data[:, 0]
    if sr != target_sr:
        raise SystemExit(
            f"El archivo está a {sr} Hz y la config espera {target_sr} Hz. "
            "Reconviértelo o ajusta audio.sample_rate."
        )
    return mono


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", type=float, metavar="SEGUNDOS")
    ap.add_argument("--file", metavar="RUTA")
    ap.add_argument("--models", help="Lista separada por comas")
    ap.add_argument("--save", metavar="RUTA", help="Guarda el audio grabado")
    ap.add_argument("--repeat", type=int, default=1, help="Llamadas por modelo")
    args = ap.parse_args()

    cfg = load_config()
    if not cfg.openrouter.api_key:
        print("Falta OPENROUTER_API_KEY en .env", file=sys.stderr)
        return 1

    if args.file:
        samples = load_file(args.file, cfg.audio.sample_rate)
    elif args.record:
        samples = record(cfg, args.record)
    else:
        print("Usa --record SEGUNDOS o --file RUTA", file=sys.stderr)
        return 1

    seconds = len(samples) / cfg.audio.sample_rate
    level = rms_dbfs(samples)
    print(f"  Audio: {seconds:.2f}s · {level:.1f} dBFS")
    if level < -55:
        print("  Aviso: eso suena a silencio. Revisa el micrófono.")

    if args.save:
        sf.write(args.save, samples, cfg.audio.sample_rate)
        print(f"  Guardado en {args.save}")

    models = (
        [m.strip() for m in args.models.split(",") if m.strip()]
        if args.models
        else DEFAULT_MODELS
    )

    rows = []
    for model in models:
        try:
            asr = OpenRouterSTT(
                api_key=cfg.openrouter.api_key,
                model=model,
                language=cfg.openrouter.language,
                timeout_s=cfg.openrouter.timeout_s,
                upload_mode=cfg.openrouter.upload_mode,
                codec=cfg.audio.codec,
            )
            asr.warm()
            best_lat, cost, text, usage = None, None, "", {}
            for _ in range(args.repeat):
                r = asr.transcribe(samples, cfg.audio.sample_rate)
                best_lat = r.latency_s if best_lat is None else min(best_lat, r.latency_s)
                cost, text, usage = r.cost_usd, r.text, r.raw_usage
            asr.close()
            rows.append((model, best_lat, cost, text, usage, None))
            print(f"\n── {model}")
            print(f"   {best_lat:.2f}s · {_fmt_cost(cost)}")
            print(f"   {text}")
            if usage:
                print(f"   usage: {usage}")
        except Exception as exc:
            rows.append((model, None, None, "", {}, exc))
            print(f"\n── {model}\n   ERROR: {_short(exc)}")

    print("\n\n=== Resumen ===")
    print(f"{'modelo':<45} {'latencia':>9} {'costo':>12} {'$/hora est.':>13}")
    print("-" * 82)
    for model, lat, cost, _text, _usage, err in rows:
        if err is not None:
            print(f"{model:<45} {'—':>9} {'error':>12} {'—':>13}")
            continue
        per_hour = f"${cost / seconds * 3600:.3f}" if cost else "—"
        print(
            f"{model:<45} {lat:>8.2f}s {_fmt_cost(cost):>12} {per_hour:>13}"
        )
    print(
        "\n  El '$/hora' es de audio procesado. Multiplícalo por tus horas de "
        "dictado al mes para el costo mensual del ASR."
    )
    return 0


def _fmt_cost(cost) -> str:
    return f"${cost:.6f}" if cost is not None else "n/d"


def _short(exc: Exception) -> str:
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code} — {exc.response.text[:200]}"
    return f"{type(exc).__name__}: {exc}"


if __name__ == "__main__":
    sys.exit(main())
