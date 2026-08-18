@echo off
REM Doble clic aqui. Mueve el mouse entre monitores y mira si el orbe te sigue.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - orbe entre monitores
.venv\Scripts\python.exe tools\test_orb_monitores.py
pause
