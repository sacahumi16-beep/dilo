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


# Ideogramas chinos, kana japoneses y hangul, junto con la puntuación de ancho
# completo que vaya pegada detrás: el «？» de «你懂？» es parte de la frase
# china y se va con ella.
_CJK = re.compile(
    r"[⺀-⿿぀-ヿ㄀-ㇿ㐀-䶿"
    r"一-鿿가-힯豈-﫿]+"
    r"[　-〿！-／：-？]*")
# Puntuación de ancho completo que el reconocedor deja pegada al texto latino
# («OK。»). Se traduce a la normal en vez de borrarla: es puntuación real.
_ANCHO_COMPLETO = str.maketrans({
    "。": ".", "，": ",", "、": ",", "？": "?", "！": "!", "：": ":",
    "；": ";", "（": "(", "）": ")", "　": " ",
})


def limpiar_cjk(text: str) -> tuple[str, str]:
    """Quita lo que el reconocedor escribió en chino, japonés o coreano.

    Devuelve (texto limpio, lo quitado). Si no había nada, el texto sale igual
    y lo quitado es "".

    `qwen3-asr` rellena las vacilaciones con muletillas de su idioma más
    entrenado. Medido sobre 2.481 dictados: 45 traían caracteres chinos —casi
    siempre «嗯。», el «eh» del chino, al principio del dictado— y 28 llegaron
    hasta el documento, porque el pulido unas veces los quitaba y otras no, y
    cuando el texto no necesitaba pulido nadie los miraba. `looks_hallucinated`
    solo cubre el caso en que TODO el texto es chino.

    El usuario dicta en español e inglés, así que nada de eso puede ser suyo.
    Se borra aquí, sin red y en microsegundos, antes del pulido.

    Si lo quitado pesa tanto como lo que queda («百度AI。» de un clip de 0,8 s),
    el dictado entero es ruido y se devuelve vacío: mejor no escribir nada que
    escribir «AI.» suelto.
    """
    quitado = "".join(_CJK.findall(text))
    # Primero se borra lo chino (con su puntuación) y DESPUÉS se traduce la
    # puntuación que queda, que ya solo es la pegada a texto latino.
    limpio = _CJK.sub(" ", text).translate(_ANCHO_COMPLETO)
    if not quitado and limpio == text:
        return text, ""
    # Lo que queda tras borrar: espacios dobles, espacio antes de un signo,
    # y signos sueltos al principio («. Hola» de «嗯。 Hola»).
    limpio = re.sub(r"\s+([.,;:?!)])", r"\1", limpio)
    limpio = re.sub(r"([.,;:?!])(?:\s*[.,;:])+", r"\1", limpio)
    limpio = re.sub(r"^[\s.,;:]+", "", limpio)
    limpio = re.sub(r"\s{2,}", " ", limpio).strip()
    if quitado and len(_LATIN.findall(limpio)) <= len(quitado):
        return "", quitado
    return limpio, quitado or "puntuación de ancho completo"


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
