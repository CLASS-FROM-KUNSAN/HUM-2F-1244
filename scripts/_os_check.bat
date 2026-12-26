@echo off
REM =====================================================================
REM  Windows version notice. NEVER stops anything (user decision
REM  2026-12-26: do not block or exclude older PCs; Windows 10 1607 LTSB
REM  build 14393 MUST install and run). It only says which compatible paths
REM  this PC will use:
REM   - Windows 10 before 1809 (build < 17763): no tar.exe/curl.exe before
REM     1803 and no winget on LTSB, so Python is unpacked with the built-in
REM     .NET extractor (_expand_targz.ps1) and git/gh/ffmpeg/Tailscale come
REM     from direct downloads instead of winget.
REM   - older than Windows 10: not tested; setup still goes on.
REM  CurrentMajorVersionNumber exists only on Windows 10+; reg.exe exists on
REM  every Windows, so this works before Python is installed.
REM  Always exits 0. SN_OS_CHECK_SKIP=1 turns the notice off.
REM =====================================================================
if "%SN_OS_CHECK_SKIP%"=="1" exit /b 0
set "SN_WIN_BUILD="
for /f "tokens=3" %%a in ('reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v CurrentBuildNumber 2^>nul') do set "SN_WIN_BUILD=%%a"
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v CurrentMajorVersionNumber >nul 2>&1
if errorlevel 1 goto :sn_older
if not defined SN_WIN_BUILD exit /b 0
if %SN_WIN_BUILD% GEQ 17763 exit /b 0
echo.
echo [i] Windows 10 build %SN_WIN_BUILD%: older build - installing through compatible paths.
chcp 65001 >nul 2>&1
call "%~dp0_say.bat" os_old_win10
exit /b 0
:sn_older
echo.
echo [i] Windows older than 10: not tested - setup continues anyway.
chcp 65001 >nul 2>&1
call "%~dp0_say.bat" os_unsupported
exit /b 0
