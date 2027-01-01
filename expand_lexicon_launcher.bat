@echo off
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
    python expand_lexicon_launcher.py
) else (
    "%~dp0python\python3\python.exe" expand_lexicon_launcher.py
)
pause
