"""Smoke test: build every DEVS figure from synthetic data (no network).  python tests/test_plots.py"""
import sys, pathlib, os
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np, pandas as pd
import tec_processor as tp, plotter as pl

obs0 = pd.read_pickle("/tmp/synthetic_obs.pkl")            # produced by test_processor_synthetic.py
day0 = pd.Timestamp("2025-11-12")
start, end = pd.Timestamp("2025-11-12"), pd.Timestamp("2025-11-14")
rng = np.random.default_rng(0)

def fake_station(lat_shift, scale):
    o = obs0.copy(); o["lat_ipp"] += lat_shift; o["vtec"] *= scale
    o2 = o.copy(); o2["time"] += pd.Timedelta(days=1)      # day 2 = "storm" with enhancement
    o2["vtec"] *= 1.35
    return pd.concat([o, o2], ignore_index=True), o

meta, obs_s, obs_q, tsd = {}, {}, {}, {}
for c, (la, lo, sc) in {"ACRG": (5.6, -0.2, 1.0), "ADIS": (9.0, 38.8, 0.9), "BRUX": (50.8, 4.4, 0.6)}.items():
    s, q = fake_station(la - 5.6, sc)
    s = s[s.time >= day0 + pd.Timedelta(days=1)]           # storm = day 13 only
    meta[c] = {"lat": la, "lon": lo}; obs_s[c] = s; obs_q[c] = q
    base = tp.quiet_baseline(tp.aggregate_station(q))
    tsd[c] = tp.apply_baseline(tp.aggregate_station(s), base)

idx = pd.date_range(start, end, freq="1min", inclusive="left")
x = np.arange(len(idx)) / 1440
sym = -5 + 30 * np.exp(-((x - 1.1) / 0.003) ** 2) - 110 * np.exp(-((x - 1.45) / 0.18) ** 2)
om = pd.DataFrame({"sym_h": sym, "bz_gsm": -8 * np.sin(2 * np.pi * x * 3) * (x > 1.1) + rng.normal(0, 1, len(x)),
                   "ae": 100 + 900 * np.exp(-((x - 1.4) / 0.2) ** 2), "vsw": 420 + 250 * (x > 1.1),
                   "kp": np.repeat(rng.uniform(1, 7, 16), 180)[:len(x)], "dst": sym}, index=idx)

ph = pl.detect_storm_phases(om); print("phases:", {k: str(v) for k, v in ph.items()})
assert "SSC" in ph and "Min SYM-H" in ph
t_s, t_e = day0 + pd.Timedelta(days=1), day0 + pd.Timedelta(days=2)
out = pathlib.Path("/tmp/devs_figs"); out.mkdir(exist_ok=True)
def save(f, n): f.savefig(out / f"{n}.png", dpi=90); pl.plt.close(f)
save(pl.plot_geomag_context(om, start, end, ph, show_kp=True), "p1_context")
save(pl.plot_tec_suite(tsd, meta, t_s, t_e, obs_s, "abs", None), "p2_suite_multi")
one = {"ACRG": tsd["ACRG"]}
save(pl.plot_tec_suite(one, {"ACRG": meta["ACRG"]}, t_s, t_e, obs_s, "pct", None), "p2_suite_single")
save(pl.plot_synchronized(om, tsd, meta, t_s, t_e, obs_s, "abs", ph), "p12_sync")
save(pl.plot_quiet_overlay(tsd["ACRG"], "ACRG", 5.6, -0.2, False, t_s, t_e, n_quiet=5), "p3_overlay_ut")
save(pl.plot_quiet_overlay(tsd["ACRG"], "ACRG", 5.6, -0.2, True), "p3_overlay_lt")
save(pl.plot_roti(tsd, meta, t_s, t_e, obs_s), "p4_roti")
allobs = pd.concat(obs_s.values()); allq = pd.concat(obs_q.values())
t, lat, Z = tp.keogram(allobs, t_s, t_e, 2, 10)
save(pl.plot_keogram(t, lat, Z, meta, t_s, t_e, date=t_s, lon_ref=0.0), "p4_keogram_vtec")
t, lat, Zd = tp.keogram(allobs, t_s, t_e, 2, 10, quiet_obs=allq, delta=True)
save(pl.plot_keogram(t, lat, Zd, meta, t_s, t_e, delta=True, date=t_s, lon_ref=0.0), "p4_keogram_dvtec")
fo = pd.DataFrame({"foF2": 8 + 3 * np.sin(np.linspace(0, 6, 96)), "hmF2": 300 + 30 * np.cos(np.linspace(0, 6, 96))},
                  index=pd.date_range(t_s, periods=96, freq="15min"))
on2 = pd.DataFrame({"on2": [0.55, 0.52, 0.31, 0.35]}, index=pd.date_range(t_s, periods=4, freq="6h"))
save(pl.plot_thermo_coupling(tsd["ACRG"], "ACRG", t_s, t_e, fo, on2, None), "p4_thermo")
st = pd.DataFrame({"code": list(meta), "lat": [m["lat"] for m in meta.values()], "lon": [m["lon"] for m in meta.values()]})
save(pl.station_map_cartopy(st, list(meta), t_s), "map_cartopy")
fig = pl.station_map_plotly(st, ["ACRG"], t_s); assert len(fig.data) >= 4
b = pl.fig_bytes(pl.plot_quiet_overlay(tsd["ACRG"], "ACRG", 5.6, -0.2), "png", 2100); print("2100 dpi png bytes:", len(b))
print("figures:", sorted(p.name for p in out.glob("*.png")))
print("ALL PLOT TESTS PASSED")
