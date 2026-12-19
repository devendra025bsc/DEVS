"""GIM-based plots, validation vs GIM, polar MLAT/MLT TEC, dense-network TID spectrum through the manager.  python tests/test_plotting_gim_polar_fft.py"""
import sys, pathlib, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1])); sys.path.insert(0, str(pathlib.Path(__file__).parent))
import numpy as np, pandas as pd
import synth, test_fft_synthetic as tf
from plotting import plotting_manager as pm, spatial_plots as SP
from data_sources import ionex

tmp = pathlib.Path(tempfile.mkdtemp())
truth_storm = lambda la, lo, h: 20 + 18*np.cos(np.radians(la))**2*(1 + 0.3*np.cos(np.radians(lo + 15*h - 180)))
truth_quiet = lambda la, lo, h: 0.8*truth_storm(la, lo, h)
synth.write_ionex(tmp/"s.INX", "2025-11-13", truth_storm); synth.write_ionex(tmp/"q.INX", "2025-11-11", truth_quiet)
gs, gq = ionex.read_ionex(tmp/"s.INX", "synthetic storm"), ionex.read_ionex(tmp/"q.INX", "synthetic quiet")
assert gs["tec"].shape == (13, 71, 73)
fig = SP.plot_diff_vtec_map(gs, [gq], pd.Timestamp("2025-11-13 10:00")); ax = fig.axes[0]
print("differential map built (expected ΔVTEC ≈ +20 % of storm field)")

# ---- stations + GIM-derived 'observations' so validation has a known answer (obs = GIM + 0.5 bias)
STN = [("PIMO", 14.6, 121.1), ("IISC", 13.0, 77.6), ("KKN4", 3.1, 101.7)]
obs_by, quiet_by, meta, dcb = synth.stations_dataset(STN, ["2025-11-13"], ["2025-11-11"])
for c, o in obs_by.items():
    g = ionex.interp_gim(gs, o.time, o.lat_ipp.values, o.lon_ipp.values)
    o["vtec"] = g + 0.5
ds = pm.Dataset(obs_by, meta, quiet_obs_by=quiet_by, gim_storm=gs, gim_quiet=[gq], dcb_applied={c: True for c in obs_by}, sat_dcb_ns=dcb)
rq = pm.PlotRequest([c for c, _, _ in STN], pd.Timestamp("2025-11-13"), pd.Timestamp("2025-11-14"),
                    plots=["gim_map", "diff_vtec_map", "tec_residual"], dpi=2100, outdir=str(tmp/"R"), el_min=20,
                    map_t0=pd.Timestamp("2025-11-13 10:00"), map_t1=pd.Timestamp("2025-11-13 11:00"))
rep = pm.PlottingManager(ds, rq).run()
print("ok:", [r["label"] for r in rep["ok"]], "| failed:", [(r["label"], r["message"]) for r in rep["failed"]])
assert not rep["failed"] and len(rep["ok"]) == 2 + len(STN)
m = [r for r in rep["ok"] if r["plot"] == "tec_residual"][0]["extra"]
print("validation metrics vs GIM:", {k: round(v, 3) for k, v in m.items()})
assert abs(m["bias"] - 0.5) < 0.2 and m["rmse"] < 1.0 and m["r"] > 0.99          # recovered the injected +0.5 TECU bias
# relative VTEC must be refused
ds.dcb_applied = {c: False for c in obs_by}
rep2 = pm.PlottingManager(ds, rq).run(); assert any("relative" in r["message"] for r in rep2["skipped"] + rep2["failed"]); print("relative-VTEC validation refused")

# ---- polar plot with high-latitude receivers
hi = [("KIRU", 67.9, 21.0), ("NYA2", 78.9, 11.9), ("TRO1", 69.7, 18.9)]
oh, qh, mh, _ = synth.stations_dataset(hi, ["2025-11-13"], ["2025-11-11"])
fig = SP.plot_polar_tec(oh, pd.Timestamp("2025-11-13 00:00"), pd.Timestamp("2025-11-14"), mlat_min=55, el_min=20); print("polar MLAT/MLT figure built")
mlat, mlt = SP.dipole_mlat_mlt(np.array([67.9]), np.array([21.0]), pd.Series(pd.to_datetime(["2025-11-13 12:00"])))
print(f"dipole check KIRU 12 UT: MLAT {mlat[0]:.1f}°, MLT {mlt[0]:.1f} h (expect ~65°, ~14-15 h)")
assert 60 < mlat[0] < 70 and 13 < mlt[0] < 16.5

# ---- dense network TID spectrum through the manager
d = tf.synth(150)
obs = {}
for s, g in d.groupby("stn"):
    obs[s] = pd.DataFrame({"time": g.time.values, "sv": "G01", "el": 60.0, "az": 0.0, "lat_ipp": g.lat_ipp.values, "lon_ipp": g.lon_ipp.values, "arc": 0,
                           "stec": 0.0, "vtec": 0.0, "rot": 0.0, "dtec": g.dtec.values})
meta2 = {s: {"lat": 40.0, "lon": -100.0} for s in obs}
ds2 = pm.Dataset(obs, meta2, ts_by={})
rq2 = pm.PlotRequest(list(obs), pd.Timestamp("2025-11-12"), pd.Timestamp("2025-11-12 02:00"), ["tid_spectrum"], dpi=2100, outdir=str(tmp/"R2"), el_min=20,
                     map_t0=pd.Timestamp("2025-11-12"), map_t1=pd.Timestamp("2025-11-12 02:00"), extra={"tid": {"cell_km": 40, "dt_s": 60}})
rep3 = pm.PlottingManager(ds2, rq2).run(); r = rep3["ok"][0]["extra"]
print("manager TID result:", {k: round(v, 1) for k, v in r.items()})
assert abs(r["bearing_deg"] - 135) < 12 and abs(r["wavelength_km"] - 300) < 45
print("GIM / POLAR / FFT MANAGER TESTS PASSED")
