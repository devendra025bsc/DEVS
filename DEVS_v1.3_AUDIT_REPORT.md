# DEVS v1.3 — code audit and correction report

## Summary

The audit covered `data_fetcher.py`, `app.py`, `tec_processor.py`, `plotter.py`, the
requirements, and the existing tests. The previous downloader did not adequately
serialize access to shared navigation/decompression/cache targets. It used unique
transfer temporary names, but the Hatanaka output path and shared daily navigation
cache could still be accessed by multiple station workers concurrently.

## Corrections

### Download and cache layer

1. Added `filelock` locks per destination, including cross-process locking, not only
   Python-thread uniqueness.
2. Added locking to daily directory-listing caches so parallel station workers do not
   issue competing listing requests or write the same metadata cache simultaneously.
3. Kept each download attempt in a unique temporary file and replaced the final cache
   only after a complete transfer.
4. Checked `Content-Length` when the server provides it; incomplete transfers are
   discarded and retried.
5. Closed HTTP responses and owned sessions reliably.
6. Added full gzip-stream/CRC validation before using cached RINEX archives; a corrupt
   gzip cache is invalidated and downloaded again.
7. Hatanaka decompression now occurs in a unique temporary working directory. Only a
   validated RINEX output is atomically moved into the shared cache.
8. Gzip-decompressed observation/navigation files are checked for a RINEX header.
9. Forced refreshes preserve the old cache until a replacement has completed.
10. Windows rename/delete operations use bounded retries and readable `FetchError`s.

### Processing cache and TEC processing

1. Station-day pickle writes are locked and atomic; incomplete pickles are not exposed
   to other workers.
2. Processing cache keys now include data source, processing configuration, DCB
   contents, and fallback station coordinates, preventing stale results from being
   reused after these inputs change.
3. GPS code and carrier observables are selected as a coherent signal pair. CODE
   P1-P2 DCB corrections are not applied to incompatible observable definitions.
4. The selected observable pair and DCB-application status are included in station-day
   metadata.
5. ROT is not calculated across a gap longer than the configured arc gap.
6. Empty/unusable GPS navigation ephemeris files now raise a clear processing error.

### Plotting

1. Fixed the ROTI plotting path where an empty observation set could leave the colorbar
   scatter object undefined.
2. Added an explicit error when no station series are supplied to the ROTI plot.
3. Kept plot functions offline; plotting does not trigger data downloads.
4. Re-ran the plot smoke test and generated the 11 expected figures.

## Tests run

- `python -m compileall -q .` — passed.
- `PYTHONPATH=. pytest -q tests/test_dcb_download_fix.py tests/test_windows_download_lock_fix.py tests/test_download_concurrency.py` — **6 passed**.
- `PYTHONPATH=. python tests/test_processor_synthetic.py` — passed, including synthetic
  receiver-bias recovery, VTEC error, ROTI response, keogram, and observable-pair tests.
- `PYTHONPATH=. python tests/test_plots.py` — passed; 11 plot images generated.
- `tests/test_app_headless.py` — not run because Streamlit is not installed in the
  audit runtime. Install project requirements and run on the target machine.

## Important remaining verification

- No live RINEX download was performed from the user's Windows computer. DNS, BKG
  availability, CDDIS credentials, and antivirus/file-lock behavior need local testing.
- IGRF was not installed in the audit runtime; synthetic map tests exercised the
  documented centered-dipole fallback. Install `ppigrf` for the IGRF model.
- Scientific validation of the CODE DCB sign and every receiver's signal convention
  still requires checking actual RINEX observable declarations and the matching CODE
  product metadata. The code now avoids applying P1-P2 DCB to known incompatible
  signal pairs, but this does not replace a station-by-station data-quality audit.
- The TEC pipeline is GPS L1/L2-based; it does not yet perform multi-GNSS processing.
- Plot smoke tests establish that the figures render, not that every scientific
  interpretation or storm-phase annotation is validated against an independent study.
