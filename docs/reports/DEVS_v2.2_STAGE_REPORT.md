# DEVS v2.2.0 — provider, publication export and formula-audit report

## Scope

This package is based on the user's uploaded DEVS v2.1.0 source package. Existing authentication, admin controls, GPS_TEC support, data processing, plotting catalogue and Windows launch scripts are retained. The work adds provider-specific archive adapters and credential handling, enforces 2100-DPI publication rendering, and tightens several scientific calculations identified during formula review.

## Provider adapters and credentials

| Source | Adapter role | Authentication in DEVS |
|---|---|---|
| BKG | Daily RINEX 3 observations and broadcast navigation | Public HTTPS; no login form required |
| NASA CDDIS | RINEX 3, broadcast navigation and IONEX products | NASA Earthdata username/password dialog |
| IGN France RGP | RINEX 3 observation/navigation listings; hourly observation merge | Public HTTPS; optional anonymous email if requested by server |
| EarthScope Consortium | RINEX 3 observation/navigation archives | Session-only Bearer token field |
| SOPAC / Scripps | Legacy RINEX 2 observations and broadcast navigation | Anonymous username plus user-supplied email password |
| CODE / AIUB | Monthly satellite DCB and IONEX GIM products | Public product download; it is not a station RINEX observation archive |
| GPS_TEC local | `.CMN`, `.STD`, `.INI` offline inputs | No network login |

Provider credentials are stored in process memory under the current Streamlit session identifier. They are not placed in `DEVS.ini`, download history, text logs or the release ZIP. Provider adapter classes and registry metadata are present; live provider login and full real-file downloads were not available for end-to-end testing here. Directory structures, file availability, retention and access policy can change at the provider's end; DEVS records clear HTTP/authentication errors.

## Implemented scientific and rendering changes

1. Publication PNG and direct export routes now enforce 2100 DPI. PDF/SVG stay vector; rasterized content uses 2100 DPI. Previews remain low resolution. The exporter rejects non-2100 DPI and refuses oversized canvases at the memory/pixel safety guard rather than silently lowering resolution.
2. The old direct `plotter.fig_bytes` export now enforces the same DPI and resets the global tight-bbox setting so fixed figure dimensions yield the declared pixel dimensions.
3. Broadcast satellite ECEF positions are rotated from the transmit-time frame to the receive-time ECEF frame using the Earth-rotation/Sagnac matrix. A valid per-observation code pseudorange estimates flight time; 75 ms is a fallback only.
4. GPST-to-UTC conversion uses a historical leap-second schedule rather than a fixed 18 s for all dates. The receiver-bias estimator now bins on UTC-aligned five-minute boundaries.
5. Carrier-to-code leveling recomputes final arc offsets from the final retained mask after clipping.
6. Legacy keogram gridding now uses the same median-per-cell statistic as the advanced keogram module. Empty cells remain NaN.
7. The previous relative VTEC fallback now uses an exact bisection solution so the requested 2nd percentile is 1 TECU even with differing mapping factors. This remains a relative reference, not an absolute calibration.
8. Partial or incompatible satellite DCB sets are not applied. Absolute VTEC status requires full compatible DCB coverage and a finite receiver-bias estimate.
9. The wavelet AR(1) red-noise parameter accepts negative as well as positive lag-1 correlation.

## Validation performed

The following checks were executed in the build environment:

- Python compilation: passed.
- Focused science-formula, provider credential/registry, GPS_TEC loader and plot, publication compatibility, DCB-download and Windows-lock tests: **36 passed** in the final focused run, including formula audit, provider registry/credentials, GPS_TEC loader and plot/keogram, publication export, DCB download, Windows file-lock and auth-manager tests.
- Exact one-inch PNG output: verifies a 2100 × 2100 pixel image and 2100-DPI metadata.
- Legacy plot smoke script: passed; produced the expected plot set and checked a 2100-DPI PNG export.
- Synthetic TID FFT: passed; recovered the known injected wave properties and rejected a sparse-network case.
- Synthetic full-chain processor: passed with injected receiver bias recovery and partial-DCB fallback assertions.
- Sagnac frame rotation: checks the sign of the x-y rotation, preservation of vector norm and unchanged z coordinate.
- Historical GPS–UTC offsets: checks pre-2017 17-second and post-2017 18-second behavior.
- Relative-VTEC pin: checks exact percentile target and elevation fallback.
- Carrier-leveling regression: confirms a rejected code outlier does not bias the final arc offset.
- Keogram regression: checks median aggregation and NaN for empty cells.
- Provider auth unit tests: verify EarthScope Bearer tokens, CDDIS username/password, SOPAC anonymous/email, and session-to-session isolation.

The full synthetic processor test was run separately and passed. It covers a simulated day with known receiver/satellite biases, injected cycle slips and an intentionally incomplete satellite-DCB set. The legacy plot smoke script and synthetic TID FFT script also passed. The GIM/polar/TID manager integration script and combined full high-resolution plotting batch did not complete within the four-minute execution limit, so no pass is claimed for those full workflows. The full all-catalogue 2100-DPI batch is computationally expensive and exceeded the four-minute runtime limit. It is not claimed as passed.

## Important limitations

- The build environment is not a Windows desktop. PyInstaller and Inno Setup output were not built or tested; included scripts are for a local Windows build.
- Streamlit browser UI behavior and live authentication/downloads for BKG, CDDIS, IGN, EarthScope, SOPAC and CODE are not asserted as tested. The provider registry, auth session handling and adapters compile and pass offline unit tests only.
- The signal flight time is estimated from pseudorange divided by c, not fully iterated with satellite clock bias and receiver clock estimation. Broadcast Kepler ephemerides are used, not precise ephemerides/clocks.
- Single-layer thin-shell mapping defaults to 350 km. It does not represent vertical electron-density structure.
- Absolute VTEC remains conditional on complete compatible DCB coverage plus a successful minimum-scalloping receiver-bias estimate. Otherwise plots/metadata must identify VTEC as relative.
- The no-DCB relative reference is a chosen 2nd-percentile = 1 TECU convention; it must not be described as a calibrated measurement.
- S4 is imported from legacy `.CMN` files, not recalculated from raw signal intensity.
- IRI/NeQuick engines and validated tomographic inversion are not bundled.
- Large publication figures can exceed the 2100-DPI pixel/memory cap. DEVS reports this condition; it does not silently produce a lower-resolution figure.

## Run on Windows

```powershell
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Or launch `DEVS.bat` after installing dependencies. Use the provider credential dialog within the active session. To compile the installer, run `installer/build_windows.bat` on Windows with the required build tools installed.


## Interface simplification (follow-up)

The main Streamlit application has been reduced to a single scientific-figure workflow.
The only generated figure is the synchronized stack containing SYM-H, IMF Bz (GSM),
AE, VTEC, STEC and ΔVTEC. All selected stations are combined in this figure.
The quick-view tab selector, publication-plot selector and presets, additional plot
tabs (quiet-vs-storm, ROTI, keogram, etc.), advanced plotting tab, Cartopy publication
map option and separate plot-layout controls have been removed from the main UI.
Station discovery, station selection, RINEX download, processing, OMNI retrieval,
quiet-day baseline and DCB correction options remain.

Legacy plotting implementation modules remain in the distribution for compatibility,
but the simplified main application does not expose or invoke their advanced catalogue.
