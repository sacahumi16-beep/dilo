@echo off
REM Doble clic aqui para ver cuanto llevas gastado y cuanto te estas ahorrando.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - gasto
.venv\Scripts\python.exe tools\costo.py
pause
