@echo off
setlocal

REM StitchCut Windows Startup Script

REM A window opened by a double click closes together with this script, so after an
REM error it waits for a key.  Run from a command prompt, the script never waits.
set "THIS_COMMAND=%cmdcmdline:"=%"
set "STARTED_BY_CLICK="
set THIS_COMMAND | "%SystemRoot%\System32\find.exe" /i "/c %~f0" >nul && set "STARTED_BY_CLICK=1"

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [StitchCut] Virtual environment not found. Creating .venv...
    where python >nul 2>nul
    if errorlevel 1 (
        echo [StitchCut] Error: Python 3 is not installed or not in PATH.
        if defined STARTED_BY_CLICK pause
        exit /b 1
    )
    call python -m venv .venv
    if errorlevel 1 (
        echo [StitchCut] Error: Failed to create virtual environment.
        if defined STARTED_BY_CLICK pause
        exit /b 1
    )
    echo [StitchCut] Virtual environment created successfully.
)

REM Ask for what the program needs: "import stitchcut" always works in this folder,
REM because Python finds the local stitchcut directory, installed or not.
".venv\Scripts\python.exe" -c "import PySide6.QtWidgets, platformdirs" >nul 2>nul
if errorlevel 1 (
    echo [StitchCut] Installing StitchCut and dependencies in editable mode...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -e .
    if errorlevel 1 (
        echo [StitchCut] Error: Failed to install StitchCut dependencies.
        echo [StitchCut] The first start downloads them from the internet ^(PyPI^): check the connection and run this script again.
        if defined STARTED_BY_CLICK pause
        exit /b 1
    )
)

REM Launch application
".venv\Scripts\python.exe" -m stitchcut %*
if errorlevel 1 (
    echo [StitchCut] Error: StitchCut ended with an error.
    if defined STARTED_BY_CLICK pause
)
exit /b %errorlevel%
