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
    Copy-Item -LiteralPath (Join-Path $Output 'payload-files.json') -Destination $kit
    $logs = [IO.Directory]::CreateDirectory((Join-Path $kit 'logs')).FullName
    icacls.exe $kit /grant ("*" + $sid + ':(OI)(CI)(RX)') | Out-Null
    if ($LASTEXITCODE) { throw 'Could not grant kit read access' }
    icacls.exe $logs /grant ("*" + $sid + ':(OI)(CI)(M)') | Out-Null
    if ($LASTEXITCODE) { throw 'Could not grant log access' }
    if (Get-NetFirewallProfile -PolicyStore ActiveStore | Where-Object Enabled -ne 'True') { throw 'Test needs enabled firewall profiles' }
    $address = [Net.Dns]::GetHostAddresses('api.github.com') | Where-Object AddressFamily -eq 'InterNetwork' | Select-Object -First 1
    $reference = [Net.Sockets.TcpClient]::new()
    try {
        if (-not $address -or -not $reference.ConnectAsync($address,443).Wait(5000)) {
            throw 'Runner could not reach the control endpoint'
        }
    } finally { $reference.Dispose() }
    New-NetFirewallRule -Name $name -DisplayName $name -Direction Outbound -Action Block -Profile Any -LocalUser "D:(A;;CC;;;$sid)" | Out-Null
    $filter = Get-NetFirewallRule -PolicyStore ActiveStore -Name $name | Get-NetFirewallSecurityFilter
    if ($filter.LocalUser -notlike "*$sid*") { throw 'Outbound block is not bound to test user' }
    $log = Join-Path $logs 'lifecycle.txt'
    $argsText = '-NoProfile -NonInteractive -File "{0}" -Kit "{1}" -Log "{2}" -ControlAddress {3}' -f (Join-Path $kit 'test-installed.ps1'),$kit,$log,$address.IPAddressToString
    $credential = [pscredential]::new("$env:COMPUTERNAME\$name",(ConvertTo-SecureString $password -AsPlainText -Force))
    Start-Service seclogon
    $process = Start-Process "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList $argsText -WorkingDirectory $kit -Credential $credential -LoadUserProfile -PassThru -WindowStyle Hidden -RedirectStandardError (Join-Path $logs 'stderr.txt')
    $finished = $process.WaitForExit(360000)
    if (Test-Path $log) { Get-Content $log | Select-String 'PASS:|Checking installer|Confirmed outbound|failed|remain|denied|expected|error|Exception|Could not|startup|upgrade|profile|Invalid' }
    if (-not $finished -or $process.ExitCode -ne 0 -or -not (Test-Path $log) -or -not (Select-String -Path $log -SimpleMatch 'PASS:')) {
        if (Test-Path $log) { Get-Content $log -Tail 18 }
        if (Test-Path (Join-Path $logs 'setup.log')) { Get-Content (Join-Path $logs 'setup.log') -Tail 12 }
        Get-Content (Join-Path $logs 'stderr.txt') -Tail 12
        throw "Standard-user lifecycle failed (finished=$finished, exit=$($process.ExitCode))"
    }
} finally {
    if ($process) {
        if (-not $process.HasExited) { $process.Kill($true); $process.WaitForExit() }
        $process.Dispose()
    }
    if (Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue) { Remove-NetFirewallRule -Name $name }
    if ($user) { Remove-LocalUser -SID $user.SID }
}
