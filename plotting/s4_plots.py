"""S4 scintillation index plots from GPS_TEC .CMN data or compatible inputs."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C
from .analysis import ensure_arc_uid

S4_THRESHOLDS = (0.2, 0.3, 0.5)


def _valid(obs: pd.DataFrame, el_min: float = 20.0) -> pd.DataFrame:
    if "s4" not in obs.columns:
        raise C.PlotInputError("S4 column is unavailable; load GPS_TEC .CMN data containing S4")
    required = {"time", "sv", "el", "s4"}
    missing = sorted(required - set(obs.columns))
    if missing:
        raise C.PlotInputError(f"S4 input is missing columns: {missing}")
    o = ensure_arc_uid(obs.copy())
    o["s4"] = pd.to_numeric(o["s4"], errors="coerce")
    o = o[(o.el >= el_min) & o.s4.notna() & np.isfinite(o.s4) & (o.s4 >= 0)]
    if o.empty:
        raise C.PlotInputError("no valid S4 values above the selected elevation mask; GPS_TEC often stores -99 for unavailable S4")
    return o


def _threshold_lines(ax):
    for threshold, style in zip(S4_THRESHOLDS, (":", "--", "-.")):
        ax.axhline(threshold, color="0.35", lw=0.75, ls=style)
        ax.text(0.995, threshold, f" {threshold:.1f}", transform=ax.get_yaxis_transform(),
                ha="right", va="bottom", fontsize=6.5, color="0.35")


@C.publication
def plot_s4_multi(obs_by, meta, start, end, *, el_min=20.0, bin_min=1, max_gap="10min"):
    """Median S4 across available PRNs per station, with standard threshold guides."""
    series = {}
    for code, obs in obs_by.items():
        if obs is None or not len(obs):
            continue
        try:
            o = _valid(obs, el_min)
        except C.PlotInputError:
            continue
        o["tb"] = pd.to_datetime(o.time).dt.floor(f"{bin_min}min")
        series[code] = o.groupby("tb").s4.median()
    if not series:
        raise C.PlotInputError("no station has usable S4 values")
    codes = C.order_by_lat(meta, list(series))
    styles = C.station_style(codes)
    fig = C.new_figure(7.2, 3.8); ax = fig.add_subplot(111)
    for code in codes:
        x, y = C.break_gaps(series[code].index, series[code].values, max_gap)
        ax.plot(x, y, color=styles[code]["color"], ls=styles[code]["ls"], lw=0.9, label=C.label(meta, code))
    _threshold_lines(ax)
    ax.set_ylim(bottom=0); ax.set_ylabel("S4 scintillation index")
    C.time_axis(ax, start, end); C.legend_below(fig, ax, min(3, len(codes)))
    ax.set_title("S4 scintillation index – station comparison", loc="left")
    C.annotate_footer(fig, f"Station median across PRNs; elevation ≥ {el_min:g}°; reference thresholds 0.2 / 0.3 / 0.5; gaps are not interpolated")
    return fig


@C.publication
def plot_s4_prn(obs, code, start, end, *, el_min=20.0, prns=None, lat=None, lon=None):
    """S4 time series by PRN and uninterrupted satellite arc."""
    o = _valid(obs, el_min)
    if prns:
        o = o[o.sv.isin(prns)]
    if o.empty:
        raise C.PlotInputError("no valid S4 samples for the selected PRNs")
    fig = C.new_figure(7.4, 3.8); ax = fig.add_subplot(111)
    for (sv, _), g in o.groupby(["sv", "arc_uid"], sort=False):
        ax.plot(g.time, g.s4, lw=0.7, marker=".", ms=1.6, color=C.prn_color(sv))
    _threshold_lines(ax)
    ax.set_ylim(bottom=0); ax.set_ylabel("S4 scintillation index")
    C.time_axis(ax, start, end)
    handles = [ax.plot([], [], color=C.prn_color(sv), lw=1.5, label=sv)[0] for sv in sorted(o.sv.unique())]
    C.legend_right(fig, handles, [h.get_label() for h in handles], title="PRN",
                   ncol=2 if len(handles) > 16 else 1, fontsize=6.5)
    loc = f" ({lat:+.1f}°, {lon:+.1f}°)" if lat is not None and np.isfinite(lat) and lon is not None and np.isfinite(lon) else ""
    ax.set_title(f"{code}{loc} – S4 per PRN arc", loc="left")
    C.annotate_footer(fig, "S4 values are used only where finite; sentinel / unavailable values are excluded")
    return fig
