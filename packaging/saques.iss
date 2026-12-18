; Inno Setup 6 — gera SAQUES-Setup-<versão>.exe. A CI passa a versão da tag: iscc /DAppVer=1.0.0-rc1 /DAppNum=1.0.0 saques.iss
#ifndef AppVer
  #define AppVer "0.0.0-dev"
#endif
#ifndef AppNum
  #define AppNum "0.0.0"
#endif
[Setup]
AppId={{6C7E0F2B-5A54-4D7B-9F43-5A5B56A0C0DE}
AppName=SAQUES - Sistema de Aquisição de Energia de Soldagem
AppVersion={#AppVer}
VersionInfoVersion={#AppNum}
DefaultDirName={autopf}\SAQUES
DefaultGroupName=SAQUES
AppPublisher=NUPEF/IFG
AppPublisherURL=https://github.com/resendepengmec-ai/SAQUES
UninstallDisplayIcon={app}\SAQUES.exe
OutputBaseFilename=SAQUES-Setup-{#AppVer}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
[Files]
Source: "..\dist\SAQUES\*"; DestDir: "{app}"; Excludes: "SAPV4.CNF*"; Flags: recursesubdirs ignoreversion
; calibração do equipamento: fica na pasta da instalação (a aba Calibração grava nela) e nunca é sobrescrita
; nem removida. Atualização de versão antiga: leva o SAPV4.CNF de Documentos\SAQUES; senão instala o padrão.
Source: "{userdocs}\SAQUES\SAPV4.CNF"; DestDir: "{app}"; Flags: external skipifsourcedoesntexist onlyifdoesntexist uninsneveruninstall
Source: "..\tests\SAPV4.CNF"; DestDir: "{app}"; Flags: onlyifdoesntexist skipifsourcedoesntexist uninsneveruninstall
; ensaios de exemplo (mesmos do módulo web do LabForce)
Source: "..\exemplos\*"; DestDir: "{userdocs}\SAQUES\exemplos"; Flags: onlyifdoesntexist skipifsourcedoesntexist
[Dirs]
Name: "{userdocs}\SAQUES"
[Icons]
Name: "{group}\SAQUES"; Filename: "{app}\SAQUES.exe"; WorkingDir: "{userdocs}\SAQUES"
Name: "{autodesktop}\SAQUES"; Filename: "{app}\SAQUES.exe"; WorkingDir: "{userdocs}\SAQUES"
[Registry]
Root: HKCU; Subkey: "Software\Classes\.aqi"; ValueType: string; ValueData: "SAQUES.aqi"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\SAQUES.aqi\shell\open\command"; ValueType: string; ValueData: """{app}\SAQUES.exe"" ""%1"""
