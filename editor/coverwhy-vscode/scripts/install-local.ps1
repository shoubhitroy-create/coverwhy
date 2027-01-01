param(
    [switch]$Uninstall,
    [string]$ExtensionsDir = (Join-Path $HOME ".vscode\extensions")
)
$ErrorActionPreference = "Stop"
$Source = Split-Path -Parent $PSScriptRoot
$Pkg = Get-Content (Join-Path $Source "package.json") -Raw | ConvertFrom-Json
$TargetName = "$($Pkg.publisher).$($Pkg.name)-$($Pkg.version)"
$Target = Join-Path $ExtensionsDir $TargetName

if ($Uninstall) {
    if (Test-Path $Target) {
        Remove-Item -LiteralPath $Target -Recurse -Force
        Write-Output "Uninstalled local CoverWhy VS Code preview from: $Target"
    } else {
        Write-Output "Not installed at: $Target"
    }
    exit 0
}

New-Item -ItemType Directory -Path $ExtensionsDir -Force | Out-Null
if (Test-Path $Target) {
    Remove-Item -LiteralPath $Target -Recurse -Force
}
New-Item -ItemType Directory -Path $Target -Force | Out-Null
foreach ($rel in @("package.json", "LICENSE", "README.md", "src", "examples")) {
    $srcPath = Join-Path $Source $rel
    if (Test-Path $srcPath) {
        Copy-Item -LiteralPath $srcPath -Destination (Join-Path $Target $rel) -Recurse -Force
    }
}
Write-Output "Installed local CoverWhy VS Code preview to: $Target"
Write-Output "Reload VS Code to activate commands. Offline fallback: run 'coverwhy' or 'coverwhy-tests' in a terminal."
