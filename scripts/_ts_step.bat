@echo off
REM =====================================================================
REM  Tailscale recovery-install step for scripts a person runs by hand
REM  (setup.bat, doctor.bat, stream_now.bat, install_tailscale.bat).
REM  "call" it right after _common.bat.
REM  python -m syncnote.stream.ts_install tries, in order: a file put on this
REM  PC (tools\tailscale\ or SYNCNOTE_TAILSCALE_INSTALLER_PATH) -> the official
REM  MSI for this device type (pkgs.tailscale.com, SHA-256 + signer checked) ->
REM  the small official setup exe -> winget -> the installer embedded in the
REM  repo (vendor\tailscale\, pinned SHA-256 + signer).
REM  - Instant no-op when Tailscale is already installed.
REM  - Never fails the calling script (UAC declined -> it just goes on).
REM  - Once per console session (SN_TS_TRIED). SN_TS_SKIP=1 turns it off.
REM  NOT for Task Scheduler scripts: nobody is there to approve UAC.
REM =====================================================================
where tailscale >nul 2>&1 && exit /b 0
if exist "%ProgramFiles%\Tailscale\tailscale.exe" exit /b 0
if defined ProgramW6432 if exist "%ProgramW6432%\Tailscale\tailscale.exe" exit /b 0
if "%SN_TS_SKIP%"=="1" exit /b 0
if defined SN_TS_TRIED exit /b 0
set "SN_TS_TRIED=1"
if not defined PY exit /b 0
if /i "%PY%"=="%~dp0_no_python.bat" exit /b 0
echo.
call "%~dp0_say.bat" ts_install
"%PY%" -m syncnote.stream.ts_install
if errorlevel 1 call "%~dp0_say.bat" ts_install_failed
echo.
exit /b 0
