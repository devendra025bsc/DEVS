# DEVS (v2.2.1)

DEVS is an open-source Python and Streamlit application for downloading, calibrating, analyzing, and plotting GNSS-derived ionospheric Total Electron Content (TEC) alongside space-weather indices.

## Capabilities

- **Multi-source data retrieval (`data_fetcher.py`, `data_sources/`)**
  - Station metadata discovery and RINEX 2/3 observation and navigation downloads with concurrent fetching and Windows file-lock handling.
  - Satellite Differential Code Bias / Observable-Specific Signal Bias (DCB/OSB) parsing from Bias-SINEX files (`bias_sinex.py`).
  - Global Ionosphere Map (GIM) IONEX support (`data_sources/ionex.py`) and optional GPS-TEC format loading (`data_sources/gps_tec_loader.py`).
  - Space-weather OMNI retrieval with SPDF reachability checks, automatic AMDA and WDC Kyoto HAPI failover, and vectorized Hapgood GSE-to-GSM coordinate rotation.
- **Ionospheric TEC processing (`tec_processor.py`, `rinex2_compat.py`)**
  - Slant TEC (STEC) and Vertical TEC (VTEC) computation with configurable elevation masks.
  - Receiver bias estimation using minimum-scalloping combined with CODE satellite DCBs.
  - Quiet-day baseline construction, $\Delta\text{VTEC}$ (absolute and percentage) anomaly calculation, detrended TEC ($d\text{TEC}$), and Rate of TEC Index (ROTI) over configurable windows (2 min, 5 min, 10 min).
- **Quality control (`quality_control/`)**
  - Input data validation (`data_validation.py`) and pre-plot diagnostic checks (`plotting_validation.py`).
- **Scientific visualization (`plotting/`, `plotter.py`)**
  - Multi-station and single-station VTEC, STEC, $\Delta\text{VTEC}$, ROTI, S4, DCB, keogram (latitude/longitude), spatial/GIM maps, polar plots, FFT/wavelet spectral analysis, space-weather panels, and validation plots.
  - Interactive low-resolution preview in the UI paired with publication-grade PNG export (`plotting/publication_export.py`, fixed 2100 DPI) and structured `plot_report.json` output.

## Repository Structure

```text
DEVS/
├── app.py                  # Main Streamlit user interface
├── data_fetcher.py         # GNSS, DCB/OSB, and OMNI HAPI retrieval
├── bias_sinex.py           # Bias-SINEX parser
├── rinex2_compat.py        # RINEX 2 compatibility layer
├── tec_processor.py        # STEC/VTEC, bias, baseline, and ROTI processing
├── plotter.py              # Core figure generation
├── data_sources/           # Provider registry, credentials UI, IONEX, GPS-TEC loader
├── plotting/               # Modular plotting suite, UI panel, and 2100 DPI export
├── quality_control/        # Data and plotting validation checks
├── docs/                   # Developer guide, formula audit, and plotting methods
├── tests/                  # Offline pytest verification and headless UI tests
├── requirements.txt        # Runtime dependencies
├── requirements-dev.txt    # Test and development dependencies
├── CITATION.cff            # Citation metadata
└── LICENSE                 # BSD-3-Clause license
```

## Installation

Python 3.10 or newer is recommended (tested on Python 3.12).

```bash
git clone https://github.com/devendra025bsc/DEVS.git
cd DEVS
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **Linux / macOS:**
  ```bash
  source .venv/bin/activate
  ```

Install dependencies:

```bash
pip install -r requirements.txt
```

For running the automated test suite, also install development dependencies:

```bash
pip install -r requirements-dev.txt
```

## Usage

Launch the Streamlit interface:

```bash
streamlit run app.py
```

Typical workflow inside the application:

1. **Select dates and data provider** in the sidebar (configure provider credentials if required for a restricted server).
2. **Discover available stations** (metadata-only query) and select target stations.
3. **Download data and generate the main figure** to retrieve RINEX, satellite biases, and OMNI indices and compute calibrated VTEC.
4. **Open the Advanced Plotting panel** to configure elevation mask, ROTI window/threshold, $\Delta\text{VTEC}$ mode, detrending window, and export directory, then preview or export selected figures as PNGs.

## Running Tests

The repository includes an offline test suite covering synthetic TEC processing, scientific formula audits, plotting scale/export behavior, concurrency, and headless Streamlit UI workflows:

```bash
pytest -q
```

## Documentation

Additional technical documentation is located in `docs/`:

- `docs/DEVELOPER_GUIDE.md` — Architecture and module conventions.
- `docs/FORMULA_AUDIT_v2.2.md` — Mathematical definitions and formula audit notes.
- `docs/PLOTTING_METHODS.md` — Figure definitions and export specifications.

## Citation

If you use DEVS in academic work, please cite it using the metadata in `CITATION.cff` (or GitHub's "Cite this repository" button).

## License

DEVS is released under the **BSD 3-Clause License**. See `LICENSE` for details.
