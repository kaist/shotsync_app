; Inno Setup script for ShotSync (installer build).
; Compile from the repo root, e.g.:
;   iscc /DAppVersion=1.0.0 packaging\installer_win.iss
; Expects the installer-mode exe at dist_installer\ShotSync.exe.
; Installed app stores its data in the per-user profile (%LOCALAPPDATA%\ShotSync),
; which the app resolves at runtime via build_mode=installer.

#define MyAppName "ShotSync"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define MyAppPublisher "Igor Zalomskij"
#define MyAppURL "https://ipano.ru"
#define MyAppExeName "ShotSync.exe"
#define RepoRoot AddBackslash(SourcePath) + ".."

[Setup]
AppId={{B2D6F4E1-7C3A-4E55-9F2C-7A1E0C9D3B10}
AppName={#MyAppName}
AppVersion={#AppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#RepoRoot}\output
OutputBaseFilename=ShotSync-{#AppVersion}-installer
SetupIconFile={#RepoRoot}\packaging\icons\icon.ico
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#RepoRoot}\dist_installer\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
