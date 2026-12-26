@echo off
REM Run this when the eClass page layout changed and collecting fails.
REM A browser window opens; results go to <data>\state\probe.
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
"%PY%" -m syncnote eclass probe --no-headless %*
echo.
pause
