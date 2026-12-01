# Test a local checkout, .whl or .tar.gz in a disposable Windows environment.
param(
    [string]$Package = (Join-Path $PSScriptRoot '..'),
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$packagePath = (Resolve-Path -LiteralPath $Package).Path
$check = (Resolve-Path (Join-Path $PSScriptRoot '../tests/check_installed.py')).Path
$stage = Join-Path ([IO.Path]::GetTempPath()) ('diff-clean-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    & $Python -m venv (Join-Path $stage 'venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the test environment.' }
    $venvPython = Join-Path $stage 'venv/Scripts/python.exe'
    & $venvPython -m pip --disable-pip-version-check install $packagePath
    if ($LASTEXITCODE -ne 0) { throw 'Package installation failed.' }
    & $venvPython -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Installed dependencies are inconsistent.' }
    Push-Location -LiteralPath $stage
    try {
        & $venvPython -I $check
        if ($LASTEXITCODE -ne 0) { throw 'The installed server check failed.' }
    } finally { Pop-Location }
} finally { Remove-Item -LiteralPath $stage -Recurse -Force }
