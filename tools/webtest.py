"""Banco de pruebas local para comparar modelos STT.

Levanta un servidor en localhost con una página donde grabas desde el
navegador y mandas el mismo audio a varios modelos a la vez, para ver texto,
latencia y costo real lado a lado.

La API key vive solo en este proceso: el navegador nunca la ve.

Uso:
    .venv\\Scripts\\python.exe tools\\webtest.py [--port 8765]

Ojo: esto NO es la app. Dilo es una app de escritorio con hotkey global; un
navegador no puede capturar Ctrl+Win ni inyectar texto en otras aplicaciones.
Esto sirve para elegir el modelo antes de construir la etapa de pulido.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dilo.asr.openrouter_stt import OpenRouterSTT
from dilo.config import load_config

CANDIDATES = [
    ("qwen/qwen3-asr-1.7b", "Qwen3 ASR 1.7B — multilingüe, fuerte en code-switching"),
    ("qwen/qwen3-asr-0.6b", "Qwen3 ASR 0.6B — el más barato"),
    ("openai/whisper-large-v3-turbo", "Whisper large-v3 turbo — rápido y barato"),
    ("openai/whisper-large-v3", "Whisper large-v3 — sólido en español"),
    ("mistralai/voxtral-mini-transcribe", "Voxtral Mini Transcribe"),
    ("openai/gpt-transcribe", "GPT Transcribe — premium de OpenAI"),
    ("deepgram/nova-3", "Deepgram Nova-3"),
    ("nvidia/parakeet-tdt-0.6b-v3", "NVIDIA Parakeet TDT v3"),
]

DEFAULT_SELECTED = {
    "qwen/qwen3-asr-1.7b",
    "openai/whisper-large-v3-turbo",
    "openai/gpt-transcribe",
}

HTML = (Path(__file__).parent / "webtest.html").read_text(encoding="utf-8")

_cfg = load_config()
_pool = ThreadPoolExecutor(max_workers=8)
_clients: dict[str, OpenRouterSTT] = {}
_clients_lock = threading.Lock()


def get_client(model: str) -> OpenRouterSTT:
    """Un cliente por modelo, reutilizado: mantiene viva la conexión HTTP/2."""
    with _clients_lock:
        if model not in _clients:
            _clients[model] = OpenRouterSTT(
                api_key=_cfg.openrouter.api_key,
                model=model,
                language=_cfg.openrouter.language,
                timeout_s=_cfg.openrouter.timeout_s,
                upload_mode=_cfg.openrouter.upload_mode,
            )
        return _clients[model]


def run_model(model: str, audio: bytes, ext: str, mime: str) -> dict:
    try:
        r = get_client(model).transcribe_bytes(audio, ext, mime)
        seconds = None
        for key in ("seconds", "audio_seconds", "duration"):
            if isinstance(r.raw_usage, dict) and key in r.raw_usage:
                seconds = r.raw_usage[key]
                break
        return {
            "model": model,
            "ok": True,
            "text": r.text,
            "latency_s": round(r.latency_s, 3),
            "cost_usd": r.cost_usd,
            "usage": r.raw_usage,
            "audio_seconds": seconds,
        }
    except Exception as exc:
        return {"model": model, "ok": False, "error": _short(exc)}


def _short(exc: Exception) -> str:
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code} — {exc.response.text[:400]}"
    return f"{type(exc).__name__}: {exc}"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # `log_error` también llega aquí, y pasa un HTTPStatus como primer arg,
        # así que hay que formatear en vez de asumir que args[0] es texto.
        try:
            line = fmt % args
        except Exception:
            line = " ".join(str(a) for a in args)
        if "api/transcribe" in line or " 500 " in line:
            sys.stderr.write(f"  → {line}\n")

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload).encode("utf-8"), "application/json")

    def do_HEAD(self) -> None:
        # Los sondeos de "¿ya arrancó el servidor?" usan HEAD; sin esto el
        # servidor responde 501 y llena la consola de trazas.
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            self._send(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/api/models":
            self._json(
                200,
                {
                    "models": [
                        {"id": m, "label": d, "default": m in DEFAULT_SELECTED}
                        for m, d in CANDIDATES
                    ],
                    "has_key": bool(_cfg.openrouter.api_key),
                    "language": _cfg.openrouter.language or "auto",
                },
            )
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        if self.path != "/api/transcribe":
            self._send(404, b"not found", "text/plain")
            return

        if not _cfg.openrouter.api_key:
            self._json(
                400,
                {
                    "error": "Falta OPENROUTER_API_KEY. Copia .env.example a .env, "
                    "pega tu key y reinicia este servidor."
                },
            )
            return

        length = int(self.headers.get("Content-Length", 0))
        if length <= 0 or length > 30 * 1024 * 1024:
            self._json(400, {"error": "Cuerpo vacío o mayor a 30 MB"})
            return

        models = [
            m for m in (self.headers.get("X-Models", "").split(",")) if m.strip()
        ]
        ext = self.headers.get("X-Audio-Ext", "webm").strip()
        mime = self.headers.get("Content-Type", "audio/webm").split(";")[0].strip()
        if not models:
            self._json(400, {"error": "No seleccionaste ningún modelo"})
            return

        audio = self.rfile.read(length)

        # En paralelo: el mismo audio a todos los modelos a la vez.
        futures = [_pool.submit(run_model, m, audio, ext, mime) for m in models]
        results = [f.result() for f in futures]
        self._json(200, {"results": results, "bytes": len(audio)})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://localhost:{args.port}"
    print(f"\n  Banco de pruebas en {url}")
    if not _cfg.openrouter.api_key:
        print("  AVISO: no hay OPENROUTER_API_KEY en .env — puedes grabar, "
              "pero transcribir va a fallar.")
    print("  Ctrl+C para parar.\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Cerrando...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
