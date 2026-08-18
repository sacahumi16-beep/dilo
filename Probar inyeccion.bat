@echo off
REM Doble clic aqui. Te da 8 segundos para hacer clic en la app donde quieras
REM probar, y ahi intenta pegar un texto de prueba.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - probar inyeccion de texto
.venv\Scripts\python.exe tools\diag_inject.py
pause
