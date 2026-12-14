@echo off
setlocal
cd /d "%~dp0.."
powershell.exe -NoLogo -NoProfile -File "%~dp0judge_setup.ps1" %*
exit /b %errorlevel%
