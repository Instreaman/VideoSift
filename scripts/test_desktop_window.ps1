# Start the built desktop executable on the OS display and verify its native window.
param([Parameter(Mandatory)][string]$ApplicationDll, [string]$DotNet = 'dotnet')
$ErrorActionPreference = 'Stop'
$assemblyPath = (Resolve-Path -LiteralPath $ApplicationDll).Path
$windowsHost = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
$start = @{ FilePath = $DotNet; ArgumentList = ('"{0}"' -f $assemblyPath); PassThru = $true }
if ($windowsHost) { $start.WindowStyle = 'Hidden' }
$process = Start-Process @start
try {
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    if ($windowsHost) {
        Add-Type -AssemblyName UIAutomationClient
        Add-Type -AssemblyName UIAutomationTypes
        $byProcess = [Windows.Automation.PropertyCondition]::new(
            [Windows.Automation.AutomationElement]::ProcessIdProperty, $process.Id)
    }
    do {
        if ($process.HasExited) { throw "Desktop exited before showing its window ($($process.ExitCode))" }
        if ($windowsHost) {
            $windows = [Windows.Automation.AutomationElement]::RootElement.FindAll(
                [Windows.Automation.TreeScope]::Children, $byProcess)
            foreach ($window in $windows) {
                if ($window.Current.Name -ne 'VideoSift') { continue }
                $namedButtons = $window.FindAll([Windows.Automation.TreeScope]::Descendants,
                    [Windows.Automation.PropertyCondition]::new(
                        [Windows.Automation.AutomationElement]::ControlTypeProperty,
                        [Windows.Automation.ControlType]::Button))
                $names = @($namedButtons | ForEach-Object { $_.Current.Name } | Where-Object { $_ })
                if ($names.Count -ge 5) {
                    Write-Output "Windows native VideoSift window and $($names.Count) named UI Automation buttons verified"
                    return
                }
            }
        } else {
            $tree = xwininfo -root -tree
            if ($LASTEXITCODE -eq 0 -and ($tree -match '"VideoSift"')) {
                Write-Output 'Linux native VideoSift window verified on the isolated X display'
                return
            }
        }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Native window did not become accessible before the deadline'
} finally {
    if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() }
    $process.Dispose()
}
