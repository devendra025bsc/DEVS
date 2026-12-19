# Developer guide (plotting layer)

```
plotting/            figure builders (matplotlib Figure objects, no pyplot state), one module per family
  common.py          style, colour-blind-safe station colours, PRN colours, gap breaking, PlotInputError
  analysis.py        ROTI (Pi 1997), detrend (Tsugawa 2007), arc ids, helpers
  publication_export.py  2100 dpi PNG export, memory guard, metadata
  plotting_manager.py    registry SPECS, requirement checks, orchestration, report
  ui_panel.py        Streamlit tab
data_sources/        provider registry, validated/ resumable downloads, history, IONEX parser
quality_control/     input validation + figure/PNG validation
tests/               synthetic-truth tests (no network)
```
Add a plot: write `plot_xxx(...) -> Figure` decorated with `@C.publication`, raise `C.PlotInputError("what is missing")` for unmet inputs, then register a `Spec` in `plotting_manager.SPECS` and a branch in `_build_*`.
Run tests: `python -m pytest tests -q --ignore=tests/test_app_headless.py` plus the stand-alone scripts `tests/test_plotting_manager.py`, `test_plotting_gim_polar_fft.py`, `test_ui_panel_headless.py`, `test_plotting_scale.py`.
Note: `tests/test_app_headless.py` (v1.x) predates the login gate and fails on the untouched v1.7 as well; use `test_ui_panel_headless.py` for the new tab.

`plotting_manager.data_needs(adv_ids, legacy_tabs)` maps a selection to the minimal data (omni / quiet / dcb / gim). `tests/test_app_selective_headless.py` drives the whole gated app (login bypassed via `devs_identity`) and asserts that unselected data is never fetched.
