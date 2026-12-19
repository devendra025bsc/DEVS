"""stec_plots.py -- STEC per PRN arc (+ elevation, arc-break markers) and multi-station STEC."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C
from .analysis import check_obs, ensure_arc_uid


def _prep(obs, el_min, prns=None):
    check_obs(obs, ("time", "sv", "el", "stec", "arc"))
    o = ensure_arc_uid(obs)
    o = o[o.el >= el_min]
    if prns:
        o = o[o.sv.isin(prns)]
    if o.empty:
        raise C.PlotInputError(f"no samples above {el_min}° elevation for the selected PRNs")
    return o


def _arc_breaks(o, slip_gap="10min"):
    """Where one arc of a PRN ends and the next begins within slip_gap: a cycle slip or a very short outage.
    Returns DataFrame[sv, time, stec]  (first sample of the following arc)."""
    rows = []
    for sv, g in o.groupby("sv"):
        starts = g.groupby("arc_uid").agg(t0=("time", "min"), t1=("time", "max")).sort_values("t0")
        first = g.sort_values("time").groupby("arc_uid").first()
        for (u0, a), (u1, b) in zip(starts.iterrows(), list(starts.iterrows())[1:]):
            if pd.Timestamp(b.t0) - pd.Timestamp(a.t1) <= pd.Timedelta(slip_gap):
                rows.append({"sv": sv, "time": b.t0, "stec": first.loc[u1, "stec"]})
    return pd.DataFrame(rows, columns=["sv", "time", "stec"])


def _draw_prn_arcs(ax, o, lw=0.8):
    for (sv, _), g in o.groupby(["sv", "arc_uid"]):
        ax.plot(g.time, g.stec, color=C.prn_color(sv), lw=lw)


@C.publication
def plot_stec_prn(obs, code, start, end, *, el_min=15.0, prns=None, slip_gap="10min", show_elevation=True,
                  lat=None, lon=None):
    """Single station: STEC of every PRN arc (consistent PRN colours) with elevation panel and arc-break markers."""
    o = _prep(obs, el_min, prns)
    fig = C.new_figure(7.0, 5.0 if show_elevation else 3.6)
    if show_elevation:
        ax, axe = fig.subplots(2, 1, sharex=True, height_ratios=[2.2, 1])
    else:
        ax = fig.add_subplot(111); axe = None
    _draw_prn_arcs(ax, o)
    br = _arc_breaks(o, slip_gap)
    if len(br):
        ax.plot(br.time, br.stec, "x", color="k", ms=4, mew=0.8, label="arc break (cycle slip / short outage)")
        ax.legend(loc="upper left")
    ax.set_ylabel("STEC (TECU)")
    pos = f" ({lat:+.1f}°, {lon:+.1f}°)" if lat is not None else ""
    ax.set_title(f"{code}{pos} – STEC per PRN arc (elevation ≥ {el_min:g}°)", loc="left")
    if axe is not None:
        for (sv, _), g in o.groupby(["sv", "arc_uid"]):
            axe.plot(g.time, g.el, color=C.prn_color(sv), lw=0.8)
        axe.set_ylabel("Elevation (°)"); axe.set_ylim(el_min - 2, 90)
        C.time_axis(axe, start, end)
    else:
        C.time_axis(ax, start, end)
    svs = sorted(o.sv.unique())
    handles = [ax.plot([], [], color=C.prn_color(s), lw=2, label=s)[0] for s in svs]
    C.legend_right(fig, handles, [h.get_label() for h in handles], ncol=1 if len(svs) < 17 else 2, title="PRN", fontsize=6.5)
    C.annotate_footer(fig, "each arc is levelled independently (carrier-to-code); STEC offsets between arcs are expected")
    return fig


@C.publication
def plot_stec_multi_station(obs_by, meta, start, end, *, el_min=30.0, prns=None):
    """Every selected station in ONE figure. Stations are stacked panels on a common time axis because arcs of
    different stations have different geometry; overlaying 5 x ~10 arcs on one axis would be unreadable.
    PRN colours are identical in every panel."""
    codes = C.order_by_lat(meta, [c for c in obs_by if len(obs_by[c])])
    if not codes:
        raise C.PlotInputError("no station has observations")
    fig = C.new_figure(7.0, min(5.0, max(3.4, 0.55 * len(codes) + 0.9)))
    axs = np.atleast_1d(fig.subplots(len(codes), 1, sharex=True))
    allsv = set()
    for ax, c in zip(axs, codes):
        o = _prep(obs_by[c], el_min, prns)
        _draw_prn_arcs(ax, o, lw=0.7); allsv |= set(o.sv.unique())
        ax.set_ylabel("STEC (TECU)"); ax.text(0.01, 0.88, C.label(meta, c), transform=ax.transAxes, fontsize=8, fontweight="bold")
    C.time_axis(axs[-1], start, end)
    handles = [axs[0].plot([], [], color=C.prn_color(s), lw=2, label=s)[0] for s in sorted(allsv)]
    C.legend_right(fig, handles, [h.get_label() for h in handles], title="PRN", fontsize=6.5, ncol=2 if len(allsv) > 16 else 1)
    axs[0].set_title(f"STEC per PRN arc – all stations (elevation ≥ {el_min:g}°)", loc="left")
    return fig


@C.publication
def plot_prn_series(obs, code, col, ylabel, start, end, *, el_min=30.0, prns=None, lat=None, lon=None, note=""):
    """Generic per-PRN arc plot of any column (e.g. 'dstec' = STEC minus 60-min running mean, TECU)."""
    from .analysis import add_derived
    o = obs if col in obs else add_derived(obs)
    o = _prep(o, el_min, prns); o = o[o[col].notna()]
    if o.empty:
        raise C.PlotInputError(f"no valid '{col}' samples (detrending needs arcs longer than its window)")
    fig = C.new_figure(7.4, 3.8); ax = fig.add_subplot(111)
    for (sv, _), g in o.groupby(["sv", "arc_uid"]):
        ax.plot(g.time, g[col], color=C.prn_color(sv), lw=0.7)
    ax.axhline(0, color="k", lw=0.5); ax.set_ylabel(ylabel); C.time_axis(ax, start, end)
    handles = [ax.plot([], [], color=C.prn_color(s), lw=2, label=s)[0] for s in sorted(o.sv.unique())]
    C.legend_right(fig, handles, [h.get_label() for h in handles], title="PRN", fontsize=6.5, ncol=2 if len(handles) > 16 else 1)
    pos = f" ({lat:+.1f}°, {lon:+.1f}°)" if lat is not None else ""
    ax.set_title(f"{code}{pos} – {ylabel}", loc="left")
    if note:
        C.annotate_footer(fig, note)
    return fig
