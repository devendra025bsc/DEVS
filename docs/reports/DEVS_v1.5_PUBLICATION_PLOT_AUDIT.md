# DEVS v1.5 — publication plotting corrections

## Changes

1. **Percentage dVTEC denominator screening**
   - `tec_processor.apply_baseline(..., min_quiet_vtec=5.0)` masks percentage anomalies when the quiet-reference VTEC is below the configurable threshold.
   - Absolute dVTEC in TECU is retained unchanged; no clipping or artificial peak reduction is applied.
   - The Streamlit interface exposes a 1–15 TECU threshold control when percentage mode is selected. The selected threshold is shown on the plot.
   - Report the chosen threshold in the manuscript methods/caption and perform a sensitivity check (for example, compare 3, 5 and 8 TECU). A 5 TECU default is a screening choice, not a universal physical constant.

2. **Storm-phase annotations**
   - Replaced terse overlapping labels with explicit names and two offset annotation lanes with leader lines.
   - Added an in-app warning that phase markers are heuristic diagnostics and require independent verification before assigning event names such as SSC.
   - Vertical marker lines and phase shading remain on all panels.

3. **Dst temporal presentation**
   - Hourly Dst values repeated on the 1-minute OMNI index are reduced to one sample per hour before plotting as a step series. This avoids visually implying minute-resolution Dst observations.

4. **Publication export settings**
   - Added embedded TrueType-compatible PDF/PS font settings and editable SVG text.
   - Preserved PNG/PDF/SVG export and 300–600 dpi controls.

## Validation

- `python -m compileall -q .`: passed.
- `python -m pytest -q --ignore=tests/test_app_headless.py`: 12 passed.
- `python tests/test_plots.py`: all synthetic plotting checks passed; 11 figure outputs generated.
- Streamlit headless integration test was not run because Streamlit is not installed in the audit runtime.
- IGRF plotting test used the existing centred-dipole fallback because `ppigrf` was unavailable in the audit runtime. Install project requirements for full IGRF behavior.
- No real ALAC observation dataset was included in this package, so final scientific validity and the size of the 1,500% feature must be checked against the user's actual processed data.

## Scientific cautions

- Do not remove or clip large dVTEC features merely for visual appearance. Investigate denominator size and compare absolute dVTEC (TECU).
- The minimum quiet-reference threshold is an analysis choice. Include sensitivity analysis and state it in the paper.
- Automatically detected SSC/main-phase/recovery markers are not authoritative event identifications. Verify against source geomagnetic records and cite the event criteria.
- Hourly Dst should remain identified as hourly; do not imply minute cadence.
- Prefer vector PDF/SVG for line art; use 600 dpi TIFF/PNG only when the journal requires raster artwork.
