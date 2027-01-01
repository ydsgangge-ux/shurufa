@echo off
chcp 936 >nul
setlocal
title AI IME - Install Local AI (deps + model)

rem ============================================================
rem  Double-click to install llama-cpp-python and download model.
rem  Uses system 64-bit Python (PIME's 32-bit 3.8 is excluded).
rem  If installed under Program Files, right-click -> Run as admin.
rem ============================================================

set "APP=%~dp0"
if "%APP:~-1%"=="\" set "APP=%APP:~0,-1%"
set "MODELS=%APP%\python\input_methods\ai_ime\models"
if not exist "%MODELS%" set "MODELS=%APP%\models"

set "PAUSEATEND=1"
for %%a in (%*) do if /I "%%a"=="-Quiet" set "PAUSEATEND="

echo ============================================================
echo   AI IME local AI installer
echo   App dir  : %APP%
echo   Model dir: %MODELS%
echo   Contents : llama-cpp-python (latest) + Qwen3.5-0.8B (~500MB)
echo ============================================================
echo.

where powershell >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PowerShell not found.
    if defined PAUSEATEND pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%\install_ai_deps.ps1" -AppDir "%APP%" -ModelsDir "%MODELS%" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
    echo [FAILED] exit code %RC%
    echo See: "%APP%\ai_deps_status.txt"
    echo If installed under Program Files, run this file as administrator.
) else (
    echo [OK] local AI ready. Switch input method again to take effect.
    echo      Without a cloud key, slot 9 falls back to the local model.
)

if defined PAUSEATEND pause
exit /b %RC%
