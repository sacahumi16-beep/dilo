@echo off
REM Doble clic aqui para editar tu diccionario personal y tus snippets.
REM Dilo lo relee cada vez que arranca.
chcp 65001 >nul
cd /d "%~dp0"

if not exist "diccionario.toml" (
    .venv\Scripts\python.exe -c "from dilo.learn.dictionary import crear_si_falta; print(crear_si_falta())"
)

start "" notepad.exe "diccionario.toml"
