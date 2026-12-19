"""
plotter.py  --  DEVS visualisation layer (Matplotlib / Plotly / Cartopy).

All figure functions return a Matplotlib Figure (or a Plotly Figure for the interactive map)
and never touch the network.  Use fig_bytes(fig, 'png'|'pdf'|'svg', dpi) to export.
Axes are drawn by small helpers (_ax_*) so that the same panels can be stacked on one
shared UTC axis (plot_synchronized) or produced stand-alone.
"""
from __future__ import annotations

import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import tec_processor as tp

plt.rcParams.update({
    "font.family": "serif", "font.size": 9, "axes.linewidth": 0.8, "axes.labelsize": 9,
    "xtick.direction": "in", "ytick.direction": "in", "xtick.top": True, "ytick.right": True,
    "legend.frameon": False, "legend.fontsize": 7.5, "figure.dpi": 120, "savefig.bbox": "tight",
    "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none",
})
PHASE_COLORS = {"SSC": "k", "Main phase": "#c0392b", "Min SYM-H": "#8e44ad", "Recovery end": "#2471a3"}


def fig_bytes(fig, fmt="png", dpi=2100) -> bytes:
    """Serialize a publication figure; all publication rasterization uses 2100 DPI.

    PDF and SVG retain vector text/lines, while any embedded raster content is
    also rendered at 2100 DPI. In-memory Streamlit previews use st.pyplot and do
    not pass through this publication export path.
    """
    fmt = str(fmt).lower()
    if fmt not in {"png", "pdf", "svg"}:
        raise ValueError("publication format must be PNG, PDF, or SVG")
    if int(dpi) != 2100:
        raise ValueError("DEVS publication exports are fixed at 2100 DPI")
    buf = io.BytesIO()
    # The legacy plotter sets savefig.bbox='tight' globally. Publication export
    # resets that default so the recorded figure size is respected consistently.
    with matplotlib.rc_context({"savefig.bbox": None}):
        fig.savefig(buf, format=fmt, dpi=2100, bbox_inches=None, facecolor="white", edgecolor="white")
    return buf.getvalue()


# ----------------------------------------------------------------------------
# Storm phases
# ----------------------------------------------------------------------------
def detect_storm_phases(omni: pd.DataFrame, min_ssc_nt=15.0) -> dict:
    """
    Heuristic phases from 1-min SYM-H:
      SSC          largest 10-min SYM-H rise (>= min_ssc_nt) before the minimum
      Main phase   start = SYM-H maximum between SSC and the minimum
      Min SYM-H    storm peak
      Recovery end first time after the minimum when SYM-H >= -30 nT
    Missing phases are simply absent from the result.
    """
    s = omni["sym_h"].dropna() if "sym_h" in omni else pd.Series(dtype=float)
    if len(s) < 30:
        return {}
    tmin = s.idxmin()
    rise = (s.shift(-10) - s)[:tmin]
    ph = {}
    if len(rise.dropna()) and rise.max() >= min_ssc_nt:
        ph["SSC"] = rise.idxmax()
    seg = s[ph.get("SSC", s.index[0]):tmin]
    if len(seg):
        ph["Main phase"] = seg.idxmax()
    ph["Min SYM-H"] = tmin
    after = s[tmin:]
    rec = after[after >= -30]
    if len(rec):
        ph["Recovery end"] = rec.index[0]
    return {k: v for k, v in ph.items() if k != "Main phase" or v < tmin}


def _decorate_time(ax, start, end):
    ax.set_xlim(pd.Timestamp(start), pd.Timestamp(end))
    loc = mdates.AutoDateLocator(minticks=4, maxticks=9)
    ax.xaxis.set_major_locator(loc)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    ax.grid(alpha=0.25, lw=0.5)


def _phase_lines(axes, phases, label_ax=None):
    if not phases:
        return
    for ax in axes:
        for k, t in phases.items():
            ax.axvline(t, color=PHASE_COLORS.get(k, "gray"), ls="--", lw=0.9, alpha=0.8)
    if "Main phase" in phases and "Min SYM-H" in phases:
        for ax in axes:
            ax.axvspan(phases["Main phase"], phases["Min SYM-H"], color="#c0392b", alpha=0.06, lw=0)
    if "Min SYM-H" in phases and "Recovery end" in phases:
        for ax in axes:
            ax.axvspan(phases["Min SYM-H"], phases["Recovery end"], color="#2471a3", alpha=0.06, lw=0)
    ax = label_ax if label_ax is not None else axes[0]
    names = {"SSC": "SSC candidate", "Main phase": "Main-phase start",
             "Min SYM-H": "SYM-H minimum", "Recovery end": "Recovery threshold"}
    # Put labels in two offset lanes and use leader lines: this remains legible
    # when several automatically detected markers occur within a few minutes.
    for i, (k, t) in enumerate(phases.items()):
        lane = i % 2
        xoff = -24 if lane == 0 else 24
        ha = "right" if lane == 0 else "left"
        ax.annotate(names.get(k, k), (t, 1.0), xycoords=("data", "axes fraction"),
                    xytext=(xoff, 18 + 11 * (i // 2)), textcoords="offset points",
                    ha=ha, va="bottom", fontsize=6.8, color=PHASE_COLORS.get(k, "gray"),
                    arrowprops={"arrowstyle": "-", "lw": 0.55, "color": PHASE_COLORS.get(k, "gray")},
                    annotation_clip=False)


# ----------------------------------------------------------------------------
# Axis helpers
# ----------------------------------------------------------------------------
def _ax_symh(ax, om, show_dst=True):
    ax.plot(om.index, om.sym_h, "k", lw=0.8, label="SYM-H")
    if show_dst and "dst" in om and om.dst.notna().any():
        dst = om.dst.dropna()
        # OMNI hourly Dst is often expanded onto the 1-min index. Reduce it to
        # one point per hour before drawing a step series.
        if len(dst) > 2 and isinstance(dst.index, pd.DatetimeIndex):
            dst = dst[~dst.index.floor("h").duplicated(keep="first")]
        ax.step(dst.index, dst.to_numpy(), where="post", color="#7f8c8d", lw=0.9,
                alpha=0.9, label="Dst (hourly)")
    ax.axhline(0, color="gray", lw=0.5)
    ax.set_ylabel("SYM-H (nT)"); ax.legend(loc="lower right", ncol=2)


def _ax_bz(ax, om):
    bz = om.bz_gsm
    ax.fill_between(om.index, 0, bz.where(bz < 0), color="#c0392b", lw=0, alpha=0.7)
    ax.fill_between(om.index, 0, bz.where(bz >= 0), color="#2471a3", lw=0, alpha=0.7)
    ax.axhline(0, color="k", lw=0.5); ax.set_ylabel("IMF $B_z$ GSM (nT)")


def _ax_ae(ax, om):
    ax.plot(om.index, om.ae, color="#16a085", lw=0.7); ax.set_ylabel("AE (nT)")


def _ax_vsw(ax, om):
    ax.plot(om.index, om.vsw, color="#d35400", lw=0.8); ax.set_ylabel("$V_{sw}$ (km s$^{-1}$)")


def _ax_kp(ax, om):
    ax.bar(om.index, om.kp, width=3 / 24, align="edge", color="#34495e"); ax.set_ylabel("Kp"); ax.set_ylim(0, 9)


def _stations_sorted(meta, codes):
    return sorted(codes, key=lambda c: -meta.get(c, {}).get("lat", 0))


def _lab(meta, c):
    la = meta.get(c, {}).get("lat")
    return f"{c} ({la:+.1f}°)" if la is not None else c


def _ax_vtec(ax, tsd, meta, obs=None, single_scatter=True):
    codes = _stations_sorted(meta, list(tsd))
    if len(codes) == 1 and obs is not None and single_scatter:
        o = obs[codes[0]]; o = o[o.el >= 30]
        sc = ax.scatter(o.time, o.vtec, c=o.el, s=1, cmap="viridis", alpha=0.35, rasterized=True)
        ax.figure.colorbar(sc, ax=ax, pad=0.01, fraction=0.025, label="elev (°)")
    for i, c in enumerate(codes):
        t = tsd[c]
        ax.plot(t.index, t.vtec, lw=1.0, color=f"C{i}" if len(codes) > 1 else "k", label=_lab(meta, c))
        if t.vtec_q.notna().any() and len(codes) == 1:
            ax.plot(t.index, t.vtec_q, "--", color="gray", lw=0.9, label="quiet mean")
    ax.set_ylabel("VTEC (TECU)"); ax.legend(ncol=min(5, len(codes) + 1), loc="upper left")


def _ax_stec(ax, tsd, meta, obs=None):
    codes = _stations_sorted(meta, list(tsd))
    if len(codes) == 1 and obs is not None:
        o = obs[codes[0]]; o = o[o.el >= 30]
        for sv, g in o.groupby("sv"):
            ax.plot(g.time, g.stec, ".", ms=1, alpha=0.5, rasterized=True)
        ax.set_ylabel("STEC per PRN (TECU)")
    else:
        for i, c in enumerate(codes):
            ax.plot(tsd[c].index, tsd[c].stec, lw=0.9, color=f"C{i}", label=_lab(meta, c))
        ax.set_ylabel("median STEC (TECU)"); ax.legend(ncol=5, loc="upper left")


def _ax_dvtec(ax, tsd, meta, mode="abs", min_quiet_vtec=5.0):
    col, unit = ("dvtec", "TECU") if mode == "abs" else ("dvtec_pct", "%")
    codes = _stations_sorted(meta, list(tsd))
    for i, c in enumerate(codes):
        ax.plot(tsd[c].index, tsd[c][col], lw=0.9, color=f"C{i}" if len(codes) > 1 else "k", label=_lab(meta, c))
    ax.axhline(0, color="gray", lw=0.6)
    if mode == "pct":
        ax.set_ylabel("$\\Delta$VTEC (%)")
        ax.text(0.995, 0.96, f"masked where quiet VTEC < {min_quiet_vtec:g} TECU",
                transform=ax.transAxes, ha="right", va="top", fontsize=6.5, color="0.35")
    else:
        ax.set_ylabel(f"$\\Delta$VTEC ({unit})")
    if len(codes) > 1:
        ax.legend(ncol=5, loc="upper left")


# ----------------------------------------------------------------------------
# Panel 1, Panel 2 and the synchronised stack
# ----------------------------------------------------------------------------
def plot_geomag_context(omni, start, end, phases=None, show_vsw=True, show_kp=False, show_dst=True):
    rows = ["symh", "bz", "ae"] + (["vsw"] if show_vsw else []) + (["kp"] if show_kp else [])
    fig, axs = plt.subplots(len(rows), 1, figsize=(8, 1.5 * len(rows) + 0.8), sharex=True, gridspec_kw={"hspace": 0.08})
    axs = np.atleast_1d(axs)
    fn = {"symh": lambda a: _ax_symh(a, omni, show_dst), "bz": lambda a: _ax_bz(a, omni), "ae": lambda a: _ax_ae(a, omni),
          "vsw": lambda a: _ax_vsw(a, omni), "kp": lambda a: _ax_kp(a, omni)}
    for r, a in zip(rows, axs):
        fn[r](a)
    for a in axs:
        _decorate_time(a, start, end)
    _phase_lines(axs, phases)
    axs[-1].set_xlabel("UTC")
    return fig


def plot_tec_suite(tsd, meta, start, end, obs=None, dmode="abs", phases=None, min_quiet_vtec=5.0):
    fig, axs = plt.subplots(3, 1, figsize=(8, 7), sharex=True, gridspec_kw={"hspace": 0.08})
    _ax_vtec(axs[0], tsd, meta, obs); _ax_stec(axs[1], tsd, meta, obs); _ax_dvtec(axs[2], tsd, meta, dmode, min_quiet_vtec)
    for a in axs:
        _decorate_time(a, start, end)
    _phase_lines(axs, phases)
    axs[-1].set_xlabel("UTC")
    return fig


def plot_synchronized(omni, tsd, meta, start, end, obs=None, dmode="abs", phases=None, show_stec=True, min_quiet_vtec=5.0):
    """Panel 1 (SYM-H, Bz, AE) stacked directly above Panel 2 (VTEC, STEC, dVTEC) on one UTC axis."""
    n_tec = 3 if show_stec else 2
    fig, axs = plt.subplots(3 + n_tec, 1, figsize=(8.5, 1.45 * (3 + n_tec) + 0.8), sharex=True,
                            gridspec_kw={"hspace": 0.07, "height_ratios": [1, 1, 1] + [1.3] * n_tec})
    _ax_symh(axs[0], omni); _ax_bz(axs[1], omni); _ax_ae(axs[2], omni)
    _ax_vtec(axs[3], tsd, meta, obs)
    k = 4
    if show_stec:
        _ax_stec(axs[4], tsd, meta, obs); k = 5
    _ax_dvtec(axs[k], tsd, meta, dmode, min_quiet_vtec)
    for a in axs:
        _decorate_time(a, start, end)
    _phase_lines(axs, phases, label_ax=axs[0])
    axs[-1].set_xlabel("UTC")
    return fig


# ----------------------------------------------------------------------------
# Panel 3: quiet-day overlay
# ----------------------------------------------------------------------------
def plot_quiet_overlay(ts, code, lat, lon, use_lt=False, start=None, end=None, phases=None, nsig=1.0, n_quiet=None):
    """Storm VTEC vs quiet-day mean +/- n*sigma for one station. x axis UTC or local time (lon/15 h)."""
    shift = tp.local_time_shift(lon) if use_lt else pd.Timedelta(0)
    t = ts.index + shift
    fig, ax = plt.subplots(figsize=(8, 3.4))
    if ts.vtec_q.notna().any():
        ax.fill_between(t, ts.vtec_q - nsig * ts.sigma_q, ts.vtec_q + nsig * ts.sigma_q, color="0.75", alpha=0.7, lw=0,
                        label=f"quiet $\\pm${nsig:g}$\\sigma$" + (f" (n={n_quiet})" if n_quiet else ""))
        ax.plot(t, ts.vtec_q, color="0.3", lw=1.0, label="quiet-day mean")
    ax.plot(t, ts.vtec, color="#c0392b", lw=1.1, label="storm-day VTEC")
    ax.set_ylabel("VTEC (TECU)"); ax.set_xlabel("Local time (LT = UT + lon/15)" if use_lt else "UTC")
    ax.set_title(f"{code}  ({lat:+.1f}°, {lon:+.1f}°)", fontsize=9, loc="left")
    ax.legend(loc="upper left", ncol=3)
    _decorate_time(ax, (start or ts.index[0]) + shift, (end or ts.index[-1]) + shift)
    if phases and not use_lt:
        _phase_lines([ax], phases)
    return fig


# ----------------------------------------------------------------------------
# Panel 4: ROTI, keogram, thermosphere / ionosonde coupling
# ----------------------------------------------------------------------------
def plot_roti(tsd, meta, start, end, obs=None, el_min=30.0, phases=None, threshold=0.5):
    """One row per station: ROTI (TECU/min), per-PRN points (elevation-masked) + station mean."""
    codes = _stations_sorted(meta, list(tsd))
    if not codes:
        raise ValueError("No station series are available for the ROTI plot")
    fig, axs = plt.subplots(len(codes), 1, figsize=(8, 1.7 * len(codes) + 0.8), sharex=True, gridspec_kw={"hspace": 0.1})
    axs = np.atleast_1d(axs)
    sc = None
    for ax, c in zip(axs, codes):
        if obs is not None:
            o = obs[c]; o = o[(o.el >= el_min) & o.roti.notna()]
            o = o[(pd.to_datetime(o.time).dt.minute % 5 == 0) & (pd.to_datetime(o.time).dt.second == 0)]
            sc = ax.scatter(o.time, o.roti, c=o.el, s=2, cmap="viridis", vmin=el_min, vmax=90, rasterized=True)
        ax.plot(tsd[c].index, tsd[c].roti, "k", lw=0.8, label="station mean")
        ax.axhline(threshold, color="r", ls=":", lw=0.7)
        ax.set_ylabel("ROTI\n(TECU/min)"); ax.set_ylim(0, max(1.0, np.nanpercentile(tsd[c].roti.dropna(), 99.5) * 1.2) if tsd[c].roti.notna().any() else 1)
        ax.text(0.005, 0.85, _lab(meta, c), transform=ax.transAxes, fontsize=8, fontweight="bold")
        _decorate_time(ax, start, end)
    _phase_lines(axs, phases)
    if sc is not None:
        fig.colorbar(sc, ax=axs, pad=0.01, fraction=0.02, label=f"elevation (°) ≥ {el_min:g}")
    axs[-1].set_xlabel("UTC")
    return fig


def plot_keogram(t, lat, Z, meta=None, start=None, end=None, delta=False, phases=None, date=None, vlim=None, lon_ref=None):
    """Latitude-time VTEC (or dVTEC) map; dashed line = dip equator, dotted = nominal EIA crests."""
    fig, ax = plt.subplots(figsize=(8.5, 4.2))
    if delta:
        vm = vlim or max(5.0, float(np.nanpercentile(np.abs(Z), 98))) if np.isfinite(Z).any() else 5.0
        pc = ax.pcolormesh(t, lat, Z, cmap="RdBu_r", vmin=-vm, vmax=vm, shading="auto", rasterized=True)
        lab = "$\\Delta$VTEC (TECU)"
    else:
        pc = ax.pcolormesh(t, lat, Z, cmap="jet", vmin=0, vmax=vlim or max(10.0, float(np.nanpercentile(Z, 99))) if np.isfinite(Z).any() else 50,
                           shading="auto", rasterized=True)
        lab = "VTEC (TECU)"
    fig.colorbar(pc, ax=ax, pad=0.01, label=lab)
    if date is not None and lon_ref is not None:
        f = tp.dip_features(date)
        for k, ls in (("equator", "--"), ("north_crest", ":"), ("south_crest", ":")):
            ax.axhline(np.interp(lon_ref, *f[k]), color="k", ls=ls, lw=0.8)
    if meta:
        for c, m in meta.items():
            ax.plot([t[0]], [m["lat"]], ">", color="k", ms=4, clip_on=False)
            ax.annotate(c, (t[0], m["lat"]), xytext=(-4, 0), textcoords="offset points", ha="right", va="center", fontsize=6.5, annotation_clip=False)
    ax.set_ylabel("IPP latitude (°)"); ax.set_xlabel("UTC")
    _decorate_time(ax, start or t[0], end or t[-1]); ax.grid(False)
    _phase_lines([ax], phases)
    if np.isfinite(Z).any():
        valid = np.where(np.isfinite(Z).any(axis=1))[0]
        ax.set_ylim(lat[valid[0]] - 2, lat[valid[-1]] + 2)
    return fig


def plot_thermo_coupling(ts, code, start, end, ionosonde=None, on2=None, phases=None):
    """VTEC / dVTEC with ionosonde foF2 (+hmF2) and an O/N2 series (e.g. TIMED/GUVI or GOLD column O/N2)."""
    rows = 1 + (ionosonde is not None) + (on2 is not None)
    fig, axs = plt.subplots(rows, 1, figsize=(8, 2.2 * rows + 0.6), sharex=True, gridspec_kw={"hspace": 0.08})
    axs = np.atleast_1d(axs)
    a = axs[0]
    a.plot(ts.index, ts.vtec, "k", lw=1, label="VTEC")
    if ts.vtec_q.notna().any():
        a.plot(ts.index, ts.vtec_q, "--", color="gray", lw=0.8, label="quiet mean")
    a.set_ylabel("VTEC (TECU)"); a.legend(loc="upper left", ncol=2); a.set_title(code, loc="left", fontsize=9)
    i = 1
    if ionosonde is not None:
        b = axs[i]; i += 1
        b.plot(ionosonde.index, ionosonde.foF2, ".-", ms=2, lw=0.6, color="#2471a3", label="foF2")
        b.set_ylabel("foF2 (MHz)", color="#2471a3")
        if "hmF2" in ionosonde and ionosonde.hmF2.notna().any():
            b2 = b.twinx(); b2.plot(ionosonde.index, ionosonde.hmF2, ".", ms=2, color="#c0392b")
            b2.set_ylabel("hmF2 (km)", color="#c0392b")
    if on2 is not None:
        c = axs[i]
        c.plot(on2.index, on2["on2"], "o-", ms=3, lw=0.8, color="#16a085")
        c.set_ylabel("$\\Sigma$O/N$_2$")
        c.text(0.01, 0.06, "decrease = composition change (neutral-wind driven upwelling)", transform=c.transAxes, fontsize=6.5, color="0.4")
    for ax in axs:
        _decorate_time(ax, start, end)
    _phase_lines(axs, phases)
    axs[-1].set_xlabel("UTC")
    return fig


# ----------------------------------------------------------------------------
# Station maps
# ----------------------------------------------------------------------------
def station_map_plotly(stations: pd.DataFrame, selected, date, show_dip=True):
    """Interactive global map: grey = all discovered, red = selected; dip equator and +/-15° crests."""
    import plotly.graph_objects as go
    fig = go.Figure()
    s = stations.dropna(subset=["lat", "lon"])
    sel = s[s.code.isin(selected)]
    rest = s[~s.code.isin(selected)]
    fig.add_trace(go.Scattergeo(lon=rest.lon, lat=rest.lat, text=rest.code, mode="markers", name="available",
                                marker=dict(size=4, color="lightgray", line=dict(width=0)), hoverinfo="text"))
    if show_dip:
        f = tp.dip_features(date)
        for k, name, dash in (("equator", "dip equator", "dash"), ("north_crest", "EIA crest (+15° dip lat)", "dot"),
                              ("south_crest", "EIA crest (−15° dip lat)", "dot")):
            fig.add_trace(go.Scattergeo(lon=f[k][0], lat=f[k][1], mode="lines", name=name,
                                        line=dict(color="black", width=1.2, dash=dash), hoverinfo="skip"))
    fig.add_trace(go.Scattergeo(lon=sel.lon, lat=sel.lat, text=sel.code, mode="markers+text", textposition="top center",
                                name="selected", marker=dict(size=9, color="crimson", line=dict(width=1, color="white")),
                                hovertext=[f"{r.code} {r.lat:+.2f}, {r.lon:+.2f}" for r in sel.itertuples()], hoverinfo="text"))
    fig.update_geos(projection_type="natural earth", showcountries=True, showland=True, landcolor="rgb(245,245,240)",
                    coastlinecolor="gray", showocean=True, oceancolor="rgb(225,236,245)")
    fig.update_layout(margin=dict(l=0, r=0, t=0, b=0), height=460, legend=dict(orientation="h", y=-0.02))
    return fig


def station_map_cartopy(stations: pd.DataFrame, selected, date, show_dip=True, projection="Robinson"):
    """Publication map with Cartopy (falls back to a plain lon/lat plot when Cartopy/Natural Earth is unavailable)."""
    sel = stations[stations.code.isin(selected)].dropna(subset=["lat", "lon"])
    try:
        import cartopy.crs as ccrs
        import cartopy.feature as cfeature
        proj = getattr(ccrs, projection)()
        fig = plt.figure(figsize=(9, 4.8))
        ax = fig.add_subplot(1, 1, 1, projection=proj)
        ax.set_global()
        try:
            list(cfeature.LAND.geometries())      # forces the (one-off) Natural Earth download *now*, so failure is catchable
            ax.add_feature(cfeature.LAND, facecolor="0.93"); ax.add_feature(cfeature.OCEAN, facecolor="#e8f0f7")
            ax.coastlines(lw=0.5)
        except Exception:      # offline / blocked: draw the map without coastlines
            ax.set_facecolor("#e8f0f7")
        ax.gridlines(lw=0.3, color="gray", alpha=0.5)
        tf = {"transform": ccrs.PlateCarree()}
    except ImportError:
        fig, ax = plt.subplots(figsize=(9, 4.5)); ax.set_xlim(-180, 180); ax.set_ylim(-90, 90); ax.grid(alpha=0.3)
        tf = {}
    if show_dip:
        f = tp.dip_features(date)
        for k, ls, lab in (("equator", "-", "dip equator"), ("north_crest", ":", "EIA crests (±15°)"), ("south_crest", ":", None)):
            ax.plot(*f[k], "k", ls=ls, lw=1.0, label=lab, **tf)
    ax.scatter(sel.lon, sel.lat, s=28, c="crimson", edgecolor="w", lw=0.6, zorder=5, label="stations", **tf)
    for r in sel.itertuples():
        ax.text(r.lon + 1.5, r.lat + 1.5, r.code, fontsize=7, **tf)
    ax.legend(loc="lower left", fontsize=7)
    return fig
