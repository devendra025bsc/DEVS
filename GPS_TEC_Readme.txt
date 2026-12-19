DEVS v2.2.0 - GPS_TEC FILE COMPATIBILITY
======================================

DEVS can directly read existing GPS_TEC text outputs. The legacy GPS_TEC.exe is
optional: it is not needed to import or plot .CMN and .STD files.

SUPPORTED FILES
---------------
1. .CMN - per-satellite observations
   Expected fields:
   MJdatet/Jdatet, Time, PRN, Az, Ele, Lat, Lon, Stec, Vtec, optional S4.
   - Time is decimal UT hours. DEVS does NOT subtract 18 seconds from this
     legacy GPS_TEC time field.
   - PRN numbers are normalised to G01...G32 where possible.
   - IPP longitude is wrapped into [-180, +180] degrees.
   - Sentinel values such as -99, -99.9, 999.99 and 9999 are treated as missing.
   - Satellite arcs are split at time gaps; ROT and centered 5-minute ROTI are
     calculated per arc using population standard deviation (ddof=0).
   - S4 columns support station-comparison and per-PRN S4 plots.

2. .STD - station-level VTEC summary
   Expected fields:
   UT time (decimal hours), mean VTEC, standard deviation, station latitude.
   - The date is read from the filename/header where possible.
   - If no date is available, choose the fallback date in the Local GPS_TEC UI.
   - .STD-only files support station-level VTEC, dVTEC (with quiet references),
     diurnal VTEC, anomaly and applicable space-weather plots.
   - Per-PRN, IPP, skyplot, ROTI and S4 plots require .CMN or processed RINEX data.

3. .INI - GPS_TEC.ini / DEVS.ini
   Sectioned INI and legacy flat KEY=VALUE settings are accepted. The DEVS.ini
   file beside app.py controls single-user mode, optional GPS_TEC.exe path and
   arc-gap settings. Do not place passwords in this file.

OPTIONAL LEGACY EXECUTABLE
--------------------------
On Windows, the UI can open an existing local GPS_TEC.exe using its configured
path. The executable and any Microsoft runtime DLLs required by that particular
legacy build must be obtained from its original trusted distribution. They are
not redistributed in this DEVS package. DEVS only launches the file selected by
the user; it does not silently download or install it.

TIME AND SCIENTIFIC NOTES
-------------------------
- GPS_TEC .CMN/.STD timestamps are treated as UT as specified by the legacy
  format. RINEX processing retains its separate GPST-to-UTC conversion.
- Missing/sentinel samples remain missing; DEVS does not replace them with zero.
- A plot is disabled or skipped when its required physical inputs are absent.
- Tomographic inversion remains unavailable until sufficient multi-station ray
  geometry and a validated inversion/background model are supplied.

For installation, see DEVS_Readme.txt. For details of the individual plots,
see docs/PLOTTING_METHODS.md.
