$ErrorActionPreference = 'Stop'

if (-not $env:LOCALAPPDATA) {
    throw 'LOCALAPPDATA is unavailable. Run this installer in your Windows user session.'
}
$sourceDir = $PSScriptRoot
$installDir = Join-Path $env:LOCALAPPDATA 'Programs\AgentCollab'

$pythonExe = $null
$pythonCommand = $null
try {
    $pythonExe = (& py -3 -c 'import sys; print(sys.executable); sys.exit(sys.version_info < (3, 11))' 2>$null | Select-Object -First 1)
    if ($LASTEXITCODE -eq 0 -and $pythonExe) {
        $pythonCommand = 'py -3'
    } else {
        $pythonExe = $null
    }
} catch {
    $pythonExe = $null
}
if (-not $pythonExe) {
    try {
        $pythonExe = (& python -c 'import sys; print(sys.executable); sys.exit(sys.version_info < (3, 11))' 2>$null | Select-Object -First 1)
        if ($LASTEXITCODE -eq 0 -and $pythonExe) {
            $pythonCommand = 'python'
        } else {
            $pythonExe = $null
        }
    } catch {
        $pythonExe = $null
    }
}
if (-not $pythonExe -or -not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
    throw 'Python 3.11 or newer is required. Install Python, then rerun this script.'
}

& git --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw 'Git is required. Install Git, then rerun this script.'
}

Push-Location $sourceDir
try {
    & $pythonExe -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) {
        throw 'Package self-test failed. Installation was stopped.'
    }
} finally {
    Pop-Location
}

New-Item -ItemType Directory -Path $installDir -Force | Out-Null
$files = @('agentctl.py', 'README.md', 'PROMPTS.md', 'P0-cloud.md', 'TASK.template.md', 'AGENTS.example.md', 'verify.example.json')
foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $sourceDir $file) -Destination $installDir -Force
}
foreach ($directory in @('.agentctl', 'tests')) {
    Copy-Item -LiteralPath (Join-Path $sourceDir $directory) -Destination $installDir -Recurse -Force
}

$launcher = Join-Path $installDir 'agentctl.cmd'
$launcherText = "@echo off`r`n$pythonCommand `"%~dp0agentctl.py`" %*`r`n"
[System.IO.File]::WriteAllText($launcher, $launcherText, [System.Text.Encoding]::ASCII)

$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (@($userPath -split ';') -notcontains $installDir) {
    $newUserPath = (@($userPath, $installDir) | Where-Object { $_ }) -join ';'
    [Environment]::SetEnvironmentVariable('Path', $newUserPath, 'User')
}
if (@($env:Path -split ';') -notcontains $installDir) {
    $env:Path += ";$installDir"
}

Write-Host "Installed AgentCollab in $installDir"
Write-Host 'Open a new PowerShell in a Git project and run: agentctl brief'
