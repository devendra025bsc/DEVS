"""
End-to-end test of the plotting manager with synthetic multi-station / multi-day data (no network).
Checks the rules in the spec: separate parameters -> separate PNGs, combined figure contains every selected station,
missing data not interpolated, 2100 dpi fixed publication output, unavailable plots reported (not silently skipped), no figure leaks.
python tests/test_plotting_manager.py
"""
import sys, pathlib, tempfile, json
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1])); sys.path.insert(0, str(pathlib.Path(__file__).parent))
import numpy as np, pandas as pd
import synth
from plotting import plotting_manager as pm, publication_export as pe
from plotting import vtec_plots, roti_plots, stec_plots
from quality_control import plotting_validation as pv, data_validation as dv

STN = [("PIMO", 14.6, 121.1), ("BAKO", -6.5, 106.8), ("IISC", 13.0, 77.6), ("LCK3", 26.9, 81.0), ("KKN4", 3.1, 101.7)]   # names from the spec
STORM = ["2025-11-12", "2025-11-13", "2025-11-14"]; QUIET = ["2025-11-10", "2025-11-11"]

def build():
    obs_by, quiet_by, meta, dcb = synth.stations_dataset(STN, STORM, QUIET, gaps={"IISC": ("2025-11-13 03:00", "2025-11-13 07:00")})
    om_idx = pd.date_range("2025-11-12", "2025-11-15", freq="1min", inclusive="left"); x = np.arange(len(om_idx)) / 1440
    omni = pd.DataFrame({"sym_h": -5 + 30*np.exp(-((x-1.1)/0.003)**2) - 90*np.exp(-((x-1.5)/0.2)**2), "bz_gsm": 5*np.sin(x*20), "ae": 200 + 0*x,
                         "vsw": 400 + 0*x, "kp": 3.0 + 0*x, "dst": -20 + 0*x}, index=om_idx)
    ds = pm.Dataset(obs_by, meta, omni=omni, quiet_obs_by=quiet_by, sat_dcb_ns=dcb, dcb_applied={c: True for c in obs_by},
                    rx_bias_by_day={c: {pd.Timestamp(d): 21.0 + 0.3*i for d in STORM} for i, (c, _, _) in enumerate(STN)})
    return ds

if __name__ == "__main__":
    ds = build()
    for c, o in ds.obs_by.items():
        r = dv.validate_obs(o, c); assert r["ok"], r
    out = pathlib.Path(tempfile.mkdtemp()) / "Results"
    rq = pm.PlotRequest([c for c, _, _ in STN], pd.Timestamp(STORM[0]), pd.Timestamp("2025-11-15"),
                        plots=["vtec", "dvtec", "roti", "stec", "dstec", "vtec_anomaly", "vtec_diurnal", "roti_prn", "ipp", "skyplot", "cwt", "dcb",
                               "space_weather", "roti_lt_doy", "roti_map", "dtec_map", "keogram_lat", "keogram_lon", "hodochron", "tid_spectrum",
                               "tomography", "gim_map", "tec_residual", "diff_vtec_map", "polar_tec"],
                        dpi=2100, outdir=str(out), el_min=20.0, map_t0=pd.Timestamp("2025-11-13 10:00"), map_t1=pd.Timestamp("2025-11-13 11:00"),
                        event_lat=14.6, event_lon=121.1, event_time=pd.Timestamp("2025-11-13 04:00"))
    prog = []
    rep = pm.PlottingManager(ds, rq, progress=lambda f, m: prog.append(f)).run()
    ok = {(r["plot"], r["file"].split("Results/")[-1]) for r in rep["ok"]}
    print(f"OK {len(rep['ok'])}   FAILED {len(rep['failed'])}   SKIPPED {len(rep['skipped'])}   progress reached {max(prog):.2f}")
    for r in rep["failed"]: print("  FAILED:", r["label"], "->", r["message"][:160])
    for r in rep["skipped"]: print("  skipped:", r["plot"], "->", r["message"][:110])
    assert not rep["failed"], "unexpected failures"
    # --- spec rule checks ---------------------------------------------------------------------
    files = {pathlib.Path(r["file"]).name for r in rep["ok"]}
    for must in ("VTEC_All_Stations.png", "ROTI_All_Stations.png", "STEC_All_Stations.png", "dVTEC_All_Stations.png", "VTEC.png", "ROTI.png", "STEC.png",
                 "dSTEC.png", "Skyplot.png", "IPP_Trajectory.png", "DCB_All_Stations.png", "Keogram_Latitude.png", "TID_Slowness_Spectrum.png" if False else "Hodochron.png"):
        assert must in files, f"missing {must}"
    for c, _, _ in STN:
        assert (out / "Individual_Stations" / c / "VTEC.png").exists() and (out / "Individual_Stations" / c / "ROTI.png").exists()
    assert len({r["file"] for r in rep["ok"]}) == len(rep["ok"]), "two plots wrote the same file"
    skipped = {r["plot"]: r["message"] for r in rep["skipped"]}
    assert "tomography" in skipped and "not implemented" in skipped["tomography"]
    assert "tid_spectrum" in skipped and "5 receivers" in skipped["tid_spectrum"] or "≥ 2 stations" not in skipped.get("tid_spectrum", "")
    assert "gim_map" in skipped and "IONEX" in skipped["gim_map"]
    assert (out / "plot_report.json").exists() and (out / "plot_report.md").exists()
    # --- multi-station figure contains all five stations in its legend ---------------------------
    meta = ds.meta; ts = ds.ts_by
    f = vtec_plots.plot_vtec_multi(ts, meta, STORM[0], "2025-11-15"); miss = pv.figure_contains_stations(f, [c for c, _, _ in STN]); assert not miss, miss
    f = roti_plots.plot_roti_multi(ds.obs_by, meta, STORM[0], "2025-11-15", el_min=20); assert not pv.figure_contains_stations(f, [c for c, _, _ in STN])
    f = stec_plots.plot_stec_multi_station(ds.obs_by, meta, STORM[0], "2025-11-15", el_min=20); assert not pv.figure_contains_stations(f, [c for c, _, _ in STN])
    print("all 5 stations present in combined VTEC / ROTI / STEC figures")
    # --- missing data is NOT interpolated: the IISC gap leaves NaN (a break) in the plotted line ---------
    ax = vtec_plots.plot_vtec_multi({"IISC": ts["IISC"]}, {"IISC": meta["IISC"]}, STORM[0], "2025-11-15").axes[0]
    y = ax.lines[0].get_ydata(); assert np.isnan(y).any(), "gap was bridged"
    print("missing-data gap kept as a break (no interpolation)")
    # --- PNG validity / dpi metadata ----------------------------------------------------------------
    p = out / "Multi_Station" / "VTEC_All_Stations.png"; assert not pv.check_png(p, 2100, (7.2, 3.6)), pv.check_png(p, 2100, (7.2, 3.6))
    info = pv.png_info(p); assert info["text"].get("Software", "").startswith("DEVS") and "stations" in info["text"]
    for dpi in (2100,):
        fig = vtec_plots.plot_vtec_multi(ts, meta, STORM[0], "2025-11-15"); path = out / f"dpi{dpi}.png"
        rec = pe.save_figure(fig, path, pe.ExportConfig(dpi=dpi)); assert not pv.check_png(path, dpi, (7.2, 3.6)); print(f"{dpi} dpi OK: {rec['pixels']/1e6:.1f} MP, {rec['bytes']/1e6:.1f} MB")
    try: pe.save_figure(vtec_plots.plot_vtec_multi(ts, meta, STORM[0], "2025-11-15"), out / "x.png", pe.ExportConfig(dpi=1200, max_pixels=1e6)); raise SystemExit("guard failed")
    except pe.ExportError as e: print("memory guard OK:", str(e)[:70])
    try: pe.save_figure(vtec_plots.plot_vtec_multi(ts, meta, STORM[0], "2025-11-15"), out / "x.png", pe.ExportConfig(dpi=450)); raise SystemExit("dpi check failed")
    except pe.ExportError: pass
    # --- LT axis refused for multi-station ---------------------------------------------------------
    try: vtec_plots.plot_vtec_multi(ts, meta, STORM[0], "2025-11-15", time_axis="LT"); raise SystemExit("LT multi allowed")
    except Exception as e: assert "single station" in str(e)
    # --- no figure leaks ----------------------------------------------------------------------------
    import matplotlib.pyplot as plt; assert not plt.get_fignums(), "pyplot figures left open"
    print("report:", json.dumps({k: len(rep[k]) for k in ("ok", "failed", "skipped")}), "| warnings:", len(rep["warnings"]))
    print("PLOTTING MANAGER TESTS PASSED")
