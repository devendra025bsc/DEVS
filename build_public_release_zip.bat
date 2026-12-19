@echo off
setlocal
pushd "%~dp0"
title DEVS v2.2.0 - Build Option A Public Release ZIP

if not exist ".venv\Scripts\python.exe" (
    call install_dependencies.bat
    if errorlevel 1 (
        popd
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pyinstaller pyarmor certifi truststore
if errorlevel 1 goto :failed

if exist "_obf_stage" rmdir /s /q "_obf_stage"
mkdir "_obf_stage"

echo [1/4] Protecting core GNSS, DCB and plotting modules with PyArmor...
pyarmor gen --output "_obf_stage" --recursive tec_processor.py data_fetcher.py plotter.py plotting data_sources quality_control
if errorlevel 1 (
    echo WARNING: PyArmor step failed; falling back to standard bytecode bundling...
    rmdir /s /q "_obf_stage"
    mkdir "_obf_stage"
    copy /Y tec_processor.py "_obf_stage\tec_processor.py" >nul
    copy /Y data_fetcher.py "_obf_stage\data_fetcher.py" >nul
    copy /Y plotter.py "_obf_stage\plotter.py" >nul
    xcopy /E /I /Y plotting "_obf_stage\plotting" >nul
    xcopy /E /I /Y data_sources "_obf_stage\data_sources" >nul
    xcopy /E /I /Y quality_control "_obf_stage\quality_control" >nul
)

echo [2/4] Staging application assets and launcher...
copy /Y app.py "_obf_stage\app.py" >nul
copy /Y DEVS.ini "_obf_stage\DEVS.ini" >nul
copy /Y LICENSE.txt "_obf_stage\LICENSE.txt" >nul
copy /Y DEVS_Readme.txt "_obf_stage\DEVS_Readme.txt" >nul
copy /Y GPS_TEC_Readme.txt "_obf_stage\GPS_TEC_Readme.txt" >nul
copy /Y README.md "_obf_stage\README.md" >nul
xcopy /E /I /Y assets "_obf_stage\assets" >nul
xcopy /E /I /Y docs "_obf_stage\docs" >nul
xcopy /E /I /Y installer "_obf_stage\installer" >nul

echo [3/4] Compiling standalone DEVS.exe...
set DEVS_BUILD_ROOT=%CD%\_obf_stage
python -m PyInstaller --clean --noconfirm --distpath "%CD%\dist" --workpath "%CD%\build" "_obf_stage\installer\DEVS.spec"
if errorlevel 1 goto :failed
rmdir /s /q "_obf_stage"

echo [4/4] Packaging Option A public release ZIP...
if exist "_public_stage" rmdir /s /q "_public_stage"
mkdir "_public_stage\DEVS_v2.2.0"
if not exist "release" mkdir "release"
if exist "release\DEVS_v2.2.0_Windows_x64.zip" del /f /q "release\DEVS_v2.2.0_Windows_x64.zip"

copy /Y "dist\DEVS.exe" "_public_stage\DEVS_v2.2.0\DEVS.exe" >nul
copy /Y "LICENSE.txt" "_public_stage\DEVS_v2.2.0\LICENSE.txt" >nul
copy /Y "README_USER.txt" "_public_stage\DEVS_v2.2.0\README_USER.txt" >nul
copy /Y "GPS_TEC_Readme.txt" "_public_stage\DEVS_v2.2.0\GPS_TEC_Readme.txt" >nul

powershell -NoProfile -Command "Compress-Archive -Path '_public_stage\DEVS_v2.2.0' -DestinationPath 'release\DEVS_v2.2.0_Windows_x64.zip' -Force"
if errorlevel 1 goto :failed
rmdir /s /q "_public_stage"

echo.
echo ============================================================
echo PUBLIC RELEASE ZIP READY:
echo   release\DEVS_v2.2.0_Windows_x64.zip
echo.
echo Contents inside public ZIP:
echo   - DEVS.exe
echo   - LICENSE.txt
echo   - README_USER.txt
echo   - GPS_TEC_Readme.txt
echo.
echo SHA-256 Checksum (publish alongside download link):
powershell -NoProfile -Command "(Get-FileHash 'release\DEVS_v2.2.0_Windows_x64.zip' -Algorithm SHA256).Hash"
echo ============================================================
pause
popd
exit /b 0

:failed
echo.
echo ERROR: Public release build failed. Review the output above.
pause
popd
exit /b 1
