# Run from the repository root in a trusted native Windows build environment.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$Compiler,
    [Parameter(Mandatory)][ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version,
    [switch]$WithUpgradeFixture
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$spec = (Resolve-Path 'packaging/windows/setup.iss').Path
if ((Test-Path -LiteralPath $Output) -and (Get-ChildItem -LiteralPath $Output -Force)) {
    throw 'Choose an empty build output directory'
}
$outDir = [IO.Directory]::CreateDirectory($Output).FullName
$stage = [IO.Directory]::CreateDirectory((Join-Path $outDir 'payload')).FullName
$desktop = Join-Path $stage 'desktop'
$project = 'desktop/VideoSift.Desktop/VideoSift.Desktop.csproj'
$lock = (Resolve-Path 'packaging/windows/packages.win-x64.lock.json').Path
$savedFlags = $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS
try {
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS = '-C target-feature=+crt-static'
    $messages = cargo build --release --locked --target x86_64-pc-windows-msvc -p videosift-cli --message-format=json-render-diagnostics
} finally {
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS = $savedFlags
}
$binaries = @($messages | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object {
    $_.reason -eq 'compiler-artifact' -and $_.target.name -eq 'videosift' -and $_.executable
})
if ($binaries.Count -ne 1) { throw 'Expected one newly built Rust CLI' }
Copy-Item -LiteralPath $binaries[0].executable -Destination $stage
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
$dumpbin = Get-ChildItem -Path "$vs/VC/Tools/MSVC/*/bin/Hostx64/x64/dumpbin.exe" | Sort-Object FullName -Descending | Select-Object -First 1
$imports = & $dumpbin.FullName /nologo /dependents $binaries[0].executable
if ($imports -match '^\s*(VCRUNTIME|MSVCP|CONCRT)\d+.*\.dll\s*$') { throw 'CLI needs an external Visual C++ runtime' }
dotnet restore $project -r win-x64 -p:SelfContained=true --locked-mode --lock-file-path $lock
dotnet publish $project --no-restore -c Release -r win-x64 --self-contained -p:DebugType=None "-p:Version=$Version" -o $desktop
Copy-Item -LiteralPath 'LICENSE' -Destination $stage
foreach ($file in (git ls-files -- 'worker/*.py' worker/pyproject.toml worker/uv.lock)) {
    if ($file -like 'worker/tests/*') { continue }
    $target = Join-Path $stage $file
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
    Copy-Item -LiteralPath $file -Destination $target
}
python packaging/windows/notices.py $stage
if ($WithUpgradeFixture) {
    # Both acceptance installers consume this exact staged payload.
    $files = @(Get-ChildItem -LiteralPath $stage -File -Recurse -Force |
        ForEach-Object { [IO.Path]::GetRelativePath($stage, $_.FullName) } | Sort-Object)
    ConvertTo-Json -InputObject $files | Set-Content -LiteralPath (Join-Path $outDir 'payload-files.json') -Encoding utf8
}
$versions = @($Version)
if ($WithUpgradeFixture) {
    if ([version]$Version -le [version]'0.0.1') { throw 'Fixture must precede the candidate' }
    $versions = @('0.0.1', $Version)
}
foreach ($v in $versions) {
    $defines = @("/DPackageVersion=$v","/DPayload=$stage","/DOutput=$outDir")
    if ($WithUpgradeFixture -and $v -eq '0.0.1') { $defines += '/DLegacyFixture' }
    & $Compiler @defines $spec
    $file = Get-Item -LiteralPath (Join-Path $outDir "VideoSift-$v-win-x64.exe")
    $sha = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllText($file.FullName + '.sha256', "$sha  $($file.Name)`n")
    Write-Output "$($file.Name) SHA256 $sha"
}
