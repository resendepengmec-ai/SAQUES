; Inno Setup 6 — gera SAPV5-Setup.exe (ETAPA FINAL, após aprovação do relatório)
#define AppVer "5.0.0"
[Setup]
AppId={{6C7E0F2B-5A54-4D7B-9F43-5A5B56A0C0DE}
AppName=SAP V5 - Aquisição de Dados para Soldagem
AppVersion={#AppVer}
DefaultDirName={autopf}\SAPV5
DefaultGroupName=SAP V5
OutputBaseFilename=SAPV5-Setup-{#AppVer}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
[Files]
Source: "..\dist\SAPV5\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
; calibração do equipamento: copiada do CD/pasta antiga se o usuário indicar, senão mantém a existente
Source: "SAPV4.CNF"; DestDir: "{userdocs}\SAPV5"; Flags: onlyifdoesntexist skipifsourcedoesntexist
[Dirs]
Name: "{userdocs}\SAPV5"
[Icons]
Name: "{group}\SAP V5"; Filename: "{app}\SAPV5.exe"; WorkingDir: "{userdocs}\SAPV5"
Name: "{autodesktop}\SAP V5"; Filename: "{app}\SAPV5.exe"; WorkingDir: "{userdocs}\SAPV5"
[Registry]
Root: HKCU; Subkey: "Software\Classes\.aqi"; ValueType: string; ValueData: "SAPV5.aqi"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\SAPV5.aqi\shell\open\command"; ValueType: string; ValueData: """{app}\SAPV5.exe"" ""%1"""
