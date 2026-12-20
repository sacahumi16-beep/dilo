#!/bin/bash
# Construye Dilo.app y la instala en ~/Applications.
#
#     empaquetar/mac/construir.sh            # construye e instala si hace falta
#     empaquetar/mac/construir.sh --forzar   # reconstruye aunque nada cambiara
#
# La app es solo un lanzador: el código de Dilo sigue en el repo y se usa desde
# ahí. Por eso casi nunca hace falta correr esto otra vez:
#   * cambiar el código de Dilo no lo exige (basta con reiniciar Dilo);
#   * mover la carpeta de Dilo sí: el script anota la ruta nueva SIN
#     reconstruir la app, así que los permisos se conservan.
#
# Reconstruir la app cambia su firma, y macOS la trata como una app nueva:
# vuelve a pedir Accesibilidad y micrófono. Por eso solo se reconstruye si
# cambió dilo.c, Info.plist o el icono (o con --forzar).
set -euo pipefail

AQUI="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$AQUI/../.." && pwd)"
PY="$REPO/.venv/bin/python"
DATOS="$HOME/Library/Application Support/Dilo"
DESTINO="$HOME/Applications/Dilo.app"
FORZAR=0
[ "${1:-}" = "--forzar" ] && FORZAR=1

if [ ! -x "$PY" ]; then
    echo "  Falta el entorno de Python en $REPO/.venv. Créalo con:"
    echo "    uv venv --python 3.14 && uv pip install -e ."
    exit 1
fi

# 1. Dónde está el código. Se anota siempre: es lo que deja mover la carpeta
#    sin tocar la app.
mkdir -p "$DATOS"
printf '%s\n' "$PY" > "$DATOS/python"
echo "  Código de Dilo: $REPO"

# 2. ¿Hace falta construir?
HUELLA="$(cat "$AQUI/dilo.c" "$AQUI/Info.plist" "$AQUI/Dilo.icns" | shasum -a 256 | cut -d' ' -f1)"
if [ $FORZAR -eq 0 ] && [ -x "$DESTINO/Contents/MacOS/Dilo" ] \
        && [ "$(cat "$DATOS/app.huella" 2>/dev/null || true)" = "$HUELLA" ]; then
    echo "  Dilo.app ya está al día en $DESTINO (los permisos se conservan)."
    exit 0
fi
YA_HABIA=0
[ -d "$DESTINO" ] && YA_HABIA=1

# 3. El Python base: sus cabeceras y su libpython. La ruta sale de pyvenv.cfg,
#    que apunta a la versión menor («cpython-3.14-…»): uv la mantiene al
#    actualizar 3.14.x. Enlazar contra la versión exacta («3.14.11») dejaría
#    la app rota en la próxima actualización.
BASE="$(dirname "$(sed -n 's/^home *= *//p' "$REPO/.venv/pyvenv.cfg")")"
VER="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
LIB="$BASE/lib/libpython$VER.dylib"
INC="$BASE/include/python$VER"
if [ ! -f "$LIB" ] || [ ! -f "$INC/Python.h" ]; then
    echo "  No encuentro libpython ni las cabeceras en $BASE"
    exit 1
fi

# 4. Construir aparte y luego instalar.
OBRA="$AQUI/build"
APP="$OBRA/Dilo.app"
rm -rf "$OBRA"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
clang -O2 -Wall -mmacosx-version-min=13.0 -I"$INC" \
    "$AQUI/dilo.c" "$LIB" -framework CoreFoundation \
    -Wl,-headerpad_max_install_names -o "$APP/Contents/MacOS/Dilo"
ENLAZADA="$(otool -D "$LIB" | tail -n 1)"
if [ "$ENLAZADA" != "$LIB" ]; then
    install_name_tool -change "$ENLAZADA" "$LIB" "$APP/Contents/MacOS/Dilo"
fi
cp "$AQUI/Info.plist" "$APP/Contents/Info.plist"
cp "$AQUI/Dilo.icns" "$APP/Contents/Resources/Dilo.icns"
plutil -lint -s "$APP/Contents/Info.plist"

# 5. Firma ad hoc (sin cuenta de desarrollador) y sin «hardened runtime»: con
#    él, macOS no dejaría cargar libpython ni los módulos de Python, que no
#    llevan nuestra firma.
xattr -cr "$APP"
codesign --force --sign - --identifier com.dilo.dictado "$APP"
codesign --verify --strict "$APP"

# 6. Instalar.
mkdir -p "$HOME/Applications"
rm -rf "$DESTINO"
ditto "$APP" "$DESTINO"
rm -rf "$OBRA"
printf '%s\n' "$HUELLA" > "$DATOS/app.huella"
# Que Spotlight y Launchpad la vean ya, sin esperar a que la indexen.
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister \
    -f "$DESTINO" >/dev/null 2>&1 || true

echo "  Dilo.app instalada en $DESTINO"
if [ $YA_HABIA -eq 1 ]; then
    echo
    echo "  La app cambió, así que macOS la ve como nueva. Si el dictado no"
    echo "  responde: Ajustes del Sistema → Privacidad y seguridad → Accesibilidad,"
    echo "  quita Dilo con «−» y ábrelo otra vez para que lo vuelva a pedir."
fi
echo
echo "  Ábrela con ⌘Espacio → «Dilo». Si es la primera vez, macOS te pedirá:"
echo "    1. acceso a la carpeta Escritorio (ahí vive el código de Dilo);"
echo "    2. Accesibilidad, para la tecla de dictar y para pegar el texto;"
echo "    3. el micrófono, la primera vez que dictes."
