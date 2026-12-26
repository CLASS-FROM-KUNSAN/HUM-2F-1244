@echo off
REM Step-by-step sound check: is the microphone really coming in?
REM (Korean guide: docs/TROUBLESHOOTING.md "audio_check"). Steps 4-5 play
REM sound on the speakers; pass --no-sound to skip them. Arguments pass through.
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
"%PY%" -m syncnote audio-check %*
REM VB-CABLE (Alfred channel): check and, if missing, install (self-elevates via
REM UAC). Idempotent - does nothing once 'CABLE Output' already exists.
"%PY%" -m syncnote.vbcable_fetch
echo.
pause
