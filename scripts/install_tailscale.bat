@echo off
REM Install Tailscale if it is missing (live streaming needs it). Recovery order:
REM file on this PC -> official MSI for this device type -> official small setup
REM exe -> winget -> installer embedded in the repo (vendor\tailscale\).
REM Each download is checked (SHA-256 + Tailscale Inc. signature) before it runs.
REM Does nothing if Tailscale is already installed. UAC asks once if needed.
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
"%PY%" -m syncnote.stream.ts_install
echo.
pause
