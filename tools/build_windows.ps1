[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $DistPath,
    [Parameter(Mandatory)][string] $WorkPath,
    [string] $Python = 'python'
)

$ErrorActionPreference = 'Stop'
$pythonExe = (Get-Command $Python -CommandType Application).Source
$pythonDir = Split-Path -Parent $pythonExe
$venvConfig = Join-Path (Split-Path -Parent $pythonDir) 'pyvenv.cfg'
$pythonRoots = @($pythonDir)
if (Test-Path -LiteralPath $venvConfig -PathType Leaf) {
    $basePython = Select-String -LiteralPath $venvConfig -Pattern '^home\s*=\s*(.+)$' |
        Select-Object -First 1
    if ($basePython) {
        $pythonRoots += $basePython.Matches[0].Groups[1].Value.Trim()
    }
}
$buildPath = foreach ($root in $pythonRoots) {
    $root
    Join-Path $root 'Library\bin'
    Join-Path $root 'DLLs'
}
$buildPath += @((Join-Path $env:SystemRoot 'System32'), $env:SystemRoot)
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DistPath)
$work = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkPath)
$repo = Split-Path -Parent $PSScriptRoot

# Conda's OpenSSL DLLs live in Library\bin. Keep other programs' DLLs out
# of both Python's loader and PyInstaller's dependency search.
$previousPath = $env:Path
Push-Location -LiteralPath $repo
try {
    $env:Path = $buildPath -join ';'
    @'
import ctypes
import sys

# Report loader failures in the build log instead of opening a Windows dialog.
ctypes.WinDLL("kernel32").SetErrorMode(0x0003)
import ssl
from PyInstaller.__main__ import run

run(sys.argv[1:])
'@ | & $pythonExe -B - --noconfirm --distpath $output --workpath $work MindSpark.spec
    if ($LASTEXITCODE -ne 0) {
        throw "Mind Spark packaging failed (Python exit code $LASTEXITCODE)."
    }
} finally {
    $env:Path = $previousPath
    Pop-Location
}
