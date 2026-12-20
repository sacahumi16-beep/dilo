"""Genera empaquetar/mac/Dilo.icns: el icono de Dilo.app.

El mismo orbe naranja del icono de Windows (empaquetar/hacer_icono.py, misma
paleta), pero sobre la placa redondeada de los iconos de macOS: desde macOS 26
un icono suelto que no tiene esa forma se muestra metido en una placa gris.

Se dibuja con numpy y se escribe el PNG a mano, así que no necesita Pillow ni
nada fuera del entorno de Dilo. El .icns resultante va en el repo: así
construir.sh no lo regenera y la firma de la app no cambia entre una
construcción y otra (cambiarla obliga a volver a dar los permisos).

Uso, desde la carpeta de Dilo:

    .venv/bin/python empaquetar/mac/hacer_icono.py
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

import numpy as np

S = 1024                 # se dibuja a 1024 y se reduce para las demás tallas
MEDIA_PLACA = 412        # la placa mide 824 px: la rejilla de iconos de macOS
EXPONENTE = 5.0          # superelipse: esquinas continuas, como las de Apple

# Paleta del orbe grabando (la del icono de Windows).
CENTRO = np.array([255, 186, 120], dtype=np.float64)
BORDE = np.array([222, 74, 28], dtype=np.float64)
RIM = np.array([150, 38, 12], dtype=np.float64)
# Placa: el fondo cálido y oscuro de la ventana de Dilo (--bg, --panel2).
ARRIBA = np.array([42, 39, 34], dtype=np.float64)
ABAJO = np.array([23, 22, 19], dtype=np.float64)
RESPLANDOR = np.array([224, 131, 79], dtype=np.float64)   # --accent


def _superelipse(x, y, cx, cy, a):
    """1.0 en el borde de la placa, menos dentro, más fuera."""
    return (np.abs((x - cx) / a) ** EXPONENTE
            + np.abs((y - cy) / a) ** EXPONENTE) ** (1 / EXPONENTE)


def dibujar() -> np.ndarray:
    """RGBA en flotante (0..1), sin premultiplicar, de S×S."""
    y, x = np.mgrid[0:S, 0:S].astype(np.float64) + 0.5
    cx = cy = S / 2

    # --- placa con su sombra ---
    f = _superelipse(x, y, cx, cy, MEDIA_PLACA)
    a_placa = np.clip((1 - f) * MEDIA_PLACA / 1.5, 0, 1)
    fs = _superelipse(x, y - 12, cx, cy, MEDIA_PLACA)
    caida = 30 / MEDIA_PLACA
    a_sombra = 0.30 * np.clip((1 + caida - fs) / caida, 0, 1) ** 2

    t = np.clip((y - (cy - MEDIA_PLACA)) / (2 * MEDIA_PLACA), 0, 1)[..., None]
    placa = ARRIBA * (1 - t) + ABAJO * t
    # Un halo del color del orbe detrás de él: la placa no queda plana.
    halo = np.clip(1 - np.hypot(x - cx, y - cy) / 400, 0, 1) ** 2 * 0.22
    placa = placa * (1 - halo[..., None]) + RESPLANDOR * halo[..., None]

    # --- el orbe (mismo dibujo que el icono de Windows, más pequeño) ---
    R = S * 0.27
    d = np.hypot(x - cx, y - cy)
    lx, ly = cx - R * 0.38, cy - R * 0.42
    tl = np.clip(np.hypot(x - lx, y - ly) / (R * 1.55), 0, 1) ** 1.25
    orbe = CENTRO * (1 - tl[..., None]) + BORDE * tl[..., None]
    rim = np.clip((d - R * 0.72) / (R * 0.28), 0, 1) ** 2
    orbe = orbe * (1 - rim[..., None]) + RIM * rim[..., None]
    ds = np.hypot(x - (cx - R * 0.34), y - (cy - R * 0.40)) / (R * 0.38)
    brillo = np.clip(1 - ds, 0, 1) ** 2.2 * 0.75
    orbe = orbe + (255 - orbe) * brillo[..., None]
    a_orbe = np.clip((R - d) / 1.5, 0, 1)

    # --- componer: sombra, placa, orbe ---
    alfa = a_sombra * (1 - a_placa) + a_placa
    rgb = placa * a_placa[..., None]
    rgb = rgb * (1 - a_orbe[..., None]) + orbe * a_orbe[..., None] * a_placa[..., None]
    # rgb está premultiplicado por la placa; la sombra es negra.
    con_alfa = np.where(alfa > 0, alfa, 1)[..., None]
    return np.dstack([np.clip(rgb / 255 / con_alfa, 0, 1), np.clip(alfa, 0, 1)])


def reducir(img: np.ndarray, lado: int) -> np.ndarray:
    """Promedio por bloques con alfa premultiplicado: sin halos oscuros en
    el borde y sin depender de un remuestreador externo."""
    k = img.shape[0] // lado
    premult = img[..., :3] * img[..., 3:4]
    bloques = np.concatenate([premult, img[..., 3:4]], axis=2)
    bloques = bloques.reshape(lado, k, lado, k, 4).mean(axis=(1, 3))
    alfa = bloques[..., 3:4]
    rgb = np.where(alfa > 0, bloques[..., :3] / np.where(alfa > 0, alfa, 1), 0)
    return np.concatenate([rgb, alfa], axis=2)


def escribir_png(ruta: Path, img: np.ndarray) -> None:
    datos = np.round(np.clip(img, 0, 1) * 255).astype(np.uint8)
    alto, ancho, _ = datos.shape
    crudo = b"".join(b"\x00" + datos[f].tobytes() for f in range(alto))

    def trozo(tipo: bytes, contenido: bytes) -> bytes:
        return (struct.pack(">I", len(contenido)) + tipo + contenido
                + struct.pack(">I", zlib.crc32(tipo + contenido) & 0xFFFFFFFF))

    ruta.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + trozo(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 6, 0, 0, 0))
                     + trozo(b"IDAT", zlib.compress(crudo, 9))
                     + trozo(b"IEND", b""))


def main() -> None:
    aqui = Path(__file__).parent
    grande = dibujar()
    tallas = {"16x16": 16, "16x16@2x": 32, "32x32": 32, "32x32@2x": 64,
              "128x128": 128, "128x128@2x": 256, "256x256": 256,
              "256x256@2x": 512, "512x512": 512, "512x512@2x": 1024}
    tmp = Path(tempfile.mkdtemp())
    try:
        juego = tmp / "Dilo.iconset"
        juego.mkdir()
        for nombre, lado in tallas.items():
            img = grande if lado == S else reducir(grande, lado)
            escribir_png(juego / f"icon_{nombre}.png", img)
        destino = aqui / "Dilo.icns"
        subprocess.run(["iconutil", "-c", "icns", str(juego), "-o", str(destino)],
                       check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"  {destino} ({destino.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
