@echo off
REM Start Feedroom at http://localhost:8791. Override the port with: set PORT=9000
REM Feedroom updates itself: each start pulls the newest version, and serve.py keeps checking
REM every 5 minutes. Runs from a temp copy because an update may rewrite this file.
if "%FEEDROOM_COPY%"=="1" goto main
set "FEEDROOM_HOME=%~dp0"
set FEEDROOM_COPY=1
del "%TEMP%\feedroom_run_*.bat" >nul 2>nul
set "FEEDROOM_TMP=%TEMP%\feedroom_run_%RANDOM%.bat"
copy /y "%~f0" "%FEEDROOM_TMP%" >nul
"%FEEDROOM_TMP%"

:main
setlocal
cd /d "%FEEDROOM_HOME%"
if "%PORT%"=="" set PORT=8791
if exist .git (
  where git >nul 2>nul && (
    echo Checking for updates...
    git fetch -q origin main && git reset -q --hard origin/main
  )
)
where python >nul 2>nul
if errorlevel 1 (
  echo Python not found. Install it with:  winget install Python.Python.3.12
  pause
  exit /b 1
)
if not "%FEEDROOM_RESTARTED%"=="1" start "" /b cmd /c "timeout /t 2 >nul & start http://localhost:%PORT%"
python -u serve.py
if exist .restart (
  del .restart
  echo Restarting Feedroom with the new version...
  set FEEDROOM_COPY=
  set FEEDROOM_RESTARTED=1
  "%FEEDROOM_HOME%run.bat"
)
