"""Verifica que el micrófono se abra por WASAPI y bajo demanda.

Lo que se prueba y por qué:
  * WASAPI, no MME. MME entrega muestras pero no abre el endpoint real, así
    que el LED del micrófono no cambia ni sale el indicador de Windows.
  * Apertura bajo demanda: no debe haber ningún stream abierto hasta que se
    pida uno.
  * Reapertura rápida: tras soltar, el stream sigue vivo unos segundos para
    que los dictados seguidos no paguen la apertura otra vez.
  * Decimación con anti-aliasing: 48000 -> 16000 sin plegar frecuencias.
"""

import sys
import time

import numpy as np
import sounddevice as sd

from dilo.audio.capture import AudioCapture, decimate, describe_device, resolve_device
from dilo.config import load_config

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def main():
    cfg = load_config()
    print()

    dev = resolve_device(cfg.audio.device)
    info = sd.query_devices(dev, kind="input")
    api = sd.query_hostapis(info["hostapi"])["name"]
    print(f"  {describe_device(dev)}\n")
    check("elige WASAPI, no MME", api == "Windows WASAPI", api)

    cap = AudioCapture(
        sample_rate=cfg.audio.sample_rate,
        ring_seconds=cfg.audio.ring_seconds,
        device=dev,
        mode=cfg.audio.mode,
        idle_close_s=2.0,
    )
    check("captura a la frecuencia nativa del dispositivo",
          cap.native_rate == int(info["default_samplerate"]),
          f"{cap.native_rate} Hz, decimando /{cap.factor} -> {cap.effective_rate} Hz")

    cap.start()
    check("bajo demanda: nada abierto al arrancar", not cap.is_open)

    ms = cap.ensure_open()
    check("abre el micrófono", cap.is_open, f"{ms:.0f} ms")
    check("abre rápido (menos de 500 ms)", ms < 500, f"{ms:.0f} ms")
    print("      >>> El LED del Yeti debería estar VERDE ahora, y el icono de")
    print("          micrófono visible en la barra de tareas.")

    # Primer dictado: el stream acaba de abrir, así que NO hay audio anterior
    # que dar como pre-roll. Solo se puede devolver lo transcurrido.
    t0 = cap.now()
    time.sleep(2.0)
    samples = cap.read_since(t0, cfg.audio.preroll_ms)
    expected = 2.0 * cap.effective_rate
    drift = abs(len(samples) - expected) / expected
    check("primer dictado: devuelve lo grabado, sin inventar pre-roll",
          drift < 0.10, f"{len(samples)} muestras, desvío {drift*100:.1f}%")

    # Reapertura instantánea mientras el stream sigue vivo.
    cap.release()
    again = cap.ensure_open()
    check("reabrir mientras sigue vivo es instantáneo", again == 0.0 and cap.is_open)

    # Segundo dictado con el stream ya caliente: aquí el pre-roll SÍ existe, y
    # es lo que evita que se pierda la primera sílaba.
    time.sleep(0.8)
    t1 = cap.now()
    time.sleep(1.0)
    s2 = cap.read_since(t1, cfg.audio.preroll_ms)
    exp2 = (1.0 + cfg.audio.preroll_ms / 1000) * cap.effective_rate
    drift2 = abs(len(s2) - exp2) / exp2
    check("dictado seguido: el pre-roll completo sí está disponible",
          drift2 < 0.10, f"{len(s2)} muestras, desvío {drift2*100:.1f}%")

    # Y se cierra solo pasado el tiempo de gracia.
    cap.release()
    time.sleep(2.6)
    check("se cierra solo tras el tiempo de gracia", not cap.is_open)
    print("      >>> El LED del Yeti debería haber vuelto a AZUL.")

    cap.close()

    # --- decimación ---
    sr = 48000
    t = np.arange(sr) / sr
    # 300 Hz (voz, debe sobrevivir) + 7 kHz (sobre la Nyquist de 16k/2=8k está
    # justo debajo; usamos 15 kHz que SÍ debe filtrarse).
    voice = (np.sin(2 * np.pi * 300 * t) * 12000).astype(np.int16)
    alias = (np.sin(2 * np.pi * 15000 * t) * 12000).astype(np.int16)

    out_voice = decimate(voice, 3)
    out_alias = decimate(alias, 3)
    check("la decimación conserva la voz (300 Hz)",
          np.abs(out_voice).max() > 8000, f"pico {np.abs(out_voice).max()}")
    check("la decimación filtra lo que produciría aliasing (15 kHz)",
          np.abs(out_alias).max() < 2000, f"pico {np.abs(out_alias).max()}")

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
