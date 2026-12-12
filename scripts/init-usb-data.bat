@echo off
chcp 65001 >nul

pwsh -NoProfile -Command "exit 0" >nul 2>&1
if %ERRORLEVEL%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0init-usb-data.ps1"
  exit /b %ERRORLEVEL%
)

powershell -NoProfile -Command "exit 0" >nul 2>&1
if %ERRORLEVEL%==0 (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0init-usb-data.ps1"
  exit /b %ERRORLEVEL%
)

if exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" (
  "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0init-usb-data.ps1"
  exit /b %ERRORLEVEL%
)

echo [ERROR] Executable PowerShell (pwsh / powershell) not found.
pause
exit /b 1
