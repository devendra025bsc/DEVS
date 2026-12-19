from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from plotting import plotting_manager as pm
from plotting import s4_plots
import tec_processor as tp


def test_s4_plots_draw_thresholds_for_valid_per_prn_data():
    times = pd.date_range("2025-11-12 00:00", periods=20, freq="30s")
    obs = pd.DataFrame({
        "time": times, "sv": "G02", "el": 45.0, "az": np.linspace(0, 180, len(times)),
        "lat_ipp": 20.0, "lon_ipp": 85.0, "stec": np.linspace(10, 12, len(times)),
        "vtec": np.linspace(8, 10, len(times)), "s4": np.linspace(0.1, 0.55, len(times)),
        "arc": 0, "arc_uid": "PIMO:G02:arc-1",
    })
    fig1 = s4_plots.plot_s4_multi({"PIMO": obs.copy()}, {"PIMO": {"lat": 14.6, "lon": 85.3}}, times[0], times[-1])
    fig2 = s4_plots.plot_s4_prn(obs.copy(), "PIMO", times[0], times[-1])
    assert len(fig1.axes[0].lines) >= 4
    assert len(fig2.axes[0].lines) >= 4
    import matplotlib.pyplot as plt
    plt.close(fig1); plt.close(fig2)


def test_keogram_leaves_missing_bins_nan_unless_opted_in():
    t = pd.Timestamp("2025-11-12 00:05")
    obs = pd.DataFrame({
        "time": [t, t], "sv": ["G01", "G02"], "el": [60.0, 60.0],
        "lat_ipp": [-3.0, 3.0], "lon_ipp": [85.0, 85.0],
        "vtec": [20.0, 30.0],
    })
    start, end = pd.Timestamp("2025-11-12 00:00"), pd.Timestamp("2025-11-12 00:30")
    _, lat, strict = tp.keogram(obs, start, end, lat_step=2.0, t_step_min=10, el_min=30, interpolate=False)
    _, _, filled = tp.keogram(obs, start, end, lat_step=2.0, t_step_min=10, el_min=30, interpolate=True)
    col = 0
    between = (lat > -3.0) & (lat < 3.0)
    assert np.isnan(strict[between, col]).all()
    assert np.isfinite(filled[between, col]).any()


def test_s4_plot_ids_export_separate_pngs_through_manager(tmp_path):
    times = pd.date_range("2025-11-12 00:00", periods=20, freq="30s")
    obs = pd.DataFrame({
        "time": times, "sv": "G02", "el": 50.0, "az": np.linspace(0, 180, len(times)),
        "lat_ipp": 20.0, "lon_ipp": 85.0, "stec": np.linspace(10, 12, len(times)),
        "vtec": np.linspace(8, 10, len(times)), "s4": np.linspace(0.1, 0.55, len(times)),
        "arc": 0, "arc_uid": "PIMO:G02:arc-1", "rot": np.linspace(0, 0.2, len(times)),
        "roti": 0.03,
    })
    ds = pm.Dataset(obs_by={"PIMO": obs}, meta={"PIMO": {"lat": 14.6, "lon": 85.3}})
    rq = pm.PlotRequest(stations=["PIMO"], start=times[0], end=times[-1] + pd.Timedelta(seconds=1),
                        plots=["s4", "s4_prn"], dpi=2100, outdir=str(tmp_path), mode="both", el_min=20)
    report = pm.PlottingManager(ds, rq).run()
    assert len(report["ok"]) == 2
    assert not report["failed"]
    assert all(Path(row["file"]).is_file() for row in report["ok"])
    assert len({Path(row["file"]).name for row in report["ok"]}) == 2
