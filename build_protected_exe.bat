@echo off
setlocal
pushd "%~dp0"
title DEVS v2.2.0 - Build PyArmor-Protected Single-File EXE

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

echo [1/3] Obfuscating proprietary GNSS, DCB and plotting modules with PyArmor...
pyarmor gen --output "_obf_stage" --recursive tec_processor.py data_fetcher.py plotter.py plotting data_sources quality_control
if errorlevel 1 goto :failed

echo [2/3] Copying launcher, UI entry script, assets and license...
copy /Y app.py "_obf_stage\app.py" >nul
copy /Y DEVS.ini "_obf_stage\DEVS.ini" >nul
copy /Y LICENSE.txt "_obf_stage\LICENSE.txt" >nul
copy /Y DEVS_Readme.txt "_obf_stage\DEVS_Readme.txt" >nul
copy /Y GPS_TEC_Readme.txt "_obf_stage\GPS_TEC_Readme.txt" >nul
copy /Y README.md "_obf_stage\README.md" >nul
xcopy /E /I /Y assets "_obf_stage\assets" >nul
xcopy /E /I /Y docs "_obf_stage\docs" >nul
xcopy /E /I /Y installer "_obf_stage\installer" >nul

echo [3/3] Packaging single protected executable (dist\DEVS.exe)...
set DEVS_BUILD_ROOT=%CD%\_obf_stage
python -m PyInstaller --clean --noconfirm --distpath "%CD%\dist" --workpath "%CD%\build" "_obf_stage\installer\DEVS.spec"
if errorlevel 1 goto :failed

copy /Y LICENSE.txt dist\LICENSE.txt >nul
rmdir /s /q "_obf_stage"

echo.
echo ============================================================
echo Protected single-file executable ready: dist\DEVS.exe
echo License copied to:                      dist\LICENSE.txt
echo ============================================================
pause
popd
exit /b 0

:failed
echo.
echo ERROR: Protected EXE build failed. Review the output above.
pause
popd
exit /b 1
