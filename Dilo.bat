@echo off
REM Doble clic aqui para usar Dilo.
REM chcp 65001 pone la consola en UTF-8; sin eso los acentos salen rotos.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - dictado por voz

if not exist ".venv\Scripts\python.exe" (
    echo.
    echo   No encuentro el entorno virtual en .venv
    echo   Ejecuta primero:  python -m venv .venv
    echo                     .venv\Scripts\python.exe -m pip install -e .
    echo.
    pause
    exit /b 1
)

.venv\Scripts\python.exe -m dilo

echo.
echo   ------------------------------------------------------------
echo   Dilo se cerro. La ventana queda abierta por si hubo un error.
echo   El registro esta en:  dilo.log
echo   ------------------------------------------------------------
pause
