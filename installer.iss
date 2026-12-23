; Inno Setup script: one-file installer (per-user install, no administrator rights needed)
[Setup]
AppName=StockGeneric
AppVersion=2.9.1
AppId={{7C1F4B52-3A9E-4D0B-9E55-6F2A8B1D0C37}
AppPublisher=z2ro
DefaultDirName={localappdata}\StockGeneric
DefaultGroupName=재고관리 범용판
PrivilegesRequired=lowest
OutputBaseFilename=StockGeneric_Setup
Compression=lzma2
SolidCompression=yes
DisableProgramGroupPage=yes
UninstallDisplayName=재고관리 범용판
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; Flags: checkedonce

[Files]
Source: "dist\StockGeneric.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.txt"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\재고관리 범용판"; Filename: "{app}\StockGeneric.exe"
Name: "{userdesktop}\재고관리 범용판"; Filename: "{app}\StockGeneric.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\StockGeneric.exe"; Description: "지금 실행"; Flags: nowait postinstall skipifsilent

; 자료(DB)는 {app}\데이터 폴더에 저장되며, 삭제(제거) 시에도 지우지 않습니다.
