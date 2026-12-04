[Setup]
AppId=VideoSift.Desktop
AppName=VideoSift
AppVersion={#PackageVersion}
AppPublisher=VideoSift contributors
DefaultDirName={localappdata}\Programs\VideoSift
DefaultGroupName=VideoSift
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
DisableProgramGroupPage=yes
DisableDirPage=yes
UninstallDisplayIcon={app}\versions\{#PackageVersion}\desktop\VideoSift.Desktop.exe
OutputDir={#Output}
OutputBaseFilename=VideoSift-{#PackageVersion}-win-x64
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=no

[Dirs]
Name: "{localappdata}\VideoSift\tasks"; Flags: uninsneveruninstall

[Files]
Source: "{#Payload}\*"; DestDir: "{app}\versions\{#PackageVersion}"; Flags: recursesubdirs ignoreversion
#ifdef LegacyFixture
Source: "settings.v1.json"; DestDir: "{localappdata}\VideoSift"; Flags: onlyifdoesntexist uninsneveruninstall
#else
Source: "{#Payload}\videosift.exe"; DestName: "prepare-config.exe"; Flags: dontcopy noencryption
#endif

[Icons]
Name: "{group}\VideoSift"; Filename: "{app}\versions\{#PackageVersion}\desktop\VideoSift.Desktop.exe"
Name: "{group}\Uninstall VideoSift"; Filename: "{uninstallexe}"

#ifndef LegacyFixture
[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ConfigDir: String;
  Code: Integer;
begin
  ConfigDir := ExpandConstant('{localappdata}\VideoSift');
  Result := 'Could not prepare the per-user configuration. Existing settings are retained.';
  if not ForceDirectories(ConfigDir) then Exit;
  ExtractTemporaryFile('prepare-config.exe');
  if Exec(ExpandConstant('{tmp}\prepare-config.exe'), 'prepare-config "' + ConfigDir + '"',
          '', SW_HIDE, ewWaitUntilTerminated, Code) then
    if Code = 0 then Result := '';
end;
#endif
