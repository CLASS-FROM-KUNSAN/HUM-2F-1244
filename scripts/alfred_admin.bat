@echo off
REM Run as administrator by principle (best-effort). The --elevated marker stops an
REM elevation loop even if admin detection fails (e.g. the Server service is off).
if "%~1"=="--elevated" goto :sn_go
fltmc >nul 2>&1
if not errorlevel 1 goto :sn_go
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -ArgumentList '--elevated' -Verb RunAs" >nul 2>&1
if not errorlevel 1 exit /b
:sn_go
call "%~dp0_common.bat"
REM VeraCrypt install step for scripts a person runs (no-op once installed).
call "%~dp0_vault_step.bat"
REM Tailscale recovery install (no-op once installed; deferred while recording).
call "%~dp0_ts_step.bat"
REM Alfred management window (PySide6). If no Python runs at all, show guidance.
if "%PY%"=="%~dp0_no_python.bat" (call "%PY%" & goto :done)
"%PY%" -m syncnote.alfred gui
:done
pause
