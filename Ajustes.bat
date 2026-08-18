@echo off
REM Doble clic aqui para abrir la ventana de ajustes de Dilo.
REM Corre en su propio proceso: si algo falla aqui, el dictado sigue vivo.
chcp 65001 >nul
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m dilo.ui.settings
exit
