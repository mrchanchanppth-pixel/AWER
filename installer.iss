; StemStudio AI — Inno Setup Installer Script
; Per-user install ({localappdata}\Programs\StemStudioAI) — no UAC admin prompt required.
; Outputs: dist_installer\StemStudioAI-Setup.exe

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{8D6B2A1E-9C4F-4E3B-B5A7-6E2F90C14D3A}
AppName=StemStudio AI
AppVersion={#AppVersion}
AppPublisher=StemStudio AI
DefaultDirName={localappdata}\Programs\StemStudioAI
DefaultGroupName=StemStudio AI
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=yes
OutputDir=dist_installer
OutputBaseFilename=StemStudioAI-Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\StemStudioAI.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "dist\StemStudioAI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\StemStudio AI"; Filename: "{app}\StemStudioAI.exe"
Name: "{autodesktop}\StemStudio AI"; Filename: "{app}\StemStudioAI.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\StemStudioAI.exe"; Description: "Launch StemStudio AI"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ModelsPath: String;
  MsgRes: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { NEVER delete %USERPROFILE%\Downloads\StemStudioAI\ (user finished WAV outputs). }
    ModelsPath := ExpandConstant('{localappdata}\StemStudioAI\models');
    if DirExists(ModelsPath) then
    begin
      MsgRes := MsgBox(
        'Do you also want to delete the downloaded AI models cache?' + #13#10 +
        ModelsPath + #13#10 + #13#10 +
        'Your exported audio stems in Downloads\StemStudioAI will NOT be deleted.',
        mbConfirmation,
        MB_YESNO or MB_DEFBUTTON2
      );
      if MsgRes = IDYES then
        DelTree(ModelsPath, True, True, True);
    end;
  end;
end;
