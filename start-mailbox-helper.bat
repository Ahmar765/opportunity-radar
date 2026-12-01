@echo off
cd /d "%~dp0"
if exist ".runtime\mailbox-helper.private.json" (
  ".venv\Scripts\python.exe" deployment\radar\start_mailbox_helper.py %*
) else (
  ".venv\Scripts\python.exe" deployment\radar\start_mailbox_helper.py --pair %*
)
pause
