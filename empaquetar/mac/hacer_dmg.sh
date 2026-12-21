#!/bin/bash
# Construye la Dilo.app autocontenida y la mete en un .dmg para descargar.
#
#     empaquetar/mac/hacer_dmg.sh            # usa el Python del entorno activo
#
# Deja empaquetar/dist/Dilo-<versión>-mac.dmg. Es lo que corre GitHub Actions
# al publicar una versión (.github/workflows/publicar.yml), y se puede correr
# igual a mano en cualquier Mac con Apple Silicon.
#
# Necesita PyInstaller y las dependencias de Dilo en el Python con el que se
# llama (`pip install . pyinstaller`). No toca el .venv de desarrollo.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"
PY="${PYTHON:-python3}"
VERSION="$("$PY" -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')"
DIST="$REPO/empaquetar/dist"
DMG="$DIST/Dilo-$VERSION-mac.dmg"

echo "  Dilo $VERSION para macOS"
"$PY" -m PyInstaller DiloMac.spec --noconfirm \
    --distpath "$DIST" --workpath "$REPO/empaquetar/build"

# El .dmg: la app y un acceso a Aplicaciones, para arrastrarla.
ESCENA="$(mktemp -d)"
trap 'rm -rf "$ESCENA"' EXIT
cp -R "$DIST/Dilo.app" "$ESCENA/"
ln -s /Applications "$ESCENA/Aplicaciones"
rm -f "$DMG"
hdiutil create -volname "Dilo $VERSION" -srcfolder "$ESCENA" \
    -ov -format UDZO "$DMG" >/dev/null

echo "  Listo: $DMG"
shasum -a 256 "$DMG"
