; lilydesk's Windows installer (Inno Setup 6): the frozen app with Neovim and
; LilyPond beside it, for the current user (no administrator rights).
; build.ps1 makes build\lilydesk (PyInstaller), build\nvim and build\lilypond.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef LilyPondVersion
  #define LilyPondVersion "?"
#endif

[Setup]
AppId={{6A1E2C47-6B0B-4B8E-9E57-1D4A3C9F2B10}
AppName=lilydesk
AppVersion={#AppVersion}
AppPublisher=lilydesk
AppPublisherURL=https://github.com/StevenTomer/lilydesk
AppSupportURL=https://github.com/StevenTomer/lilydesk/issues
DefaultDirName={autopf}\lilydesk
DefaultGroupName=lilydesk
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=build\out
OutputBaseFilename=lilydesk-{#AppVersion}-setup
SetupIconFile=build\lilydesk.ico
UninstallDisplayIcon={app}\lilydesk.exe
LicenseFile=..\..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "A shortcut on the desktop"; Flags: unchecked
Name: "associate"; Description: "Open LilyPond files (.ly) with lilydesk"; Flags: unchecked

[Files]
Source: "build\lilydesk\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "build\nvim\*"; DestDir: "{app}\nvim"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "build\lilypond\*"; DestDir: "{app}\lilypond"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "build\lilydesk.ico"; DestDir: "{app}"

[Icons]
Name: "{group}\lilydesk"; Filename: "{app}\lilydesk.exe"; Comment: "LilyPond in Neovim, beside the score"
Name: "{group}\lilydesk (Vim 9)"; Filename: "{app}\lilydesk.exe"; Parameters: "--editor vim"; Comment: "LilyPond in your own Vim 9, beside the score"
Name: "{group}\lilydesk (Qt editor)"; Filename: "{app}\lilydesk.exe"; Parameters: "--editor qt"; Comment: "LilyPond in a Frescobaldi-style editor, beside the score"
Name: "{group}\Uninstall lilydesk"; Filename: "{uninstallexe}"
Name: "{autodesktop}\lilydesk"; Filename: "{app}\lilydesk.exe"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\.ly\OpenWithProgids"; ValueType: string; ValueName: "lilydesk.ly"; ValueData: ""; Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\lilydesk.ly"; ValueType: string; ValueName: ""; ValueData: "LilyPond file"; Flags: uninsdeletekey; Tasks: associate
Root: HKA; Subkey: "Software\Classes\lilydesk.ly\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\lilydesk.ico"; Tasks: associate
Root: HKA; Subkey: "Software\Classes\lilydesk.ly\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\lilydesk.exe"" ""%1"""; Tasks: associate

[Run]
Filename: "{app}\lilydesk.exe"; Description: "Start lilydesk"; Flags: nowait postinstall skipifsilent

[Messages]
FinishedLabel=lilydesk is installed, with Neovim and LilyPond {#LilyPondVersion}.%n%nFor the Vim 9 shortcut, install Vim from vim.org (lilydesk finds it).
