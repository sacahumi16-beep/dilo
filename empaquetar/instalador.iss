; Instalador de Dilo con Inno Setup.
;
;   ISCC.exe empaquetar\instalador.iss
;
; (antes hay que compilar el programa: pyinstaller Dilo.spec)
;
; Decisiones que importan, y por qué:
;
; * PrivilegesRequired=lowest — se instala POR USUARIO, en
;   %LOCALAPPDATA%\Programs\Dilo, sin pedir administrador. Un instalador sin
;   firmar que además pide UAC es la combinación que más desconfianza genera;
;   por usuario, Windows solo muestra el aviso de SmartScreen y ya.
;
; * Los datos NUNCA se tocan. La configuración, el diccionario y el historial
;   viven en %APPDATA%\Dilo (ver src/dilo/config.py) y este instalador ni los
;   crea ni los borra: sobreviven a actualizaciones y también a desinstalar,
;   que es lo que uno espera de su diccionario personal.
;
; * CloseApplications=yes — si Dilo está corriendo al actualizar, Windows lo
;   cierra en vez de fallar con "archivo en uso".

; GitHub Actions la pasa con /DMiVersion=x.y.z, sacada de pyproject.toml.
; A mano, sin /D, vale la de aquí: mantenerla en sincronía.
#ifndef MiVersion
  #define MiVersion "1.1.0"
#endif

[Setup]
AppId={{A7D3C9E1-4B2F-4E8A-9D61-0C5B7F2A9E44}
AppName=Dilo
AppVersion={#MiVersion}
AppPublisher=Samuel Ahumada
AppPublisherURL=https://github.com/sacahumi16-beep/dilo
DefaultDirName={autopf}\Dilo
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=Dilo-Setup-{#MiVersion}
SetupIconFile=dilo.ico
UninstallDisplayIcon={app}\Dilo.exe
LicenseFile=..\LICENSE
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; Arrancar con Windows viene marcado: Dilo es una utilidad de bandeja y su
; gracia es estar siempre lista. La casilla está a la vista para desmarcarla.
Name: "arranque"; Description: "{cm:AutoStartProgram,Dilo}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "escritorio"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\Dilo\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Dilo"; Filename: "{app}\Dilo.exe"
Name: "{autoprograms}\Dilo — Ajustes"; Filename: "{app}\Dilo.exe"; Parameters: "--ajustes"
Name: "{userstartup}\Dilo"; Filename: "{app}\Dilo.exe"; Tasks: arranque
Name: "{autodesktop}\Dilo"; Filename: "{app}\Dilo.exe"; Tasks: escritorio

[Run]
; El primer arranque sin clave abre solo la ventana de ajustes (ver
; __main__.py), así que lanzar Dilo al terminar ES el flujo de bienvenida.
Filename: "{app}\Dilo.exe"; Description: "{cm:LaunchProgram,Dilo}"; Flags: nowait postinstall skipifsilent
