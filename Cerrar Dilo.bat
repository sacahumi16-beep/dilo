@echo off
REM Doble clic aqui para cerrar Dilo, tenga ventana o no.
REM Util si quedo alguna instancia colgada y no la ves en ningun sitio.
chcp 65001 >nul
cd /d "%~dp0"
title Dilo - cerrar

echo.
echo   Instancias de Dilo encontradas:
echo.
powershell -NoProfile -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" |" ^
  "Where-Object { $_.CommandLine -like '*-m dilo*' } |" ^
  "ForEach-Object { '     PID ' + $_.ProcessId + '  (' + $_.Name + ')' }"

echo.
powershell -NoProfile -Command ^
  "$p = Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" |" ^
  "Where-Object { $_.CommandLine -like '*-m dilo*' };" ^
  "if (-not $p) { Write-Host '   No hay ninguna corriendo.'; exit }" ^
  "$p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "Start-Sleep -Milliseconds 600;" ^
  "$q = Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" |" ^
  "Where-Object { $_.CommandLine -like '*-m dilo*' };" ^
  "if ($q) { Write-Host '   Quedaron' $q.Count 'sin cerrar.' } else { Write-Host '   Cerradas todas.' }"

echo.
pause
