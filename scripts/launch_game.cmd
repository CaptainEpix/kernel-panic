@echo off
setlocal
cd /d "%~dp0.."

where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
    if not errorlevel 1 goto launch_with_py
)

where python >nul 2>nul
if errorlevel 1 (
    echo Python 3.10 or later is required.
    echo Install Python from https://www.python.org/downloads/windows/ and try again.
    exit /b 2
)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo Python 3.10 or later is required. Check the Python installation and try again.
    exit /b 2
)
python scripts\frontend.py %*
exit /b %errorlevel%

:launch_with_py
py -3 scripts\frontend.py %*
exit /b %errorlevel%