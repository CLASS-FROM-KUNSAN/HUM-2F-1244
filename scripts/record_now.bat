@echo off
REM =====================================================================
REM  Start recording right now.
REM  Closing this window or pressing Ctrl+C finishes the file safely.
REM  A desktop shortcut to this file is handy.
REM =====================================================================
call "%~dp0_common.bat"
call "%~dp0_say.bat" rn_start
echo.
"%PY%" -m syncnote record start %*
REM VeraCrypt install step AFTER the session ends: never delays the start
REM or overlaps a live capture (stream-only has no lock file to gate on).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
echo.
pause
