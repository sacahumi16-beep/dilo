# Genera un WAV de 16 kHz mono con la voz TTS de Windows.
# Sirve para validar la conexión con OpenRouter sin depender del micrófono.
# NO sirve para medir calidad: el audio de TTS es antinaturalmente limpio.
param(
  [string]$Text = "I deployed the endpoint and the build failed, we need to check the pipeline configuration before the standup.",
  [string]$Out  = "tests/golden/tts_en.wav",
  [string]$Voice = ""
)

Add-Type -AssemblyName System.Speech
$dir = Split-Path -Parent $Out
if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }

$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($Voice) { $synth.SelectVoice($Voice) }

$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(
  16000,
  [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
  [System.Speech.AudioFormat.AudioChannel]::Mono)

$synth.SetOutputToWaveFile((Resolve-Path -LiteralPath $dir).Path + "\" + (Split-Path -Leaf $Out), $fmt)
$synth.Speak($Text)
$synth.Dispose()

$path = Join-Path (Resolve-Path -LiteralPath $dir).Path (Split-Path -Leaf $Out)
"Generado: $path ($([math]::Round((Get-Item $path).Length/1KB)) KB)"
"Texto de referencia: $Text"
