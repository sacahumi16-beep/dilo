# Empaquetado de Dilo con PyInstaller.
#
#     .venv\Scripts\pyinstaller Dilo.spec --noconfirm
#
# Se genera una CARPETA (onedir), no un .exe suelto. Es a proposito: en onefile
# cada arranque descomprime todo a una carpeta temporal, y aqui el .exe se
# relanza a si mismo para abrir los ajustes desde la bandeja — pagar esa
# descompresion dos veces se nota. La carpeta la envuelve luego el instalador.
#
# Lo que NO va dentro y por que:
#   - config.toml, diccionario.toml, dilo.db, dilo.log y .env son del USUARIO.
#     Viven en APPDATA\Dilo (ver config.carpeta_datos) porque Archivos de
#     programa es de solo lectura para quien ejecuta el programa.

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datos = [
    # La interfaz de ajustes. Se pasa como cadena a pywebview, no como ruta,
    # pero el archivo tiene que existir para leerlo.
    ("src/dilo/ui/app.html", "dilo/ui"),
]
# La DLL de PortAudio: sin esto sounddevice no encuentra el microfono y el
# programa arranca pero no graba nada.
datos += collect_data_files("sounddevice")
datos += collect_data_files("soundfile")
# pywebview lleva sus propios recursos (el puente JS que inyecta en la pagina).
datos += collect_data_files("webview")

ocultos = [
    # pywebview elige el motor en tiempo de ejecucion, asi que PyInstaller no
    # ve el import de edgechromium por ningun lado.
    "webview.platforms.edgechromium",
    "clr_loader",
    "clr_loader.netfx",
    # httpx negocia HTTP/2 con h2, que tambien se importa dinamicamente.
    "h2",
    "h2.connection",
    "h2.events",
]
ocultos += collect_submodules("pythonnet")

a = Analysis(
    ["empaquetar/arranque.py"],
    pathex=["src"],
    binaries=[],
    datas=datos,
    hiddenimports=ocultos,
    hookspath=[],
    runtime_hooks=[],
    # Nada de esto se usa y arrastra decenas de megabytes.
    excludes=["tkinter", "matplotlib", "PIL", "pytest", "IPython", "pandas"],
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
    # Sin consola: Dilo vive en la bandeja. Los mensajes van a dilo.log.
    console=False,
    icon="empaquetar/dilo.ico" if __import__("os").path.exists("empaquetar/dilo.ico") else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Dilo",
)
