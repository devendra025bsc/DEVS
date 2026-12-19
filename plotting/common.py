"""common.py -- style, colours, gap handling and time axes shared by all plot modules."""
from __future__ import annotations

import functools

import matplotlib
import matplotlib.dates as mdates
import numpy as np
import pandas as pd
from matplotlib.figure import Figure

# Okabe & Ito (2008) colour-blind-safe palette, then tab20 for >8 series
OKABE_ITO = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#F0E442", "#000000"]
_LINESTYLES = ["-", "--", "-.", ":"]
_MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]

PUB_RC = {
    "font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "font.size": 9, "axes.titlesize": 10, "axes.labelsize": 9, "xtick.labelsize": 8, "ytick.labelsize": 8,
    "legend.fontsize": 8, "legend.frameon": False, "axes.linewidth": 0.8,
    "xtick.direction": "out", "ytick.direction": "out", "axes.grid": False,
    "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none",
    "figure.facecolor": "white", "axes.facecolor": "white", "savefig.facecolor": "white",
    "image.interpolation": "nearest", "mathtext.default": "regular",
}


def publication(func):
    """Run a figure builder under the publication rc settings (local: global state is untouched)."""
    @functools.wraps(func)
    def wrapper(*a, **k):
        with matplotlib.rc_context(PUB_RC):
            return func(*a, **k)
    return wrapper


def new_figure(width=7.0, height=3.6, **kw) -> Figure:
    fig = Figure(figsize=(width, height), layout="constrained", **kw)
    fig.get_layout_engine().set(rect=(0.0, 0.035, 1.0, 0.965))      # leaves a strip for the footer note
    return fig


def station_style(codes) -> dict:
    """Stable colour + linestyle + marker per station (distinguishable in colour AND greyscale)."""
    cols = OKABE_ITO if len(codes) <= 8 else list(matplotlib.colormaps["tab20"].colors)
    return {c: {"color": cols[i % len(cols)], "ls": _LINESTYLES[(i // len(cols)) % 4], "marker": _MARKERS[i % 8]}
            for i, c in enumerate(codes)}


def prn_color(sv: str):
    """Consistent colour for a PRN across every plot (G01..G32)."""
    try:
        n = int("".join(ch for ch in sv if ch.isdigit()))
    except ValueError:
        n = 0
    # PRN 1-20 -> tab20, 21-32 -> tab20b : every GPS PRN gets a distinct colour
    return matplotlib.colormaps["tab20"](n - 1) if 1 <= n <= 20 else matplotlib.colormaps["tab20b"]((n - 21) % 20)


def order_by_lat(meta, codes):
    return sorted(codes, key=lambda c: -meta.get(c, {}).get("lat", 0.0))


def label(meta, c):
    m = meta.get(c, {})
    lat, lon = m.get("lat"), m.get("lon")
    if lat is not None and lon is not None and np.isfinite(lat) and np.isfinite(lon):
        return f"{c} ({lat:+.1f}°, {lon:+.1f}°)"
    if lat is not None and np.isfinite(lat):
        return f"{c} ({lat:+.1f}°)"
    return c


def break_gaps(index, values, max_gap):
    """Insert NaN where consecutive samples are further apart than max_gap, so lines are NOT drawn across
    missing data (no interpolation). index: DatetimeIndex; returns (index, values)."""
    idx = pd.DatetimeIndex(index)
    v = np.asarray(values, float)
    if len(idx) < 2:
        return idx, v
    gaps = np.where(np.diff(idx.values) > np.timedelta64(int(pd.Timedelta(max_gap).total_seconds()), "s"))[0]
    if not len(gaps):
        return idx, v
    ins = idx.values[gaps] + np.timedelta64(1, "s")
    new_idx = np.insert(idx.values, gaps + 1, ins)
    new_v = np.insert(v, gaps + 1, np.nan)
    return pd.DatetimeIndex(new_idx), new_v


def missing_intervals(index, start, end, max_gap):
    """List of (t0, t1) intervals in [start, end] with no samples for longer than max_gap."""
    idx = pd.DatetimeIndex(index).sort_values()
    edges = [pd.Timestamp(start)] + list(idx) + [pd.Timestamp(end)]
    mg = pd.Timedelta(max_gap)
    return [(a, b) for a, b in zip(edges[:-1], edges[1:]) if (b - a) > mg]


def shade_missing(ax, index, start, end, max_gap, color="0.9"):
    for a, b in missing_intervals(index, start, end, max_gap):
        ax.axvspan(a, b, color=color, lw=0, zorder=0)


def time_axis(ax, start, end, xlabel="Time (UTC)"):
    ax.set_xlim(pd.Timestamp(start), pd.Timestamp(end))
    loc = mdates.AutoDateLocator(minticks=3, maxticks=7, interval_multiples=True)
    ax.xaxis.set_major_locator(loc)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    ax.set_xlabel(xlabel)


def lt_shift(lon_deg):
    return pd.Timedelta(hours=float(lon_deg) / 15.0)


def symmetric_limits(*arrays, pct=99.0, floor=1.0):
    vals = np.concatenate([np.abs(np.asarray(a, float).ravel()) for a in arrays])
    vals = vals[np.isfinite(vals)]
    return max(floor, float(np.percentile(vals, pct))) if vals.size else floor


def annotate_footer(fig, text):
    fig.text(0.995, 0.005, text, ha="right", va="bottom", fontsize=5.5, color="0.45")


class PlotInputError(ValueError):
    """Required input missing / insufficient. Message tells the user exactly what is needed (never swallowed)."""


def legend_below(fig, ax, ncol=3, **kw):
    """Place a figure legend below the axes; fall back on Matplotlib 3.6–3.10 syntax."""
    h, l = ax.get_legend_handles_labels()
    if not h:
        return None
    try:
        return fig.legend(h, l, loc="outside lower center", ncol=ncol, **kw)
    except (ValueError, TypeError):
        # "outside ..." legend locations were added after older Matplotlib releases.
        return fig.legend(h, l, loc="upper center", bbox_to_anchor=(0.5, -0.04),
                          ncol=ncol, borderaxespad=0.0, **kw)


def legend_right(fig, handles, labels, ncol=1, **kw):
    """Place supplied legend entries at the right, with an old-Matplotlib fallback."""
    if not handles:
        return None
    try:
        return fig.legend(handles, labels, loc="outside right center", ncol=ncol, **kw)
    except (ValueError, TypeError):
        return fig.legend(handles, labels, loc="center left", bbox_to_anchor=(1.01, 0.5),
                          borderaxespad=0.0, ncol=ncol, **kw)
