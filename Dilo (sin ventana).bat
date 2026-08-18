@echo off
REM Doble clic aqui para usar Dilo SIN dejar una ventana abierta.
REM Queda un icono en la bandeja del sistema, junto al reloj:
REM   clic derecho -> menu y "Salir de Dilo".
REM
REM pythonw.exe es Python sin consola. Todo lo que se imprimiria va a dilo.log.
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo.
    echo   No encuentro el entorno virtual en .venv
    echo.
    pause
    exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" -m dilo
exit
