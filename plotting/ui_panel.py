"""Streamlit UI for Advanced Scientific Plotting.

The plot catalogue is deliberately tick-only: no plot is selected on first launch,
and only explicitly ticked entries are previewed or exported.
"""
from __future__ import annotations

import copy
import datetime as dt
import io
from pathlib import Path

import pandas as pd

from . import plotting_manager as pm
from . import publication_export as pe


def build_dataset(res, sat_dcb=None, gim_storm=None, gim_quiet=None) -> pm.Dataset:
    info = res.get("info", {})
    rx, applied = {}, {}
    for (c, d), i in info.items():
        rx.setdefault(c, {})[pd.Timestamp(d)] = i.get("rx_bias_tecu", float("nan"))
        applied[c] = applied.get(c, True) and str(i.get("bias_method", "")).startswith("min-scalloping")
    return pm.Dataset(obs_by=res["obs_storm"], meta=res["meta"], omni=res.get("omni"), quiet_obs_by=res.get("obs_quiet", {}),
                      sat_dcb_ns=sat_dcb or None, rx_bias_by_day=rx, dcb_applied=applied, gim_storm=gim_storm, gim_quiet=gim_quiet or [],
                      quiet_days=res.get("quiet", []), std_by=res.get("std_storm"), quiet_std_by=res.get("std_quiet"))


def _thumb(path, width=900) -> bytes:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(path) as im:
        im.thumbnail((width, width))
        buf = io.BytesIO(); im.save(buf, "PNG"); return buf.getvalue()


def _render_data_sources(st, S, d0, res, dfx):
    with st.expander("Data sources (providers, credentials, manual URL, download history)"):
        from data_sources import source_manager as sm
        from data_sources.credentials_ui import open_credentials_dialog
        credential_id = S.get("devs_credential_id", "default")
        st.dataframe(pd.DataFrame([{"provider": p.name, "status": p.status, "credentials": "required / optional" if p.needs_auth else "not required",
                                    "products wired": "; ".join(p.products) or "—", "note": p.note}
                                   for p in sm.REGISTRY.values()]), hide_index=True, width="stretch")
        if st.button("🔐 Configure provider credentials", key="adv_config_provider_credentials"):
            open_credentials_dialog(st, dfx, credential_id)
        gc1, gc2, gc3 = st.columns([1, 1, 2])
        prod = gc1.selectbox("GIM product", ["FIN", "RAP"], key="adv_gimprod")
        if gc2.button("Fetch GIM for storm + quiet days", key="adv_fetch_gim"):
            try:
                S["adv_gim_storm"] = sm.fetch_gim(pd.Timestamp(d0), prod, credential_id=credential_id)
                S["adv_gim_quiet"] = []
                for q in res.get("quiet", []):
                    try:
                        S["adv_gim_quiet"].append(sm.fetch_gim(pd.Timestamp(q), prod, credential_id=credential_id))
                    except dfx.FetchError as exc:
                        st.warning(f"quiet-day GIM {q}: {exc}")
                st.success("GIM loaded")
            except dfx.FetchError as exc:
                st.error(str(exc))
        url = st.text_input("Manual URL (https) to download and validate", key="adv_url")
        kind = st.selectbox("File type", ["generic", "ionex"], key="adv_kind")
        if url and st.button("Download manual URL", key="adv_dl"):
            try:
                p = sm.download_manual(url, kind=None if kind == "generic" else kind, credential_id=credential_id)
                st.success(f"downloaded and validated: {p}")
                if kind == "ionex":
                    from data_sources.ionex import read_ionex
                    S["adv_gim_storm"] = read_ionex(p, source=url.rsplit("/", 1)[-1])
            except dfx.FetchError as exc:
                st.error(str(exc))
        h = sm.history(50)
        if len(h):
            st.dataframe(h[["ts", "provider", "product", "date", "station", "status", "message"]], hide_index=True, width="stretch")


def _show_report(st, S, outdir):
    rep = S.get("adv_report")
    if not rep:
        return
    st.success(f"{len(rep['ok'])} figures written, {len(rep['failed'])} failed, {len(rep['skipped'])} not generated  →  {outdir}")
    for w in rep["warnings"]:
        st.warning(w)
    if rep["failed"]:
        st.error("Failed:\n" + "\n".join(f"- {r['label']}: {r['message']}" for r in rep["failed"]))
    if rep["skipped"]:
        st.info("Not generated (missing/insufficient input):\n" + "\n".join(f"- {r['label']}: {r['message']}" for r in rep["skipped"]))
    if rep["ok"]:
        st.dataframe(pd.DataFrame([{"file": r["file"], "dpi": r["dpi"], "MP": round(r["pixels"] / 1e6, 1),
                                   "MB": round(r["bytes"] / 1e6, 2), "seconds": r["seconds"]} for r in rep["ok"]]),
                     hide_index=True, width="stretch")
        report_path = Path(outdir) / "plot_report.md"
        if report_path.exists():
            st.download_button("Download plot report (Markdown)", report_path.read_bytes(), "plot_report.md", mime="text/markdown")


def render(st, res, *, d0, d1, sat_dcb=None, dfx=None, chosen=None, dataset=None):
    """Render the common plotting UI for online RINEX or local GPS_TEC uploads."""
    S = st.session_state
    if dfx is None:
        import data_fetcher as dfx
    codes = sorted((dataset.obs_by if dataset is not None else res["obs_storm"]).keys())
    st.subheader("Advanced scientific plotting")
    st.caption("Every graph starts unticked. Choose exactly what to preview or export. Each exported graph is a separate PNG; "
               "combined station plots preserve separate station traces, and missing intervals remain blank.")
    _render_data_sources(st, S, d0, res, dfx)
    ds = dataset if dataset is not None else build_dataset(res, sat_dcb, S.get("adv_gim_storm"), S.get("adv_gim_quiet"))

    # ------------------------------------------------------------------ selections
    sel = st.multiselect("Stations", codes, default=codes[:5], key="adv_stations")
    c1, c2, c3, c4 = st.columns(4)
    dpi = pe.PUBLICATION_DPI
    c1.info(f"Publication export: {dpi} DPI (fixed). Preview is rendered separately at low resolution.")
    mode = c2.radio("Output", ["both", "combined", "individual"], horizontal=True, key="adv_mode")
    out = c3.text_input("Export directory", str(Path.home() / "DEVS_Results"), key="adv_out")
    el_min = c4.slider("Elevation mask (°)", 10, 60, 30, key="adv_el")
    p1, p2, p3, p4 = st.columns(4)
    roti_w = p1.selectbox("ROTI window", ["2min", "5min", "10min"], index=1, key="adv_rw")
    roti_thr = p2.number_input("ROTI threshold (TECU/min)", 0.1, 3.0, 0.5, 0.1, key="adv_rt")
    dmode = p3.radio("ΔVTEC", ["abs", "pct"], horizontal=True, key="adv_dm")
    detr = p4.selectbox("Detrend window (dTEC)", ["15min", "30min", "60min"], index=2, key="adv_dw")
    q1, q2, q3 = st.columns(3)
    interp = q1.checkbox("Interpolate small keogram gaps (explicit opt-in)", False, key="adv_interp")
    ta = q2.radio("Time axis (single station)", ["UTC", "LT"], horizontal=True, key="adv_ta")
    prn_txt = q3.text_input("PRN filter (e.g. G05,G12; blank = all)", "", key="adv_prn")
    m1, m2, m3 = st.columns(3)
    mday = m1.date_input("Map / analysis interval – day", pd.Timestamp(d0).date(), key="adv_mday")
    mt0 = m2.time_input("start (UTC)", dt.time(12, 0), key="adv_mt0")
    mdur = m3.number_input("duration (h)", 0.25, 24.0, 1.0, 0.25, key="adv_mdur")
    with st.expander("Hodochron / event (optional)"):
        e1, e2, e3 = st.columns(3)
        elat = e1.number_input("Event/reference latitude", -90.0, 90.0, 0.0, key="adv_elat")
        elon = e2.number_input("Event/reference longitude", -180.0, 180.0, 0.0, key="adv_elon")
        use_ev = e3.checkbox("Use these coordinates", False, key="adv_use_ev")
        etime = st.text_input("Event time UTC (YYYY-MM-DD HH:MM, optional – needed for a speed estimate)", "", key="adv_etime")

    start, end = pd.Timestamp(d0), pd.Timestamp(d1) + pd.Timedelta(days=1)
    t0 = pd.Timestamp(dt.datetime.combine(mday, mt0))
    rq = pm.PlotRequest(stations=sel, start=start, end=end, plots=[], dpi=int(dpi), outdir=out, mode=mode, el_min=float(el_min),
                        roti_window=roti_w, roti_threshold=float(roti_thr), dmode=dmode, detrend_window=detr,
                        interpolate_keogram=interp, time_axis=ta if len(sel) == 1 else "UTC", map_t0=t0,
                        map_t1=t0 + pd.Timedelta(hours=float(mdur)), event_lat=elat if use_ev else None,
                        event_lon=elon if use_ev else None,
                        event_time=pd.Timestamp(etime) if (use_ev and etime.strip()) else None,
                        prns=[p.strip().upper() for p in prn_txt.split(",") if p.strip()] or None)
    avail = pm.available_plots(ds, rq)
    labels = {i: pm.SPECS[i].label for i in pm.SPECS}

    if chosen is not None:
        st.caption("The earlier workflow selection controls which source products were fetched. It does not auto-tick plots here.")
        if chosen:
            st.write("Earlier dependency selection: " + ", ".join(labels.get(i, i) for i in chosen))

    # Every catalogue entry is independent and starts unticked.
    st.markdown("#### Plot catalogue — tick only the figures you need")
    grouped = {}
    for pid, spec in pm.SPECS.items():
        grouped.setdefault(spec.group, []).append(pid)
    plot_buttons = {}
    for group, ids in grouped.items():
        with st.expander(f"{group} ({len(ids)})", expanded=True):
            for pid in ids:
                spec = pm.SPECS[pid]
                missing = avail.get(pid, ["unknown plot"])
                left, right = st.columns([5, 1])
                key = f"adv_tick_{pid}"
                left.checkbox(f"{spec.label}" + (" — Missing: " + "; ".join(missing) if missing else " — Ready"),
                              value=False, key=key, disabled=bool(missing), help="; ".join(missing) if missing else "Ready to plot")
                plot_buttons[pid] = right.button("Plot", key=f"adv_plot_btn_{pid}", disabled=bool(missing), use_container_width=True)

    selected = [pid for pid in pm.SPECS if bool(S.get(f"adv_tick_{pid}", False))]
    stat1, stat2 = st.columns(2)
    stat1.metric("Ticked plots", len(selected))
    stat2.metric("Ready plots", sum(not avail.get(pid) for pid in pm.SPECS))
    with st.expander("Why are some plot types disabled?", expanded=False):
        st.dataframe(pd.DataFrame([{"plot": pm.SPECS[i].label, "group": pm.SPECS[i].group,
                                   "status": "ready" if not p else "missing input", "missing / reason": "; ".join(p)}
                                   for i, p in avail.items()]), hide_index=True, width="stretch")

    if not sel:
        st.info("Select at least one station."); return

    # Per-plot button: generate exactly this single plot family, no other checked plots.
    for pid, pressed in plot_buttons.items():
        if pressed:
            if avail.get(pid):
                st.warning(f"{labels[pid]} is not ready: {'; '.join(avail[pid])}")
                break
            one = copy.copy(rq); one.plots = [pid]
            bar = st.progress(0.0, text=f"Generating {labels[pid]}…")
            try:
                S["adv_report"] = pm.PlottingManager(ds, one, progress=lambda f, m: bar.progress(min(1.0, f), text=m)).run()
            except Exception as exc:
                st.error(f"{labels[pid]} generation stopped: {exc}")
            bar.empty()
            break

    # Preview selected entries only; previews are in memory and never write output files.
    b1, b2, b3 = st.columns(3)
    if b1.button("Untick All", key="adv_untick_all"):
        for pid in pm.SPECS:
            S.pop(f"adv_tick_{pid}", None)
        st.rerun()
    if b2.button("Preview Ticked Plots", key="adv_prev"):
        if not selected:
            st.info("No plots are ticked; nothing to preview.")
        else:
            for pid in selected:
                try:
                    png = pm.preview(ds, rq, pid, None if len(sel) > 1 or pm.SPECS[pid].kind == "single" else sel[0])
                    st.image(png, caption=labels[pid])
                except Exception as exc:
                    st.error(f"{labels[pid]} preview: {exc}")
    if b3.button("Generate Ticked Plots Only (PNG)", type="primary", key="adv_gen"):
        if not selected:
            st.info("No plots are ticked. Zero plot files were created.")
        else:
            rq.plots = selected
            bar = st.progress(0.0, text="Starting…")
            try:
                S["adv_report"] = pm.PlottingManager(ds, rq, progress=lambda f, m: bar.progress(min(1.0, f), text=m)).run()
            except Exception as exc:
                st.error(f"plot generation stopped: {exc}")
            bar.empty()
    _show_report(st, S, out)
