@echo off
REM Doble clic aqui si Dilo no funciona.
REM Prueba entorno, microfono, teclado, orbe y red, y da un veredicto de cada uno.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - diagnostico

if not exist ".venv\Scripts\python.exe" (
    echo.
    echo   No encuentro el entorno virtual en .venv
    echo.
    pause
    exit /b 1
)

.venv\Scripts\python.exe tools\doctor.py

echo.
echo   ------------------------------------------------------------
echo   Copia todo lo de arriba y pegaselo a Claude.
echo   ------------------------------------------------------------
pause
