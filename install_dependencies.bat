@echo off
setlocal EnableDelayedExpansion
pushd "%~dp0"
title DEVS - Install Dependencies

echo ============================================================
echo DEVS v2.2.0 - Python environment setup
echo ============================================================

if not exist ".venv\Scripts\python.exe" (
    echo Searching for 64-bit Python 3.11+...
    for %%V in (3.12 3.11 3.13 3) do (
        if not exist ".venv\Scripts\python.exe" (
            py -%%V -c "import sys, venv; assert sys.version_info >= (3,11) and sys.maxsize > 2**32" >nul 2>&1
            if not errorlevel 1 (
                echo Found 64-bit Python via py -%%V
                py -%%V -m venv .venv
            )
        )
    )
    for %%D in ("%LocalAppData%\Programs\Python\Python313" "%LocalAppData%\Programs\Python\Python312" "%LocalAppData%\Programs\Python\Python311" "C:\Program Files\Python313" "C:\Program Files\Python312" "C:\Program Files\Python311") do (
        if not exist ".venv\Scripts\python.exe" (
            if exist "%%~D\python.exe" (
                echo Found %%~D\python.exe
                "%%~D\python.exe" -m venv .venv
            )
        )
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: 64-bit Python 3.11+ was not found.
    echo Install 64-bit Python 3.11 or 3.12 from python.org and retry.
    pause
    popd
    exit /b 1
)

call ".venv\Scripts\activate.bat"
if errorlevel 1 (
    echo ERROR: Could not activate .venv.
    pause
    popd
    exit /b 1
)

python -m pip install --upgrade pip
if errorlevel 1 goto :failed
python -m pip install -r requirements.txt
if errorlevel 1 goto :failed

echo.
echo Dependencies installed. Run build_public_release_zip.bat next.
pause
popd
exit /b 0

:failed
echo.
echo ERROR: Dependency installation failed. Read the pip error above.
echo Do not delete your research data or download cache.
pause
popd
exit /b 1
