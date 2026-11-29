# install.ps1 - One-line Windows installer for PageOut
# Usage: irm https://raw.githubusercontent.com/rayan-esseghir/Notion-Exporter/main/install.ps1 | iex
#
# Downloads Python if needed, creates a venv, installs PageOut, and optionally launches the GUI.

param(
    [switch]$Update,
    [switch]$Uninstall,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$AppName = 'PageOut'
$AppNameLower = 'pageout'
$InstallDir = Join-Path $env:LOCALAPPDATA $AppName
$VenvDir = Join-Path $InstallDir 'venv'
$BinDir = Join-Path $InstallDir 'bin'
$RepoUrl = 'https://github.com/rayan-esseghir/Notion-Exporter'

function Write-Status {
    param($Message)
    Write-Host "[$AppName] $Message" -ForegroundColor Cyan
}

function Test-Command {
    param($Command)
    $null -ne (Get-Command $Command -ErrorAction SilentlyContinue)
}

function Get-PythonVersion {
    if (Test-Command 'python') {
        $ver = python --version 2>&1
        return $ver
    }
    return $null
}

function Install-Python {
    Write-Status 'Python not found. Installing Python 3.13...'

    $TempDir = Join-Path $env:TEMP "pageout_python"
    New-Item -ItemType Directory -Force -Path $TempDir | Out-Null

    $InstallerUrl = 'https://www.python.org/ftp/python/3.13.7/python-3.13.7-windows-x86_64.exe'
    $InstallerPath = Join-Path $TempDir 'python-installer.exe'

    Invoke-WebRequest -Uri $InstallerUrl -OutFile $InstallerPath
    Start-Process -FilePath $InstallerPath -ArgumentList '/quiet', 'InstallAllUsers=1', 'PrependPath=1' -Wait

    Remove-Item -Recurse -Force $TempDir
    Write-Status 'Python installed successfully.'
}

function Uninstall-PageOut {
    Write-Status "Uninstalling $AppName..."

    if (Test-Path $InstallDir) {
        Remove-Item -Recurse -Force $InstallDir
    }

    # Remove shim if it exists in PATH
    $ShimPath = Join-Path $BinDir 'pageout.cmd'
    if (Test-Path $ShimPath) {
        Remove-Item -Recurse -Force $InstallDir
    }

    # Remove from user PATH if added
    $RegPath = 'HKCU:\Environment'
    if (Test-Path $RegPath) {
        $CurrentPath = (Get-ItemProperty $RegPath -Name Path -ErrorAction SilentlyContinue).Path
        if ($CurrentPath -and $CurrentPath.Contains($BinDir)) {
            $NewPath = ($CurrentPath -split ';' | Where-Object { $_ -ne $BinDir }) -join ';'
            Set-ItemProperty $RegPath -Name Path -Value $NewPath
            Write-Status 'Removed from PATH. Restart your terminal to see changes.'
        }
    }

    Write-Status 'Uninstall complete.'
    exit 0
}

function Install-PageOut {
    # Check/install Python
    $PythonInfo = Get-PythonVersion
    if (-not $PythonInfo) {
        Install-Python
        $PythonInfo = Get-PythonVersion
    }

    Write-Status "Found Python: $PythonInfo"

    # Parse version
    if ($PythonInfo -match '(\d+)\.(\d+)') {
        $Major = [int]$matches[1]
        $Minor = [int]$matches[2]
        if ($Major -lt 3 -or ($Major -eq 3 -and $Minor -lt 10)) {
            Write-Status 'ERROR: Python 3.10 or later is required.'
            exit 1
        }
    }

    # Create venv if needed
    if (-not (Test-Path $VenvDir)) {
        Write-Status "Creating virtual environment at $VenvDir..."
        python -m venv $VenvDir
    }

    # Activate venv and install
    $ActivateScript = Join-Path $VenvDir 'Scripts\Activate.ps1'
    . $ActivateScript

    Write-Status 'Installing PageOut...'
    pip install --upgrade pip
    pip install pageout[gui,secure,yaml]

    # Create shims
    if (-not (Test-Path $BinDir)) {
        New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
    }

    # Create pageout.cmd
    $PageoutCmd = @"
@echo off
@" + "`n" + '@"$VenvDir\Scripts\python.exe" -m pageout %*' + "`n"
@"
    Set-Content -Path (Join-Path $BinDir 'pageout.cmd') -Value $PageoutCmd

    # Create pageout-gui.cmd
    $PageoutGuiCmd = @"
@echo off
@" + "`n" + '@"$VenvDir\Scripts\python.exe" -m pageout.gui.app %*' + "`n"
"@
    Set-Content -Path (Join-Path $BinDir 'pageout-gui.cmd') -Value $PageoutGuiCmd

    # Add to PATH if not already there
    $RegPath = 'HKCU:\Environment'
    $CurrentPath = (Get-ItemProperty $RegPath -Name Path -ErrorAction SilentlyContinue).Path
    if ($CurrentPath -and $BinDir -notin $CurrentPath -split ';') {
        $NewPath = $CurrentPath + ';' + $BinDir
        Set-ItemProperty $RegPath -Name Path -Value $NewPath
        Write-Status "Added $BinDir to your PATH."
        Write-Status 'Please restart your terminal or run "refreshenv" to use the new commands.'
    }

    # Show installed size
    $Size = (Get-ChildItem -Recurse $InstallDir | Measure-Object -Property Length -Sum).Sum
    $SizeMB = [math]::Round($Size / 1MB, 1)
    Write-Status "Installation complete. Installed size: ${SizeMB} MB"

    # Measure startup time
    Write-Status 'Measuring CLI startup time...'
    $Start = Get-Date
    python -m pageout --help | Out-Null
    $End = Get-Date
    $StartupMs = ($End - $Start).TotalMilliseconds
    Write-Status "pageout --help startup time: $([math]::Round($StartupMs, 0)) ms"

    if (-not $NoLaunch) {
        Write-Host ''
        Write-Status 'Installation complete!'
        Write-Host ''
        Write-Host "To run:"
        Write-Host "  pageout --help     (CLI)"
        Write-Host "  pageout-gui        (GUI)"
        Write-Host ''
        Write-Host "Or restart your terminal and run the commands above."

        $Launch = Read-Host 'Launch PageOut GUI now? (y/n)'
        if ($Launch -eq 'y' -or $Launch -eq 'Y') {
            pageout-gui
        }
    }
}

# Main logic
if ($Uninstall) {
    Uninstall-PageOut
    exit 0
}

if ($Update) {
    Write-Status 'Updating PageOut...'
}

Install-PageOut