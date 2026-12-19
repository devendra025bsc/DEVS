from __future__ import annotations

import io

import numpy as np
import pandas as pd
import pytest

from data_sources import gps_tec_loader as gps
from plotting import plotting_manager as pm


class NamedBytesIO(io.BytesIO):
    def __init__(self, data: str, name: str):
        super().__init__(data.encode("utf-8"))
        self.name = name


def _cmn_text():
    rows = []
    for i in range(8):
        hour = 1.0 + i / 60.0
        mjd = 60331.0 + hour / 24.0
        s4 = "-99.000" if i == 0 else f"{0.12 + i * 0.01:.3f}"
        rows.append(f"{mjd:.8f} {hour:.6f} 2 {360.2 + i:.2f} 45.0 20.0 190.0 {30+i:.3f} {25+i*.2:.3f} {s4}")
    return "\n".join([
        "PIMO, Philippines",
        "14.6 190.0 50",
        "MJdatet Time PRN Az Ele Lat Lon Stec Vtec S4",
        *rows,
    ])


def _std_text():
    return "\n".join([
        "PIMO, Philippines",
        "14.6 121.0 50",
        "Time Vtec Std Lat",
        "1.000 20.0 1.5 14.6",
        "1.017 21.0 1.7 14.6",
        "1.033 22.0 1.9 14.6",
    ])


def test_read_cmn_uses_ut_and_normalises_sentinels_prn_and_longitude():
    obs, meta = gps.read_cmn(NamedBytesIO(_cmn_text(), "PIMO_20240122.CMN"))
    assert meta["station"] == "PIMO"
    assert meta["lat"] == pytest.approx(14.6)
    assert meta["lon"] == pytest.approx(-170.0)
    assert obs.iloc[0].sv == "G02"
    assert obs.iloc[0].time == pd.Timestamp("2024-01-22 01:00:00")
    assert obs.iloc[0].az == pytest.approx(0.2)
    assert obs.iloc[0].lon_ipp == pytest.approx(-170.0)
    assert np.isnan(obs.iloc[0].s4)
    assert np.isfinite(obs.iloc[1:].s4).all()
    assert obs.arc_uid.nunique() == 1
    assert obs.rot.notna().sum() == 7
    assert obs.roti.notna().any()


def test_read_std_and_std_only_dataset_produce_station_series_but_no_prn_plots():
    loaded = gps.load_local_dataset(
        [NamedBytesIO(_std_text(), "PIMO_20240122.STD")],
        default_date=pd.Timestamp("2024-01-22").date(),
    )
    ds = pm.Dataset(obs_by=loaded["obs_storm"], meta=loaded["meta"], std_by=loaded["std_storm"])
    ts = ds.derive(el_min=30, bin_min=1)
    assert "PIMO" in ts
    assert ts["PIMO"].vtec.notna().sum() >= 2
    request = pm.PlotRequest(
        stations=["PIMO"], start=pd.Timestamp("2024-01-22"),
        end=pd.Timestamp("2024-01-23"), plots=["stec"],
    )
    problems = pm.available_plots(ds, request)["stec"]
    assert any("per-PRN observations" in p for p in problems)


def test_ini_reads_legacy_and_sectioned_settings_and_recovers_bad_gap():
    sectioned = gps.read_ini(NamedBytesIO("[app]\nmax_arc_gap_s = invalid\n", "DEVS.ini"))
    cfg = gps.normalise_app_config(sectioned)
    assert cfg["max_arc_gap_s"] == 90.0
    legacy = gps.read_ini(NamedBytesIO("EXEPATH=C:/GPS/GPS_TEC.exe\n", "GPS_TEC.ini"))
    cfg2 = gps.normalise_app_config(legacy)
    assert cfg2["gps_tec_exe"] == "C:/GPS/GPS_TEC.exe"


def test_non_windows_legacy_exe_launch_is_explicitly_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(gps.sys, "platform", "linux")
    with pytest.raises(OSError, match="only be launched on Windows"):
        gps.launch_gps_tec_exe(tmp_path / "GPS_TEC.exe")


def test_std_quiet_reference_is_ready_on_first_plot_catalogue_render():
    storm = NamedBytesIO(_std_text(), "PIMO_20240122.STD")
    quiet_text = _std_text().replace("20.0", "18.0").replace("21.0", "19.0").replace("22.0", "20.0")
    quiet = NamedBytesIO(quiet_text, "PIMO_20240120.STD")
    loaded = gps.load_local_dataset([storm], [quiet])
    ds = pm.Dataset(obs_by=loaded["obs_storm"], meta=loaded["meta"],
                    quiet_obs_by=loaded["obs_quiet"], std_by=loaded["std_storm"],
                    quiet_std_by=loaded["std_quiet"], quiet_days=loaded["quiet"])
    request = pm.PlotRequest(stations=["PIMO"], start=pd.Timestamp("2024-01-22"),
                             end=pd.Timestamp("2024-01-23"), plots=["dvtec"])
    readiness = pm.available_plots(ds, request)
    assert readiness["dvtec"] == []
    assert readiness["vtec_anomaly"] == []
