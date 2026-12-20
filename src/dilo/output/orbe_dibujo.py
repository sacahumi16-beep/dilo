"""Cómo se ve el orbe, sin saber nada de ventanas.

Lo comparten el orbe de Windows (`overlay.py`, ventana en capas de Win32) y el
de macOS (`mac/orbe.py`, NSPanel con Core Animation). Cada uno pone su propia
ventana; los píxeles salen de aquí, así que los dos se ven idénticos.

El lienzo es BGRA premultiplicado y top-down: en Windows es lo que pide
`UpdateLayeredWindow` y en macOS es exactamente un CGImage de 32 bits
little-endian con alfa premultiplicado delante, sin convertir nada.
"""

from __future__ import annotations

import math

import numpy as np

# El lienzo es fijo y suficientemente grande para el orbe a cualquier escala.
# Dibujar el orbe escalado DENTRO de un lienzo constante evita tener que
# recrear la ventana y el DIB cada vez que cambia de monitor.
SIZE_PX = 260

# (centro, halo) en RGB. El halo es el resplandor exterior.
_COLORS = {
    "idle":       ((150, 150, 160), (90, 90, 110)),
    "recording":  ((255, 138, 76),  (200, 70, 30)),
    "processing": ((130, 160, 255), (70, 90, 220)),
    "done":       ((110, 220, 150), (40, 160, 110)),
    "error":      ((255, 100, 90),  (200, 40, 40)),
}


def _render(state: str, level: float, phase: float, scale: float = 1.0,
            size: int = SIZE_PX) -> np.ndarray:
    """Devuelve un lienzo BGRA premultiplicado, top-down, de `size` píxeles.

    `scale` viene del DPI del monitor: sin él, en una pantalla al 150 % el orbe
    se vería la mitad de grande que en una al 100 %. En Windows el lienzo es
    siempre SIZE_PX; en una pantalla Retina el de macOS mide SIZE_PX × 2 y se
    dibuja con scale=2, para que el orbe tenga los mismos puntos pero el doble
    de píxeles (nítido, no estirado).
    """
    n = size
    c = (n - 1) / 2.0
    yy, xx = np.ogrid[:n, :n]
    # Medimos la distancia en unidades sin escalar: así toda la geometría de
    # abajo se expresa una sola vez, en píxeles a 96 DPI.
    dist = np.sqrt((xx - c) ** 2 + (yy - c) ** 2) / max(scale, 0.1)

    core_rgb, halo_rgb = _COLORS.get(state, _COLORS["idle"])
    rgb = np.zeros((n, n, 3), dtype=np.float32)
    alpha = np.zeros((n, n), dtype=np.float32)

    # Núcleo: late suavemente y crece con el volumen de tu voz.
    pulse = 0.5 + 0.5 * math.sin(phase * 2.2)
    radius = 26.0 + 12.0 * level + (2.5 * pulse if state != "idle" else 0.0)
    edge = 1.6
    core_a = np.clip((radius - dist) / edge, 0.0, 1.0)

    # Halo: resplandor exterior con caída exponencial.
    halo_r = radius + 26.0 + 16.0 * level
    halo_a = np.clip((halo_r - dist) / (halo_r - radius + 1e-6), 0.0, 1.0) ** 2.4
    halo_a *= 0.42 + 0.16 * pulse

    for i in range(3):
        rgb[..., i] = halo_rgb[i] * halo_a + core_rgb[i] * core_a
    alpha = np.clip(halo_a + core_a, 0.0, 1.0)

    # Anillo de nivel: solo mientras grabamos, para que veas que te oye.
    if state == "recording" and level > 0.02:
        ring_r = 58.0
        ring = np.exp(-((dist - ring_r) ** 2) / (2 * 2.6 ** 2))
        ring *= min(1.0, level * 2.4)
        for i in range(3):
            rgb[..., i] += core_rgb[i] * ring
        alpha = np.clip(alpha + ring * 0.85, 0.0, 1.0)

    # Arco giratorio mientras se transcribe, para que no parezca colgado.
    if state == "processing":
        ang = (np.arctan2(yy - c, xx - c) - phase * 3.0) % (2 * math.pi)
        arc = np.exp(-((dist - 52.0) ** 2) / (2 * 3.0 ** 2))
        arc = arc * np.clip(1.0 - ang / 1.5, 0.0, 1.0)
        for i in range(3):
            rgb[..., i] += 255 * arc
        alpha = np.clip(alpha + arc, 0.0, 1.0)

    rgb = np.clip(rgb, 0, 255)
    out = np.zeros((n, n, 4), dtype=np.uint8)
    # Premultiplicado: cada canal de color va escalado por su propio alfa.
    out[..., 0] = (rgb[..., 2] * alpha).astype(np.uint8)  # B
    out[..., 1] = (rgb[..., 1] * alpha).astype(np.uint8)  # G
    out[..., 2] = (rgb[..., 0] * alpha).astype(np.uint8)  # R
    out[..., 3] = (alpha * 255).astype(np.uint8)
    return out
