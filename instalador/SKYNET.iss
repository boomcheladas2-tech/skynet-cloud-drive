; 0.20.0: instalador de SKYNET Cloud Drive (Inno Setup 6). Lo compila construir.bat.
; Se instala solo para el usuario actual, sin permisos de administrador.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E1B5D2A-5C1F-4C59-9E0B-5B1D7A0C2E41}
AppName=SKYNET Cloud Drive
AppVersion={#AppVersion}
AppPublisher=SKYNET
DefaultDirName={localappdata}\Programs\SKYNET Cloud Drive
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=SKYNET-Setup-{#AppVersion}
SetupIconFile=..\skynet\assets\skynet.ico
UninstallDisplayIcon={app}\SKYNET.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; La app crea este mutex: el instalador pide cerrarla antes de reemplazar archivos
AppMutex=SKYNETCloudDrive
CloseApplications=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"
Name: "autostart"; Description: "Abrir SKYNET al iniciar Windows"; GroupDescription: "Inicio:"; Flags: unchecked

[Files]
Source: "..\dist\SKYNET\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SKYNET Cloud Drive"; Filename: "{app}\SKYNET.exe"
Name: "{autodesktop}\SKYNET Cloud Drive"; Filename: "{app}\SKYNET.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SKYNET Cloud Drive"; ValueData: """{app}\SKYNET.exe"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\SKYNET.exe"; Description: "Abrir SKYNET Cloud Drive"; Flags: nowait postinstall skipifsilent
; 0.21.0: tras una actualización automática (instalación silenciosa) SKYNET se vuelve a abrir solo
Filename: "{app}\SKYNET.exe"; Flags: nowait; Check: WizardSilent

[Code]
function WinFspInstalled(): Boolean;
begin
  Result := RegKeyExists(HKLM32, 'SOFTWARE\WinFsp') or RegKeyExists(HKLM64, 'SOFTWARE\WinFsp')
    or RegKeyExists(HKLM, 'SOFTWARE\WOW6432Node\WinFsp');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
begin
  if (CurStep = ssPostInstall) and (not WinFspInstalled()) then
  begin
    if MsgBox('SKYNET necesita WinFsp para el disco T: (sin él, la app funciona pero no monta el disco).' + #13#10 + #13#10 +
              '¿Abrir la página de descarga de WinFsp ahora?', mbConfirmation, MB_YESNO) = IDYES then
      ShellExec('open', 'https://winfsp.dev/rel/', '', '', SW_SHOWNORMAL, ewNoWait, Code);
  end;
end;
