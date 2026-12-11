@echo off
cd /d "%~dp0"
python -m shorts_maker.gui
if errorlevel 1 pause
