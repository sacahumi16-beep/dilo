# Captura la zona del orbe mientras se muestra, para verificar que se dibuja
# de verdad en pantalla (no basta con que el proceso no falle).
param([string]$Out = "$env:TEMP\orb.png", [string]$State = "recording")

Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms

$py = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
$code = @"
import time, math, sys
from dilo.output.overlay import Overlay
orb = Overlay(enabled=True)
orb.start()
orb.set_state('$State')
t0 = time.perf_counter()
while time.perf_counter() - t0 < 9:
    orb.set_level(0.65)
    time.sleep(0.03)
orb.stop()
"@
$tmp = Join-Path $env:TEMP "orb_show.py"
$code | Out-File -FilePath $tmp -Encoding utf8
$proc = Start-Process -FilePath $py -ArgumentList $tmp -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 3

$screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$side = 190
$x = [int](($screen.Width - $side) / 2) - 30
$y = $screen.Height - $side - 130 - 30
$w = $side + 60
$h = $side + 60

$bmp = New-Object System.Drawing.Bitmap($w, $h)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($x, $y, 0, 0, (New-Object System.Drawing.Size($w, $h)))
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()

Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Remove-Item $tmp -ErrorAction SilentlyContinue
"Captura guardada en $Out ($w x $h desde $x,$y)"
