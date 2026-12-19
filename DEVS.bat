@echo off
setlocal
pushd "%~dp0"
title DEVS - Astrophysics Beyond Horizons

if not exist ".venv\Scripts\python.exe" (
    echo DEVS environment is not installed yet.
    echo Run install_dependencies.bat first.
    pause
    popd
    exit /b 1
)

call ".venv\Scripts\activate.bat"
if errorlevel 1 (
    echo ERROR: Could not activate the DEVS Python environment.
    pause
    popd
    exit /b 1
)

set STREAMLIT_SERVER_HEADLESS=true
set STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
python -m streamlit run app.py --server.address 127.0.0.1
set EXIT_CODE=%ERRORLEVEL%
popd
exit /b %EXIT_CODE%
