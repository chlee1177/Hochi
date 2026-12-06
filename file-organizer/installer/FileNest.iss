#ifndef ReleaseName
  #error Pass /DReleaseName=FileNest-version when compiling
#endif
#define Version "2026.12.3.1"
[Setup]
AppId={code:InstallId}
AppName=FileNest
AppVersion={#Version}
AppPublisher=FileNest
VersionInfoVersion={#Version}
DefaultDirName={code:ProgramDir}
DefaultGroupName={code:MenuGroup}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename={#ReleaseName}-Setup
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#if VER >= EncodeVer(7,0,0)
SetupArchitecture=x64
#endif
MinVersion=10.0
UsePreviousLanguage=no
UsePreviousTasks=yes
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\FileNest.exe
WizardStyle=modern

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"

[CustomMessages]
en.CliGroup=AI command-line tools
ko.CliGroup=AI 명령줄 도구
en.CodexTask=Set up Codex CLI (OpenAI)
ko.CodexTask=Codex CLI 설치 (OpenAI)
en.ClaudeTask=Set up Claude Code (Anthropic)
ko.ClaudeTask=Claude Code 설치 (Anthropic)
en.CliInfo=If needed, Windows Package Manager (WinGet) downloads the selected tools and their dependencies. You can sign in later from FileNest.
ko.CliInfo=필요한 도구와 종속 구성 요소는 Windows 패키지 관리자(WinGet)가 다운로드합니다. 계정 로그인은 설치 후 FileNest에서 할 수 있습니다.
en.CliPreparing=Setting up %1…
ko.CliPreparing=%1 설치 확인 중…
en.CliRetry=%1 setup could not finish.%n%n%2%n%nRetry this tool? Choose No to continue installing FileNest.
ko.CliRetry=%1 설치를 완료하지 못했습니다.%n%n%2%n%n이 도구 설치를 다시 시도할까요? 아니요를 선택하면 FileNest 설치를 계속합니다.
en.CliRepair=Ensure Microsoft App Installer (WinGet) is installed and up to date, and check your internet connection. You may retry here or run this command later:%n%nwinget install --id %1 --exact --source winget%n%nMicrosoft App Installer: https://apps.microsoft.com/detail/9nblggh4nns1
ko.CliRepair=Microsoft 앱 설치 관리자(WinGet)와 인터넷 연결을 확인하세요. 터미널에서도 설치할 수 있습니다:%n%nwinget install --id %1 --exact --source winget
en.DataTitle=FileNest data folder
ko.DataTitle=FileNest 데이터 폴더
en.DataDescription=Choose where FileNest stores its database and working files.
ko.DataDescription=FileNest 데이터베이스와 작업 파일을 저장할 위치를 선택하세요.
en.DataInfo=FileNest creates db and temp under this folder and initializes the database. The contents are kept when you update or uninstall FileNest. Choose a folder you can write to.
ko.DataInfo=선택한 위치에 db와 temp 폴더를 만들고 데이터베이스를 초기화합니다. 업데이트하거나 제거해도 데이터가 유지됩니다. 쓰기 가능한 폴더를 선택하세요.
en.DataName=Data folder:
ko.DataName=데이터 폴더:
en.DataInvalid=Choose a dedicated folder using its full path (such as C:\FileNest), separate from the program installation folder.
ko.DataInvalid=C:\FileNest처럼 전체 경로를 입력하세요. 프로그램 설치 폴더와 별도의 데이터 전용 하위 폴더를 선택해야 합니다.
en.DataCreating=Initializing the FileNest database and temporary working directory…
ko.DataCreating=FileNest 데이터베이스와 임시 작업 폴더 초기화 중…
en.DataFailed=FileNest could not initialize its database and working folders here:%n%1%n%nCheck that your account can write to this folder and access its database. To use a different folder in unattended Setup, specify /FILENESTDATA="D:\FileNest".
ko.DataFailed=이 위치에서 데이터베이스와 작업 폴더를 초기화하지 못했습니다.%n%1%n%n현재 계정이 폴더와 데이터베이스에 쓸 수 있는지 확인하세요. 무인 설치에서는 /FILENESTDATA="D:\FileNest"로 다른 위치를 지정할 수 있습니다.
en.DataChoices=Yes: retry this location.  No: choose another data folder.  Cancel: stop Setup.
ko.DataChoices=예: 같은 위치에서 다시 시도.  아니요: 다른 데이터 폴더 선택.  취소: 설치 중단.
en.CliReady=Ready
ko.CliReady=사용 가능
en.CliIncomplete=Setup incomplete
ko.CliIncomplete=설치 미완료
en.CliNoDetail=Run FileNest Setup again to retry. Ensure App Installer (WinGet) and an internet connection are available.
ko.CliNoDetail=인터넷 연결과 앱 설치 관리자(WinGet)를 확인한 뒤 FileNest 설치 파일을 다시 실행할 수 있습니다.
en.CliResults=AI tool setup results
ko.CliResults=AI 도구 설치 결과
en.CliNext=Use FileNest's AI settings to sign in to a ready tool. Tools installed through WinGet are managed separately from FileNest.
ko.CliNext=사용 가능한 도구는 FileNest의 AI 연결·분석 설정에서 로그인하세요. WinGet으로 설치한 도구는 Windows에서 별도로 관리합니다.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "codexcli"; Description: "{cm:CodexTask}"; GroupDescription: "{cm:CliGroup}"; Check: CliTaskAvailable('codexcli')
Name: "claudecli"; Description: "{cm:ClaudeTask}"; GroupDescription: "{cm:CliGroup}"; Check: CliTaskAvailable('claudecli')

[InstallDelete]
Type: files; Name: "{app}\_internal\google_oauth_client.json"

[Files]
Source: "..\dist\FileNest\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Registry]
; No uninstall deletion flags: the data and its location belong to the user.
Root: HKCU; Subkey: "{code:DataKey}"; ValueType: string; ValueName: "DataDir"; ValueData: "{code:DataLocation}"

[Icons]
Name: "{group}\FileNest"; Filename: "{app}\FileNest.exe"
Name: "{userdesktop}\{code:MenuGroup}"; Filename: "{app}\FileNest.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FileNest.exe"; Description: "{cm:LaunchProgram,FileNest}"; Flags: nowait postinstall skipifsilent

[Code]
var
  CliResultsPage: TOutputMsgMemoWizardPage;
  CliSummary: String;
  ReportNumber: Integer;
  DataRuntimeStaged: Boolean;
  DataPage: TInputDirWizardPage;

function TestSuffix: String;
var
  S: String;
  I: Integer;
begin
  S := ExpandConstant('{param:FILENESTTEST|}');
  Result := '';
  if S = '' then Exit;
  if Length(S) <> 32 then RaiseException('Invalid test install ID');
  for I := 1 to 32 do
    if Pos(S[I], '0123456789abcdef') = 0 then RaiseException('Invalid test install ID');
  Result := '-test-' + S;
end;

function DataKey(Param: String): String;
begin
  Result := 'Software\FileNest' + TestSuffix;
end;

function ProgramDir(Param: String): String;
begin
  Result := ExpandConstant('{localappdata}\Programs\FileNest') + TestSuffix;
end;

function InitialDataRoot: String;
var
  Saved: String;
begin
  Result := ExpandConstant('{param:FILENESTDATA|}');
  if Result <> '' then Exit;
  if RegQueryStringValue(HKCU, DataKey(''), 'DataDir', Saved) then
    if Saved <> '' then begin
      Result := Saved;
      Exit;
    end;
  if TestSuffix = '' then Result := 'C:\FileNest'
  else Result := ExpandConstant('{localappdata}\FileNest') + TestSuffix;
end;

function InvalidDataPath(const Value: String): Boolean;
var
  I: Integer;
begin
  Result := True;
  if Value = '' then Exit;
  for I := 1 to Length(Value) do begin
    { Use integer code points. Passing an individual UTF-16 char to Pos can
      narrow a Korean character to '?' in Pascal Script. }
    case Ord(Value[I]) of
      0..31, 34, 42, 47, 60, 62, 63, 124: Exit;
    end;
    if (Value[I] = '.') or (Value[I] = ' ') then begin
      if I = Length(Value) then Exit;
      if Value[I + 1] = '\' then Exit;
    end;
  end;
  Result := False;
end;

function NormalDataRoot(var Value: String): Boolean;
var
  Drive, AppDir, Tail, DataPath, ProgramPath: String;
begin
  Result := False;
  Value := Trim(Value);
  if InvalidDataPath(Value) then Exit;
  Drive := ExtractFileDrive(Value);
  Tail := Copy(Value, Length(Drive) + 1, Length(Value));
  { A drive-relative path (C:folder) must not depend on Setup's working folder. }
  if (Drive = '') or (Length(Tail) < 2) or (Copy(Tail, 1, 1) <> '\') or
     (Pos(':', Tail) <> 0) or (Pos('\\.\', Value) = 1) or (Pos('\\?\', Value) = 1) then Exit;
  Value := RemoveBackslashUnlessRoot(ExpandFileName(Value));
  if (Copy(Value, Length(Value), 1) = '\') or (CompareText(Value, Drive) = 0) then Exit;
  AppDir := RemoveBackslashUnlessRoot(ExpandFileName(WizardDirValue));
  DataPath := Lowercase(AddBackslash(Value));
  ProgramPath := Lowercase(AddBackslash(AppDir));
  Result := (Pos(DataPath, ProgramPath) <> 1) and (Pos(ProgramPath, DataPath) <> 1);
end;

function DataLocation(Param: String): String;
begin
  Result := DataPage.Values[0];
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Value: String;
begin
  Result := True;
  if (CurPageID = DataPage.ID) and (not WizardSilent) then begin
    Value := DataLocation('');
    Result := NormalDataRoot(Value);
    if Result then DataPage.Values[0] := Value
    else MsgBox(CustomMessage('DataInvalid'), mbError, MB_OK);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Value, Failure, Alternative, RuntimeDir: String;
  Answer, ExitCode: Integer;
  Ready: Boolean;
begin
  { BeforeInstall/AfterInstall entry hooks cannot abort an Inno transaction.
    Prepare the data BEFORE publishing any program files or registry preference.
    ExtractTemporaryFiles preserves the literal app-constant subfolder in the temp tree. }
  Result := '';
  RuntimeDir := ExpandConstant('{tmp}') + '\{app}';
  Value := DataLocation('');
  repeat
    Ready := False;
    if not NormalDataRoot(Value) then Failure := CustomMessage('DataInvalid')
    else begin
      WizardForm.PreparingLabel.Caption := CustomMessage('DataCreating');
      if not DataRuntimeStaged then begin
        try
          ExtractTemporaryFiles('{app}\*');
          DataRuntimeStaged := True;
        except
          Result := GetExceptionMessage;
          Exit;
        end;
      end;
      Ready := Exec(RuntimeDir + '\FileNest.exe', '--init-data-dir "' + Value + '"',
        RuntimeDir, SW_HIDE, ewWaitUntilTerminated, ExitCode);
      Ready := Ready and (ExitCode = 0);
      Log('FileNest data initialization exit=' + IntToStr(ExitCode));
      Failure := FmtMessage(CustomMessage('DataFailed'), [Value]);
    end;
    if Ready then begin
      DataPage.Values[0] := Value;
      Exit;
    end;
    Log(Failure);
    if WizardSilent then begin
      Result := Failure;
      Exit;
    end;
    Answer := MsgBox(Failure + #13#10 + #13#10 + CustomMessage('DataChoices'),
      mbError, MB_YESNOCANCEL or MB_DEFBUTTON2);
    if Answer = IDCANCEL then begin
      Result := Failure;
      Exit;
    end;
    if Answer = IDNO then begin
      Alternative := ExpandConstant('{localappdata}\FileNest') + TestSuffix;
      if BrowseForFolder(CustomMessage('DataTitle'), Alternative, True) then
        Value := Alternative;
    end;
  until False;
end;

function CliTaskAvailable(const Name: String): Boolean;
var
  I, StartAt, Comma: Integer;
  Arg, List, TaskName: String;
begin
  Result := not WizardSilent;
  if Result then Exit;
  { Only explicitly named tools may cause downloads during an unattended install.
    Inno applies regular /TASKS and /MERGETASKS inclusion/exclusion semantics. }
  for I := 1 to ParamCount do begin
    Arg := Lowercase(ParamStr(I));
    if (Pos('/tasks=', Arg) = 1) or (Pos('/mergetasks=', Arg) = 1) then begin
      StartAt := Pos('=', Arg) + 1;
      List := Copy(Arg, StartAt, Length(Arg));
      StringChangeEx(List, '"', '', True);
      List := List + ',';
      while List <> '' do begin
        Comma := Pos(',', List);
        TaskName := Trim(Copy(List, 1, Comma - 1));
        if (TaskName = Name) or (TaskName = '*' + Name) then begin
          Result := True;
          Exit;
        end;
        Delete(List, 1, Comma);
      end;
    end;
  end;
end;

procedure InitializeWizard;
begin
  DataPage := CreateInputDirPage(wpSelectDir, CustomMessage('DataTitle'),
    CustomMessage('DataDescription'), CustomMessage('DataInfo'), False, '');
  DataPage.Add(CustomMessage('DataName'));
  { The Values setter expands relative paths against Setup's working directory. }
  DataPage.Edits[0].Text := InitialDataRoot;
  WizardForm.SelectTasksLabel.Caption := WizardForm.SelectTasksLabel.Caption +
    ' ' + CustomMessage('CliInfo');
  WizardForm.AdjustLabelHeight(WizardForm.SelectTasksLabel);
  WizardForm.TasksList.Top := WizardForm.SelectTasksLabel.Top +
    WizardForm.SelectTasksLabel.Height + ScaleY(8);
  WizardForm.TasksList.Height := WizardForm.SelectTasksPage.ClientHeight -
    WizardForm.TasksList.Top;
  CliResultsPage := CreateOutputMsgMemoPage(wpInstalling, CustomMessage('CliResults'),
    'FileNest', CustomMessage('CliNext'), '');
end;

procedure SetupCli(const TaskName, Provider, DisplayName: String);
var
  FileName, Args, MessageText, Status: String;
  Data: AnsiString;
  ExitCode, Size: Integer;
  Started, Succeeded, Retry: Boolean;
begin
  if not WizardIsTaskSelected(TaskName) or not CliTaskAvailable(TaskName) then begin
    Log('FileNest CLI ' + Provider + ': skipped');
    Exit;
  end;

  repeat
    ReportNumber := ReportNumber + 1;
    FileName := ExpandConstant('{tmp}\FileNest-') + Provider + '-' +
      IntToStr(ReportNumber) + '.txt';
    Args := '--install-cli ' + Provider + ' "' + FileName + '"';
    WizardForm.StatusLabel.Caption := FmtMessage(CustomMessage('CliPreparing'), [DisplayName]);
    Started := Exec(ExpandConstant('{app}\FileNest.exe'), Args,
      ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ExitCode);
    Succeeded := Started and (ExitCode = 0);
    if Started then
      Log('FileNest CLI ' + Provider + ': exit=' + IntToStr(ExitCode))
    else
      Log('FileNest CLI ' + Provider + ': launch-error=' + IntToStr(ExitCode));

    MessageText := '';
    if Started and FileSize(FileName, Size) then
      if (Size > 0) and (Size <= 4096) then
        if LoadStringFromFile(FileName, Data) then
          MessageText := Trim(Utf8Decode(Data));
    if (MessageText = '') and not Succeeded then
      MessageText := CustomMessage('CliNoDetail');
    if MessageText <> '' then Log('FileNest CLI ' + Provider + ': ' + MessageText);
    if ActiveLanguage = 'en' then begin
      { The helper provides safe technical details in Korean. Preserve them in the log
        while presenting English next steps and the verified version to English users. }
      if Succeeded then begin
        Size := Pos(' · ', MessageText);
        if Size > 1 then MessageText := Copy(MessageText, 1, Size - 1)
        else MessageText := '';
      end else if Provider = 'codex' then
        MessageText := FmtMessage(CustomMessage('CliRepair'), ['OpenAI.Codex'])
      else
        MessageText := FmtMessage(CustomMessage('CliRepair'), ['Anthropic.ClaudeCode']);
    end;
    Retry := False;
    if (not Succeeded) and (not WizardSilent) then
      Retry := MsgBox(FmtMessage(CustomMessage('CliRetry'), [DisplayName, MessageText]),
        mbInformation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  until not Retry;

  if Succeeded then Status := CustomMessage('CliReady')
  else Status := CustomMessage('CliIncomplete');
  CliSummary := CliSummary + DisplayName + ' — ' + Status + #13#10;
  if MessageText <> '' then CliSummary := CliSummary + MessageText + #13#10;
  CliSummary := CliSummary + #13#10;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    SetupCli('codexcli', 'codex', 'Codex CLI');
    SetupCli('claudecli', 'claude', 'Claude Code');
    if CliSummary <> '' then
      CliResultsPage.RichEditViewer.Lines.Text := Trim(CliSummary);
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = CliResultsPage.ID) and (CliSummary = '');
end;

function InstallId(Param: String): String;
begin
  Result := '{8023328A-81D8-4C6F-A907-AD61E70B5F08}' + TestSuffix;
end;

function MenuGroup(Param: String): String;
begin
  Result := 'FileNest' + TestSuffix;
end;
