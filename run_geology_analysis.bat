@echo off
cd /d "%~dp0"
pixi run python analyze_geology.py
pause
