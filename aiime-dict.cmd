@echo off
setlocal EnableExtensions

set "APP_DIR="
if exist "%~dp0python\python3\python.exe" set "APP_DIR=%~dp0"

if not defined APP_DIR (
  for /f "tokens=2,*" %%a in ('reg query "HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\AI IME_is1" /v InstallLocation 2^>nul ^| findstr /i "InstallLocation"') do set "APP_DIR=%%b"
)
if not defined APP_DIR (
  for /f "tokens=2,*" %%a in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\AI IME_is1" /v InstallLocation 2^>nul ^| findstr /i "InstallLocation"') do set "APP_DIR=%%b"
)
if not defined APP_DIR (
  for %%D in ("%ProgramFiles(x86)%\AI_IME" "%ProgramFiles%\AI_IME" "%LOCALAPPDATA%\Programs\AI_IME") do (
    if exist "%%~D\aiime_dict.py" set "APP_DIR=%%~D"
  )
)

if not defined APP_DIR (
  echo [aiime-dict] AI IME install directory not found. 1>&2
  exit /b 1
)
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

set "PY=%APP_DIR%\python\python3\python.exe"
set "SCRIPT=%APP_DIR%\aiime_dict.py"
set "PYTHONIOENCODING=utf-8"

if exist "%PY%" (
  "%PY%" "%SCRIPT%" %*
) else (
  python "%SCRIPT%" %*
)
exit /b %ERRORLEVEL%
