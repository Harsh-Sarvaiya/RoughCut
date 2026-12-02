@echo off
setlocal
call "%~dp0edit.cmd" --gui
if not errorlevel 1 exit /b 0
pause
exit /b 1
