; AI Smart RAM Manager - Inno Setup 6 Installer Script
; Derleme komutu:
;   .\scripts\build_installer.ps1
; veya dogrudan:
;   iscc.exe /DMyAppVersion=1.0.0 installer\windows\setup.iss

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

#define MyAppName "AI Smart RAM Manager"
#define MyAppPublisher "Team Gelecegi Tasarlayanlar"
#define MyAppExeName "AI_Smart_RAM_Manager.exe"
#define MyAppId "{{7A4E5D2B-4F31-4C9E-9A1D-8E6F12B9C031}"
#define MyAppURL "https://github.com/Team-Gelecegi-Tasarlayanlar/AI_Smart_RAM_Manager_DataBase"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist
OutputBaseFilename=AI_Smart_RAM_Manager_Setup
SetupIconFile=..\..\assets\logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ShowLanguageDialog=auto
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
turkish.AdditionalIcons=Ek kısayollar:
turkish.CreateDesktopIcon=Masaüstü kısayolu oluştur
turkish.CreateStartMenuIcon=Başlat Menüsü kısayolu oluştur
turkish.LaunchProgram=Kurulum tamamlandığında %1 uygulamasını başlat
turkish.UninstallProgram=%1 uygulamasını kaldır
english.AdditionalIcons=Additional shortcuts:
english.CreateDesktopIcon=Create Desktop shortcut
english.CreateStartMenuIcon=Create Start Menu shortcut
english.LaunchProgram=Launch %1 when setup finishes
english.UninstallProgram=Uninstall %1

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startmenuicon"; Description: "{cm:CreateStartMenuIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\..\dist\AI_Smart_RAM_Manager\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: startmenuicon
Name: "{autoprograms}\{#MyAppName}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"; Tasks: startmenuicon
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\logs"
Type: dirifempty; Name: "{app}"
