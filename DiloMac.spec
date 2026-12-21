# Dilo.app autocontenida para macOS, con PyInstaller.
#
#     pyinstaller DiloMac.spec --noconfirm --distpath empaquetar/dist --workpath empaquetar/build
#
# Es la app que se DESCARGA desde GitHub: trae su propio Python y no necesita
# el repo. No confundir con empaquetar/mac/construir.sh, que hace un lanzador
# para quien desarrolla y carga el código del repo en vivo.
#
# Va firmada «ad hoc» (sin identidad de Apple), que es lo mínimo para que un
# Mac con Apple Silicon la ejecute. Sin la firma de Apple Developer, macOS
# pide la primera vez «Abrir de todas formas» en Privacidad y seguridad.
#
# Los datos del usuario (config.toml, diccionario, historial, registro) viven
# en ~/Library/Application Support/Dilo, fuera de la app (ver
# config.carpeta_datos): actualizar Dilo es reemplazar la app y nada más.

import plistlib
import tomllib

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

with open("pyproject.toml", "rb") as fh:
    VERSION = tomllib.load(fh)["project"]["version"]

# Las mismas claves que el lanzador: permisos, sin icono en el Dock, etc.
with open("empaquetar/mac/Info.plist", "rb") as fh:
    plist = plistlib.load(fh)
plist.update({
    "CFBundleShortVersionString": VERSION,
    "CFBundleVersion": VERSION,
})

datos = [("src/dilo/ui/app.html", "dilo/ui")]
datos += collect_data_files("sounddevice")
datos += collect_data_files("soundfile")
datos += collect_data_files("webview")

ocultos = [
    # pywebview elige el motor en tiempo de ejecución: en Mac, WebKit vía Cocoa.
    "webview.platforms.cocoa",
    "h2",
    "h2.connection",
    "h2.events",
    # Se importan dentro de funciones, donde el análisis no siempre llega.
    "AppKit",
    "Foundation",
    "Quartz",
    "ApplicationServices",
    "AVFoundation",
    "UserNotifications",
    "ServiceManagement",
    "PyObjCTools.AppHelper",
]
ocultos += collect_submodules("dilo")

a = Analysis(
    ["empaquetar/arranque.py"],
    pathex=["src"],
    binaries=[],
    datas=datos,
    hiddenimports=ocultos,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PIL", "pytest", "IPython", "pandas",
              # Solo existen en Windows.
              "winrt", "pythonnet", "clr_loader"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Dilo",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    # Sin esto, macOS pasa los argumentos de `open --args` como eventos de
    # Apple y no por sys.argv: `--ajustes` nunca llegaría.
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,       # firma ad hoc
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Dilo",
)

app = BUNDLE(
    coll,
    name="Dilo.app",
    icon="empaquetar/mac/Dilo.icns",
    bundle_identifier=plist["CFBundleIdentifier"],
    version=VERSION,
    info_plist=plist,
)
