"""Genera empaquetar/dilo.ico: el orbe, que es la identidad visual de la app.

El icono es el orbe en su estado de grabación (naranja), que es el que el
usuario asocia con «Dilo está escuchando». Se dibuja a mano con numpy en vez
de partir de una imagen porque así el icono es reproducible: cualquiera que
clone el repo puede regenerarlo o ajustarlo sin depender de un archivo de
diseño que nadie tiene.

Uso (Pillow es herramienta de construcción, no dependencia del programa):

    .venv\\Scripts\\python.exe -m pip install pillow
    .venv\\Scripts\\python.exe empaquetar\\hacer_icono.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

# Se dibuja a 1024 y se reduce: el antialias sale gratis y las tallas
# pequeñas (16, 32) quedan nítidas en vez de pixeladas.
S = 1024
R = S * 0.46          # radio del orbe, con margen para que no toque el borde

# La paleta del orbe grabando: centro cálido, borde naranja profundo.
CENTRO = np.array([255, 186, 120], dtype=np.float64)
BORDE = np.array([222, 74, 28], dtype=np.float64)
RIM = np.array([150, 38, 12], dtype=np.float64)   # oscurecido del contorno


def main() -> None:
    y, x = np.mgrid[0:S, 0:S].astype(np.float64)
    cx = cy = S / 2
    d = np.hypot(x - cx, y - cy)

    # La luz entra por arriba a la izquierda: el gradiente no es concéntrico
    # sino desplazado hacia la fuente de luz, que es lo que hace que unabola
    # plana parezca una esfera.
    lx, ly = cx - R * 0.38, cy - R * 0.42
    dl = np.hypot(x - lx, y - ly) / (R * 1.55)
    t = np.clip(dl, 0.0, 1.0) ** 1.25

    rgb = CENTRO[None, None, :] * (1 - t[..., None]) + BORDE[None, None, :] * t[..., None]

    # Oscurecer el contorno: sin esto el borde inferior se funde con fondos
    # claros y el orbe pierde el volumen.
    rim = np.clip((d - R * 0.72) / (R * 0.28), 0.0, 1.0) ** 2
    rgb = rgb * (1 - rim[..., None]) + RIM[None, None, :] * rim[..., None]

    # Brillo especular suave, pequeño y arriba a la izquierda.
    ds = np.hypot(x - (cx - R * 0.34), y - (cy - R * 0.40)) / (R * 0.38)
    spec = np.clip(1 - ds, 0.0, 1.0) ** 2.2 * 0.75
    rgb = rgb + (255 - rgb) * spec[..., None]

    # Borde antialiasado: la transición de opaco a transparente dura ~3 px a
    # esta escala, que reducido a 16 px es medio píxel de suavidad.
    alpha = np.clip((R - d) / 3.0, 0.0, 1.0) * 255

    img = np.dstack([np.clip(rgb, 0, 255), alpha]).astype(np.uint8)
    icono = Image.fromarray(img, "RGBA").resize((256, 256), Image.LANCZOS)

    destino = Path(__file__).parent / "dilo.ico"
    icono.save(destino, sizes=[(256, 256), (128, 128), (64, 64),
                               (48, 48), (32, 32), (16, 16)])
    print(f"  {destino} ({destino.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
