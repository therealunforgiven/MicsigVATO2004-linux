$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Target = Join-Path $Root "Launch_CarComputerScope.bat"
$Icon = Join-Path $Root "ui\assets\car-computer-scope.ico"
if (-not (Test-Path $Icon)) {
    $Icon = Join-Path $Root "car-computer-scope.ico"
}
if (-not (Test-Path $Target)) {
    throw "Launch_CarComputerScope.bat was not found in $Root"
}
if (-not (Test-Path $Icon)) {
    throw "car-computer-scope.ico was not found in $Root"
}

$shell = New-Object -ComObject WScript.Shell

function New-ScopeShortcut([string]$LinkPath) {
    $shortcut = $shell.CreateShortcut($LinkPath)
    $shortcut.TargetPath = $Target
    $shortcut.WorkingDirectory = $Root
    $shortcut.WindowStyle = 1
    $shortcut.Description = "Car & Computer Electric Diagnostic Oscilloscope"
    $shortcut.IconLocation = "$Icon,0"
    $shortcut.Save()
}

$desktop = [Environment]::GetFolderPath("Desktop")
$startMenu = Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs"
New-Item -ItemType Directory -Force -Path $startMenu | Out-Null

$desktopLink = Join-Path $desktop "Car Computer Scope.lnk"
$startLink = Join-Path $startMenu "Car Computer Scope.lnk"
New-ScopeShortcut $desktopLink
New-ScopeShortcut $startLink

Write-Host "Created shortcuts with the gold-and-navy Car Computer Scope icon:"
Write-Host "  $desktopLink"
Write-Host "  $startLink"
