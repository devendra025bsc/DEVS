; Inno Setup 6 script. Build installer/DEVS.iss after a successful Windows PyInstaller build.
[Setup]
AppName=DEVS - Astrophysics Beyond Horizons
AppVersion=2.2.1
DefaultDirName={localappdata}\Programs\DEVS
DefaultGroupName=DEVS
OutputBaseFilename=DEVS_Setup_2.2.1
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest

[Files]
Source: "..\dist\DEVS.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\DEVS"; Filename: "{app}\DEVS.exe"
Name: "{userdesktop}\DEVS"; Filename: "{app}\DEVS.exe"

[Run]
Filename: "{app}\DEVS.exe"; Description: "Launch DEVS"; Flags: nowait postinstall skipifsilent
