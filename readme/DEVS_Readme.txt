DEVS v2.2.0 - DESKTOP PACKAGE
===========================
Data | Explore | Visualize | Study
Astrophysics Made Easier

CONTENTS
--------
DEVS.bat                    Launch the local Streamlit desktop workspace.
install_dependencies.bat    Create the local Python environment and install packages.
build_windows_exe.bat       Build a Windows one-folder executable (run on Windows).
DEVS.ini                    Local application and GPS_TEC compatibility settings.
GPS_TEC_Readme.txt          GPS_TEC .CMN/.STD/.INI format and time-handling notes.
app.py                      Main DEVS application.
assets/devs_brand.webp      DEVS brand artwork supplied for this build.
assets/blackhole_background.webp  Background artwork.
data_sources/               Provider registry, IONEX reader and GPS_TEC parser.
plotting/                   Retained plotting support modules; advanced UI is disabled.
quality_control/            Data and figure validation utilities.
installer/                  PyInstaller launcher and Inno Setup files.
tests/                      Offline synthetic and regression tests.

INSTALL AND START (WINDOWS)
---------------------------
1. Install 64-bit Python 3.11 (or another version supported by all packages).
2. Extract the DEVS ZIP to a writable folder (avoid Program Files for a source run).
3. Double-click install_dependencies.bat once and allow it to finish.
4. Double-click DEVS.bat to launch DEVS in your local browser.

DEVS runs on 127.0.0.1 by default through Streamlit. Keep it local; do not expose
its development server to an untrusted network.

DATA INPUT MODES
----------------
- Online IGS RINEX (BKG / CDDIS): use the existing online download/process path.
  CDDIS Earthdata credentials are supplied through the existing environment or
  authentication flow; do not store passwords in DEVS.ini.
- Local GPS_TEC Files (.CMN / .STD): import the native legacy text products.
  The GPS_TEC.exe executable is optional and is not required for file import.

PLOTTING
--------
The catalogue has 27 entries. Every plot starts unticked. Tick only the plots to
preview or export, or use an individual Plot button. Each exported figure is a
separate PNG; all publication PNGs export at a fixed 2100 DPI. PDF/SVG remain vector formats. Combined station plots compare the
selected stations in one figure, while individual output is stored separately.
A figure is not generated when its required data are missing. Tomography is
explicitly unavailable pending a validated inversion method and adequate ray
coverage. See docs/PLOTTING_METHODS.md for plot-by-plot requirements.


LEGACY GPS_TEC.exe AND OTHER UTILITIES
--------------------------------------
DEVS can read .CMN and .STD files without GPS_TEC.exe, WinSCP or the old Microsoft
runtime DLLs. To launch a GPS_TEC.exe you already have, enter its full path in
DEVS.ini or the Local GPS_TEC Files panel. The legacy executable and its required
DLLs are not included because they were not supplied with this project and may
be subject to separate licensing. WinSCP is not used by DEVS; its supported data
retrieval path uses the existing Python HTTPS clients.

WINDOWS EXECUTABLE / INSTALLER
------------------------------
build_windows_exe.bat must be run on Windows. It uses PyInstaller to create a
one-folder build under dist/DEVS. Then open installer/DEVS.iss with Inno Setup 6
and compile it to create the Setup installer. This build environment is Linux,
so a Windows .exe/Setup installer is NOT included or claimed as tested here.

OUTPUT AND CACHE
----------------
Publication figures and reports are written to the selected output folder.
RINEX and download caches are kept in the DEVS cache location under the user
profile. Keep research inputs and cache backups separately from the application
ZIP. See docs/ for additional details.


Provider notes (v2.2.0): BKG is open; CDDIS uses Earthdata username/password; EarthScope uses a bearer access token; IGN normally permits public HTTPS access; SOPAC uses anonymous access with an email password. CODE/AIUB supplies DCB and IONEX products, not station RINEX observations. Credentials are stored only in application memory for the current session.

Scientific note: VTEC is absolute only when a complete compatible satellite DCB set is applied and the receiver-bias solution succeeds. Otherwise it is relative and must not be compared as an absolute TEC level. See docs/FORMULA_AUDIT_v2.2.md.

Main application UI: one synchronized scientific figure only (SYM-H, IMF Bz, AE, VTEC, STEC and ΔVTEC). Advanced plotting tabs and secondary plot choices are removed.
