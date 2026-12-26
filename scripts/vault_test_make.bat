@echo off
REM =====================================================================
REM  TEST ONLY: create test "locked storage" (VeraCrypt containers) that
REM  reproduce leftovers: normal / stale mount / container without key /
REM  key without container / (with --dialog on a nearly full drive) an
REM  orphan VeraCrypt error dialog. Kept apart from real ones:
REM  <drive>\sync-note-vtest and <state>ault_test.
REM    vault_test_make.bat              (temp folder)
REM    vault_test_make.bat --drive D: --dialog
REM  Clean up with vault_test_clean.bat. src/syncnote/vault_testkit.py
REM =====================================================================
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
"%PY%" -m syncnote.vault_testkit make %*
echo.
pause
