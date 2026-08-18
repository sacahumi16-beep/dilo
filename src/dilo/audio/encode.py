"""Codificación del audio antes de subirlo.

FLAC pesa ~la mitad que WAV sin pérdida, lo que recorta directo la latencia de
subida. Si libsndfile falla por lo que sea, caemos a WAV con la stdlib.
"""

from __future__ import annotations

import io
import re
import wave

import numpy as np


def encode_wav(samples: np.ndarray, sample_rate: int) -> tuple[bytes, str, str]:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue(), "wav", "audio/wav"


def encode_flac(samples: np.ndarray, sample_rate: int) -> tuple[bytes, str, str]:
    import soundfile as sf

    buf = io.BytesIO()
    sf.write(buf, samples, sample_rate, format="FLAC", subtype="PCM_16")
    return buf.getvalue(), "flac", "audio/flac"


def encode(
    samples: np.ndarray, sample_rate: int, codec: str = "flac"
) -> tuple[bytes, str, str]:
    """Devuelve (bytes, extensión, mime)."""
    if codec == "flac":
        try:
            return encode_flac(samples, sample_rate)
        except Exception:
            pass
    return encode_wav(samples, sample_rate)


_LATIN = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]")


def looks_hallucinated(text: str) -> str:
    """¿El transcript parece inventado a partir de ruido?

    Los modelos ASR rellenan el silencio con muletillas de sus idiomas más
    frecuentes en el entrenamiento. Visto en producción: «嗯。» y «对。»
    inyectados en un documento a partir de ruido ambiente.

    El usuario dicta en español e inglés, así que un texto sin una sola letra
    latina ni un dígito no puede ser suyo. Devuelve el motivo, o "" si parece
    legítimo.
    """
    limpio = text.strip()
    if not limpio:
        return "vacío"
    if not _LATIN.search(limpio):
        return f"sin caracteres latinos ({limpio[:20]!r})"
    return ""


def peak_dbfs(samples: np.ndarray) -> float:
    if samples.size == 0:
        return -120.0
    peak = float(np.abs(samples).max()) / 32768.0
    if peak <= 1e-7:
        return -120.0
    return 20.0 * float(np.log10(peak))


def has_speech(samples: np.ndarray, rms_floor: float = -50.0,
               peak_floor: float = -26.0) -> tuple[bool, str]:
    """¿Hay voz de verdad, o solo ruido de fondo?

    El RMS solo no basta: un ventilador o el aire acondicionado lo levantan
    lo suficiente para pasar el umbral, y entonces el modelo alucina texto de
    la nada (visto en producción: devolvió «对。» sobre ruido ambiente).
    La voz además tiene picos muy por encima de su propio RMS —el factor de
    cresta—, y el ruido continuo no.
    """
    rms = rms_dbfs(samples)
    peak = peak_dbfs(samples)
    detail = f"{rms:.0f} dBFS RMS, pico {peak:.0f} dBFS"
    if rms < rms_floor:
        return False, f"demasiado bajo ({detail})"
    if peak < peak_floor:
        return False, f"sin picos de voz ({detail})"
    return True, detail


def rms_dbfs(samples: np.ndarray) -> float:
    """Nivel RMS en dBFS. Sirve para descartar grabaciones vacías.

    Whisper alucina frases enteras cuando le mandas silencio, así que conviene
    filtrar antes de gastar una llamada.
    """
    if samples.size == 0:
        return -120.0
    x = samples.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(x * x)))
    if rms <= 1e-7:
        return -120.0
    return 20.0 * float(np.log10(rms))
