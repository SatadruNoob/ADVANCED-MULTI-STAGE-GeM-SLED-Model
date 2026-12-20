@echo off
title GeM Portal Scraper - Production Launcher
setlocal enabledelayedexpansion

REM =====================================================
REM CONFIG
REM PROJECT_PATH = folder this .bat file is in (works on any drive)
REM =====================================================
set "PROJECT_PATH=%~dp0"
if "%PROJECT_PATH:~-1%"=="\" set "PROJECT_PATH=%PROJECT_PATH:~0,-1%"
set "VENV_PYTHON=%PROJECT_PATH%\.venv\Scripts\python.exe"
set "PORT=8501"
set "MAX_WAIT=60"

echo.
echo ===============================================
echo   GeM Portal Scraper Production Launcher
echo ===============================================
echo.
echo Project folder: %PROJECT_PATH%
echo.

REM =====================================================
REM STEP 1 - Kill anything using the port
REM =====================================================
echo Checking for processes using port %PORT%...

for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    echo Killing process with PID %%a
    taskkill /F /PID %%a >nul 2>&1
)

REM Extra cleanup for orphan streamlit processes
taskkill /F /IM streamlit.exe >nul 2>&1
taskkill /F /FI "WINDOWTITLE eq Streamlit*" >nul 2>&1

echo Port cleanup complete.
echo.

REM =====================================================
REM STEP 2 - Validate project folder
REM =====================================================
if not exist "%PROJECT_PATH%\launcher.py" (
    echo ERROR: launcher.py not found in %PROJECT_PATH%
    echo Make sure this .bat file is inside the project folder.
    pause
    exit /b 1
)

cd /d "%PROJECT_PATH%"

REM =====================================================
REM STEP 3 - Create virtual environment if missing
REM =====================================================
set "VENV_OK=0"
if exist "%VENV_PYTHON%" (
    "%VENV_PYTHON%" -c "import sys" >nul 2>&1
    if not errorlevel 1 set "VENV_OK=1"
)

if "%VENV_OK%"=="0" (
    if exist "%PROJECT_PATH%\.venv" (
        echo Existing virtual environment is broken ^(its base Python is missing^).
        echo Removing it and rebuilding...
        rmdir /s /q "%PROJECT_PATH%\.venv"
    ) else (
        echo Virtual environment not found. Creating it now...
    )
    echo.

    REM Find a working system Python: try the py launcher first, then PATH
    set "SYS_PY="
    py -3 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "SYS_PY=py -3"
    if not defined SYS_PY (
        python -c "import sys" >nul 2>&1
        if not errorlevel 1 set "SYS_PY=python"
    )
    if not defined SYS_PY (
        echo ERROR: No working Python found on this computer.
        echo Install Python 3 from python.org and tick "Add python.exe to PATH",
        echo then run this file again.
        pause
        exit /b 1
    )

    echo Using system Python: !SYS_PY!
    !SYS_PY! -m venv ".venv"
    if errorlevel 1 (
        echo ERROR: Failed to create virtual environment.
        pause
        exit /b 1
    )

    echo Installing requirements...
    "%VENV_PYTHON%" -m pip install --upgrade pip
    "%VENV_PYTHON%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo ERROR: Failed to install requirements.
        pause
        exit /b 1
    )

    echo Installing Playwright Chromium browser...
    "%VENV_PYTHON%" -m playwright install chromium
    if errorlevel 1 (
        echo ERROR: Failed to install Playwright Chromium.
        pause
        exit /b 1
    )

    echo.
    echo Virtual environment setup complete.
    echo.
)

echo Using virtual environment Python:
echo %VENV_PYTHON%
echo.

REM =====================================================
REM STEP 4 - Start Python launcher
REM =====================================================
echo Starting Streamlit launcher...
start "GeM Scraper Server" cmd /k ""%VENV_PYTHON%" launcher.py"

echo Waiting for server to become available...

REM =====================================================
REM STEP 5 - Wait until port is LIVE
REM =====================================================
set /a counter=0

:CHECK_PORT
set /a counter+=1

netstat -ano | findstr ":%PORT% " | findstr LISTENING >nul

if %errorlevel%==0 (
    echo Server is LIVE!
    goto OPEN_BROWSER
)

if %counter% GEQ %MAX_WAIT% (
    echo ERROR: Server failed to start within %MAX_WAIT% seconds.
    echo Check the "GeM Scraper Server" window for errors.
    pause
    exit /b 1
)

timeout /t 1 >nul
goto CHECK_PORT

REM =====================================================
REM STEP 6 - Open browser
REM =====================================================
:OPEN_BROWSER
echo Opening browser...
start http://localhost:%PORT%

echo.
echo ===== SUCCESS =====
echo Application started successfully.
echo.
exit