@echo off
rem Poacher Detecting System - one-click install. Double-click this file.
rem Installs Python, the packages and desktop shortcuts, then starts Poacher Detecting System. Needs internet once.
title Poacher Detecting System - install
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install.ps1" %*
echo.
pause
