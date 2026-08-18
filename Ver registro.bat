@echo off
REM Doble clic aqui para ver el registro de la ultima sesion.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - registro

if not exist "dilo.log" (
    echo.
    echo   Todavia no hay registro. Abre Dilo.bat primero, usa el dictado,
    echo   cierra con Ctrl+C, y vuelve aqui.
    echo.
    pause
    exit /b 0
)

type dilo.log

echo.
echo   ------------------------------------------------------------
echo   Selecciona todo con el mouse, Ctrl+C para copiar,
echo   y pegaselo a Claude.
echo   ------------------------------------------------------------
pause
