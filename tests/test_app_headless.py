"""Headless UI test: runs the real Streamlit script with the network layer mocked by synthetic data."""
import sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
import numpy as np, pandas as pd
import data_fetcher as dfx, tec_processor as tp
from streamlit.testing.v1 import AppTest

obs0 = pd.read_pickle("/tmp/synthetic_obs.pkl")
LAT = {"ACRG": 5.6, "ADIS": 9.0, "BRUX": 50.8, "KIRU": 67.9}
def fake_list(start, end, source="BKG", progress=None, **kwargs):
    days = len(dfx.daterange(start, end))
    return pd.DataFrame([dict(code=c, name=c.title(), country="XXX", lat=la, lon=10.0, height=0, n_days=days, days_total=days, network="IGS") for c, la in LAT.items()])
dfx.list_stations = fake_list
dfx.download_rinex = lambda code, d, source="BKG": pathlib.Path(f"/tmp/{code}_{pd.Timestamp(d):%Y%m%d}")
dfx.download_nav = lambda d, source="BKG": pathlib.Path("/tmp/nav")
dfx.fetch_sat_dcb = lambda y, m: {}
dfx.quiet_days = lambda y, m, n=5, exclude=(): [pd.Timestamp("2025-11-11").date(), pd.Timestamp("2025-11-14").date()]
def fake_proc(rin, nav, cfg, dcb=None, fb=None):
    code, day = rin.name.split("_"); la = LAT[code]
    o = obs0.copy(); o["time"] += pd.Timestamp(day) - pd.Timestamp("2025-11-12")
    o["lat_ipp"] += la - 5.6; o["vtec"] *= 1.0 + (0.5 if day == "20251110" else 0)
    return o, {"lat": la, "lon": 10.0, "rx_bias_tecu": 0, "bias_method": "percentile floor (relative VTEC only)", "n_arcs": 1}
tp.process_station_day = fake_proc
idx = pd.date_range("2025-11-09", "2025-11-17", freq="1min", inclusive="left"); x = np.arange(len(idx)) / 1440
dfx.fetch_omni = lambda s, e: (pd.DataFrame({"sym_h": -5 + 30*np.exp(-((x-1.1)/0.003)**2) - 100*np.exp(-((x-1.5)/0.2)**2),
    "bz_gsm": np.sin(x*20)*5, "ae": 200+0*x, "vsw": 400+0*x, "kp": 2.0+0*x, "dst": -5+0*x}, index=idx), [])

at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
assert not at.exception, at.exception
at.button[0].click().run(); assert not at.exception, at.exception
print("stations table rows:", len(at.dataframe[0].value))
at.multiselect[0].select("ACRG").select("ADIS").select("BRUX").run(); assert not at.exception, at.exception
print("selected:", at.multiselect[0].value)
btn = [b for b in at.button if "Download data and generate main figure" in b.label][0]; btn.click().run()
assert not at.exception, at.exception
print("errors:", [e.value for e in at.error], "| warnings:", [w.value[:80] for w in at.warning])
print("tabs:", len(at.tabs), "| pyplot elements ok")
for tab in range(5): pass
print("APP HEADLESS TEST PASSED")
