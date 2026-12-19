"""Large-dataset check: many stations x many days. Prints wall time and peak RSS per stage.  python tests/test_plotting_scale.py"""
import sys, pathlib, tempfile, time
try:
    import resource
except ImportError:
    resource = None
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1])); sys.path.insert(0, str(pathlib.Path(__file__).parent))
import pandas as pd, synth
from plotting import plotting_manager as pm

rss = lambda: (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss if resource else 0) / 1024
STN = [(f"ST{i:02d}", la, lo) for i, (la, lo) in enumerate([(14, 121), (13, 77), (3, 101), (-6, 106), (27, 81), (45, 10)])]
DAYS = [str(d.date()) for d in pd.date_range("2025-11-09", periods=8)]
t = time.time(); obs_by, q, meta, dcb = synth.stations_dataset(STN, DAYS, ["2025-11-02", "2025-11-03"])
rows = sum(len(o) for o in obs_by.values()); print(f"data: {len(STN)} stations x {len(DAYS)} days = {rows/1e6:.2f} M rows  (built in {time.time()-t:.0f}s, RSS {rss():.0f} MB)")
ds = pm.Dataset(obs_by, meta, quiet_obs_by=q, sat_dcb_ns=dcb, dcb_applied={c: True for c in obs_by})
out = tempfile.mkdtemp()
rq = pm.PlotRequest([c for c, _, _ in STN], pd.Timestamp(DAYS[0]), pd.Timestamp(DAYS[-1]) + pd.Timedelta(days=1),
                    ["vtec", "dvtec", "roti", "stec", "dstec", "keogram_lat", "roti_lt_doy", "vtec_anomaly"], dpi=2100, outdir=out, el_min=20, mode="combined")
t = time.time(); rep = pm.PlottingManager(ds, rq).run()
print(f"{len(rep['ok'])} ok / {len(rep['failed'])} failed / {len(rep['skipped'])} skipped in {time.time()-t:.0f}s; peak RSS {rss():.0f} MB")
for r in rep["failed"]: print("FAILED", r["label"], r["message"][:150])
assert not rep["failed"]
for r in sorted(rep["ok"], key=lambda r: -r["seconds"])[:3]: print(f"  slowest: {r['label']} {r['seconds']} s")
print("SCALE TEST PASSED")
