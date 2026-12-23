; CFD Studio – Installationsprogramm (Inno Setup 6)
; Installiert je Benutzer (ohne Administratorrechte) nach %LOCALAPPDATA%\Programs\CFD Studio.
; Projekte liegen getrennt (z. B. C:\Users\<Name>\CFD_Studio_Projekte) und bleiben bei Updates
; und beim Deinstallieren erhalten. OpenFOAM für Windows lädt das Setup auf Wunsch von openfoam.com
; (cfd_studio\tools\openfoam_windows.py). WSL2 ist eine Alternative dazu: Extras → Einstellungen.

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif
#define MyAppName "CFD Studio"

[Setup]
AppId={{6F1C2B7E-3A41-4E58-9C1D-CFD5715D1001}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=CFD Studio
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=CFD_Studio_Setup_{#MyAppVersion}
SetupIconFile=..\cfd_studio\app\resources\cfd_studio.ico
UninstallDisplayIcon={app}\cfd_studio\app\resources\cfd_studio.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
InfoBeforeFile=ANLEITUNG.txt
MinVersion=10.0.19041
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "openfoam"; Description: "OpenFOAM für Windows mit einrichten – nötig zum Rechnen (lädt rund 200 MB von openfoam.com, belegt rund 650 MB). Enthält Microsoft MPI, es gelten die Lizenzbedingungen von Microsoft."; GroupDescription: "Rechenkern:"
Name: "desktopicon"; Description: "Verknüpfung auf dem Desktop anlegen"; GroupDescription: "Zusätzlich:"
Name: "assoc"; Description: "Projektdateien (.cfdproj, .cfdcht) mit CFD Studio öffnen"; GroupDescription: "Zusätzlich:"

[InstallDelete]
; altes Programm und alte Pakete entfernen (Update), Projekte liegen woanders
Type: filesandordirs; Name: "{app}\cfd_studio"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "..\build\app\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m cfd_studio.app.main"; WorkingDir: "{app}"; IconFilename: "{app}\cfd_studio\app\resources\cfd_studio.ico"
Name: "{autoprograms}\{#MyAppName} (mit Meldungsfenster)"; Filename: "{app}\python\python.exe"; Parameters: "-m cfd_studio.app.main"; WorkingDir: "{app}"; IconFilename: "{app}\cfd_studio\app\resources\cfd_studio.ico"; Comment: "Zeigt Fehlermeldungen in einem Konsolenfenster"
Name: "{autoprograms}\{#MyAppName} – Anleitung"; Filename: "{app}\ANLEITUNG.txt"
Name: "{autoprograms}\{#MyAppName} – OpenFOAM für Windows einrichten"; Filename: "{app}\python\python.exe"; Parameters: "-m cfd_studio.tools.openfoam_windows --warten"; WorkingDir: "{app}"; IconFilename: "{app}\cfd_studio\app\resources\cfd_studio.ico"; Comment: "Rechenkern OpenFOAM laden und einrichten"
Name: "{autoprograms}\{#MyAppName} – WSL-Speicher einstellen"; Filename: "{app}\WSL_Speicher_einstellen.bat"; Comment: "WSL2 etwa 75 % des Arbeitsspeichers geben"
Name: "{autoprograms}\{#MyAppName} – KI-Hilfe-Prompt"; Filename: "{app}\KI_Hilfe_Prompt.txt"; Comment: "Frage für ChatGPT, Claude o. Ä., wenn etwas nicht klappt"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m cfd_studio.app.main"; WorkingDir: "{app}"; IconFilename: "{app}\cfd_studio\app\resources\cfd_studio.ico"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\.cfdproj"; ValueType: string; ValueData: "CFDStudio.Projekt"; Flags: uninsdeletevalue; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\.cfdcht"; ValueType: string; ValueData: "CFDStudio.Projekt"; Flags: uninsdeletevalue; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\CFDStudio.Projekt"; ValueType: string; ValueData: "CFD-Studio-Projekt"; Flags: uninsdeletekey; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\CFDStudio.Projekt\DefaultIcon"; ValueType: string; ValueData: "{app}\cfd_studio\app\resources\cfd_studio.ico"; Tasks: assoc
Root: HKCU; Subkey: "Software\Classes\CFDStudio.Projekt\shell\open\command"; ValueType: string; ValueData: """{app}\python\pythonw.exe"" -m cfd_studio.app.main ""%1"""; Tasks: assoc

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m cfd_studio.app.main"; WorkingDir: "{app}"; Description: "CFD Studio jetzt starten"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\cfd_studio"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode, Show: Integer;
begin
  if (CurStep <> ssPostInstall) or not WizardIsTaskSelected('openfoam') then
    Exit;
  WizardForm.StatusLabel.Caption := 'OpenFOAM für Windows laden und einrichten (einige Minuten) ...';
  if WizardSilent then
    Show := SW_HIDE
  else
    Show := SW_SHOWNORMAL;
  if not Exec(ExpandConstant('{app}\python\python.exe'), '-m cfd_studio.tools.openfoam_windows',
              ExpandConstant('{app}'), Show, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
    SuppressibleMsgBox('CFD Studio ist installiert, aber OpenFOAM konnte nicht eingerichtet werden.' + #13#10#13#10 +
      'Ohne OpenFOAM lässt sich nicht rechnen. Bitte die Internetverbindung prüfen und später im Startmenü ' +
      '„CFD Studio – OpenFOAM für Windows einrichten“ starten. Dort steht auch die genaue Meldung.',
      mbError, MB_OK, IDOK);
end;

procedure RemoveOpenFOAM(Folder: String);
begin
  { nur Ordner, die CFD Studio selbst eingerichtet hat }
  if FileExists(Folder + '\cfd-studio-openfoam.json') then
    if MsgBox('Auch OpenFOAM für Windows entfernen (rund 650 MB)?' + #13#10#13#10 + Folder,
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Folder, True, True, True);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usUninstall) and not UninstallSilent then
  begin
    RemoveOpenFOAM(ExpandConstant('{localappdata}\CFD-Studio-OpenFOAM'));
    RemoveOpenFOAM(ExpandConstant('{sd}\CFD-Studio-OpenFOAM'));
  end;
end;
