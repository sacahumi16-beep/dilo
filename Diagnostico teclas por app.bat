@echo off
REM Doble clic aqui si el dictado solo responde con la ventana de Dilo al frente.
REM Comprueba si la tecla del atajo llega segun que aplicacion este activa.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - teclas por aplicacion
.venv\Scripts\python.exe tools\diag_focus.py
echo.
echo   ------------------------------------------------------------
echo   Copia el RESUMEN de arriba y pegaselo a Claude.
echo   ------------------------------------------------------------
pause
