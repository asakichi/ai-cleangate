@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\cleangate-bundle.ps1" %*
exit /b %ERRORLEVEL%
