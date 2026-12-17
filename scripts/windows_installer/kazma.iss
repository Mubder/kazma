; Kazma's Windows installer (Inno Setup 6), REMAINING 2.7.
;
; It installs Kazma without git or a terminal: the files of the release's
; source archive (kazma-<version>.tar.gz, the archive every release signs),
; laid down by build.py together with the release-install marker
; (.kazma-release.json, kazma_cli/release_tree.py), then setup.cmd, the same
; setup a clone runs, in a window that shows its progress. `kazma update`
; updates the folder from the next release's signed archive.
;
; Built by scripts/windows_installer/build.py (it passes the defines below);
; never edit a define here. Signing is the release workflow's
; (.github/workflows/release.yml, job windows-installer): the installer is
; signed there once a signing account is configured, and is unsigned until
; then.
;
; Saved as UTF-8 with a byte-order mark: Inno Setup reads the Arabic of the
; projects-folder page right only then.

#ifndef AppVersion
  #error Build with scripts/windows_installer/build.py
#endif

[Setup]
; One id for every version: a new installer replaces the old one in
; Settings > Apps instead of adding a second entry.
AppId={{9C64B6AC-4F23-48DB-B198-5E4896430379}
AppName=Kazma
AppVersion={#AppVersion}
AppVerName=Kazma {#AppVersion}
AppPublisher=Kazma
AppPublisherURL=https://kazma.ai
AppSupportURL=https://github.com/KazmaAI/kazma/issues
AppUpdatesURL=https://github.com/KazmaAI/kazma/releases
AppCopyright=MIT License
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Kazma setup
; Kazma keeps its data beside its files (kazma-data) and the person runs it,
; so it goes where a person's programs go, never Program Files.
DefaultDirName={localappdata}\Programs\Kazma
DisableProgramGroupPage=yes
DefaultGroupName=Kazma
; Setup installs system parts (WSL, Docker's engine, the service): it needs
; administrator rights, asked for once, here.
PrivilegesRequired=admin
UsedUserAreasWarning=no
ArchitecturesAllowed=x64compatible arm64
ArchitecturesInstallIn64BitMode=x64compatible arm64
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename=kazma-{#AppVersion}-windows-setup
SetupIconFile=kazma.ico
UninstallDisplayIcon={app}\kazma.ico
UninstallDisplayName=Kazma
LicenseFile={#SourceDir}\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Kazma's own files are replaced while its server may run (as git does);
; setup.cmd then holds and restarts it.
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; The last file runs setup (AfterInstall): Inno Setup asks NeedRestart before
; ssPostInstall, so setup run from ssPostInstall could never ask for the WSL
; restart (the first VM drill, 2026-11-16: "Need to restart Windows? No").
Source: "kazma.ico"; DestDir: "{app}"; Flags: ignoreversion; AfterInstall: RunKazmaSetup

[Icons]
Name: "{group}\Kazma"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m kazma_cli open"; WorkingDir: "{app}"; IconFilename: "{app}\kazma.ico"; Comment: "Open Kazma in your browser"
Name: "{group}\Update Kazma"; Filename: "{cmd}"; Parameters: "/k """"{app}\.venv\Scripts\python.exe"" -m kazma_cli update"""; WorkingDir: "{app}"; IconFilename: "{app}\kazma.ico"; Comment: "Install the newest signed release"
Name: "{group}\Finish or repair Kazma setup"; Filename: "{app}\setup.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\kazma.ico"; Comment: "Run Kazma's setup again: it continues where it stopped"
Name: "{group}\Kazma documentation"; Filename: "https://kazma.ai/docs/"
Name: "{autodesktop}\Kazma"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m kazma_cli open"; WorkingDir: "{app}"; IconFilename: "{app}\kazma.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Put a Kazma shortcut on the desktop"; Flags: unchecked

[UninstallRun]
; `kazma uninstall` takes off what setup put on (the service, its tasks,
; Kazma's containers and engine, .venv) and keeps the data: kazma-data and
; .env stay in {app} unless the owner removes them.
Filename: "{app}\.venv\Scripts\python.exe"; Parameters: "-m kazma_cli uninstall --yes"; WorkingDir: "{app}"; Flags: waituntilterminated; RunOnceId: "KazmaUninstall"; Check: KazmaEnvironmentExists

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.kazma\update"

[Code]
const
  // embedding_profiles.LIGHT_BELOW_RAM_GB (8.5 GB) in tenths of a GB, and
  // LIGHT_BELOW_CORES: below them the installer suggests the Light model
  // (tests/test_memory_model_setup.py holds them to the Python ones).
  LightBelowRamTenths = 85;
  LightBelowCores = 4;

type
  // Windows' MEMORYSTATUSEX (GlobalMemoryStatusEx).
  TMemoryStatusEx = record
    dwLength: DWORD;
    dwMemoryLoad: DWORD;
    ullTotalPhys: Int64;
    ullAvailPhys: Int64;
    ullTotalPageFile: Int64;
    ullAvailPageFile: Int64;
    ullTotalVirtual: Int64;
    ullAvailVirtual: Int64;
    ullAvailExtendedVirtual: Int64;
  end;

var
  ModePage: TInputOptionWizardPage;
  WorkspacePage: TInputDirWizardPage;
  MemoryPage: TWizardPage;
  StandardButton, LightButton: TNewRadioButton;
  RestartAfter: Boolean;

function GlobalMemoryStatusEx(var lpBuffer: TMemoryStatusEx): BOOL;
  external 'GlobalMemoryStatusEx@kernel32.dll stdcall';

function KazmaEnvironmentExists(): Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\.venv\Scripts\python.exe'));
end;

// ── The memory model: Standard or Light (kazma_core.memory.embedding_profiles) ──
// The page says what each model costs and loses and which suits this PC, in
// English and Arabic, as `kazma setup install` does; the choice goes to
// setup.cmd as -MemoryModel on a first install only (an upgrade keeps the
// model it has: Settings -> Memory -> Model size changes it). A silent
// install keeps Standard: only a person chooses Light here.

// The memory model's words, equal to kazma_core.memory.embedding_profiles'
// EXPLANATION, SUGGESTIONS and NAMES (tests/test_memory_model_setup.py reads
// them here): the paragraph every setup path says, in English and Arabic.
function MemoryWords(const Key: String): String;
begin
  Result := '';
  if Key = 'explanation.en' then
    Result := 'Memory model: Kazma remembers your conversations and finds what they are about with a model that ' +
      'runs on this computer. Standard ({standard_label}) finds the most, in English and in Arabic; it ' +
      'needs about {standard_ram} of RAM and a {standard_disk} download. Light ({light_label}) needs ' +
      'about {light_ram} of RAM and a {light_disk} download, but it finds somewhat fewer memories, most ' +
      'of all in Arabic, and shows more unrelated ones beside them. You can change it later in Settings ' +
      '→ Memory → Model size; the memories kept by then are redone with the new model. {suggestion}'
  else if Key = 'explanation.ar' then
    Result := 'نموذج الذاكرة: تتذكّر كاظمه محادثاتك وتجد ما تدور حوله بنموذج يعمل على هذا الجهاز. القياسي ' +
      '({standard_label}) يجد أكثر، بالإنجليزية وبالعربية، ويحتاج نحو {standard_ram} من الذاكرة ' +
      'العشوائية (RAM) وتنزيل {standard_disk}. والخفيف ({light_label}) يحتاج نحو {light_ram} من الذاكرة ' +
      'العشوائية وتنزيل {light_disk}، لكنه يجد ذكريات أقل قليلًا، ولا سيما بالعربية، ويُظهر معها ذكريات ' +
      'لا صلة لها أكثر. يمكنك تغييره لاحقًا من الإعدادات ← الذاكرة ← حجم النموذج، وتُعاد حينها معالجة ' +
      'الذكريات المحفوظة بالنموذج الجديد. {suggestion}'
  else if Key = 'suggestion.low_ram.en' then
    Result := 'Suggested for this PC: {name}. It has {ram} of memory, and the standard model needs about {need} ' +
      'of it.'
  else if Key = 'suggestion.low_ram.ar' then
    Result := 'المقترح لهذا الجهاز: {name}. ذاكرته {ram}، والنموذج القياسي يحتاج منها نحو {need}.'
  else if Key = 'suggestion.no_gpu_few_cores.en' then
    Result := 'Suggested for this PC: {name}. It has no graphics card the model can use, and its processor core ' +
      'count is {cores}, so the standard model would be slow here.'
  else if Key = 'suggestion.no_gpu_few_cores.ar' then
    Result := 'المقترح لهذا الجهاز: {name}. لا بطاقة رسوميات فيه يستطيع النموذج استخدامها، وعدد أنوية معالجه ' +
      '{cores}، فسيكون النموذج القياسي بطيئًا عليه.'
  else if Key = 'suggestion.enough.en' then
    Result := 'Suggested for this PC: {name}. It has {ram} of memory, enough for the standard model.'
  else if Key = 'suggestion.enough.ar' then
    Result := 'المقترح لهذا الجهاز: {name}. ذاكرته {ram}، وهي تكفي النموذج القياسي.'
  else if Key = 'suggestion.unknown.en' then
    Result := 'This PC''s memory could not be read, so nothing is suggested: Standard is the default.'
  else if Key = 'suggestion.unknown.ar' then
    Result := 'تعذّرت قراءة ذاكرة هذا الجهاز، فلا اقتراح: القياسي هو الافتراضي.'
  else if Key = 'name.standard.en' then
    Result := 'Standard (best quality)'
  else if Key = 'name.standard.ar' then
    Result := 'قياسي (أفضل جودة)'
  else if Key = 'name.light.en' then
    Result := 'Light (for smaller PCs)'
  else if Key = 'name.light.ar' then
    Result := 'خفيف (للأجهزة الأصغر)'
  else if Key = 'gb.en' then
    Result := '{size} GB'
  else if Key = 'gb.ar' then
    Result := '{size} غيغابايت';
end;

// A size with its unit, in Lang (embedding_profiles.GB).
function GbText(const Size, Lang: String): String;
begin
  Result := MemoryWords('gb.' + Lang);
  StringChangeEx(Result, '{size}', Size, True);
end;

// The measured figures the words name (embedding_profiles.PROFILES), sizes whole.
procedure MemoryFigures(var S: String; const Lang: String);
begin
  StringChangeEx(S, '{standard_label}', 'bge-m3', True);
  StringChangeEx(S, '{light_label}', 'IBM Granite 97M', True);
  StringChangeEx(S, '{standard_ram}', GbText('2.4', Lang), True);
  StringChangeEx(S, '{standard_disk}', GbText('4.6', Lang), True);
  StringChangeEx(S, '{light_ram}', GbText('1.2', Lang), True);
  StringChangeEx(S, '{light_disk}', GbText('0.22', Lang), True);
  StringChangeEx(S, '{need}', GbText('2.4', Lang), True);
end;

// This PC's RAM in tenths of a GB, rounded as the Python suggestion rounds
// it (one decimal); 0 when Windows cannot say. dwLength is the record's
// size: two 32-bit and seven 64-bit numbers.
function RamTenths(): Int64;
var
  Status: TMemoryStatusEx;
  MB: Int64;
begin
  Result := 0;
  Status.dwLength := 64;
  if GlobalMemoryStatusEx(Status) then
  begin
    MB := Status.ullTotalPhys div 1048576;
    Result := (MB * 10 + 512) div 1024;
  end;
end;

// embedding_profiles.suggest_profile's rule on Windows, where PyPI's
// PyTorch runs on the processor only (no graphics card helps).
function MemoryReason(Tenths: Int64; Cores: Integer): String;
begin
  if Tenths <= 0 then
    Result := 'unknown'
  else if Tenths < LightBelowRamTenths then
    Result := 'low_ram'
  else if (Cores > 0) and (Cores < LightBelowCores) then
    Result := 'no_gpu_few_cores'
  else
    Result := 'enough';
end;

function TenthsText(Tenths: Int64): String;
begin
  if Tenths mod 10 = 0 then
    Result := IntToStr(Tenths div 10)
  else
    Result := IntToStr(Tenths div 10) + '.' + IntToStr(Tenths mod 10);
end;

function MemoryExplanation(const Lang, Reason: String; Tenths: Int64; Cores: Integer): String;
var
  Suggested, Suggestion: String;
begin
  if (Reason = 'low_ram') or (Reason = 'no_gpu_few_cores') then
    Suggested := 'light'
  else
    Suggested := 'standard';
  Suggestion := MemoryWords('suggestion.' + Reason + '.' + Lang);
  StringChangeEx(Suggestion, '{name}', MemoryWords('name.' + Suggested + '.' + Lang), True);
  StringChangeEx(Suggestion, '{ram}', GbText(TenthsText(Tenths), Lang), True);
  StringChangeEx(Suggestion, '{cores}', IntToStr(Cores), True);
  MemoryFigures(Suggestion, Lang);
  Result := MemoryWords('explanation.' + Lang);
  MemoryFigures(Result, Lang);
  StringChangeEx(Result, '{suggestion}', Suggestion, True);
end;

procedure CreateMemoryPage(AfterID: Integer);
var
  Memo: TNewMemo;
  Tenths: Int64;
  Cores: Integer;
  Reason: String;
begin
  Tenths := RamTenths();
  Cores := StrToIntDef(GetEnv('NUMBER_OF_PROCESSORS'), 0);
  Reason := MemoryReason(Tenths, Cores);
  MemoryPage := CreateCustomPage(AfterID, 'Memory model / نموذج الذاكرة',
    'Standard or Light / قياسي أم خفيف');
  Memo := TNewMemo.Create(MemoryPage);
  Memo.Parent := MemoryPage.Surface;
  Memo.Left := 0;
  Memo.Top := 0;
  Memo.Width := MemoryPage.SurfaceWidth;
  Memo.Height := MemoryPage.SurfaceHeight - ScaleY(52);
  Memo.ReadOnly := True;
  Memo.ScrollBars := ssVertical;
  Memo.WordWrap := True;
  Memo.Text := MemoryExplanation('en', Reason, Tenths, Cores) + #13#10#13#10 +
    MemoryExplanation('ar', Reason, Tenths, Cores);
  StandardButton := TNewRadioButton.Create(MemoryPage);
  StandardButton.Parent := MemoryPage.Surface;
  StandardButton.Left := 0;
  StandardButton.Top := Memo.Top + Memo.Height + ScaleY(8);
  StandardButton.Width := MemoryPage.SurfaceWidth;
  StandardButton.Caption := MemoryWords('name.standard.en') + ' / ' + MemoryWords('name.standard.ar');
  LightButton := TNewRadioButton.Create(MemoryPage);
  LightButton.Parent := MemoryPage.Surface;
  LightButton.Left := 0;
  LightButton.Top := StandardButton.Top + StandardButton.Height + ScaleY(4);
  LightButton.Width := MemoryPage.SurfaceWidth;
  LightButton.Caption := MemoryWords('name.light.en') + ' / ' + MemoryWords('name.light.ar');
  // The suggestion is picked for a person; a silent install keeps Standard.
  LightButton.Checked := ((Reason = 'low_ram') or (Reason = 'no_gpu_few_cores')) and not WizardSilent();
  StandardButton.Checked := not LightButton.Checked;
end;

// setup.cmd's -MemoryModel: the page's choice, on a first install only (an
// upgrade keeps the model it has; the page is not shown: ShouldSkipPage).
function MemoryModelArgument(): String;
begin
  Result := '';
  if KazmaEnvironmentExists() then
    exit;
  if LightButton.Checked then
    Result := ' -MemoryModel Light'
  else
    Result := ' -MemoryModel Standard';
end;

procedure InitializeWizard();
begin
  ModePage := CreateInputOptionPage(wpSelectDir,
    'How to install Kazma', 'Express or Full',
    'Express installs the everyday parts: chat, memory, documents, the web pages and Kazma as a service ' +
    'that starts with Windows, with private web search and the memory graph where this computer can run ' +
    'containers. Full installs every part, PostgreSQL among them. Run "Finish or repair Kazma setup" later ' +
    'to add parts.',
    True, False);
  ModePage.Add('Express (recommended)');
  ModePage.Add('Full');
  ModePage.SelectedValueIndex := 0;
  // The projects folder (kazma_core.workspace.projects_folder): where Kazma
  // creates and clones your projects, never inside its install. Browse
  // changes it; the setting is workspace.home, and `kazma setup workspace`
  // or the Workspace page changes it later.
  WorkspacePage := CreateInputDirPage(ModePage.ID,
    'Your projects folder', 'Where Kazma creates and clones your projects',
    'Kazma''s workspace is the folder where it creates and clones your projects. ' +
    'It must be outside Kazma''s own install.' + #13#10 +
    'مساحة عمل كاظمه هي المجلد الذي تُنشئ فيه مشاريعك وتستنسخها إليه. ' +
    'ويجب أن يكون خارج مجلد تثبيت كاظمه نفسها.' + #13#10#13#10 +
    'Press Browse to choose another folder. / اضغط Browse لاختيار مجلد آخر.',
    False, 'kazma-workspace');
  WorkspacePage.Add('Projects folder / مجلد المشاريع:');
  WorkspacePage.Values[0] := ExpandConstant('{%USERPROFILE}\kazma-workspace');
  CreateMemoryPage(WorkspacePage.ID);
end;

function SameOrInside(const Path, Folder: String): Boolean;
var
  P, F: String;
begin
  P := Lowercase(AddBackslash(ExpandFileName(Path)));
  F := Lowercase(AddBackslash(ExpandFileName(Folder)));
  Result := Pos(F, P) = 1;
end;

// The rule of kazma_core.workspace.projects_folder.path_problem as far as
// the installer can tell before Kazma exists: never the top of a drive,
// never inside the install folder (its kazma-data too), never holding it.
function WorkspaceRefusal(const Folder, AppDir: String): String;
begin
  Result := '';
  if Length(AddBackslash(ExpandFileName(Folder))) <= 3 then
    Result := 'It must be a folder, not the top of a drive. / يجب أن يكون مجلدًا، لا جذر قرص كامل.'
  else if SameOrInside(Folder, AppDir) then
    Result := 'It is inside Kazma''s own install (' + AppDir + '): Kazma''s tools would work in its running code. / ' +
      'إنه داخل مجلد تثبيت كاظمه نفسها: ستعمل أدوات كاظمه داخل شيفرتها العاملة.'
  else if SameOrInside(AppDir, Folder) then
    Result := 'Kazma''s own install (' + AppDir + ') is inside it. / مجلد تثبيت كاظمه نفسها موجود داخله.';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Why: String;
begin
  Result := True;
  if CurPageID = WorkspacePage.ID then
  begin
    Why := WorkspaceRefusal(WorkspacePage.Values[0], WizardDirValue());
    if Why <> '' then
    begin
      SuppressibleMsgBox(WorkspacePage.Values[0] + ' cannot be Kazma''s projects folder: ' + Why,
        mbError, MB_OK, IDOK);
      Result := False;
    end;
  end;
end;

// An upgrade (Kazma's environment is already there) keeps the projects
// folder chosen before (the setting workspace.home) and the memory model it
// has: neither page is shown, and setup is not told a choice that would
// replace them.
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := ((PageID = WorkspacePage.ID) or (PageID = MemoryPage.ID)) and KazmaEnvironmentExists();
end;

// setup.cmd's -WorkspaceFolder: the folder chosen on the page, quoted, with
// no trailing backslash (before the closing quote it would escape it). Only
// on a first install: an upgrade passes none (ShouldSkipPage).
function WorkspaceArgument(): String;
begin
  Result := '';
  if not KazmaEnvironmentExists() then
    Result := ' -WorkspaceFolder "' + RemoveBackslashUnlessRoot(WorkspacePage.Values[0]) + '"';
end;

function SetupMode(): String;
begin
  if ModePage.SelectedValueIndex = 1 then
    Result := 'full'
  else
    Result := 'express';
end;

procedure RunKazmaSetup();
var
  ResultCode: Integer;
  App, Params: String;
begin
  App := ExpandConstant('{app}');
  // setup.cmd in a window of its own, so its progress shows: uv, Python,
  // Kazma's packages, then `kazma setup install`. -NoElevate: this installer
  // already runs as administrator. -WorkspaceFolder: the projects folder the
  // page chose (kept as the setting workspace.home), and -MemoryModel the
  // memory model, on a first install only.
  Params := '/c ""' + App + '\setup.cmd" -Mode ' + SetupMode() + ' -Yes -NoElevate' + WorkspaceArgument() +
    MemoryModelArgument() + '"';
  WizardForm.StatusLabel.Caption := 'Setting Kazma up (a window shows each step)...';
  if not Exec(ExpandConstant('{cmd}'), Params, App, SW_SHOW, ewWaitUntilTerminated, ResultCode) then
  begin
    // Suppressible: a silent install (/SUPPRESSMSGBOXES) answers it itself. A
    // plain MsgBox waits for a click nobody can give (the VM drill hung on one).
    SuppressibleMsgBox('Kazma''s setup could not start (' + SysErrorMessage(ResultCode) + '). ' +
      'Run "Finish or repair Kazma setup" from the Start menu.', mbError, MB_OK, IDOK);
    exit;
  end;
  if ResultCode = 3 then
  begin
    // Windows must restart (WSL) before the container parts: setup goes on
    // by itself at the next sign-in (kazma_cli.install EXIT_RESTART).
    RegWriteStringValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\RunOnce',
      'KazmaSetup', '"' + App + '\setup.cmd" -Mode ' + SetupMode() + ' -Yes');
    RestartAfter := True;
  end
  else if ResultCode <> 0 then
    SuppressibleMsgBox('Kazma is installed, but not every part of it yet. Run "Finish or repair Kazma setup" ' +
      'from the Start menu: it continues where it stopped. What happened is in ' + App + '\.kazma\install.log',
      mbInformation, MB_OK, IDOK);
end;

function NeedRestart(): Boolean;
begin
  Result := RestartAfter;
end;
