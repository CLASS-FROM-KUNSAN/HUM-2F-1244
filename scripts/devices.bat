@echo off
REM Audio device list. Put the names shown here into config.toml.
REM Arguments are passed through (the timetable editor uses --json).
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
"%PY%" -m syncnote devices %*
REM VB-CABLE (Alfred channel): check and, if missing, install (self-elevates via
REM UAC). Idempotent. Not with --json (the timetable editor parses this output).
if /i not "%~1"=="--json" "%PY%" -m syncnote.vbcable_fetch
echo.
pause
