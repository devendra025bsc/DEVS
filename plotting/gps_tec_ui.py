"""Local GPS_TEC input mode for Streamlit."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

from data_sources import gps_tec_loader as gps
from . import plotting_manager as pm
from . import ui_panel


def _read_omni_csv(upload) -> pd.DataFrame:
    if upload is None:
        return None
    import io
    raw = upload.getvalue() if hasattr(upload, "getvalue") else upload
    df = pd.read_csv(io.BytesIO(raw) if isinstance(raw, bytes) else raw)
    aliases = {
        "datetime": "time", "timestamp": "time", "utc": "time", "date_time": "time",
        "imf_bz_gsm": "bz_gsm", "bz": "bz_gsm", "bzgsm": "bz_gsm",
        "solar_wind_speed": "vsw", "speed": "vsw", "sw_speed": "vsw",
        "dst_index": "dst", "kp_index": "kp", "ae_index": "ae", "symh": "sym_h", "sym_h_index": "sym_h",
    }
    rename = {}
    for col in df.columns:
        key = str(col).strip().lower().replace(" ", "_").replace("-", "_")
        rename[col] = aliases.get(key, key)
    df = df.rename(columns=rename)
    if "time" not in df:
        raise ValueError("OMNI CSV needs a time/datetime/UTC column")
    df["time"] = pd.to_datetime(df["time"], errors="coerce", utc=True).dt.tz_convert(None)
    df = df.dropna(subset=["time"]).set_index("time").sort_index()
    for col in ("bz_gsm", "vsw", "dst", "kp", "ae", "sym_h"):
        if col in df:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    usable = [c for c in ("bz_gsm", "vsw", "dst", "kp", "ae", "sym_h") if c in df]
    if not usable:
        raise ValueError("OMNI CSV contains no recognised columns (bz_gsm, vsw, dst, kp, ae, sym_h)")
    return df[usable]


def _merge_meta(storm, quiet):
    meta = dict(storm.get("meta", {}))
    for code, row in quiet.get("meta", {}).items():
        meta.setdefault(code, dict(row))
        for key in ("lat", "lon", "height_m"):
            if not np.isfinite(meta[code].get(key, np.nan)) and np.isfinite(row.get(key, np.nan)):
                meta[code][key] = row[key]
    return meta


def render(st):
    S = st.session_state
    root = Path(__file__).resolve().parents[1]
    config_path = root / "DEVS.ini"
    config = gps.load_app_config(config_path)

    st.header("Local GPS_TEC Files")
    st.caption("Import existing GPS_TEC .CMN/.STD outputs directly. Their Time column is UT; DEVS does not apply a GPST−UTC leap-second shift.")

    with st.expander("GPS_TEC compatibility and local settings", expanded=False):
        ini_upload = st.file_uploader("Optional GPS_TEC.ini / DEVS.ini", type=["ini"], key="gps_ini_upload")
        if ini_upload is not None:
            try:
                parsed_ini = gps.read_ini(ini_upload)
                st.json(gps.normalise_app_config(parsed_ini))
                ini_text = gps.write_ini(parsed_ini if any(k != "legacy" for k in parsed_ini) else {"legacy": parsed_ini.get("legacy", {})})
                st.download_button("Download normalized INI settings", ini_text, "DEVS.ini", mime="text/plain")
            except Exception as exc:
                st.error(f"Could not read INI settings: {exc}")
        exe_path = st.text_input("Optional path to an already-installed GPS_TEC.exe", value=config.get("gps_tec_exe", ""), key="gps_tec_exe_path")
        if st.button("Open GPS_TEC.exe", key="gps_tec_launch"):
            try:
                pid = gps.launch_gps_tec_exe(exe_path)
                st.success(f"GPS_TEC.exe opened (process ID {pid}).")
            except Exception as exc:
                st.error(str(exc))
        readme = root / "GPS_TEC_Readme.txt"
        if readme.exists():
            st.download_button("Download GPS_TEC compatibility notes", readme.read_bytes(), readme.name, mime="text/plain")
            with st.expander("Read the compatibility notes"):
                st.text(readme.read_text(encoding="utf-8", errors="replace"))
        else:
            st.info("The compatibility guide is included in the DEVS ZIP under GPS_TEC_Readme.txt.")

    st.subheader("1 · Upload event and quiet-reference files")
    col_a, col_b = st.columns(2)
    with col_a:
        storm_files = st.file_uploader("Event / storm files (.CMN and/or .STD)", type=["cmn", "std"], accept_multiple_files=True, key="gps_storm_uploads")
    with col_b:
        quiet_files = st.file_uploader("Quiet-reference files (.CMN and/or .STD; optional)", type=["cmn", "std"], accept_multiple_files=True, key="gps_quiet_uploads")
    fallback_date = st.date_input("Fallback date only for files whose name contains no date", dt.date.today(), key="gps_fallback_date")
    om_up = st.file_uploader("Optional OMNI CSV (time, bz_gsm, vsw, dst, kp, ae, sym_h)", type=["csv"], key="gps_omni_csv")

    if st.button("Load local GPS_TEC data", type="primary", key="gps_load_local"):
        if not storm_files:
            st.error("Upload at least one event/storm .CMN or .STD file.")
        else:
            with st.spinner("Parsing GPS_TEC files…"):
                try:
                    loaded = gps.load_local_dataset(storm_files, quiet_files or [], default_date=fallback_date,
                                                    max_gap_s=float(config.get("max_arc_gap_s", 90.0)))
                    omni = _read_omni_csv(om_up) if om_up is not None else None
                    meta = loaded["meta"]
                    dataset = pm.Dataset(obs_by=loaded["obs_storm"], meta=meta, quiet_obs_by=loaded["obs_quiet"],
                                         omni=omni, std_by=loaded["std_storm"], quiet_std_by=loaded["std_quiet"],
                                         quiet_days=loaded["quiet"])
                    S["gps_local_dataset"] = dataset
                    S["gps_local_meta"] = loaded
                    S["gps_local_omni"] = omni
                    S.pop("adv_report", None)
                except Exception as exc:
                    st.error(f"Local GPS_TEC import failed: {type(exc).__name__}: {exc}")

    dataset = S.get("gps_local_dataset")
    loaded = S.get("gps_local_meta")
    if dataset is None or loaded is None:
        st.info("Upload your .CMN/.STD files and select **Load local GPS_TEC data** to begin.")
        return

    for error in loaded.get("errors", []):
        st.warning(error)
    start, end = loaded["window"]
    st.success(f"Loaded {len(dataset.obs_by)} station(s), {sum(len(x) for x in dataset.obs_by.values()):,} observation rows; event window {start:%Y-%m-%d} to {(end - pd.Timedelta(days=1)):%Y-%m-%d} UTC.")
    rows = []
    for code, obs in dataset.obs_by.items():
        info = dataset.meta.get(code, {})
        rows.append({"station": code, "latitude": info.get("lat"), "longitude": info.get("lon"),
                     "source": info.get("data_kind", "CMN"), "rows": len(obs),
                     "valid PRNs": int(obs.sv.astype(str).str.fullmatch(r"[A-Z]\d{2}").sum()),
                     "valid S4": int(pd.to_numeric(obs.get("s4", pd.Series(dtype=float)), errors="coerce").notna().sum())})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    res = {"obs_storm": dataset.obs_by, "obs_quiet": dataset.quiet_obs_by, "meta": dataset.meta,
           "omni": dataset.omni, "info": {}, "quiet": loaded.get("quiet", []),
           "std_storm": dataset.std_by, "std_quiet": dataset.quiet_std_by}
    st.subheader("2 · Generate plots from local files")
    ui_panel.render(st, res, d0=start.date(), d1=(end - pd.Timedelta(days=1)).date(),
                    dfx=None, chosen=None, dataset=dataset)
