; Inno Setup script for Photo Sorter. Built by packaging/build.py, which passes
; AppVersion, SourceDir, OutputDir and OutputBase with /D.
#define AppName "Photo Sorter"

[Setup]
AppId={{6F1C2B9E-7A54-4C1D-9D0B-3E6A2F8C5B41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Photo Sorter contributors
AppPublisherURL=https://github.com/prasodium/PhotoShort
DefaultDirName={autopf}\PhotoSorter
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBase}
SetupIconFile=..\icons\icon.ico
UninstallDisplayIcon={app}\PhotoSorter.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\..\LICENSE

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\PhotoSorter.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\PhotoSorter.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PhotoSorter.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
