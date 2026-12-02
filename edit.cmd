@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" goto install
py -3.12 -m venv .venv || exit /b 1
:install
if exist ".venv\roughcut-ready" goto edit
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
echo ready>".venv\roughcut-ready"
:edit
".venv\Scripts\python.exe" -m roughcut %*
exit /b %errorlevel%
