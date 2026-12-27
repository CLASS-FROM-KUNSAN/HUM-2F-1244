@echo off
REM =====================================================================
REM  Put the admin server link into the About box of the GitHub repository
REM  now, and say why if it does not work. The server does this by itself
REM  while it is running; use this when the link is missing.
REM    admin_link.bat --dry-run       only show what would change
REM =====================================================================
call "%~dp0_common.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
"%PY%" -m syncnote admin-server --publish-only %*
set "SN_LINK_RC=%ERRORLEVEL%"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
echo.
pause
exit /b %SN_LINK_RC%
