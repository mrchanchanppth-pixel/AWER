; StemStudio AI — per-user Windows installer
#ifndef AppVersion
  #define AppVersion "2.2.0"
#endif

[Setup]
AppId={{8D6B2A1E-9C4F-4E3B-B5A7-6E2F90C14D3A}
AppName=StemStudio AI
AppVersion={#AppVersion}
AppPublisher=StemStudio AI
DefaultDirName={localappdata}\Programs\StemStudioAI
DefaultGroupName=StemStudio AI
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=yes
OutputDir=..\dist_installer
OutputBaseFilename=StemStudioAI-Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\src-tauri\icons\icon.ico
WizardImageFile=..\src-tauri\icons\wizard.png
WizardSmallImageFile=..\src-tauri\icons\wizard-small.png
WizardImageBackColor=$141211
UninstallDisplayIcon={app}\StemStudioAI.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "..\build\windows\MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy
Source: "..\src-tauri\target\release\StemStudioAI.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\backend\bootstrap.py"; DestDir: "{app}\resources\python"; Flags: ignoreversion
Source: "..\backend\separate_stems.py"; DestDir: "{app}\resources\python"; Flags: ignoreversion
Source: "..\backend\models.json"; DestDir: "{app}\resources\python"; Flags: ignoreversion
Source: "..\backend\requirements.txt"; DestDir: "{app}\resources\python"; Flags: ignoreversion
Source: "..\backend\hardware.py"; DestDir: "{app}\resources\python"; Flags: ignoreversion
Source: "..\backend\runtime_bridge.py"; DestDir: "{app}\resources\python"; Flags: ignoreversion
Source: "..\VERSION"; DestDir: "{app}\resources\python"; Flags: ignoreversion

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"; Check: CanRemoveLegacyRuntime

[Icons]
Name: "{autoprograms}\StemStudio AI"; Filename: "{app}\StemStudioAI.exe"
Name: "{autodesktop}\StemStudio AI"; Filename: "{app}\StemStudioAI.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\StemStudioAI.exe"; Description: "Launch StemStudio AI"; Flags: nowait postinstall skipifsilent

[Code]
const
  WebViewKey = 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasWebViewAt(Root: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(Root, WebViewKey, 'pv', Version);
  if Result then Result := (Version <> '') and (Version <> '0.0.0.0');
end;

function HasWebView: Boolean;
begin
  Result := HasWebViewAt(HKLM32) or HasWebViewAt(HKCU32);
end;

function ContainsWav(const Dir: String): Boolean;
var
  Entry: TFindRec;
  Child: String;
begin
  Result := False;
  if FindFirst(Dir + '\*', Entry) then
  try
    repeat
      if (Entry.Name <> '.') and (Entry.Name <> '..') then
      begin
        Child := AddBackslash(Dir) + Entry.Name;
        if (Entry.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
        begin
          if ContainsWav(Child) then begin Result := True; Exit; end;
        end
        else if CompareText(ExtractFileExt(Entry.Name), '.wav') = 0 then
        begin Result := True; Exit; end;
      end;
    until not FindNext(Entry);
  finally
    FindClose(Entry);
  end;
end;

function CanRemoveLegacyRuntime: Boolean;
var
  Legacy: String;
begin
  Legacy := ExpandConstant('{app}\_internal');
  Result := FileExists(Legacy + '\base_library.zip') and
    not FileExists(ExpandConstant('{app}\resources\python\bootstrap.py'));
  if Result then Result := not ContainsWav(Legacy);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
  Root, Destination, Legacy: String;
begin
  Result := '';
  if not HasWebView then
  begin
    ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
    if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'),
      '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ExitCode) then
    begin
      Result := 'Could not start the WebView2 installation.';
      Exit;
    end;
    if (ExitCode <> 0) or not HasWebView then
    begin
      Result := 'WebView2 could not be installed. Check your internet connection and retry.';
      Exit;
    end;
  end;
  Root := ExpandConstant('{localappdata}\StemStudioAI');
  Destination := Root + '\settings.json';
  if not FileExists(Destination) then
  begin
    Legacy := ExpandConstant('{app}\_internal\settings.json');
    if not FileExists(Legacy) then Legacy := ExpandConstant('{app}\settings.json');
    if FileExists(Legacy) then
    begin
      if not ForceDirectories(Root) then
      begin Result := 'Could not create the settings folder.'; Exit; end;
      if not FileCopy(Legacy, Destination, True) then
      begin Result := 'Could not preserve the existing settings.'; Exit; end;
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Root: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Root := ExpandConstant('{localappdata}\StemStudioAI');
    if DirExists(Root) and not UninstallSilent then
      if MsgBox('Delete the downloaded AI models and portable runtime?' + #13#10 +
        Root + #13#10 + #13#10 +
        'Your Downloads\StemStudioAI exports will be kept.',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Root, True, True, True);
  end;
end;
