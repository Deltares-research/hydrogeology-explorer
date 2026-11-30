@echo off
rem Starts the Hydrogeology explorer server in its own window, then opens it in the browser.
rem Usage: start_viewer.bat [port]   (default: [server] port in config.toml, else 8765)
setlocal
cd /d "%~dp0"
if not exist config.toml (
  echo No config.toml found: starting with defaults ^(GeoTOP/REGIS online, no local salinity/LHM data^).
  echo Copy config.example.toml to config.toml to use local data files.
)
set "PORT=%~1"
if "%PORT%"=="" (
  start "Hydrogeology explorer server" pixi run start
  set "URL_PORT=8765"
  for /f "tokens=2 delims== " %%p in ('findstr /r /c:"^port *=" config.toml 2^>nul') do set "URL_PORT=%%p"
) else (
  start "Hydrogeology explorer server" pixi run start --port %PORT%
  set "URL_PORT=%PORT%"
)

echo Waiting for the server to start...
ping -n 6 127.0.0.1 >nul
start "" "http://127.0.0.1:%URL_PORT%"
endlocal
