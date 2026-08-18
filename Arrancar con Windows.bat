@echo off
REM Doble clic aqui para que Dilo arranque solo al encender el equipo.
REM Vuelve a ejecutarlo para quitarlo.
chcp 65001 >nul
cd /d "%~dp0"

set "INICIO=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "ACCESO=%INICIO%\Dilo.lnk"

if exist "%ACCESO%" (
    del "%ACCESO%"
    echo.
    echo   QUITADO. Dilo ya no arrancara con Windows.
    echo.
    pause
    exit /b 0
)

REM Un .lnk y no una entrada de registro: se ve en la carpeta de Inicio y el
REM usuario puede quitarlo a mano sin tocar el registro.
powershell -NoProfile -Command ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('%ACCESO%');" ^
  "$s.TargetPath = '%CD%\.venv\Scripts\pythonw.exe';" ^
  "$s.Arguments  = '-m dilo';" ^
  "$s.WorkingDirectory = '%CD%';" ^
  "$s.Description = 'Dilo - dictado por voz';" ^
  "$s.Save()"

if exist "%ACCESO%" (
    echo.
    echo   LISTO. Dilo arrancara solo al iniciar Windows, sin ventana.
    echo   Lo veras como un circulito en la bandeja, junto al reloj.
    echo.
    echo   Vuelve a ejecutar este archivo para quitarlo.
) else (
    echo.
    echo   No pude crear el acceso directo en:
    echo   %INICIO%
)
echo.
pause
