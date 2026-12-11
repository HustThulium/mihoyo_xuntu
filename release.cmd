@echo off
setlocal
rem Let Windows PowerShell resolve its own modules when called from PowerShell 7.
set "PSModulePath="
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0release.ps1"
exit /b %errorlevel%
