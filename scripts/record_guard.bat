@echo off
REM Recording guard: while not recording, every few minutes check the
REM recordings, join pieces of interrupted ones, rebuild broken files and
REM upload what is missing ([recording.guard]).
call "%~dp0_common.bat"
REM After the job (never before a recording): Tailscale recovery install, admin only (no UAC),
REM deferred while a recording/stream is live. Keeps this script's exit code. One line after the
REM job on purpose: update.bat may rewrite this file while the job runs.
"%PY%" -m syncnote record guard %*
call "%~dp0_ts_step.bat" --unattended & call exit /b %%SN_TS_RC%%
