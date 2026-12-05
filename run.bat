@echo off
cd /d "%~dp0"
if "%PORT%"=="" set PORT=8791
echo Feedroom running at http://localhost:%PORT%  (close this window to stop)
start "" http://localhost:%PORT%
python -m http.server %PORT% --bind 127.0.0.1
