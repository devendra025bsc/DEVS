@echo off
setlocal
pushd "%~dp0"
title DEVS v2.2.0 - Build Single-File Windows EXE

if not exist ".venv\Scripts\python.exe" (
    call install_dependencies.bat
    if errorlevel 1 (
        popd
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pyinstaller certifi truststore
if errorlevel 1 goto :failed

set DEVS_BUILD_ROOT=%CD%
python -m PyInstaller --clean --noconfirm installer\DEVS.spec
if errorlevel 1 goto :failed

copy /Y LICENSE.txt dist\LICENSE.txt >nul
echo.
echo ============================================================
echo Single-file executable ready: dist\DEVS.exe
echo License copied to:            dist\LICENSE.txt
echo ============================================================
pause
popd
exit /b 0

:failed
echo.
echo ERROR: Single-file EXE build failed. Review the output above.
pause
popd
exit /b 1
