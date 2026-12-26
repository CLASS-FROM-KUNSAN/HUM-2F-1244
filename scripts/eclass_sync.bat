@echo off
REM Collect eClass materials and upload them to releases.
REM Task Scheduler runs this periodically.
call "%~dp0_common.bat"
REM After the job (never before a recording): Tailscale recovery install, admin only (no UAC),
REM deferred while a recording/stream is live. Keeps this script's exit code. One line after the
REM job on purpose: update.bat may rewrite this file while the job runs.
"%PY%" -m syncnote eclass sync %*
call "%~dp0_ts_step.bat" --unattended & call exit /b %%SN_TS_RC%%
