@echo off
REM Unattended night transcription (Task Scheduler). Runs without asking.
call "%~dp0_common.bat"
REM After the job (never before a recording): Tailscale recovery install, admin only (no UAC),
REM deferred while a recording/stream is live. Keeps this script's exit code. One line after the
REM job on purpose: update.bat may rewrite this file while the job runs.
"%PY%" -m syncnote --quiet transcribe queue
call "%~dp0_ts_step.bat" --unattended & call exit /b %%SN_TS_RC%%
