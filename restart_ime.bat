@echo off
title AI IME Restart
cd /d "%~dp0"

:: Do NOT force UAC elevation: restarting PIMELauncher as Administrator breaks
:: communication with normal (non-elevated) desktop apps and text boxes.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0restart_ime.ps1"
pause
