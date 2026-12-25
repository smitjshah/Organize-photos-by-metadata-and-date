; Inno Setup script for Photo Organizer.
; Builds a per-user installer (no admin rights required) that installs to
; %LOCALAPPDATA%\Programs\PhotoOrganizer, adds a Start Menu shortcut and an
; optional Desktop shortcut, and registers a normal Windows uninstaller.
;
; Build with packaging\build.ps1, which makes the onedir app first and then runs ISCC.
; Output: dist\release\PhotoOrganizer-Setup-<version>.exe

#define MyAppName "Photo Organizer"
; build.ps1 passes the real version with /DMyAppVersion=x.y.z
#ifndef MyAppVersion
  #define MyAppVersion "1.1.0"
#endif
#define MyAppPublisher "Photo Organizer"
#define MyAppExeName "PhotoOrganizer.exe"
#define RepoRoot ".."  ; relative to this .iss file's directory (photo_organizer\packaging)

[Setup]
AppId={{B6E2B6B4-6C3E-4E9E-9F2C-6E7B6B0F1A2D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DisableProgramGroupPage=yes
OutputDir={#RepoRoot}\..\dist\release
OutputBaseFilename=PhotoOrganizer-Setup-{#MyAppVersion}
; Qt 6 needs Windows 10 1809 or newer.
MinVersion=10.0.17763
; The app holds this mutex, so Setup/Uninstall ask to close it instead of replacing files mid-run.
AppMutex=PhotoOrganizerAppMutex
SetupIconFile={#RepoRoot}\app\resources\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#RepoRoot}\..\dist\app\PhotoOrganizer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; upgrades: drop libraries left over from the previous version
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
