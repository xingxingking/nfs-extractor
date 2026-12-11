@echo off
setlocal
cd /d "%~dp0"
set "NFS_PYTHON=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%NFS_PYTHON%" set "NFS_PYTHON=python"
"%NFS_PYTHON%" -X utf8 app.py gui
if errorlevel 1 pause
