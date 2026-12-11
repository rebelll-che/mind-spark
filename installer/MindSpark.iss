#define AppName "Mind Spark"
#define AppVersion "0.4.0"

#ifndef PayloadDir
  #define PayloadDir AddBackslash(SourcePath) + "..\.tmp\v0.4.0\final-dist\MindSpark"
#endif

#if !FileExists(AddBackslash(PayloadDir) + "_internal\corpus-package\index.db") || !FileExists(AddBackslash(PayloadDir) + "_internal\corpus-package\manifest.json")
  #error The PyInstaller payload must include the prebuilt corpus index and manifest.
#endif

[Setup]
AppId={{1F6BCF0B-E83B-40DA-9AC3-0C83E9D4B499}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
UninstallDisplayName={#AppName} {#AppVersion}
DefaultDirName={userpf}\MindSpark
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64os
ArchitecturesAllowed=x64os
MinVersion=10.0.22000
AppMutex=Local\MindSpark.v0.4.Desktop,Local\MindSpark.v0.4.Backend
CloseApplications=no
UninstallDisplayIcon={app}\MindSpark.exe
SetupIconFile=..\src\mind_spark\assets\app-icon.ico
VersionInfoVersion={#AppVersion}
OutputDir=..\.tmp\v0.4.0\installer
OutputBaseFilename=MindSpark-{#AppVersion}-win-x64-setup
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Messages]
UninstallAppRunningError=%1 正在运行。%n%n请先退出 Mind Spark，再点击“确定”继续卸载。
ConfirmUninstall=要卸载 %1 吗？%n%n卸载将移除 Mind Spark 程序及快捷方式；卸载完成后可选择是否一并删除本机对话、设置和 API Key。
WizardSelectTasks=快捷方式
SelectTasksDesc=选择是否创建桌面快捷方式。
SelectTasksLabel2=勾选后将在桌面创建 [name] 快捷方式。
ReadyMemoTasks=快捷方式：

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"

[Files]
Source: "{#PayloadDir}\MindSpark.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\MindSparkBackend.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PayloadDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Mind Spark"; Filename: "{app}\MindSpark.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Mind Spark"; Filename: "{app}\MindSpark.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Code]
procedure ClearMindSparkCredentials();
var
  ScriptPath: String;
  ScriptText: AnsiString;
  ResultCode: Integer;
begin
  ScriptPath := ExpandConstant('{tmp}\mindspark-clean-creds.ps1');
  ScriptText :=
    'Add-Type -TypeDefinition @"' + #13#10 +
    'using System;' + #13#10 +
    'using System.Runtime.InteropServices;' + #13#10 +
    'public static class MindSparkCredCleaner {' + #13#10 +
    '  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]' + #13#10 +
    '  struct CREDENTIAL {' + #13#10 +
    '    public uint Flags; public uint Type; public string TargetName; public string Comment;' + #13#10 +
    '    public long LastWritten; public uint CredentialBlobSize; public IntPtr CredentialBlob;' + #13#10 +
    '    public uint Persist; public uint AttributeCount; public IntPtr Attributes;' + #13#10 +
    '    public string TargetAlias; public string UserName;' + #13#10 +
    '  }' + #13#10 +
    '  [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]' + #13#10 +
    '  static extern bool CredEnumerateW(string filter, int flag, out int count, out IntPtr pCredentials);' + #13#10 +
    '  [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]' + #13#10 +
    '  static extern bool CredDeleteW(string target, uint type, int flags);' + #13#10 +
    '  [DllImport("advapi32.dll")]' + #13#10 +
    '  static extern void CredFree(IntPtr buffer);' + #13#10 +
    '  public static void Clean(string[] filters) {' + #13#10 +
    '    foreach (var f in filters) {' + #13#10 +
    '      int count; IntPtr ptr;' + #13#10 +
    '      if (!CredEnumerateW(f, 0, out count, out ptr)) continue;' + #13#10 +
    '      try {' + #13#10 +
    '        for (int i = 0; i < count; i++) {' + #13#10 +
    '          IntPtr itemPtr = Marshal.ReadIntPtr(ptr, i * IntPtr.Size);' + #13#10 +
    '          var cred = (CREDENTIAL)Marshal.PtrToStructure(itemPtr, typeof(CREDENTIAL));' + #13#10 +
    '          if (!string.IsNullOrEmpty(cred.TargetName)) CredDeleteW(cred.TargetName, cred.Type, 0);' + #13#10 +
    '        }' + #13#10 +
    '      } finally { CredFree(ptr); }' + #13#10 +
    '    }' + #13#10 +
    '  }' + #13#10 +
    '}' + #13#10 +
    '"@' + #13#10 +
    '[MindSparkCredCleaner]::Clean(@(''MindSpark:*'', ''api-key@MindSpark:*'', ''PersonaAtlas:*'', ''api-key@PersonaAtlas:*''))' + #13#10;
  if SaveStringToFile(ScriptPath, ScriptText, False) then
  begin
    try
      Exec(
        ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
        '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + ScriptPath + '"',
        '',
        SW_HIDE,
        ewWaitUntilTerminated,
        ResultCode
      );
    finally
      DeleteFile(ScriptPath);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
  begin
    if MsgBox(
      '是否同时删除本机的历史对话、设置和 API Key？'#13#10#13#10 +
      '选择“否”将保留这些数据，方便以后重新安装时继续使用。',
      mbConfirmation,
      MB_YESNO or MB_DEFBUTTON2
    ) = IDYES then
    begin
      DataDir := ExpandConstant('{localappdata}\MindSpark');
      if DirExists(DataDir) then
        DelTree(DataDir, True, True, True);
      ClearMindSparkCredentials();
    end;
  end;
end;
