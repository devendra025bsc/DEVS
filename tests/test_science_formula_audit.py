"""Regression checks for the scientific equations and 2100-DPI publication export."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
from PIL import Image

import tec_processor as tp
import plotter as pl
from plotting import analysis as pa
from plotting import publication_export as pe
from matplotlib.figure import Figure


def test_l1_l2_tec_conversion_and_mapping_equations():
    assert np.isclose(tp.A_TECU, 9.519643288304653, rtol=1e-12)
    # At zenith the thin-shell mapping cosine is exactly one.
    assert np.isclose(tp.inv_mapping(np.array([np.pi / 2]), 350.0)[0], 1.0)
    # At the horizon the mapping expression remains finite and equals the shell geometry limit.
    expected = np.sqrt(1.0 - (tp.RE_KM / (tp.RE_KM + 350.0)) ** 2)
    assert np.isclose(tp.inv_mapping(np.array([0.0]), 350.0)[0], expected)


def test_ipp_zenith_returns_receiver_latitude_and_longitude():
    lat, lon = tp.ipp_location(27.7, 85.3, np.array([np.pi / 2]), np.array([0.4]), 350.0)
    assert np.isclose(lat[0], 27.7, atol=1e-10)
    delta_lon = ((lon[0] - 85.3 + 180) % 360) - 180
    assert abs(delta_lon) < 1e-10


def test_exact_relative_pin_targets_requested_percentile():
    stec = np.array([10.0, 18.0, 25.0, 31.0, 39.0, 43.0])
    mapping = np.array([0.72, 0.81, 0.88, 0.93, 0.97, 0.99])
    elev = np.array([31.0, 35.0, 42.0, 55.0, 70.0, 82.0])
    offset, fallback = tp.estimate_relative_vtec_pin(stec, mapping, elevation_deg=elev)
    assert not fallback
    vtec = (stec - offset) * mapping
    assert np.isclose(np.percentile(vtec, 2), 1.0, atol=1e-10)
    # When no sample reaches 30 degrees, the documented fallback uses the finite samples.
    offset2, fallback2 = tp.estimate_relative_vtec_pin(stec, mapping,
        elevation_deg=np.array([10, 12, 15, 18, 20, 25]))
    assert fallback2
    assert np.isclose(np.percentile((stec - offset2) * mapping, 2), 1.0, atol=1e-10)


def test_roti_is_population_standard_deviation_of_rot():
    times = pd.date_range("2025-11-12", periods=11, freq="30s")
    obs = pd.DataFrame({"time": times, "sv": "G01", "arc": 0,
                       "rot": np.array([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10], dtype=float)})
    got = pa.roti_from_obs(obs, window="5min", center=True, min_frac=0.6, ddof=0)
    expected = pd.Series(obs.rot.values, index=times).rolling("5min", center=True, min_periods=6).std(ddof=0)
    np.testing.assert_allclose(got.to_numpy(), expected.to_numpy(), equal_nan=True)




def test_gps_utc_leap_offset_is_historical_not_fixed():
    gpst = np.array(["2016-12-31T23:59:59", "2017-01-01T00:00:16",
                     "2017-01-01T00:00:17", "2025-11-12T00:00:18"], dtype="datetime64[ns]")
    np.testing.assert_array_equal(tp.gps_utc_offset_seconds(gpst), np.array([17, 17, 18, 18]))


def test_carrier_to_code_leveling_recomputes_offset_after_outlier_clipping():
    n = 30
    sp = np.full(n, 25.0)
    sl = np.full(n, 10.0)
    sp[7] += 12.0  # one bad code sample should be excluded from the final arc offset
    el = np.radians(np.linspace(25, 80, n))
    stec, keep, offsets = tp.level_phase_to_code(sp, sl, el, np.zeros(n, dtype=int), clip_passes=2)
    assert not keep[7]
    assert np.isclose(offsets[0], 15.0, atol=1e-10)
    assert np.allclose(stec[keep], 25.0, atol=1e-10)


def test_legacy_keogram_grid_uses_median_and_preserves_empty_cells():
    frame = pd.DataFrame({"tnum": [5.0, 5.1, 5.2], "lat_ipp": [0.1, 0.2, 0.3], "vtec": [10.0, 12.0, 500.0]})
    z = tp._grid(frame, np.array([0.0, 1.0]), np.array([0.0, 10.0, 20.0]), "vtec")
    assert np.isclose(z[0, 0], 12.0)
    assert np.isnan(z[0, 1])

def test_sagnac_rotation_transforms_transmit_ecef_to_receive_frame():
    xyz_tx = np.array([[20_000_000.0, 10_000_000.0, 15_000_000.0]])
    tau = np.array([0.075])
    angle = tp.OMEGA_E * tau[0]
    expected = np.array([[np.cos(angle) * xyz_tx[0, 0] + np.sin(angle) * xyz_tx[0, 1],
                         -np.sin(angle) * xyz_tx[0, 0] + np.cos(angle) * xyz_tx[0, 1],
                         xyz_tx[0, 2]]])
    got = tp.rotate_satellite_ecef_to_reception(xyz_tx, tau)
    np.testing.assert_allclose(got, expected, rtol=0, atol=1e-8)
    np.testing.assert_allclose(np.linalg.norm(got, axis=1), np.linalg.norm(xyz_tx, axis=1), rtol=1e-14)
    assert not np.allclose(got[:, :2], xyz_tx[:, :2])


def test_publication_figure_bytes_are_fixed_2100_dpi():
    fig = Figure(figsize=(1.0, 1.0))
    fig.add_subplot(111).plot([0, 1], [0, 1])
    data = pl.fig_bytes(fig, "png", 2100)
    from io import BytesIO
    with Image.open(BytesIO(data)) as im:
        assert im.size == (2100, 2100)
    try:
        pl.fig_bytes(fig, "png", 1200)
    except ValueError as exc:
        assert "2100 DPI" in str(exc)
    else:
        raise AssertionError("direct publication export must reject non-2100 DPI")

def test_publication_export_is_fixed_2100_dpi(tmp_path):
    assert pe.PUBLICATION_DPI == 2100
    assert pe.DPI_CHOICES == (2100,)
    fig = Figure(figsize=(1.0, 1.0))
    ax = fig.add_subplot(111)
    ax.plot([0, 1], [0, 1])
    path = tmp_path / "publication.png"
    record = pe.save_figure(fig, path, pe.ExportConfig())
    assert record["dpi"] == 2100
    assert record["pixels"] == 2100 * 2100
    with Image.open(path) as im:
        assert im.size == (2100, 2100)
        assert "dpi" in im.info
        assert abs(im.info["dpi"][0] - 2100) < 1.0


def test_publication_export_rejects_lower_dpi_and_oversized_canvas(tmp_path):
    fig = Figure(figsize=(1.0, 1.0))
    try:
        pe.save_figure(fig, tmp_path / "wrong.png", pe.ExportConfig(dpi=1200))
    except pe.ExportError:
        pass
    else:
        raise AssertionError("lower-DPI publication export must be rejected")
    large = Figure(figsize=(10.0, 10.0))
    try:
        pe.save_figure(large, tmp_path / "oversized.png", pe.ExportConfig())
    except pe.ExportError as exc:
        assert "safety limit" in str(exc)
    else:
        raise AssertionError("oversized 2100-DPI canvas must be stopped by the memory guard")
