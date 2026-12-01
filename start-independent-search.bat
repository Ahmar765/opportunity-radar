@echo off
cd /d "%~dp0"
set "RADAR_SEARCH_PROVIDER=local"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" salon_verifier\app.py %*
) else (
    python salon_verifier\app.py %*
)
