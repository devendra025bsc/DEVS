@echo off
setlocal
pushd "%~dp0.."
title DEVS v2.2.0 - PyInstaller build

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Run install_dependencies.bat before building.
    popd
    exit /b 1
)
call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pyinstaller certifi truststore
if errorlevel 1 goto :failed

python -m PyInstaller --clean --noconfirm --onedir --name DEVS ^
  --collect-all streamlit --collect-all cartopy --collect-all georinex --collect-all hatanaka --collect-all ppigrf --collect-all certifi --collect-all truststore --collect-all requests --collect-all urllib3 --collect-all charset_normalizer --collect-all idna ^
  --add-data "app.py;." --add-data "DEVS.ini;." --add-data "DEVS_Readme.txt;." --add-data "GPS_TEC_Readme.txt;." ^
  --add-data "README.md;." --add-data "LICENSE.txt;." ^
  --add-data "assets;assets" --add-data "plotting;plotting" --add-data "data_sources;data_sources" --add-data "quality_control;quality_control" --add-data "docs;docs" ^
  --add-data "tec_processor.py;." --add-data "data_fetcher.py;." --add-data "plotter.py;." ^
  installer\launcher.py
if errorlevel 1 goto :failed

echo.
echo PyInstaller one-folder build completed in dist\DEVS.
echo To create an installer, compile installer\DEVS.iss using Inno Setup 6.
popd
exit /b 0

:failed
echo.
echo ERROR: PyInstaller build failed. Review the output above.
popd
exit /b 1
