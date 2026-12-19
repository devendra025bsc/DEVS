"""
app.py -- DEVS: Dynamic Earth & Ionosphere Visualization System  (Streamlit UI)

Run:   streamlit run app.py
Flow:  1) dates (+ optional quiet-day baseline)  ->  2) discover stations (metadata only)
       3) pick stations -> map appears           ->  4) fetch + process on demand
       5) synchronized main figure + quiet-versus-storm comparison figure.
Re-plotting never re-downloads: RINEX/nav/OMNI are cached on disk (~/.devs_cache) and
per-station-day TEC results are cached as pickles, so only the first run is slow.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import hashlib
import base64
import os
import tempfile
from pathlib import Path
from filelock import FileLock, Timeout as FileLockTimeout
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import streamlit as st

import data_fetcher as dfx
import plotter as pl
import tec_processor as tp
from plotting import vtec_plots
from plotting.common import PlotInputError
from data_sources import gps_tec_loader as gps_tec

logging.basicConfig(level=logging.INFO)
_APP_ROOT = Path(__file__).resolve().parent
_APP_CONFIG = gps_tec.load_app_config(_APP_ROOT / "DEVS.ini")
_BRAND_ASSET = _APP_ROOT / "assets" / "devs_brand.webp"
st.set_page_config(page_title="DEVS", page_icon=str(_BRAND_ASSET) if _BRAND_ASSET.exists() else "🛰️", layout="wide")

# ----------------------------------------------------------------------------
# DEVS visual identity
# ----------------------------------------------------------------------------
from uuid import uuid4


def _load_background_css():
    asset = Path(__file__).parent / "assets" / "blackhole_background.webp"
    encoded = base64.b64encode(asset.read_bytes()).decode("ascii") if asset.exists() else ""
    bg = f"data:image/webp;base64,{encoded}" if encoded else "linear-gradient(135deg,#050812,#101a35)"
    st.markdown(f"""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
    :root {{ --devs-cyan:#75d8ff; --devs-blue:#527dff; --devs-violet:#a78bfa; }}
    html, body, [class*="css"] {{ font-family:Inter,sans-serif; }}
    [data-testid="stAppViewContainer"] {{ background:radial-gradient(ellipse at 15% 5%,rgba(40,83,155,.22),transparent 42%),linear-gradient(145deg,#050812,#0a1020 55%,#10182c);color:#edf5ff; }}
    [data-testid="stHeader"] {{ background:rgba(3,7,18,.65); }}
    [data-testid="stSidebar"] {{ background:linear-gradient(180deg,#0a1223,#080d19);border-right:1px solid #233453; }}
    .devs-topbar {{ display:flex;align-items:center;justify-content:space-between;gap:18px;padding:10px 18px;border:1px solid rgba(117,216,255,.25);border-radius:16px;background:linear-gradient(100deg,rgba(17,35,64,.86),rgba(19,20,48,.78));box-shadow:0 8px 35px rgba(0,0,0,.22);margin-bottom:18px; }}
    .devs-brand-image {{ display:block;max-width:min(38vw,300px);max-height:118px;width:auto;height:auto;object-fit:contain;border-radius:8px; }}
    .devs-brand {{ font-size:1.12rem;font-weight:800;letter-spacing:.08em;background:linear-gradient(90deg,#fff,var(--devs-cyan),#b6a5ff);-webkit-background-clip:text;color:transparent; }}
    .devs-credit {{ color:#c9d7f0;font-size:.82rem;letter-spacing:.035em; }} .devs-credit b {{ color:var(--devs-cyan); }}
    .devs-hero {{ position:relative;overflow:hidden;min-height:300px;padding:36px 34px;border-radius:24px;border:1px solid rgba(141,197,255,.28);background-image:linear-gradient(90deg,rgba(3,7,17,.95),rgba(4,10,24,.62),rgba(4,10,24,.22)),url('{bg}');background-size:cover;background-position:center 48%;box-shadow:0 18px 60px rgba(0,0,0,.38); }}
    .devs-hero h1 {{ font-size:clamp(2rem,4vw,3.3rem);line-height:1.08;margin:8px 0 12px;color:#f4f8ff; }} .devs-hero p {{ max-width:620px;color:#c6d8f4;font-size:1.02rem; }}
    .devs-kicker {{ color:#8ee3ff;text-transform:uppercase;font-weight:700;letter-spacing:.18em;font-size:.72rem; }}
    .devs-glow {{ width:90px;height:4px;border-radius:10px;background:linear-gradient(90deg,#6ee7ff,#9b8cff);box-shadow:0 0 22px #5ccfff;animation:devs-pulse 2.8s ease-in-out infinite; }}
    .devs-card {{ border:1px solid rgba(126,176,238,.22);border-radius:18px;padding:18px;background:linear-gradient(145deg,rgba(20,37,66,.82),rgba(12,19,37,.88));box-shadow:0 12px 32px rgba(0,0,0,.2); }}
    .devs-muted {{ color:#aabbd6;font-size:.9rem; }}
    div.stButton>button {{ border-radius:12px;border:1px solid rgba(117,216,255,.35);background:linear-gradient(100deg,#17658a,#4655a9);color:white;font-weight:650;transition:transform .18s ease,box-shadow .18s ease; }}
    div.stButton>button:hover {{ transform:translateY(-2px);box-shadow:0 8px 24px rgba(62,167,255,.25); }}
    @keyframes devs-pulse {{ 0%,100%{{opacity:.72;transform:scaleX(.92)}}50%{{opacity:1;transform:scaleX(1.08)}} }}
    @media(prefers-reduced-motion:reduce){{*,*:before,*:after{{animation:none!important;transition:none!important;}}}}
    </style>""", unsafe_allow_html=True)


def _topbar():
    if _BRAND_ASSET.exists():
        encoded = base64.b64encode(_BRAND_ASSET.read_bytes()).decode("ascii")
        image_html = f'<img class="devs-brand-image" src="data:image/webp;base64,{encoded}" alt="DEVS — Astrophysics Beyond Horizons">'
    else:
        image_html = '<div class="devs-brand">DEVS · ASTROPHYSICS BEYOND HORIZONS</div>'
    st.markdown(f'<div class="devs-topbar">{image_html}'
                '<div class="devs-credit">Made by: <b>Devendra Bhetuwal</b></div></div>', unsafe_allow_html=True)


_load_background_css()
_topbar()

source_mode = st.radio("Data input mode", ["Online GNSS archives (BKG / CDDIS / IGN / EarthScope / SOPAC)", "Local GPS_TEC Files (.CMN / .STD)"],
                       horizontal=True, key="devs_source_mode")
if source_mode.startswith("Local"):
    from plotting import gps_tec_ui
    gps_tec_ui.render(st)
    st.stop()

# ----------------------------------------------------------------------------
# Cached helpers
# ----------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def cached_omni(start, end):
    return dfx.fetch_omni(start, end)


@st.cache_data(ttl=86400, show_spinner=False)
def cached_quiet(year, month, exclude):
    return dfx.quiet_days(year, month, 5, exclude)


@st.cache_data(ttl=86400, show_spinner=False)
def cached_dcb(year, month):
    return dfx.fetch_sat_dcb(year, month)


@st.cache_data(ttl=86400, show_spinner=False)
def cached_p1c1_dcb(year, month):
    return dfx.fetch_p1c1_dcb(year, month)


@st.cache_data(ttl=86400, show_spinner=False)
def cached_bias_sinex(d):
    return dfx.fetch_bias_sinex(d)


def process_one(code, d, source, cfg, dcb, fallback, credential_id="default", p1c1=None, bias_table=None):
    """Locked, atomic station-day processing cache; never expose a partial pickle."""
    bsx_fp = (bias_table or {}).get("fingerprint", "")
    dcb_payload = ("dcbv3", bsx_fp, sorted((dcb or {}).items()), sorted((p1c1 or {}).items()))
    dcb_token = hashlib.sha256(repr(dcb_payload).encode()).hexdigest()[:10]
    fb_token = hashlib.sha256(repr(fallback).encode()).hexdigest()[:8]
    source_token = str(source).lower()
    credential_token = hashlib.sha256(str(credential_id).encode("utf-8")).hexdigest()[:8]
    p = dfx.CACHE_DIR / "processed" / (
        f"{code}_{pd.Timestamp(d):%Y%m%d}_{source_token}_{credential_token}_{cfg.key()}_{dcb_token}_{fb_token}.pkl"
    )
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(p) + ".lock", timeout=600):
            if p.exists() and p.stat().st_size > 0:
                try:
                    return pd.read_pickle(p)
                except Exception:
                    p.unlink(missing_ok=True)
            rin = dfx.download_rinex(code, d, source, credential_id=credential_id)
            nav = dfx.download_nav(d, source, station=code, credential_id=credential_id)
            out = tp.process_station_day(
                rin, nav, cfg, dcb, fallback,
                sat_p1c1_ns=p1c1, sat_bias_table=bias_table,
            )
            fd, tmp_name = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=p.parent)
            os.close(fd)
            tmp = Path(tmp_name)
            try:
                pd.to_pickle(out, tmp)
                with open(tmp, "rb+") as fh:
                    fh.flush(); os.fsync(fh.fileno())
                dfx._replace_with_retry(tmp, p)
            finally:
                tmp.unlink(missing_ok=True)
            return out
    except FileLockTimeout as exc:
        raise dfx.FetchError(f"timed out waiting for station cache lock: {p.name}") from exc


def run_pipeline(codes, storm_days, quiet_days, source, cfg, stations, progress, use_dcb=True, credential_id="default"):
    days = sorted(set(storm_days) | set(quiet_days))
    jobs = [(c, d) for c in codes for d in days]
    dcb_by_month = {}
    p1c1_by_month = {}
    bias_by_day = {}
    for d in days:
        ym = (d.year, d.month)
        if ym not in dcb_by_month:
            dcb_by_month[ym] = cached_dcb(*ym) if use_dcb else {}
            p1c1_by_month[ym] = cached_p1c1_dcb(*ym) if use_dcb else {}
        bias_by_day[d] = cached_bias_sinex(d) if use_dcb else {}
    res = {"obs_storm": {}, "obs_quiet": {}, "meta": {}, "errors": [], "info": {}}
    parts_s, parts_q = {c: [] for c in codes}, {c: [] for c in codes}
    storm_set, quiet_set = set(storm_days), set(quiet_days)
    fb = {r.code: (r.lat, r.lon) for r in stations.itertuples() if pd.notna(r.lat)}
    # Network-bound daily files benefit from a few concurrent workers. Keep the
    # default moderate for BKG/CDDIS servers and slower disks; users can tune it
    # with DEVS_DOWNLOAD_WORKERS (1..6) without editing the source.
    try:
        download_workers = max(1, min(6, int(os.environ.get("DEVS_DOWNLOAD_WORKERS", "4"))))
    except (TypeError, ValueError):
        download_workers = 4
    with ThreadPoolExecutor(max_workers=download_workers) as ex:
        futs = {
            ex.submit(
                process_one, c, d, source, cfg,
                dcb_by_month[(d.year, d.month)], fb.get(c), credential_id,
                p1c1_by_month[(d.year, d.month)], bias_by_day[d],
            ): (c, d)
            for c, d in jobs
        }
        for i, f in enumerate(as_completed(futs)):
            c, d = futs[f]
            try:
                obs, info = f.result()
                if d in storm_set:
                    parts_s[c].append(obs)
                if d in quiet_set:
                    parts_q[c].append(obs)
                res["info"][(c, d)] = info
                res["meta"][c] = {"lat": info["lat"], "lon": info["lon"]}
            except (dfx.FetchError, tp.ProcessingError) as exc:
                res["errors"].append(f"{c} {d}: {exc}")
            except Exception as exc:     # never let one bad file kill the batch
                res["errors"].append(f"{c} {d}: unexpected {type(exc).__name__}: {exc}")
            progress((i + 1) / len(futs), f"{c} {d}  ({i + 1}/{len(futs)})")
    for c in codes:
        if parts_s[c]:
            res["obs_storm"][c] = pd.concat(parts_s[c], ignore_index=True).sort_values("time")
        if parts_q[c]:
            res["obs_quiet"][c] = pd.concat(parts_q[c], ignore_index=True)
    return res


def series(res, el_min, bin_min):
    """Station series + quiet baseline (cheap; re-run whenever the elevation mask changes)."""
    key = (el_min, bin_min)
    if res.get("_key") != key:
        tsd, bases = {}, {}
        for c, o in res["obs_storm"].items():
            ts = tp.aggregate_station(o, el_min, bin_min, el_min)
            q = res["obs_quiet"].get(c)
            base = tp.quiet_baseline(tp.aggregate_station(q, el_min, bin_min), bin_min) if q is not None else None
            tsd[c] = tp.apply_baseline(ts, base); bases[c] = base
        res["tsd"], res["bases"], res["_key"] = tsd, bases, key
    return res["tsd"], res["bases"]


def export_ui(fig, name):
    with st.expander("Export figure"):
        c1, c2, c3 = st.columns(3)
        fmt = c1.selectbox("Format", ["png", "pdf", "svg"], key=f"{name}_f")
        dpi = 2100
        c2.info("Publication export: 2100 DPI (PNG; PDF/SVG remain vector formats)")
        if c3.checkbox("Prepare file", key=f"{name}_p"):
            st.download_button(f"Download {name}.{fmt}", pl.fig_bytes(fig, fmt, dpi), f"{name}.{fmt}",
                               mime={"png": "image/png", "pdf": "application/pdf", "svg": "image/svg+xml"}[fmt])


def show(fig, name):
    st.pyplot(fig, clear_figure=False)
    export_ui(fig, name)


# ----------------------------------------------------------------------------
# Sidebar: Step 1 -- event definition
# ----------------------------------------------------------------------------
st.title("🛰️ DEVS — Dynamic Earth & Ionosphere Visualization System")
S = st.session_state
if "devs_credential_id" not in S:
    S["devs_credential_id"] = uuid4().hex
if "devs_credentials_epoch" not in S:
    S["devs_credentials_epoch"] = "initial"
with st.sidebar:
    st.header("1 · Storm event (UTC)")
    c1, c2 = st.columns(2)
    d0 = c1.date_input("Start", dt.date(2025, 11, 9))
    d1 = c2.date_input("End", dt.date(2025, 11, 16))
    if d1 < d0:
        st.error("End date precedes start date"); st.stop()
    storm_days = dfx.daterange(d0, d1)
    source = st.selectbox(
        "RINEX source", ["BKG", "CDDIS", "IGN", "EARTHSCOPE", "SOPAC"],
        format_func=lambda k: {"BKG": "BKG — IGS data centre (open)",
                               "CDDIS": "NASA CDDIS — Earthdata login",
                               "IGN": "IGN France — RGP archive",
                               "EARTHSCOPE": "EarthScope — access token",
                               "SOPAC": "SOPAC / Scripps — anonymous email login"}[k],
        help="Select the archive that supplies the station observation files and broadcast navigation data.")
    if st.button("🔐 Configure data-server credentials", key="open_provider_credentials", use_container_width=True):
        from data_sources.credentials_ui import open_credentials_dialog
        open_credentials_dialog(st, dfx, S["devs_credential_id"], source)
    if source == "CDDIS":
        st.caption("Requires NASA Earthdata username and password. Configure them in the credentials dialog.")
    elif source == "EARTHSCOPE":
        st.caption("Requires a Bearer token for archive downloads from 15 Dec 2026. Configure or refresh it in the credentials dialog.")
    elif source == "IGN":
        st.caption("Public RGP HTTPS archive. Email is optional for anonymous access if the server requests it.")
    elif source == "SOPAC":
        st.caption("SOPAC anonymous archive login uses your email address as the password. Configure it in the credentials dialog.")
    if st.button("Test selected server", key="test_selected_provider", use_container_width=True):
        try:
            if source == "CDDIS":
                message = dfx.test_earthdata_login(d0, credential_id=S["devs_credential_id"])
            else:
                available = dfx.list_remote_obs(d0, source, credential_id=S["devs_credential_id"])
                message = f"Connection successful — {len(available)} station(s) listed for {d0}."
            st.success(message)
        except dfx.FetchError as exc:
            st.error(str(exc))

    st.subheader("Quiet-day baseline")
    use_quiet = st.toggle("Enable quiet-day comparison", value=True)
    quiet_list: list = []
    if use_quiet:
        mode = st.radio("Reference days", ["Auto: 5 quietest days of the month", "Manual"], horizontal=False)
        if mode.startswith("Auto"):
            try:
                quiet_list = list(cached_quiet(d0.year, d0.month, tuple(storm_days)))
                st.caption("Kp-ranked quiet days: " + ", ".join(map(str, quiet_list)))
            except dfx.FetchError as exc:
                st.warning(f"Could not auto-select quiet days ({exc}). Use Manual.")
        else:
            txt = st.text_input("Dates (YYYY-MM-DD, comma separated)", "")
            try:
                quiet_list = [pd.Timestamp(x.strip()).date() for x in txt.split(",") if x.strip()]
            except ValueError:
                st.error("Could not parse dates")

    st.subheader("Processing")
    shell = st.number_input("Thin-shell height (km)", 200, 600, 350, 10)
    el_proc = st.slider("Arc elevation cut (°)", 5, 30, 15)
    el_plot = st.slider("Plot elevation mask (°)", 10, 60, 30, help="Applied at plot time - no reprocessing.")
    bin_min = st.selectbox("Time bin (min)", [1, 5, 10, 15], index=1)
    cfg = tp.TecConfig(shell_km=float(shell), el_cut_deg=float(el_proc))

# ----------------------------------------------------------------------------
# Step 2: station discovery (metadata only) + selection
# ----------------------------------------------------------------------------
st.header("2 · Station discovery")
if st.button("🔎 Discover available stations (metadata only)", type="primary"):
    bar = st.progress(0.0, text="Listing station files…")
    try:
        S["stations"] = dfx.list_stations(d0, d1, source, lambda f, m: bar.progress(f, text=m),
                                                   credential_id=S["devs_credential_id"])
        S["stations_key"] = (d0, d1, source, S["devs_credentials_epoch"])
        S.pop("res", None)
    except dfx.FetchError as exc:
        st.error(f"Station discovery failed: {exc}")
    bar.empty()

stations = S.get("stations")
if stations is None:
    st.info("Pick the dates, then press **Discover**. Only directory listings and the station catalogue are "
            "fetched here (a few kB) — no observation files are downloaded.")
    st.stop()
if S.get("stations_key") != (d0, d1, source, S["devs_credentials_epoch"]):
    st.warning("Dates/source changed since discovery — press Discover again to refresh the list.")
for e in stations.attrs.get("errors", [])[:3]:
    st.caption(f"⚠️ {e}")

f1, f2, f3, f4 = st.columns([2, 2, 2, 1])
q = f1.text_input("Search (code / name / country)", "")
lat_rng = f2.slider("Latitude range", -90, 90, (-90, 90))
need_all = f3.checkbox("Only stations with data on every day", value=True)
view = stations.copy()
if q:
    m = view.apply(lambda r: q.lower() in f"{r.code} {r['name']} {r.country}".lower(), axis=1)
    view = view[m]
view = view[(view.lat.isna()) | ((view.lat >= lat_rng[0]) & (view.lat <= lat_rng[1]))]
if need_all:
    view = view[view.n_days == view.days_total]
st.caption(f"{len(view)} of {len(stations)} stations match")
st.dataframe(view[["code", "name", "country", "network", "lat", "lon", "n_days"]], height=220, width="stretch", hide_index=True)

opts = view.code.tolist()
S.setdefault("sel", [])
S["sel"] = [c for c in S["sel"] if c in set(stations.code)]


def _add_all():
    S["sel"] = sorted(set(S["sel"]) | set(opts[:40]))


f4.button("Add all shown (≤40)", on_click=_add_all)
label = {r.code: (f"{r.code} · {r['name']} · {r.lat:+.1f}, {r.lon:+.1f}" if pd.notna(r.lat) else f"{r.code} · {r['name']}")
         for _, r in stations.iterrows()}
selected = st.multiselect("Selected stations (type to search)", sorted(set(opts) | set(S["sel"])), key="sel",
                          format_func=lambda c: label.get(c, c))

# ----------------------------------------------------------------------------
# Station selection — the simplified release keeps one primary figure only.
# ----------------------------------------------------------------------------
if not selected:
    st.info("Select one or more stations to continue.")
    st.stop()

# ----------------------------------------------------------------------------
# Step 3: download and process data for the main synchronized figure
# ----------------------------------------------------------------------------
st.header("3 · Download and process")
st.caption(
    "DEVS generates one main synchronized scientific figure. "
    "Only the main synchronized scientific figure is generated."
)
c1, c2 = st.columns(2)
want_quiet = c1.checkbox(
    "Use quiet-day baseline for ΔVTEC",
    value=bool(use_quiet),
    disabled=not use_quiet,
    help="Uses the quiet days selected in the sidebar to calculate the VTEC reference."
)
want_dcb = c2.checkbox(
    "Apply compatible satellite DCB corrections",
    value=True,
    help="Absolute VTEC is only reported when the required compatible DCB coverage and receiver-bias solution are available."
)
quiet_eff = list(quiet_list) if (use_quiet and want_quiet) else []
n_files = len(selected) * len(set(storm_days) | set(quiet_eff))
st.caption(
    f"{n_files} station-days (approximately {n_files * 8:.0f} MB compressed on first download). "
    "Cached data are reused on subsequent runs."
)

if st.button("⬇️ Download data and generate main figure", type="primary"):
    bar = st.progress(0.0, text="Starting…")
    om, warns = None, []
    with st.spinner("Fetching OMNIWeb geomagnetic data…"):
        try:
            om, warns = cached_omni(d0, d1)
        except dfx.FetchError as exc:
            warns = [f"OMNIWeb unavailable: {exc}"]
    res = run_pipeline(
        selected, storm_days, quiet_eff, source, cfg, stations,
        lambda f, m: bar.progress(f, text=m),
        use_dcb=want_dcb,
        credential_id=S["devs_credential_id"]
    )
    res["omni"], res["warns"], res["quiet"], res["storm_days"] = om, warns, quiet_eff, storm_days
    res["requested"] = {"omni": True, "quiet": bool(quiet_eff), "dcb": want_dcb}
    res["window"] = (pd.Timestamp(d0), pd.Timestamp(d1) + pd.Timedelta(days=1))
    S["res"] = res
    bar.empty()

res = S.get("res")
if not res:
    st.stop()

for warning in res.get("warns", []):
    st.warning(warning)
if res.get("errors"):
    with st.expander(f"⚠️ {len(res['errors'])} station-day processing issue(s)"):
        st.write("\n".join(res["errors"]))
if not res.get("obs_storm"):
    st.error("No station produced usable GNSS data.")
    st.stop()

methods = {item.get("bias_method", "") for item in res.get("info", {}).values()}
if res.get("requested", {}).get("dcb", True) and any("percentile" in method for method in methods):
    st.warning(
        "A complete compatible satellite DCB set or receiver-bias solution was unavailable "
        "for at least one station-day. The corresponding VTEC is relative-only, not an "
        "absolute calibrated measurement."
    )
    rel_details = []
    for (st_code, st_day), item in sorted(res.get("info", {}).items()):
        if not item.get("absolute_vtec_valid", False):
            pair = item.get("observable_pair", "unknown")
            reason = item.get("dcb_reason") or "receiver-bias solution unavailable"
            rel_details.append(f"- `{st_code} {st_day}` ({pair}): {reason}")
    if rel_details:
        with st.expander(f"Details for {len(rel_details)} relative-only station-day(s)"):
            st.markdown("\n".join(rel_details))

# ----------------------------------------------------------------------------
# Step 4: the only retained scientific figure — synchronized main plot
# ----------------------------------------------------------------------------
st.header("4 · Main scientific figure")
tsd, bases = series(res, float(el_plot), bin_min)
meta = res["meta"]
start, end = res["window"]
om = res.get("omni")
phases = pl.detect_storm_phases(om) if om is not None else {}
shown = st.multiselect(
    "Stations included in the main figure",
    list(tsd),
    default=list(tsd)[:6],
    key="main_figure_stations"
)
if not shown:
    st.info("Select at least one processed station to display the main figure.")
    st.stop()

sub = {code: tsd[code] for code in shown}
submeta = {code: meta[code] for code in shown}
subobs = res["obs_storm"]

if om is not None:
    fig = pl.plot_synchronized(
        om, sub, submeta, start, end,
        obs=subobs, dmode="abs", phases=phases,
        show_stec=True
    )
    show(fig, "main_synchronized")
else:
    st.warning(
        "OMNIWeb data could not be loaded. Displaying the main TEC figure without "
        "the SYM-H, IMF Bz and AE context panels."
    )
    show(
        pl.plot_tec_suite(sub, submeta, start, end, subobs, dmode="abs", phases=None),
        "main_tec"
    )

st.caption(
    "Main figure panels: SYM-H, IMF Bz (GSM), AE, VTEC, STEC and ΔVTEC. "
    "All selected stations are combined in the same figure."
)

# ----------------------------------------------------------------------------
# Step 5: one explicitly retained secondary figure — quiet versus storm VTEC
# ----------------------------------------------------------------------------
if res.get("quiet") and any(
    "vtec_q" in frame and frame["vtec_q"].notna().any() for frame in sub.values()
):
    st.header("5 · Quiet-versus-storm comparison")
    st.caption("Compares storm-time VTEC with the UT-matched quiet-day mean; shaded bands show ±1σ where available.")
    try:
        quiet_storm_fig = vtec_plots.plot_quiet_storm_comparison(sub, submeta, start, end)
        show(quiet_storm_fig, "quiet_vs_storm")
    except PlotInputError as exc:
        st.info(f"Quiet-versus-storm comparison unavailable: {exc}")
elif not res.get("quiet"):
    st.info("Quiet-versus-storm comparison is disabled because no quiet-day reference data were processed.")
else:
    st.info("Quiet-versus-storm comparison is unavailable because no matched quiet-day VTEC baseline was produced.")
