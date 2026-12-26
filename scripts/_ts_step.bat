@echo off
REM =====================================================================
REM  Tailscale recovery-install step for EVERY script (user decision
REM  2026-12-26: install automatically from all scripts, but never while a
REM  recording or stream is live). "call" it right after _common.bat.
REM    call "%~dp0_ts_step.bat"               scripts a person runs (UAC ok)
REM    call "%~dp0_ts_step.bat" --unattended  Task Scheduler scripts: installs
REM                                           only when already admin; never
REM                                           opens a UAC prompt nobody answers
REM  python -m syncnote.stream.ts_install tries, in order: a file put on this
REM  PC (tools\tailscale\) -> official MSI for this device type
REM  (pkgs.tailscale.com, SHA-256 + signer checked; page links or the page
REM  snapshot in vendor\tailscale\ if the JSON index is blocked) -> small
REM  official exe -> winget -> installers embedded in the repo (locked 7z).
REM  Exit codes of the module: 0 present/installed, 1 failed, 3 a live
REM  recording/stream holds the capture lock (deferred), 4 unattended and
REM  not admin (skipped).
REM  - Instant no-op when Tailscale is already installed.
REM  - Never fails the calling script and never changes its ERRORLEVEL use:
REM    callers that need their own exit code save it before calling this.
REM  - Once per console session (SN_TS_TRIED). SN_TS_SKIP=1 turns it off.
REM =====================================================================
REM Unattended: hand the caller's ERRORLEVEL back unchanged (set/if keep it).
set "SN_TS_RC=0"
if /i "%~1"=="--unattended" set "SN_TS_RC=%ERRORLEVEL%"
where tailscale >nul 2>&1 && exit /b %SN_TS_RC%
if exist "%ProgramFiles%\Tailscale\tailscale.exe" exit /b %SN_TS_RC%
if defined ProgramW6432 if exist "%ProgramW6432%\Tailscale\tailscale.exe" exit /b %SN_TS_RC%
if "%SN_TS_SKIP%"=="1" exit /b %SN_TS_RC%
if defined SN_TS_TRIED exit /b %SN_TS_RC%
set "SN_TS_TRIED=1"
if not defined PY exit /b %SN_TS_RC%
if /i "%PY%"=="%~dp0_no_python.bat" exit /b %SN_TS_RC%
if /i "%~1"=="--unattended" (
    "%PY%" -m syncnote.stream.ts_install --unattended
    exit /b %SN_TS_RC%
)
echo.
call "%~dp0_say.bat" ts_install
"%PY%" -m syncnote.stream.ts_install
REM errorlevel N means N or higher: check 4 and 3 before 1.
if errorlevel 4 (
    rem unattended skip cannot happen here; nothing to say
) else if errorlevel 3 (
    call "%~dp0_say.bat" ts_install_deferred
) else if errorlevel 1 (
    call "%~dp0_say.bat" ts_install_failed
)
echo.
exit /b %SN_TS_RC%
