@echo off
REM Remote git-ops: run the owner's signed plan fetched from GitHub.
REM Only normalized git operations (src/syncnote/remote_ops.py); inert
REM until a signing secret is set (syncnote secrets set remote_ops).
call "%~dp0_common.bat"
REM After the job (never before a recording): Tailscale recovery install, admin only (no UAC),
REM deferred while a recording/stream is live. Keeps this script's exit code. One line after the
REM job on purpose: update.bat may rewrite this file while the job runs.
"%PY%" -m syncnote remote-ops poll %*
call "%~dp0_ts_step.bat" --unattended & call exit /b %%SN_TS_RC%%
