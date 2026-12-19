# DEVS — Dynamic Earth & Ionosphere Visualization System

**Current build: v2.2.0** — publication export fixed at 2100 DPI for PNG and all rasterized content in PDF/SVG.

    pip install -r requirements.txt
    streamlit run app.py

| file | role |
|---|---|
| `app.py` | Streamlit UI: dates → station discovery → selection + map → fetch/process → figures/export |
| `data_fetcher.py` | All network I/O: station listings (BKG/CDDIS), IGS catalogue, RINEX/nav, CODE DCB, OMNIWeb, GIRO; retries, timeouts, atomic disk cache (`~/.devs_cache`, override with `DEVS_CACHE`) |
| `tec_processor.py` | Broadcast-orbit satellite positions, IPP @350 km, STEC (phase levelled to code), min-scalloping receiver bias, VTEC, ROT/ROTI, quiet-day baseline, keogram gridding, IGRF dip equator / EIA crests |
| `plotter.py` | Matplotlib figures (Panels 1–4), Plotly + Cartopy maps, export helper |
| `tests/` | Offline tests (synthetic observables with known truth; mocked-network headless UI test) |

## Data sources
* RINEX 3 daily obs + broadcast nav: **BKG** open IGS mirror (default, no login) or **CDDIS**
  (set `EARTHDATA_USER` / `EARTHDATA_PASS`).
* OMNIWeb 1-min (SYM-H, AE, IMF Bz GSM, Vsw) and OMNI2 hourly (Kp, Dst) from NASA SPDF.
* Satellite DCB: CODE monthly P1–P2 products from the official AIUB HTTPS archive. Without a compatible DCB product VTEC is *relative*; the software reports the missing-correction status.
* foF2/hmF2: GIRO DIDBase (best-effort) or CSV upload. ΣO/N₂ (TIMED/GUVI, GOLD): CSV upload (`time,on2`).

## Method notes
* STEC = 9.52·(P2−P1) TECU, carrier phase levelled to code per arc (sin²(el) weights, 3σ clipping); arcs split at gaps (>90 s) and phase jumps (>3 TECU).
* Receiver bias: minimum inter-satellite VTEC variance (closed-form least squares) after applying satellite DCBs.
* VTEC = STEC·cosχ′, thin shell 350 km. ROTI = σ(ROT) over 5 min per arc. Time is UTC (GPST − 18 s).
* Quiet-day "auto" mode ranks days of the month by Σ Kp, Σ Kp², max Kp from OMNI2 — an approximation of the GFZ international quiet-day list.
* EIA crests are drawn as ±15° dip-latitude contours (nominal, not observed).

## Tests
    python tests/test_processor_synthetic.py && python tests/test_plots.py && python tests/test_app_headless.py


## CODE DCB download fix (v1.1)

The CODE DCB downloader now uses the official file-by-file HTTPS product server:
`https://www.aiub.unibe.ch/download/CODE/YYYY/P1P2YYMM.DCB.Z`

The old `ftp.aiub.unibe.ch` host is no longer the supported download service. CODE/AIUB announced the move to HTTPS and decommissioning of FTP in 2025–2026. Monthly CODE DCB files are Unix-compressed `.Z` files, so DEVS now uses `unlzw3` to decompress them before parsing.

The downloader also retries interrupted streamed downloads up to three times, removes partial `.part` files, and only promotes a completed download into the cache. If the DCB product remains unavailable, the function returns an empty mapping with a warning; it does not insert zero biases. Downstream processing should preserve the existing missing-DCB/uncorrected status.

If you already have an old cache file named `P1P2YYMM.DCB`, it is not treated as the new `.DCB.Z` cache entry. The new compressed file is downloaded and cached separately.


### Windows RINEX cache file-lock handling

RINEX downloads now use a unique temporary `.part` filename for each worker/attempt,
close the HTTP response before the final rename, and retry atomic renames when Windows
or antivirus software briefly locks a file. Temporary-file cleanup is best-effort so
a transient lock does not hide the original download error. Existing cached RINEX
files are preserved.

## v1.3 reliability and analysis audit

This build adds cross-process file locks around shared cache targets, unique temporary
files for every download/decompression, atomic replacement, gzip integrity checks,
RINEX-header validation, and atomic station-day pickle caching. A failed forced refresh
no longer deletes the previously cached file before the replacement has completed.

The GPS observation reader now selects a coherent dual-frequency observable pair.
CODE P1-P2 satellite DCBs are applied only to P1/P2-compatible pairs (C1W/C2W or
C1P/C2P). Other supported pairs are retained for relative TEC, but the software does
not silently apply a P1-P2 DCB to a different signal definition. The station-day
metadata records the selected pair and whether a DCB was applied.

The ROT calculation also rejects differences spanning a gap longer than the configured
arc gap, and the ROTI plot handles empty scatter data safely.

Install/update dependencies from the project directory:

```powershell
python -m pip install -r requirements.txt
```

Run the application:

```powershell
python -m streamlit run app.py
```

The cache remains in `%USERPROFILE%\\.devs_cache` by default. Do not delete it as a
routine fix; valid downloaded observations and navigation files are reused.

### Validation status

- Python syntax compilation: passed.
- Focused download/DCB/concurrency tests: 6 passed.
- Synthetic TEC processor test: passed.
- Plot smoke test: passed; all 11 figure outputs generated.
- Streamlit headless integration test: not run in the audit environment because
  Streamlit was not installed there.
- Live BKG/CDDIS download and Windows antivirus/file-lock behavior: must still be
  confirmed on the user's Windows machine.

## v1.4 download-speed tuning

The transfer stream now writes 1 MiB chunks instead of 64 KiB chunks, reducing
per-chunk overhead on larger RINEX archives. Verified gzip archives receive a small
sidecar validation record, so later runs do not decompress and CRC-scan the same
cached archive on every access. The record is checked against the archive size and
modification timestamp; changed files are validated again.

The station-day pipeline defaults to four concurrent workers (previously three).
For a slower connection or a server that rate-limits requests, use 2–3 workers. For a
fast stable connection, try 5 workers. The setting is capped at six:

```powershell
$env:DEVS_DOWNLOAD_WORKERS = "5"
python -m streamlit run app.py
```

If you see HTTP 429/503 responses, repeated timeouts, or new file-lock errors, lower
the setting to `3` or `2`. More workers are not always faster; the best value depends
on the connection, server limits, disk speed, and CPU available for Hatanaka/TEC work.



## v2.0 – Historical plotting implementation (plotting/, data_sources/, quality_control/)
* Earlier releases exposed an Advanced plotting tab and a catalogue of secondary figures. That interface is not part of the current simplified application.
  Legacy implementation modules are retained for compatibility; see `docs/PLOTTING_METHODS.md` for developer/reference details.
* IONEX parser + validated GIM downloads (CDDIS/CODE), manual-URL validated downloads, download history.
* Existing processing, authentication and admin modules are unchanged; `plotter.py` and the original tabs are untouched.
* Not implemented (reported by the app, never faked): tomography; IGN/EarthScope/SOPAC automatic endpoints; IRI/NeQuick engine; Windows installer (scripts only, untested).
* Earlier releases supported selective generation of quick-view and publication plots. The current interface instead generates only the main synchronized figure.


## v2.1 – Native GPS_TEC support, S4 and desktop package

- Local input mode reads legacy GPS_TEC `.CMN` per-PRN files and `.STD` station summaries, and accepts sectioned or flat `.ini` settings. GPS_TEC `Time` is interpreted as UT; no 18-second RINEX GPST correction is applied to these already-UT files.
- ROTI is calculated with a centred cadence-aware window and population standard deviation (`ddof=0`) per uninterrupted arc. Arc identifiers include receiver coordinates to avoid cross-station collisions.
- Keogram interpolation is off by default; users must explicitly opt in. Matplotlib legend helpers include fallback placement for versions that do not support `outside ...` locations.
- Added multi-station and per-PRN S4 plotting with 0.2 / 0.3 / 0.5 reference lines.
- Plot UI is tick-only: all plots begin unchecked, each plot can be generated on its own, and bulk export includes only checked entries.
- The catalogue has 27 plot entries. Tomography remains disabled until a physically validated inversion implementation and adequate multi-station ray geometry are available.
- `DEVS.bat` and `install_dependencies.bat` provide a local Python desktop launch path. `build_windows_exe.bat` prepares a Windows PyInstaller build; a compiled Windows executable is not part of the ZIP produced from this Linux environment.
- New brand banner is stored at `assets/devs_brand.webp`.

See `DEVS_Readme.txt`, `GPS_TEC_Readme.txt`, `DEVS_v2.2_STAGE_REPORT.md`, and `docs/FORMULA_AUDIT_v2.2.md` for packaging and validation details.


## v2.2 – Provider adapters, 2100-DPI export and formula audit

- RINEX provider adapters are available for BKG, NASA CDDIS, IGN RGP, EarthScope and SOPAC. CODE/AIUB is correctly treated as a DCB/IONEX product source, not as an IGS station-observation archive. Provider credential inputs are session-scoped: Earthdata username/password, EarthScope bearer token, and anonymous-access email where applicable. BKG and IGN normally need no login.
- All publication PNG export paths are fixed to **2100 DPI**. PDF/SVG remain vector documents; rasterized components are rendered at 2100 DPI. In-app previews remain low-resolution and are not saved as publication files. Oversized canvases fail with an explicit safety-limit message rather than silently falling back to lower resolution.
- Broadcast satellite positions are evaluated at signal-transmission time, then rotated into the receive-epoch ECEF frame using the Earth-rotation/Sagnac transformation. A valid dual-frequency pseudorange provides the per-observation flight-time estimate; a 75-ms approximation is used only when no valid code range is present.
- Formula handling is documented in `docs/FORMULA_AUDIT_v2.2.md`: GPS L1/L2 STEC conversion, carrier-to-code leveling, complete compatible CODE DCB coverage, minimum-scalloping receiver bias, exact relative-VTEC pinning, thin-shell IPP/mapping, ROT/ROTI, detrending, IONEX scaling and TID spectral methods.
- Partial satellite-DCB coverage is not applied. Without complete compatible satellite DCBs and a valid receiver-bias solution, VTEC is explicitly relative and the station-day metadata records the relative reference.
- The formula/provider test suite includes numerical checks, a Sagnac rotation regression test, provider credential isolation, 2100-DPI pixel verification and partial-DCB fallback checks.

See `DEVS_v2.2_STAGE_REPORT.md` and `docs/FORMULA_AUDIT_v2.2.md` for validation and limitations.


## Simplified main-figure interface

The current v2.2.0 interface is intentionally simplified. The main application exposes
one scientific figure only: the synchronized SYM-H, IMF Bz (GSM), AE, VTEC, STEC and
ΔVTEC stack. Multiple selected stations are drawn together in that same figure.
The Advanced plotting tab, publication-plot catalogue, plot presets, quick-view tabs,
and secondary figure controls are no longer exposed in the main application UI.
The underlying legacy plotting modules are retained in the source package for
compatibility, but are not called by the simplified main application.
