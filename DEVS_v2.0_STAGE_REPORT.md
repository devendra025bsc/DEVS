# DEVS v2.0 – stage report (work done on DEVS_Local_Accounts_v1_7)

Backup of the untouched upload: the original ZIP you supplied (unchanged). Existing modules (tec_processor, data_fetcher, plotter, auth_manager, app tabs 1-5) were NOT rewritten; changes = one extra tab in app.py, `Pillow` in requirements, README/docs.

| Stage | Status |
|---|---|
| 1 Audit | done – findings below |
| 2 Existing-plot upgrade | **partly**: new, spec-compliant VTEC/ΔVTEC/ROTI/STEC/dSTEC/DCB/IPP/skyplot figures were added next to the old ones; the old `plotter.py` figures were left as they are |
| 3 Multi-station engine | done (combined + individual + both; tested with 5 stations) |
| 4 Publication export | historical v2.0: 300/600/1200 DPI; superseded in v2.2 by fixed 2100 DPI publication export |
| 5 Advanced plots | 24 of the 25 plot ids work on synthetic-truth tests; **tomography deliberately not implemented**; polar plot uses dipole coordinates |
| 6 Data centres | CDDIS, BKG, CODE wired (GIM added); IGN, EarthScope, SOPAC **not implemented** (endpoints unverified) – manual validated URL download works; history log; no live-network test was possible |
| 7 Testing | synthetic-truth + mocked-network tests only; **no real RINEX/IONEX/OMNI data was processed** |
| 8 Windows installer | scripts only (`installer/`), **not built or tested** |

## Stage-1 findings (existing code)
1. `tp.keogram` (app Keogram tab) linearly interpolates latitude gaps ≤12° by default – conflicts with "no interpolation without explicit selection". New keograms interpolate only on opt-in.
2. `compute_tec` ROTI: trailing window, fixed `min_periods=5` regardless of cadence (wrong for 1 Hz data), ddof=1. New ROTI: centred, cadence-aware, ddof=0 (Pi et al. 1997 moments). The old column is unchanged.
3. `arc` ids restart for every RINEX file, so concatenated multi-day tables merge unrelated arcs in per-arc operations; new code builds `arc_uid`.
4. First 18 s of each GPST day file belong to the previous UTC date (GPST→UTC); date-based grouping must not use `.dt.date` on raw times.
5. `tests/test_app_headless.py` predates the login gate and fails on the untouched v1.7.
6. Bug found and fixed during this work: `DataFrame.lt` shadowing in LT heatmap; IONEX/MLT conventions verified numerically (MLT = 12.0 at the subsolar point).
