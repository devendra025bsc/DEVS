# DEVS v2.1 – Build and validation report

## Scope of this build

This release is a patch to the uploaded DEVS v2.0 project. It retains the existing
online RINEX and local account architecture and adds native GPS_TEC compatibility,
S4 plotting, the requested tick-only plot workflow, updated branding, and Windows
source-package launch/build files.

## Implemented changes

1. **GPS_TEC `.CMN` reader** (`data_sources/gps_tec_loader.py`)
   - Parses `MJdatet`/`Jdatet`, `Time`, `PRN`, `Az`, `Ele`, `Lat`, `Lon`, `Stec`,
     `Vtec`, and optional `S4` fields.
   - Uses the legacy GPS_TEC time field as UT; it does not apply the RINEX GPST-to-UTC
     correction.
   - Screens known sentinel values, normalises numeric PRNs, wraps IPP longitude,
     reconstructs arcs and derives ROT / centred cadence-aware five-minute ROTI.

2. **GPS_TEC `.STD` reader and settings**
   - Parses UT-hour station VTEC summaries, their standard deviation and station
     latitude; filename/header dates are preferred, with a UI fallback date.
   - `.STD`-only station series support station-level plots. PRN-dependent plots are
     explicitly gated because `.STD` contains no satellite-level geometry.
   - Reads sectioned and legacy flat `KEY=VALUE` INI files. Malformed arc-gap values
     fall back safely to 90 seconds.

3. **Optional legacy executable launch**
   - A Windows-only runner starts a user-selected existing `GPS_TEC.exe` with
     `shell=False`. DEVS does not bundle or download the legacy executable or its
     companion DLLs.

4. **Processing and plotting fixes**
   - The RINEX ROTI implementation uses centred rolling windows, cadence-derived
     `min_periods`, and `ddof=0` per arc.
   - RINEX arc UIDs include the receiver location so two stations processing the
     same satellite and timestamp cannot accidentally share an identifier.
   - Keogram interpolation defaults to `False`; missing bins remain `NaN` unless
     the user explicitly opts in.
   - Legend placement has fallbacks for older Matplotlib versions.
   - Added station-comparison S4 and per-PRN S4 figures with 0.2 / 0.3 / 0.5
     reference lines.

5. **Plot UI and branding**
   - Two input modes: online IGS RINEX and local GPS_TEC files.
   - Every catalogue plot starts unticked; a single-plot action, untick-all,
     ticked-only preview and ticked-only PNG export are available.
   - The catalogue contains 27 entries. Tomographic inversion remains unavailable
     by design and is reported as such rather than generating a placeholder plot.
   - Replaced the top-bar logo with the supplied `DEVS_ Astrophysics Beyond Horizons`
     WEBP artwork.

6. **Windows package layout**
   - Added `DEVS.bat`, `install_dependencies.bat`, `build_windows_exe.bat`, `DEVS.ini`,
     `DEVS_Readme.txt`, and `GPS_TEC_Readme.txt`.
   - Updated the PyInstaller and Inno Setup scripts to version 2.1.0.
   - No dummy DLLs or WinSCP binaries are included. The current DEVS downloader uses
     Python HTTPS clients; those old support files are not runtime dependencies.

## Validation performed in this environment

- Python `compileall`: passed.
- GPS_TEC / S4 / keogram regression tests: **8 passed**.
- Publication legend / plot-fix tests: **3 passed**.
- Downloader concurrency, speed, DCB and Windows-lock tests: **9 passed**.
- Local account tests: **7 passed**.
- Synthetic TEC processor script: passed, including the observable-pair checks.
- Existing plotting smoke script: passed; all 11 original figures were generated.
- 3-D FFT synthetic recovery script: passed; recovered wavelength, period, bearing and
  phase speed were within the test tolerances and sparse-network gating worked.
- GIM / differential map / TEC validation / polar / TID manager script: passed; synthetic
  validation recovered the injected +0.5 TECU bias and relative-VTEC validation was refused.
- Python source compilation and final ZIP integrity: passed.

## Not verified / known limitations

- Streamlit is not installed in this Linux build runtime. A package install was attempted,
  but the host could not resolve the package index; therefore the interactive Streamlit
  browser session and Streamlit headless UI tests were not executed.
- The full `tests/test_plotting_manager.py` synthetic all-catalogue/export script
  exceeded the 240-second run limit. The complete legacy test collection also exceeded
  the available execution window. This is recorded as a timeout, not a pass.
- No live BKG/CDDIS RINEX downloads, NASA Earthdata authentication, real GPS_TEC
  station files, or external IONEX datasets were available for end-to-end validation.
- The Windows PyInstaller and Inno Setup scripts were updated but cannot be compiled or
  tested on this Linux host. The ZIP is a source/portable desktop package, not a compiled
  Windows `.exe` installer.
- The GPS_TEC `.exe` and optional Microsoft runtime DLLs are not redistributed. The
  user must provide a legitimate local copy if they wish to launch that legacy program.
- Tomography remains unimplemented pending a validated inversion algorithm and
  adequate ray coverage. Provider connectors previously marked not implemented in the
  v2.0 project have not been promoted to implemented in this patch.

## Reproducible checks

```powershell
python -m compileall -q .
python -m pytest -q tests/test_gps_tec_loader.py tests/test_gps_tec_plots_and_keogram.py
python -m pytest -q tests/test_publication_plot_fixes.py
python -m pytest -q tests/test_dcb_download_fix.py tests/test_download_concurrency.py tests/test_download_speed.py tests/test_windows_download_lock_fix.py
```
