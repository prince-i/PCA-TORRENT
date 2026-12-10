@echo off
setlocal
cd /d "%~dp0"

set "VENV_PYTHONW=%~dp0.venv\Scripts\pythonw.exe"
set "VENV_PYTHON=%~dp0.venv\Scripts\python.exe"
set "ENTRY=%~dp0PCA-TORRENT.pyw"

if not exist "%VENV_PYTHONW%" (
    echo Creating PCA-TORRENT virtual environment...
    python -m venv "%~dp0.venv"
    if errorlevel 1 (
        echo Failed to create .venv. Ensure Python 3.11+ is installed and on PATH.
        pause
        exit /b 1
    )
    "%VENV_PYTHON%" -m pip install --upgrade pip
    "%VENV_PYTHON%" -m pip install -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo Failed to install dependencies from requirements.txt.
        pause
        exit /b 1
    )
)

REM LAUNCH WINDOWLESS SO NO CONSOLE WINDOW REMAINS OPEN.
start "" "%VENV_PYTHONW%" "%ENTRY%" %*
exit /b 0
