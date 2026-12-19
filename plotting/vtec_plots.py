"""vtec_plots.py -- VTEC / dVTEC time series. One parameter per figure; many stations -> one comparative figure."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C
from .analysis import running_stats


def _need(ts_by, col):
    ok = {c: t for c, t in ts_by.items() if col in t and t[col].notna().any()}
    if not ok:
        raise C.PlotInputError(f"no station has any '{col}' data")
    return ok


@C.publication
def plot_vtec_multi(ts_by, meta, start, end, *, time_axis="UTC", max_gap="30min", show_quiet=True,
                    show_missing=True, title=None, note=""):
    """Same parameter, every selected station, one axes, one time axis, one VTEC axis. No averaging across stations."""
    ts_by = _need(ts_by, "vtec")
    codes = C.order_by_lat(meta, list(ts_by))
    if time_axis == "LT" and len(codes) > 1:
        raise C.PlotInputError("local-time axis needs a single station (stations have different longitudes); use UTC")
    sty = C.station_style(codes)
    fig = C.new_figure(7.2, 3.6); ax = fig.add_subplot(111)
    for c in codes:
        t = ts_by[c]
        sh = C.lt_shift(meta[c]["lon"]) if time_axis == "LT" else pd.Timedelta(0)
        x, y = C.break_gaps(t.index + sh, t["vtec"].values, max_gap)
        ax.plot(x, y, lw=1.0, color=sty[c]["color"], ls=sty[c]["ls"], label=C.label(meta, c))
        if len(codes) == 1:
            if show_missing:
                C.shade_missing(ax, t.index + sh, pd.Timestamp(start) + sh, pd.Timestamp(end) + sh, max_gap)
            if show_quiet and "vtec_q" in t and t.vtec_q.notna().any():
                ax.fill_between(t.index + sh, t.vtec_q - t.sigma_q, t.vtec_q + t.sigma_q, color="0.7", alpha=0.5, lw=0,
                                label="quiet mean $\\pm1\\sigma$")
    sh0 = C.lt_shift(meta[codes[0]]["lon"]) if time_axis == "LT" else pd.Timedelta(0)
    C.time_axis(ax, pd.Timestamp(start) + sh0, pd.Timestamp(end) + sh0,
                "Local time (UT + lon/15)" if time_axis == "LT" else "Time (UTC)")
    ax.set_ylabel("VTEC (TECU)"); ax.margins(y=0.05)
    C.legend_below(fig, ax, min(3, len(codes) + 1))
    ax.set_title(title or ("VTEC – " + ", ".join(codes)), loc="left")
    C.annotate_footer(fig, note or "station VTEC = median over PRNs above the elevation mask; gaps are not interpolated")
    return fig


@C.publication
def plot_vtec_diurnal(ts_by, meta, start, end, *, window="60min", max_gap="30min", show_quiet=True, title=None):
    """Raw VTEC (light), running median, running inter-quartile range, optional quiet-day mean ± 1σ."""
    ts_by = _need(ts_by, "vtec")
    codes = C.order_by_lat(meta, list(ts_by)); sty = C.station_style(codes)
    fig = C.new_figure(7.2, 3.8); ax = fig.add_subplot(111)
    for c in codes:
        t = ts_by[c]["vtec"]
        rs = running_stats(t, window)
        col = sty[c]["color"]
        x, y = C.break_gaps(t.index, t.values, max_gap); ax.plot(x, y, color=col, lw=0.4, alpha=0.35)
        ax.fill_between(rs.index, rs.q25, rs.q75, color=col, alpha=0.18 if len(codes) > 1 else 0.25, lw=0)
        x, y = C.break_gaps(rs.index, rs["median"].values, max_gap)
        ax.plot(x, y, color=col, lw=1.3, ls=sty[c]["ls"], label=f"{C.label(meta, c)} – running median")
        if show_quiet and len(codes) == 1 and "vtec_q" in ts_by[c] and ts_by[c].vtec_q.notna().any():
            q = ts_by[c]; ax.plot(q.index, q.vtec_q, color="k", ls="--", lw=0.9, label="quiet-day mean")
            ax.fill_between(q.index, q.vtec_q - q.sigma_q, q.vtec_q + q.sigma_q, color="0.6", alpha=0.3, lw=0)
    C.time_axis(ax, start, end); ax.set_ylabel("VTEC (TECU)")
    C.legend_below(fig, ax, 2)
    ax.set_title(title or f"Diurnal VTEC – running median and IQR ({window} window)", loc="left")
    return fig


@C.publication
def plot_dvtec_multi(ts_by, meta, start, end, *, mode="abs", min_quiet=5.0, max_gap="30min", title=None):
    """ΔVTEC = storm − quiet-day mean (TECU) or % of quiet (masked where quiet VTEC < min_quiet)."""
    col = "dvtec" if mode == "abs" else "dvtec_pct"
    ts_by = _need(ts_by, col)
    codes = C.order_by_lat(meta, list(ts_by)); sty = C.station_style(codes)
    fig = C.new_figure(7.2, 3.6); ax = fig.add_subplot(111)
    for c in codes:
        x, y = C.break_gaps(ts_by[c].index, ts_by[c][col].values, max_gap)
        ax.plot(x, y, lw=1.0, color=sty[c]["color"], ls=sty[c]["ls"], label=C.label(meta, c))
    ax.axhline(0, color="k", lw=0.6)
    C.time_axis(ax, start, end)
    ax.set_ylabel("$\\Delta$VTEC (TECU)" if mode == "abs" else "$\\Delta$VTEC (% of quiet)")
    C.legend_below(fig, ax, min(3, len(codes)))
    ax.set_title(title or "VTEC anomaly relative to quiet-day mean", loc="left")
    if mode != "abs":
        C.annotate_footer(fig, f"percentage masked where quiet-day VTEC < {min_quiet:g} TECU")
    return fig


@C.publication
def plot_quiet_storm_comparison(ts_by, meta, start, end, *, max_gap="30min", title=None):
    """Compare storm-time VTEC with its matched UT quiet-day mean for each station."""
    valid = {
        code: frame for code, frame in ts_by.items()
        if {"vtec", "vtec_q"}.issubset(frame.columns)
        and frame["vtec"].notna().any() and frame["vtec_q"].notna().any()
    }
    if not valid:
        raise C.PlotInputError("quiet-day baseline unavailable; enable quiet-day comparison and process quiet data")
    codes = C.order_by_lat(meta, list(valid))
    sty = C.station_style(codes)
    fig = C.new_figure(7.2, 4.0)
    ax = fig.add_subplot(111)
    for code in codes:
        frame = valid[code]
        color = sty[code]["color"]
        x, storm = C.break_gaps(frame.index, frame["vtec"].values, max_gap)
        ax.plot(x, storm, color=color, lw=1.0, ls="-", label=f"{code} — storm")
        xq, quiet = C.break_gaps(frame.index, frame["vtec_q"].values, max_gap)
        ax.plot(xq, quiet, color=color, lw=0.9, ls="--", label=f"{code} — quiet mean")
        if "sigma_q" in frame and frame["sigma_q"].notna().any():
            lo = frame["vtec_q"] - frame["sigma_q"]
            hi = frame["vtec_q"] + frame["sigma_q"]
            ax.fill_between(frame.index, lo, hi, color=color, alpha=0.10, linewidth=0)
    C.time_axis(ax, start, end)
    ax.set_ylabel("VTEC (TECU)")
    ax.set_title(title or "Quiet-day baseline versus storm-time VTEC", loc="left")
    C.legend_below(fig, ax, min(4, max(1, len(codes))))
    C.annotate_footer(fig, "Solid: storm-time VTEC; dashed: UT-matched quiet-day mean; shading: quiet mean ±1σ where available.")
    return fig
