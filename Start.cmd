@echo off
cd /d "%~dp0"
python -X utf8 app.py gui
if errorlevel 1 pause
