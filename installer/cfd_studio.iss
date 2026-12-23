; CFD Studio – Installationsprogramm (Inno Setup 6)
; Installiert je Benutzer (ohne Administratorrechte) nach %LOCALAPPDATA%\Programs\CFD Studio.
; Projekte liegen getrennt (z. B. C:\Users\<Name>\CFD_Studio_Projekte) und bleiben bei Updates
; und beim Deinstallieren erhalten. OpenFOAM (WSL2) wird separat eingerichtet: Extras → Systemprüfung.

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
