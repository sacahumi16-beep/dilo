"""Interfaz común de transcripción.

Las dos rutas de OpenRouter (endpoint dedicado /audio/transcriptions y
/chat/completions con input_audio) implementan esto, para poder medirlas
una contra otra sin tocar el resto del programa.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np


@dataclass
class Transcript:
    text: str
    model: str
    cost_usd: float | None = None
    latency_s: float = 0.0
    # Codificar a FLAC va DENTRO de latency_s. Separarlo permite
    # saber si el tiempo se va en la red o en la CPU local.
    encode_ms: float = 0.0
    raw_usage: dict = field(default_factory=dict)


class Transcriber(Protocol):
    def transcribe(self, samples: np.ndarray, sample_rate: int) -> Transcript: ...
