@echo off
REM =====================================================================
REM  TEST ONLY: clean up test "locked storage" and test leftovers.
REM  First runs the SAME cleanup functions as production (orphan reaper,
REM  stale mounts, unmatched container/key) - that is the test - then
REM  lists what is left and deletes it after Y. Never touches real
REM  containers (sync-note-overflow) or real keys.
REM  src/syncnote/vault_testkit.py
REM =====================================================================
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
"%PY%" -m syncnote.vault_testkit clean
echo.
set "GO="
set /p "GO=Delete the listed test leftovers? (Y/N) "
if /i not "%GO%"=="Y" goto :done
"%PY%" -m syncnote.vault_testkit clean --yes
:done
echo.
pause
