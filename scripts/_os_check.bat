@echo off
REM =====================================================================
REM  Supported Windows check (user decision 2026-12-26). Python 3.10+,
REM  Playwright/Chromium, Tailscale, faster-whisper and PySide6 all need
REM  Windows 10 or later, so older PCs (XP, Vista, 7, 8.1) stop here with
REM  a clear message instead of failing later in an unreadable way.
REM  CurrentMajorVersionNumber exists only on Windows 10 and later; reg.exe
REM  exists on every Windows, so this works before Python is installed.
REM  Exit 0 = supported, 1 = unsupported. SN_OS_CHECK_SKIP=1 turns it off.
REM =====================================================================
if "%SN_OS_CHECK_SKIP%"=="1" exit /b 0
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v CurrentMajorVersionNumber >nul 2>&1
if not errorlevel 1 exit /b 0
echo.
echo [!] This PC runs a Windows version older than Windows 10. Sync Note needs Windows 10 or later.
chcp 65001 >nul 2>&1
call "%~dp0_say.bat" os_unsupported
exit /b 1
