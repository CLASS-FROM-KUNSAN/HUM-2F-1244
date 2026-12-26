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
REM  Timetable editor (GUI). Saving changes [[recording.timetable]] in config.toml.
REM  If PySide6 is missing, explain why and offer to install it right here.
REM  If no Python runs at all, show that guidance first (installing would not help).
if "%PY%"=="%~dp0_no_python.bat" (call "%PY%" & goto :done)
"%PY%" -c "import PySide6.QtWidgets, PySide6.QtUiTools" >nul 2>&1
if errorlevel 1 (
    echo.
    call "%~dp0_say.bat" tt_need_pyside
    echo "%PY%" -m pip install PySide6
    echo.
    call "%~dp0_say.bat" tt_install_now
    choice /c YN
    if errorlevel 2 goto :done
    "%PY%" -m pip install PySide6
    if errorlevel 1 goto :failed
)
"%PY%" -m syncnote timetable edit
if errorlevel 1 goto :done
exit /b 0

:failed
echo.
call "%~dp0_say.bat" tt_install_failed
:done
pause
