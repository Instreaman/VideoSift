# Runner-only harness. The installer itself never creates accounts or firewall rules.
param([Parameter(Mandatory)][string]$Output)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows') { throw 'Requires a disposable Windows runner' }
$name = 'VS' + [Guid]::NewGuid().ToString('N').Substring(0,10)
$kit = [IO.Directory]::CreateDirectory((Join-Path $env:PUBLIC $name)).FullName
$user = $null
try {
    $password = [Guid]::NewGuid().ToString('N') + 'aA9!'
    $user = New-LocalUser -Name $name -Password (ConvertTo-SecureString $password -AsPlainText -Force)
    $sid = $user.SID.Value
    Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user -ErrorAction SilentlyContinue
    foreach ($file in (Get-ChildItem -LiteralPath $Output -File -Filter 'VideoSift-*.exe*')) {
        Copy-Item -LiteralPath $file.FullName -Destination $kit
    }
    Copy-Item -LiteralPath 'packaging/windows/test-installed.ps1' -Destination $kit
    $logs = [IO.Directory]::CreateDirectory((Join-Path $kit 'logs')).FullName
    icacls.exe $kit /grant ("*" + $sid + ':(OI)(CI)(RX)') | Out-Null
    if ($LASTEXITCODE) { throw 'Could not grant kit read access' }
    icacls.exe $logs /grant ("*" + $sid + ':(OI)(CI)(M)') | Out-Null
    if ($LASTEXITCODE) { throw 'Could not grant log access' }
    if (Get-NetFirewallProfile -PolicyStore ActiveStore | Where-Object Enabled -ne 'True') { throw 'Test needs enabled firewall profiles' }
    $rule = New-NetFirewallRule -Name $name -DisplayName $name -Direction Outbound -Action Block -Profile Any -LocalUser "D:(A;;CC;;;$sid)"
    $filter = Get-NetFirewallRule -PolicyStore ActiveStore -Name $name | Get-NetFirewallSecurityFilter
    if ($filter.LocalUser -notlike "*$sid*") { throw 'Outbound block is not bound to test user' }
    $log = Join-Path $logs 'lifecycle.txt'
    $argsText = '-NoProfile -NonInteractive -File "{0}" -Kit "{1}" -Log "{2}"' -f (Join-Path $kit 'test-installed.ps1'),$kit,$log
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $argsText -WorkingDirectory $kit
    Register-ScheduledTask -TaskName $name -Action $action -User "$env:COMPUTERNAME\$name" -Password $password -RunLevel Limited | Out-Null
    Start-ScheduledTask -TaskName $name
    $deadline = [DateTime]::UtcNow.AddMinutes(6)
    do {
        Start-Sleep -Seconds 2
        $info = Get-ScheduledTaskInfo -TaskName $name
        $state = (Get-ScheduledTask -TaskName $name).State
    } until (($state -ne 'Running' -and $info.LastRunTime.Year -gt 2000) -or [DateTime]::UtcNow -ge $deadline)
    if (Test-Path $log) { Get-Content $log | Select-String 'PASS:|failed|remain|denied|expected|error|Exception|Could not|startup|upgrade|profile|Invalid' }
    if ($state -eq 'Running' -or $info.LastTaskResult -ne 0 -or -not (Select-String -Path $log -SimpleMatch 'PASS:')) {
        if (Test-Path $log) { Get-Content $log -Tail 18 }
        throw "Standard-user lifecycle failed ($($info.LastTaskResult))"
    }
} finally {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
    }
    if (Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue) { Remove-NetFirewallRule -Name $name }
    if ($user) { Remove-LocalUser -SID $user.SID }
}
