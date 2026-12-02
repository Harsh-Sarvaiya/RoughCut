@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" goto install
py -3.12 -m venv .venv || exit /b 1
:install
".venv\Scripts\python.exe" -m roughcut.setup_env || exit /b 1
if /i "%~1"=="--gui" goto gui
".venv\Scripts\python.exe" -m roughcut %*
exit /b %errorlevel%
:gui
".venv\Scripts\python.exe" -c "import tkinter, tkinterdnd2" || goto missingtk
start "" ".venv\Scripts\pythonw.exe" -m roughcut.gui
exit /b %errorlevel%
:missingtk
echo Install the Tcl/Tk component in your 64-bit Python 3.12 setup, then try again.
exit /b 1
