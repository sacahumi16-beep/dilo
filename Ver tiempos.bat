@echo off
REM Doble clic aqui para ver en que se va el tiempo de cada dictado.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - tiempos
.venv\Scripts\python.exe tools\tiempos.py
pause
