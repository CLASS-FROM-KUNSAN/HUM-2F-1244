# =====================================================================
#  bootstrap_python.ps1 - Provision a self-contained Python into <repo>\.python
#  when the PC has NO Python installed. No administrator rights and no
#  pre-installed Python are needed: it downloads a PINNED python-build-standalone
#  (install_only) build, verifies its SHA-256 (fail-closed), and extracts it with
#  the bundled tar.exe. After this, scripts\_find_python.bat picks up
#  <repo>\.python\python\python.exe as a last-resort interpreter, so every app
#  (python -m syncnote ...) runs the same way as on a PC that has Python.
#
#  Called by setup.bat ONLY when _find_python.bat found no usable Python.
#  Idempotent: if .python already runs, it does nothing. The runtime is never
#  committed (.gitignore: .python/).
#
#  Safety mirrors syncnote.vbcable_fetch / sox_fetch: a pinned URL + SHA-256 hard
#  gate + an https host allowlist. ASCII only (no BOM needed; see tests/test_scripts.py).
# =====================================================================
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Repo,
    # Where to put the .python folder. Default: the repo (setup, elevated commissioning).
    # repair_env.ps1 passes a USER-WRITABLE location so recovery needs no admin/UAC.
    [string]$Dest = ''
)

$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 may default to TLS 1.0/1.1; GitHub needs TLS 1.2+.
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

# --- Pinned runtime: python-build-standalone 20261124 / CPython 3.12.16 (x86_64) ---
# To bump: pick a release asset and record its SHA-256 from the release SHA256SUMS.
$Version    = '3.12.16'
$Url        = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261124/cpython-3.12.16+20261124-x86_64-pc-windows-msvc-install_only.tar.gz'
$Sha256     = '8152ff5b6c6c044ddbbaa3531dda59cb9ce5bd6cb670d4c9ac2e3ab91afa8778'
$Size       = 47497711   # bytes; an early guard before the SHA-256 (a wrong size = truncated/HTML)
$AllowHosts = @('github.com', 'objects.githubusercontent.com', 'codeload.github.com')

$parent = if ($Dest) { $Dest } else { $Repo }
$dest = Join-Path $parent '.python'
$exe  = Join-Path $dest 'python\python.exe'

function Say($m) { Write-Output ('[bootstrap-python] ' + $m) }

# 0) Already provisioned and runnable? Then stop (idempotent).
if (Test-Path $exe) {
    & $exe -c 'import sys' 2>$null
    if ($LASTEXITCODE -eq 0) { Say ('already present: ' + $exe); exit 0 }
}

# Host allowlist (defence in depth; the SHA-256 pin is the real gate).
$u = [Uri]$Url
if ($u.Scheme -ne 'https' -or ($AllowHosts -notcontains $u.Host)) {
    Say ('blocked host (not on allowlist): ' + $u.Host); exit 3
}
# tar.exe only exists on Windows 10 1803+; 1607 LTSB (14393) / 1703 / 1709 extract with .NET instead.
$haveTar = [bool](Get-Command tar -ErrorAction SilentlyContinue)
. (Join-Path $PSScriptRoot '_expand_targz.ps1')

$work = Join-Path $env:TEMP ('sn-pybootstrap-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
try {
    $arc = Join-Path $work 'runtime.tar.gz'
    Say ('downloading CPython ' + $Version + ' (no admin, no system Python needed) ...')
    $prev = $ProgressPreference
    try { $ProgressPreference = 'SilentlyContinue'; Invoke-WebRequest -Uri $Url -OutFile $arc -UseBasicParsing }
    finally { $ProgressPreference = $prev }

    $len = (Get-Item -LiteralPath $arc).Length
    if ($len -ne $Size) { Say ('size mismatch - not installing (got ' + $len + ' / expected ' + $Size + '; truncated or an HTML error page)'); exit 4 }
    $got = (Get-FileHash -LiteralPath $arc -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $Sha256) { Say ('SHA-256 mismatch - not installing (got ' + $got + ')'); exit 4 }
    Say 'size + SHA-256 verified; extracting ...'

    $stage = Join-Path $work 'x'
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    $extracted = $false
    if ($haveTar) {
        & tar -xf "$arc" -C "$stage"
        $extracted = ($LASTEXITCODE -eq 0)
        if (-not $extracted) { Say 'tar.exe failed - retrying with the built-in .NET extractor' }
    } else {
        Say 'tar.exe not found (Windows 10 before 1803) - extracting with the built-in .NET extractor'
    }
    if (-not $extracted) {
        try { $n = Expand-TarGz -Archive $arc -Into $stage; Say ('extracted ' + $n + ' files') }
        catch { Say ('extract failed: ' + $_.Exception.Message); exit 6 }
    }

    # install_only layout: <stage>\python\python.exe
    $srcDir = Join-Path $stage 'python'
    if (-not (Test-Path (Join-Path $srcDir 'python.exe'))) { Say 'archive layout unexpected'; exit 7 }

    if (Test-Path $dest) { Remove-Item -LiteralPath $dest -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Path $dest -Force | Out-Null
    Move-Item -LiteralPath $srcDir -Destination (Join-Path $dest 'python')

    & $exe -c 'import sys,ssl,sqlite3,ctypes,venv,zlib; assert sys.version_info[:2] >= (3, 10)'
    if ($LASTEXITCODE -ne 0) { Say 'bundled runtime failed to run'; exit 8 }
    Say ('ready: ' + $exe)
    exit 0
}
catch {
    Say ('failed: ' + $_.Exception.Message)
    exit 9
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
