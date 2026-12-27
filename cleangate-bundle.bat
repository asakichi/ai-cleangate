@echo off
setlocal
set "PS_EXE="
if defined CLEANGATE_PS (
    set "PS_EXE=%CLEANGATE_PS%"
) else (
    where pwsh >nul 2>&1
    if not errorlevel 1 (
        pwsh -NoProfile -Command "exit 0" >nul 2>&1
        if not errorlevel 1 set "PS_EXE=pwsh"
    )
    if not defined PS_EXE set "PS_EXE=powershell"
)
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\cleangate-bundle.ps1" %*
exit /b %ERRORLEVEL%
