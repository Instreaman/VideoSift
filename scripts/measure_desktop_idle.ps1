# Measure release working sets on an idle Windows desktop with no Worker loaded.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Core,
    [Parameter(Mandatory)][string]$Desktop
)
$ErrorActionPreference = 'Stop'
$corePath = (Resolve-Path -LiteralPath $Core).Path
$desktopPath = (Resolve-Path -LiteralPath $Desktop).Path
$root = [IO.Path]::GetTempPath()
$dir = [IO.Directory]::CreateTempSubdirectory('videosift-idle-').FullName
$processes = @()
try {
    $start = [Diagnostics.ProcessStartInfo]::new($corePath)
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    # Idle tasks never dispatch. Use existing absolute paths for the unused runtime options.
    foreach ($arg in @('--data-dir',$dir,'pipeline','serve','--ffmpeg',$corePath,'--ffprobe',$corePath,
            '--worker-python',$corePath,'--worker-dir',$dir,'--models',$dir)) {
        $start.ArgumentList.Add($arg)
    }
    $service = [Diagnostics.Process]::Start($start)
    $processes += $service
    $pipe = [IO.Pipes.NamedPipeClientStream]::new('.', 'VideoSift.Core', [IO.Pipes.PipeDirection]::InOut)
    try { $pipe.Connect(5000) } finally { $pipe.Dispose() }
    $gui = Start-Process -FilePath $desktopPath -PassThru
    $processes += $gui
    if (-not $gui.WaitForInputIdle(15000)) { throw 'Desktop did not become idle' }
    Start-Sleep -Seconds 60
    $gui.Refresh()
    if ($gui.MainWindowHandle -eq 0) { throw 'Expected a native desktop window' }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $lastTime = 0.0
    $lastCpu = ($processes.TotalProcessorTime.TotalSeconds | Measure-Object -Sum).Sum
    $samples = @(for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        foreach ($process in $processes) {
            $process.Refresh()
            if ($process.HasExited) { throw 'Process exited during idle measurement' }
        }
        $now = $timer.Elapsed.TotalSeconds
        $cpu = ($processes.TotalProcessorTime.TotalSeconds | Measure-Object -Sum).Sum
        [pscustomobject]@{
            core_rss = $service.WorkingSet64
            core_private = $service.PrivateMemorySize64
            gui_rss = $gui.WorkingSet64
            gui_private = $gui.PrivateMemorySize64
            total_rss = $service.WorkingSet64 + $gui.WorkingSet64
            cpu_percent_one_core = 100 * ($cpu - $lastCpu) / ($now - $lastTime)
        }
        $lastTime = $now
        $lastCpu = $cpu
    })
    $report = [ordered]@{ samples = $samples.Count; warmup_seconds = 60 }
    foreach ($field in $samples[0].PSObject.Properties.Name) {
        $sorted = @($samples.$field | Sort-Object)
        $report[$field] = @{
            mean = ($sorted | Measure-Object -Average).Average
            p50 = ($sorted[29] + $sorted[30]) / 2
            p95 = $sorted[56]
        }
    }
    $report | ConvertTo-Json -Depth 3 -Compress
} finally {
    foreach ($process in $processes) {
        if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() }
        $process.Dispose()
    }
    if ((Split-Path -Parent $dir) -eq [IO.Path]::TrimEndingDirectorySeparator($root) -and
        (Split-Path -Leaf $dir).StartsWith('videosift-idle-')) {
        Remove-Item -LiteralPath $dir -Recurse -Force
    }
}
