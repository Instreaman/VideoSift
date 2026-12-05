# Invoked in a fresh, non-administrator Windows profile with outbound traffic blocked.
param([Parameter(Mandatory)][string]$Kit,[Parameter(Mandatory)][string]$Log,[Parameter(Mandatory)][ipaddress]$ControlAddress)
$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Start-Transcript -LiteralPath $Log
function Assert($condition, [string]$message) {
    if (-not $condition) { throw $message }
}
function Install([string]$version, [bool]$expectSuccess = $true) {
    Write-Output "Checking installer $version (expected success: $expectSuccess)"
    $path = Join-Path $Kit "VideoSift-$version-win-x64.exe"
    $hash = (Get-Content -LiteralPath ($path + '.sha256') -Raw).Split(' ')[0]
    Assert ((Get-FileHash -LiteralPath $path).Hash -eq $hash) 'Installer hash mismatch'
    $setupLog = Join-Path (Split-Path $Log) 'setup.log'
    $p = Start-Process -FilePath $path -ArgumentList ('/SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG="{0}"' -f $setupLog) -Wait -PassThru
    Assert (($p.ExitCode -eq 0) -eq $expectSuccess) "Unexpected installer result $($p.ExitCode)"
}
function RunCli($cli, [string[]]$Arguments) {
    $lines = & $cli @Arguments
    if ($LASTEXITCODE) { throw "Installed CLI failed ($LASTEXITCODE)" }
    $lines | ForEach-Object { $_ | ConvertFrom-Json }
}
function Get-InstalledManifest([string]$version) {
    $folder = Join-Path $root "versions\$version"
    $paths = @(
        foreach ($relative in $payload) { Join-Path $folder $relative }
        $shortcut
        Join-Path $programs 'VideoSift\Uninstall VideoSift.lnk'
        (Get-ItemProperty -LiteralPath $key).UninstallString.Trim('"')
        # Inno also owns its generated uninstall data and message files.
        (Get-ChildItem -LiteralPath $root -File -Force).FullName
    )
    foreach ($path in $paths) {
        Assert (Test-Path -LiteralPath $path -PathType Leaf) "Missing installed file: $path"
    }
    return $paths
}
function Assert-Uninstalled([string[]]$paths) {
    $unique = @($paths | Sort-Object -Unique)
    foreach ($path in $unique) {
        Assert (-not (Test-Path -LiteralPath $path)) "Installed file remains: $path"
    }
    Assert (-not (Test-Path -LiteralPath $key)) 'Uninstall registration remains'
    Write-Output "Verified removal of $($unique.Count) manifest entries"
}
try {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    Assert (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) 'Test needs a standard user'
    $probe = [Net.Sockets.TcpClient]::new()
    try {
        try { [void]$probe.ConnectAsync($ControlAddress,443).Wait(4000) } catch [System.AggregateException] { }
        Assert (-not $probe.Connected) 'Standard user unexpectedly reached the runner control endpoint'
    } finally { $probe.Dispose() }
    Write-Output 'Confirmed outbound connection blocked for the standard user'
    # Secondary logon can inherit the launcher environment. Resolve the
    # disposable account's profile by SID before expanding user shell paths.
    $sid = $principal.Identity.User.Value
    Assert ($principal.Identity.Name.Split('\')[-1] -cmatch '^VS[0-9a-f]{10}$') 'Expected the disposable CI account'
    $profileKey = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid"
    $env:USERPROFILE = (Get-ItemProperty -LiteralPath $profileKey).ProfileImagePath
    Assert (Test-Path -LiteralPath $env:USERPROFILE -PathType Container) 'Missing standard-user profile'
    $env:LOCALAPPDATA = Join-Path $env:USERPROFILE 'AppData\Local'
    $env:APPDATA = Join-Path $env:USERPROFILE 'AppData\Roaming'
    $programs = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
    # Explorer normally registers these locations at first interactive login.
    # Provision only the new account's hive, leaving the runner account alone.
    $explorer = "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows\CurrentVersion\Explorer"
    $folders = @{
        'Local AppData' = $env:LOCALAPPDATA
        'AppData' = $env:APPDATA
        'Start Menu' = Split-Path $programs
        'Programs' = $programs
        'Desktop' = Join-Path $env:USERPROFILE 'Desktop'
    }
    foreach ($dir in $folders.Values) { [void][IO.Directory]::CreateDirectory($dir) }
    foreach ($subkey in @('User Shell Folders','Shell Folders')) {
        $path = Join-Path $explorer $subkey
        if (-not (Test-Path -LiteralPath $path)) { [void](New-Item -Path $path -Force) }
        foreach ($folder in $folders.GetEnumerator()) {
            $kind = if ($subkey -eq 'User Shell Folders') { 'ExpandString' } else { 'String' }
            [void](New-ItemProperty -LiteralPath $path -Name $folder.Key -Value $folder.Value -PropertyType $kind -Force)
        }
    }
    $env:TEMP = [IO.Directory]::CreateDirectory((Join-Path $env:LOCALAPPDATA 'Temp')).FullName
    $env:TMP = $env:TEMP
    $env:PATH = "$env:SystemRoot\system32;$env:SystemRoot"
    Assert (-not (Get-Command python,ffmpeg,dotnet -ErrorAction SilentlyContinue)) 'Development tools unexpectedly available'
    $env:DOTNET_ROOT = Join-Path $env:TEMP 'unavailable-dotnet'
    $root = Join-Path $env:LOCALAPPDATA 'Programs\VideoSift'
    $prefs = Join-Path $env:LOCALAPPDATA 'VideoSift'
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\VideoSift.Desktop_is1'
    $shortcut = Join-Path $programs 'VideoSift\VideoSift.lnk'
    $userPath = [Environment]::GetEnvironmentVariable('PATH','User')
    Assert (-not ((Test-Path $root) -or (Test-Path $prefs) -or (Test-Path $key))) 'Profile has existing installation'
    $v1 = Join-Path $prefs 'settings.v1.json'
    $v2 = Join-Path $prefs 'settings.v2.json'
    $current = '0.1.1'
    $cli = Join-Path $root "versions\$current\videosift.exe"
    $oldCli = Join-Path $root 'versions\0.0.1\videosift.exe'
    $payload = Get-Content -LiteralPath (Join-Path $Kit 'payload-files.json') -Raw | ConvertFrom-Json
    foreach ($required in @('videosift.exe','desktop\coreclr.dll','worker\main.py','notices\inventory.json')) {
        Assert ($payload -contains $required) "Missing acceptance payload entry: $required"
    }
    Install $current
    $freshManifest = Get-InstalledManifest $current
    $original = Join-Path $env:TEMP 'original video.mp4'
    [IO.File]::WriteAllBytes($original, [Text.Encoding]::ASCII.GetBytes('abc'))
    $identity = RunCli $cli @('video-id','--',$original)
    Assert ($identity.video_id -eq 'video_6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85') 'Original video identity mismatch'
    $fresh = Get-Content $v2 -Raw | ConvertFrom-Json
    Assert ($fresh.schema_version -eq 2 -and $fresh.storage.directory -eq 'tasks') 'Fresh settings incorrect'
    Assert ((@(RunCli $cli @('--config',$v2,'run'))[-1]).state -eq 'succeeded') 'Fresh offline run failed'
    $firstRemove = (Get-ItemProperty $key).UninstallString.Trim('"')
    $p = Start-Process $firstRemove -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru
    Assert ($p.ExitCode -eq 0 -and (Test-Path $v2)) 'Fresh uninstall failed'
    Assert-Uninstalled $freshManifest
    # Reset only this fixture's newly generated settings to model a first-generation install.
    [IO.File]::Delete($v2)
    Install '0.0.1'
    $legacyManifest = Get-InstalledManifest '0.0.1'
    Assert ((Get-ItemProperty $key).DisplayVersion -eq '0.0.1') 'Missing old installation'
    [void][IO.Directory]::CreateDirectory((Join-Path $prefs 'custom store'))
    [IO.File]::WriteAllText($v1, '{"schema_version":1,"data_dir":"custom store"}')
    $original = (Get-FileHash $v1).Hash
    $job = @(RunCli $oldCli @('--config',$v1,'run'))[-1]
    Assert ($job.state -eq 'succeeded') 'Legacy offline task failed'
    $id = [string]$job.task_id
    $before = (RunCli $oldCli @('--config',$v1,'result',$id)).summary
    Assert ($before.StartsWith('Mock summary:')) 'Expected the stored Mock summary'
    [IO.File]::WriteAllText($v2,'{"schema_version":99,"storage":{"directory":"custom store"}}')
    $future = (Get-FileHash $v2).Hash
    Install $current $false
    Assert (((Get-FileHash $v2).Hash -eq $future) -and (Get-ItemProperty $key).DisplayVersion -eq '0.0.1') 'Failed upgrade changed existing state'
    Assert ((RunCli $oldCli @('--config',$v1,'result',$id)).summary -ceq $before) 'Failed upgrade damaged the legacy result'
    [IO.File]::Delete($v2)
    Install $current
    Assert ((Get-ItemProperty $key).DisplayVersion -eq $current) 'Upgrade registration failed'
    $config = Get-Content $v2 -Raw | ConvertFrom-Json
    Assert ($config.schema_version -eq 2 -and $config.storage.directory -eq 'custom store') 'Incorrect migrated settings'
    Assert ((Get-FileHash $v1).Hash -eq $original) 'Migration overwrote legacy settings'
    Assert ((RunCli $cli @('--config',$v2,'result',$id)).summary -ceq $before) 'Upgrade lost the stored result'
    $saved = (Get-FileHash $v2).Hash
    Install $current
    Assert ((Get-FileHash $v2).Hash -eq $saved) 'Repeat install rewrote settings'
    $folder = Split-Path $cli
    $shell = New-Object -ComObject WScript.Shell
    Assert ((Test-Path $shortcut) -and $shell.CreateShortcut($shortcut).TargetPath -eq (Join-Path $folder 'desktop\VideoSift.Desktop.exe')) 'Wrong current-user shortcut'
    Assert ([Environment]::GetEnvironmentVariable('PATH','User') -ceq $userPath) 'Installer modified PATH'
    Assert (-not (Test-Path ($key.Replace('HKCU:', 'HKLM:')))) 'Machine-wide uninstall registration found'
    Assert (Test-Path (Join-Path $folder 'notices\inventory.json')) 'Missing third-party inventory'
    Assert (Test-Path (Join-Path $folder 'worker\main.py')) 'Missing Worker entry point'
    $gui = Start-Process (Join-Path $folder 'desktop\VideoSift.Desktop.exe') -PassThru
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(30)
        do {
            Start-Sleep -Milliseconds 250
            $gui.Refresh()
            Assert (-not $gui.HasExited) 'Installed desktop exited during startup'
        } until ($gui.MainWindowHandle -ne 0 -or [DateTime]::UtcNow -gt $deadline)
        Assert ($gui.MainWindowHandle -ne 0) 'Installed desktop did not open a native window'
        $clr = @($gui.Modules | Where-Object ModuleName -eq 'coreclr.dll')
        Assert ($clr.Count -eq 1 -and $clr[0].FileName -eq (Join-Path $folder 'desktop\coreclr.dll')) 'Desktop used an unexpected runtime'
    } finally {
        if (-not $gui.HasExited) { $gui.Kill(); $gui.WaitForExit() }
        $gui.Dispose()
    }
    $remove = (Get-ItemProperty $key).UninstallString.Trim('"')
    $upgradeManifest = $legacyManifest + @(Get-InstalledManifest $current)
    $p = Start-Process $remove -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru
    Assert ($p.ExitCode -eq 0 -and -not (Test-Path $key)) 'Uninstall registration remains'
    Assert-Uninstalled $upgradeManifest
    Assert ((Get-FileHash $v1).Hash -eq $original) 'Legacy settings removed or changed'
    Assert ((Get-FileHash $v2).Hash -eq $saved -and (Test-Path (Join-Path $prefs 'custom store\tasks.sqlite3'))) 'User data removed'
    Install '0.0.1'
    Assert ((RunCli $oldCli @('--config',$v1,'result',$id)).summary -ceq $before) 'Offline reinstall failed to recover the stored result'
    Write-Output 'PASS: standard token, install, rejected future config, upgrade, idempotence, offline Mock and existing result, bundled desktop runtime, uninstall, offline rollback.'
} catch {
    Write-Output $_.Exception.Message
    Write-Output $_.InvocationInfo.PositionMessage
    exit 1
} finally { Stop-Transcript }
