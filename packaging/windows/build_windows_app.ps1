param(
    [string]$PythonExe = "..\..\..\.venv\Scripts\python.exe",
    [switch]$InstallBuildDeps
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path
$PythonCandidate = Join-Path $ScriptDir $PythonExe
if (-not (Test-Path $PythonCandidate)) {
    throw "Python executable not found at '$PythonCandidate'. Pass -PythonExe with the interpreter you want to use."
}
$PythonPath = (Resolve-Path $PythonCandidate).Path

$AppName = "LHS-Dataplate-046440-Hotplate-Control-Panel"
$BuildRoot = Join-Path $ProjectRoot "build\pyinstaller"
$DistRoot = Join-Path $ProjectRoot "dist\windows-app"
$ReleaseRoot = Join-Path $ProjectRoot "release\windows-app"
$BundleRoot = Join-Path $ReleaseRoot $AppName
$ZipPath = Join-Path $ReleaseRoot "$AppName.zip"
$EntryScript = Join-Path $ProjectRoot "packaging\windows\gui_entry.py"
$CxBuildRoot = Join-Path $ProjectRoot "build\cxfreeze"
$MsiDistRoot = Join-Path $ReleaseRoot "installer"

if (Test-Path $BuildRoot) {
    Remove-Item -Recurse -Force -LiteralPath $BuildRoot
}
if (Test-Path $CxBuildRoot) {
    Remove-Item -Recurse -Force -LiteralPath $CxBuildRoot
}
if (Test-Path $DistRoot) {
    Remove-Item -Recurse -Force -LiteralPath $DistRoot
}
if (Test-Path $BundleRoot) {
    Remove-Item -Recurse -Force -LiteralPath $BundleRoot
}
if (Test-Path $ZipPath) {
    Remove-Item -Force -LiteralPath $ZipPath
}
if (Test-Path $MsiDistRoot) {
    Remove-Item -Recurse -Force -LiteralPath $MsiDistRoot
}

New-Item -ItemType Directory -Force -Path $BuildRoot | Out-Null
New-Item -ItemType Directory -Force -Path $CxBuildRoot | Out-Null
New-Item -ItemType Directory -Force -Path $DistRoot | Out-Null
New-Item -ItemType Directory -Force -Path $ReleaseRoot | Out-Null
New-Item -ItemType Directory -Force -Path $MsiDistRoot | Out-Null

& $PythonPath -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PyInstaller') else 1)"
$PyInstallerPresent = ($LASTEXITCODE -eq 0)
& $PythonPath -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('cx_Freeze') else 1)"
$CxFreezePresent = ($LASTEXITCODE -eq 0)
if ((-not $PyInstallerPresent) -or (-not $CxFreezePresent)) {
    if ($InstallBuildDeps) {
        Write-Host "Installing packaging dependencies into $PythonPath..."
        & $PythonPath -m pip install pyinstaller cx_Freeze
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to install packaging dependencies into '$PythonPath'."
        }
    }
    else {
        if (-not $PyInstallerPresent -and -not $CxFreezePresent) {
            throw "PyInstaller and cx_Freeze are not installed in '$PythonPath'. Run `& '$PythonPath' -m pip install pyinstaller cx_Freeze` or rerun this script with -InstallBuildDeps."
        }
        elseif (-not $PyInstallerPresent) {
            throw "PyInstaller is not installed in '$PythonPath'. Run `& '$PythonPath' -m pip install pyinstaller` or rerun this script with -InstallBuildDeps."
        }
        else {
            throw "cx_Freeze is not installed in '$PythonPath'. Run `& '$PythonPath' -m pip install cx_Freeze` or rerun this script with -InstallBuildDeps."
        }
    }
}

Push-Location $ProjectRoot
try {
    & $PythonPath -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --name $AppName `
        --paths (Join-Path $ProjectRoot "src") `
        --collect-submodules serial `
        --specpath $BuildRoot `
        --distpath $DistRoot `
        --workpath $BuildRoot `
        $EntryScript
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

$BuiltAppRoot = Join-Path $DistRoot $AppName
if (-not (Test-Path $BuiltAppRoot)) {
    throw "PyInstaller did not produce the expected app folder: $BuiltAppRoot"
}

Copy-Item -Recurse -Force -LiteralPath $BuiltAppRoot -Destination $BundleRoot
Copy-Item -Force -LiteralPath (Join-Path $ProjectRoot "README.md") -Destination (Join-Path $BundleRoot "README.md")
Copy-Item -Force -LiteralPath (Join-Path $ProjectRoot "LICENSE") -Destination (Join-Path $BundleRoot "LICENSE")
New-Item -ItemType Directory -Force -Path (Join-Path $BundleRoot "docs") | Out-Null
Copy-Item -Force -LiteralPath (Join-Path $ProjectRoot "docs\PROTOCOL.md") -Destination (Join-Path $BundleRoot "docs\PROTOCOL.md")
New-Item -ItemType Directory -Force -Path (Join-Path $BundleRoot "examples") | Out-Null
Copy-Item -Force -LiteralPath (Join-Path $ProjectRoot "examples\sample_program.csv") -Destination (Join-Path $BundleRoot "examples\sample_program.csv")

Compress-Archive -Path $BundleRoot -DestinationPath $ZipPath -Force
$CxFreezeSetup = Join-Path $ProjectRoot "packaging\windows\setup_installer.py"
Push-Location $ProjectRoot
try {
    & $PythonPath $CxFreezeSetup build_exe --build-exe $CxBuildRoot
    if ($LASTEXITCODE -ne 0) {
        throw "cx_Freeze build_exe failed with exit code $LASTEXITCODE."
    }
    & $PythonPath $CxFreezeSetup bdist_msi --dist-dir $MsiDistRoot
    if ($LASTEXITCODE -ne 0) {
        throw "cx_Freeze bdist_msi failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

$MsiArtifact = Get-ChildItem -LiteralPath $MsiDistRoot -Filter *.msi | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($null -eq $MsiArtifact) {
    throw "cx_Freeze did not produce an MSI installer under '$MsiDistRoot'."
}

Write-Host ""
Write-Host "Standalone Windows app bundle created:"
Write-Host "  Folder: $BundleRoot"
Write-Host "  Zip:    $ZipPath"
Write-Host "  MSI:    $($MsiArtifact.FullName)"
