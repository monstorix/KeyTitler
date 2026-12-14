@echo off
rem KeyTitler for Windows: double-click this file to install.
rem Install:   install.cmd
rem Uninstall: install.cmd -Uninstall
rem Options:   -SkipPlugin  -SkipDeps  -Python "C:\path\to\python.exe"
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
