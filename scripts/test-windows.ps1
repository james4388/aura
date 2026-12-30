<#
  Tries Aura on this Windows PC and writes one report.

  Everything happens in a new throwaway folder: its own Python, its own packages, its own Chrome profile.
  It installs nothing for the PC, changes no settings, uses no AI model and no graphics card, and opens only
  its own two windows (a small practice window, and a hidden browser). It runs at low priority.
  The report has versions, times and results, and no names, paths, window titles or files of yours.

  Run it from the folder that has pyproject.toml:
      powershell -ExecutionPolicy Bypass -File scripts\test-windows.ps1
#>
param([switch]$Keep)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$source = Split-Path -Parent $PSScriptRoot
$box = Join-Path ([IO.Path]::GetTempPath()) ("aura-test-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
$report = Join-Path $source 'aura-report-windows.json'
New-Item -ItemType Directory $box | Out-Null
(Get-Process -Id $PID).PriorityClass = 'BelowNormal'          # what it starts inherits this

$names = 'UV_CACHE_DIR', 'UV_PYTHON_INSTALL_DIR', 'UV_PROJECT_ENVIRONMENT', 'UV_UNMANAGED_INSTALL', 'UV_NO_CONFIG', 'UV_PYTHON_PREFERENCE', 'UV_PYTHON_INSTALL_REGISTRY', 'AURA_HOME', 'AURA_WORKSPACE', 'PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV'
$before = @{}; foreach ($n in $names) { $before[$n] = [Environment]::GetEnvironmentVariable($n) }
try {
    $env:UV_CACHE_DIR = "$box\cache"; $env:UV_PYTHON_INSTALL_DIR = "$box\python"; $env:UV_PROJECT_ENVIRONMENT = "$box\env"
    $env:UV_UNMANAGED_INSTALL = "$box\uv"; $env:UV_NO_CONFIG = '1'; $env:UV_PYTHON_PREFERENCE = 'only-managed'; $env:UV_PYTHON_INSTALL_REGISTRY = '0'
    $env:AURA_HOME = "$box\home"; $env:AURA_WORKSPACE = "$box\work"
    Remove-Item Env:PYTHONPATH, Env:PYTHONHOME, Env:VIRTUAL_ENV -ErrorAction SilentlyContinue

    Write-Host "Setting up in a throwaway folder (about 150 MB)..."
    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Out-File "$box\get-uv.ps1" -Encoding utf8
        & powershell -NoProfile -ExecutionPolicy Bypass -File "$box\get-uv.ps1" | Out-Null
        $uv = "$box\uv\uv.exe"
    }
    # uv writes its progress to the error stream, which older PowerShell would take for a failure
    $ErrorActionPreference = 'Continue'
    & $uv venv --quiet --python 3.12 "$box\env"
    if ($LASTEXITCODE) { throw 'Python could not be set up. Is there an internet connection?' }
    & $uv pip install --quiet --python "$box\env\Scripts\python.exe" "$source"
    if ($LASTEXITCODE) { throw 'The packages could not be installed.' }

    & "$box\env\Scripts\python.exe" -m aura check --report $report
    Write-Host "`nReport: $report"
    Write-Host 'You can open it to see what is in it before you send it.'
}
finally {
    foreach ($n in $names) { [Environment]::SetEnvironmentVariable($n, $before[$n]) }
    if ($Keep) { Write-Host "Left in place: $box" }
    else {
        for ($i = 0; $i -lt 5 -and (Test-Path $box); $i++) { Remove-Item -Recurse -Force $box -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 600 }
        if (Test-Path $box) { Write-Host "Some of it is still in use. You can delete this folder later: $box" } else { Write-Host 'The throwaway folder is gone.' }
    }
}
