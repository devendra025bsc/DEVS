"""Headless test of the Advanced plotting tab (login gate bypassed; synthetic processed data).  python tests/test_ui_panel_headless.py"""
import sys, pathlib, tempfile
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
from streamlit.testing.v1 import AppTest

OUT = tempfile.mkdtemp()
SCRIPT = f'''
import sys; sys.path.insert(0, r"{ROOT}"); sys.path.insert(0, r"{ROOT / 'tests'}")
import streamlit as st, pandas as pd, numpy as np
import synth, data_fetcher as dfx
from plotting import ui_panel
@st.cache_resource
def make():
    obs, q, meta, dcb = synth.stations_dataset([("PIMO",14.6,121.1),("IISC",13.0,77.6),("KKN4",3.1,101.7)], ["2025-11-12","2025-11-13"], ["2025-11-10"])
    info = {{(c, pd.Timestamp(d).date()): dict(lat=meta[c]["lat"], lon=meta[c]["lon"], rx_bias_tecu=21.0, bias_method="min-scalloping + CODE satellite DCB") for c in obs for d in ("2025-11-12","2025-11-13")}}
    idx = pd.date_range("2025-11-12","2025-11-14",freq="1min",inclusive="left"); x=np.arange(len(idx))/1440
    om = pd.DataFrame({{"sym_h":-40*x,"bz_gsm":np.sin(x*9)*4,"ae":150+0*x,"vsw":420+0*x,"kp":2.0+0*x,"dst":-15*x}}, index=idx)
    return dict(obs_storm=obs, obs_quiet=q, meta=meta, info=info, omni=om, quiet=[pd.Timestamp("2025-11-10").date()]), dcb
res, dcb = make()
ui_panel.render(st, res, d0=pd.Timestamp("2025-11-12").date(), d1=pd.Timestamp("2025-11-13").date(), sat_dcb=dcb, dfx=dfx)
'''
at = AppTest.from_string(SCRIPT, default_timeout=180).run()
assert not at.exception, at.exception
ms = {m.key: m for m in at.multiselect}
print("stations preselected:", ms["adv_stations"].value)
at.text_input(key="adv_out").set_value(OUT).run()
for _cb in at.checkbox:
    if _cb.key and any(_k in _cb.key for _k in ("vtec", "roti", "stec", "dvtec", "keogram_lat", "tomography")):
        try:
            _cb.set_value(True).run()
        except Exception:
            pass
if any(r.key == "adv_dpi" for r in at.radio): at.radio(key="adv_dpi").set_value(300).run(); assert not at.exception, at.exception
at.button(key="adv_prev").click().run(); assert not at.exception, at.exception
print("preview images shown:", len(at.get("imgs")) if hasattr(at, "get") else "n/a")
at.button(key="adv_gen").click().run(); assert not at.exception, at.exception
print("success:", [s.value[:90] for s in at.success]); print("info:", [i.value[:120] for i in at.info][:1])
out = pathlib.Path(OUT); pngs = sorted(p.relative_to(out) for p in out.rglob("*.png")); print(len(pngs), "PNG files, e.g.", [str(p) for p in pngs[:4]])
assert (out / "plot_report.json").exists() and (out / "Multi_Station" / "VTEC_All_Stations.png").exists() and (out / "Individual_Stations" / "PIMO" / "ROTI.png").exists()
assert any("0 failed" in s.value for s in at.success), "expected successful plot generation"
print("UI PANEL HEADLESS TEST PASSED")
