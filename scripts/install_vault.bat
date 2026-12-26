@echo off
REM Admin by default: installing VeraCrypt's driver (or registering tasks) needs elevation.
REM Self-elevate once via UAC; the --elevated marker stops a loop if admin detection fails
REM (same block as timetable_edit.bat / alfred_admin.bat).
if "%~1"=="--elevated" goto :sn_go
fltmc >nul 2>&1
if not errorlevel 1 goto :sn_go
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -ArgumentList '--elevated' -Verb RunAs" >nul 2>&1
if not errorlevel 1 exit /b
:sn_go
REM Install VeraCrypt, used for encrypted containers when recordings overflow to
REM another drive (src/syncnote/vault.py). Separate from recording on purpose, so
REM recording never triggers an install. Downloads the official signed MSI and
REM opens its real setup wizard and clicks through it via UI Automation; elevates via UAC if this window is not admin. Does nothing
REM if VeraCrypt is already present. Run this once per classroom PC during setup.
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
REM The step above did the install; this only prints the result.
"%PY%" -m syncnote.vault
echo.
pause
