@echo off
rem Starts the Hydrogeology explorer server in its own window, then opens it in the browser.
rem Usage: start_viewer.bat [port]   (default port 8765)
setlocal
cd /d "%~dp0"
set "PORT=%~1"
if "%PORT%"=="" set "PORT=8765"

echo Starting Hydrogeology explorer server on port %PORT%...
start "Hydrogeology explorer server" pixi run python webapp.py --port %PORT%

echo Waiting for the server to start...
ping -n 6 127.0.0.1 >nul

start "" "http://127.0.0.1:%PORT%"

endlocal
