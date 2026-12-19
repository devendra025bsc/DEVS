DEVS v2.2.0 - Dynamic Earth & Ionosphere Visualization System
==============================================================
Data | Explore | Visualize | Study
Made by: Devendra Bhetuwal

QUICK START (WINDOWS 10 / 11 x64)
---------------------------------
1. Extract all files from this ZIP into a writable folder (for example, C:\DEVS\).
   Do not run DEVS.exe directly from inside the compressed ZIP preview window.
2. Double-click DEVS.exe.
3. A local server window will start and automatically open DEVS in your default
   web browser at http://127.0.0.1:8501.
   (If Windows Defender SmartScreen prompts on first run, click "More info" ->
   "Run anyway".)

INCLUDED FILES
--------------
DEVS.exe              Standalone DEVS desktop application (no Python required).
LICENSE.txt           Software license terms and copyright notice.
README_USER.txt       Quick-start and usage guide.
GPS_TEC_Readme.txt    Notes on importing local GPS_TEC (.CMN / .STD) files.

DATA INPUT MODES
----------------
- Online GNSS Archives (BKG / NASA CDDIS / IGN / EarthScope / SOPAC):
  Select dates, discover stations, download RINEX/nav/OMNIWeb data, and generate
  the synchronized space-weather & TEC figure plus Quiet-versus-Storm VTEC plot.
  * BKG: open access (no credentials needed).
  * NASA CDDIS: click "Configure data-server credentials" to enter your NASA
    Earthdata username and password (kept in RAM for the active session only).
  * EarthScope / SOPAC / IGN: configure optional token/email in the same dialog.
- Local GPS_TEC Files (.CMN / .STD):
  Switch to "Local GPS_TEC Files (.CMN / .STD)" at the top of the workspace to
  import legacy text outputs directly without GPS_TEC.exe.

OUTPUT & CACHE LOCATION
-----------------------
- Exported figures (2100 DPI PNG, vector PDF, vector SVG) download directly
  through your browser.
- Downloaded GNSS/OMNIWeb files are cached locally under:
  %USERPROFILE%\.devs_cache
