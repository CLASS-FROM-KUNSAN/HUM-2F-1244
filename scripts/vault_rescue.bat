@echo off
REM =====================================================================
REM  Rescue quarantined encrypted containers (VeraCrypt, src/syncnote/vault.py).
REM  The guard never deletes a container it cannot open: it moves it to
REM  <drive>\sync-note-overflow\.v\.quarantine and raises an issue. This
REM  tries every known password (key file, keyring backup, ones you type)
REM  with the primary header and then the embedded backup header, shows
REM  what is inside, and after Y moves it back so the guard uploads it,
REM  verifies it on GitHub and only then deletes it. Never deletes anything.
REM =====================================================================
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
"%PY%" -m syncnote.vault --rescue
echo.
pause
