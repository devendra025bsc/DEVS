"""
roti_plots.py -- ROTI time series (multi-station), PRN-specific ROTI, geographic ROTI map, LT x DOY heatmap.

ROTI follows Pi et al. (1997): standard deviation of ROT (TECU/min) over a 5-min window.
ROTI maps follow the JPL/IGS convention: IPP values binned on a lat x lon grid, MEDIAN per bin (2.5° x 5° default).
Typical interpretation threshold: ROTI >= 0.5 TECU/min indicates irregularities (user-adjustable).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C
from .analysis import add_derived, check_obs, ensure_arc_uid, local_time_hours
from .geo import auto_extent, geo_axes

ROTI_COL = "roti_dev"


def _with_roti(obs, window="5min"):
    check_obs(obs, ("time", "sv", "el", "rot", "arc", "lat_ipp", "lon_ipp"))
    return obs if ROTI_COL in obs and obs[ROTI_COL].notna().any() else add_derived(obs, roti_window=window)


def roti_station_series(obs, *, window="5min", el_min=30.0, bin_min=5, stat="mean") -> pd.Series:
    """Station ROTI series: statistic over PRNs (elevation ≥ el_min) in each bin. stat: mean|median|max (user choice)."""
    o = _with_roti(obs, window)
    o = o[(o.el >= el_min) & o[ROTI_COL].notna()].copy()
    if o.empty:
        raise C.PlotInputError(f"no ROTI samples above {el_min}° (ROT needs continuous arcs of ≥ one window)")
    o["tb"] = pd.to_datetime(o.time).dt.floor(f"{bin_min}min")
    return getattr(o.groupby("tb")[ROTI_COL], stat)().rename("roti")


@C.publication
def plot_roti_multi(obs_by, meta, start, end, *, window="5min", el_min=30.0, bin_min=5, stat="mean", threshold=0.5,
                    max_gap="30min", title=None):
    series = {c: roti_station_series(o, window=window, el_min=el_min, bin_min=bin_min, stat=stat)
              for c, o in obs_by.items() if len(o)}
    if not series:
        raise C.PlotInputError("no station has ROTI data")
    codes = C.order_by_lat(meta, list(series)); sty = C.station_style(codes)
    fig = C.new_figure(7.2, 3.6); ax = fig.add_subplot(111)
    for c in codes:
        x, y = C.break_gaps(series[c].index, series[c].values, max_gap)
        ax.plot(x, y, lw=0.9, color=sty[c]["color"], ls=sty[c]["ls"], label=C.label(meta, c))
    ax.axhline(threshold, color="0.3", ls=":", lw=0.8)
    ax.text(0.995, threshold, f" {threshold:g} TECU/min", transform=ax.get_yaxis_transform(), ha="right", va="bottom", fontsize=6.5, color="0.3")
    ax.set_ylabel("ROTI (TECU min$^{-1}$)"); ax.set_ylim(bottom=0)
    C.time_axis(ax, start, end); C.legend_below(fig, ax, min(3, len(codes)))
    ax.set_title(title or "ROTI – " + ", ".join(codes), loc="left")
    C.annotate_footer(fig, f"ROTI: σ of ROT over {window} (Pi et al. 1997); station value = {stat} over PRNs, el ≥ {el_min:g}°; ddof=0")
    return fig


@C.publication
def plot_roti_prn(obs, code, start, end, *, window="5min", el_min=30.0, prns=None, threshold=0.5, lat=None, lon=None):
    o = _with_roti(obs, window)
    o = o[(o.el >= el_min) & o[ROTI_COL].notna()]
    if prns:
        o = o[o.sv.isin(prns)]
    if o.empty:
        raise C.PlotInputError("no PRN-specific ROTI samples for the selection")
    fig = C.new_figure(7.4, 3.8); ax = fig.add_subplot(111)
    o = o[(pd.to_datetime(o.time).dt.second % 30 == 0)]             # thin to ≤1 sample/30 s for legibility
    for sv, g in o.groupby("sv"):
        ax.plot(g.time, g[ROTI_COL], ".", ms=1.6, color=C.prn_color(sv), label=sv, rasterized=True)
    ax.axhline(threshold, color="0.3", ls=":", lw=0.8)
    ax.set_ylabel("ROTI (TECU min$^{-1}$)"); ax.set_ylim(bottom=0); C.time_axis(ax, start, end)
    handles = [ax.plot([], [], "o", ms=4, color=C.prn_color(s), label=s)[0] for s in sorted(o.sv.unique())]
    C.legend_right(fig, handles, [h.get_label() for h in handles], title="PRN", fontsize=6.5, ncol=2 if len(handles) > 16 else 1)
    pos = f" ({lat:+.1f}°, {lon:+.1f}°)" if lat is not None else ""
    ax.set_title(f"{code}{pos} – ROTI per PRN (el ≥ {el_min:g}°, {window} window)", loc="left")
    return fig


def roti_map_grid(obs_by, t0, t1, *, window="5min", el_min=30.0, dlat=2.5, dlon=5.0, min_count=3):
    """Median ROTI at IPPs in [t0, t1) on a lat x lon grid (JPL convention). Returns (lon_edges, lat_edges, Z, N)."""
    parts = []
    for c, o in obs_by.items():
        if not len(o):
            continue
        o = _with_roti(o, window)
        t = pd.to_datetime(o.time)
        m = (t >= pd.Timestamp(t0)) & (t < pd.Timestamp(t1)) & (o.el >= el_min) & o[ROTI_COL].notna()
        parts.append(o.loc[m, ["lat_ipp", "lon_ipp", ROTI_COL]].assign(stn=c))
    if not parts or not sum(len(p) for p in parts):
        raise C.PlotInputError("no ROTI samples in the selected interval")
    d = pd.concat(parts)
    lat_e = np.arange(-90, 90 + dlat, dlat); lon_e = np.arange(-180, 180 + dlon, dlon)
    li = np.digitize(d.lat_ipp, lat_e) - 1; lo = np.digitize(d.lon_ipp, lon_e) - 1
    g = pd.DataFrame({"li": li, "lo": lo, "v": d[ROTI_COL].values}).groupby(["li", "lo"]).v.agg(["median", "count"])
    Z = np.full((len(lat_e) - 1, len(lon_e) - 1), np.nan); N = np.zeros_like(Z)
    ok = g["count"] >= min_count
    for (a, b), r in g[ok].iterrows():
        if 0 <= a < Z.shape[0] and 0 <= b < Z.shape[1]:
            Z[a, b] = r["median"]; N[a, b] = r["count"]
    return lon_e, lat_e, Z, N


@C.publication
def plot_roti_map(obs_by, meta, t0, t1, *, window="5min", el_min=30.0, dlat=2.5, dlon=5.0, min_count=3, vmax=1.0,
                  cmap="turbo"):
    lon_e, lat_e, Z, N = roti_map_grid(obs_by, t0, t1, window=window, el_min=el_min, dlat=dlat, dlon=dlon, min_count=min_count)
    ext = auto_extent([m["lat"] for m in meta.values()] + list(lat_e[[0, -1]]), [m["lon"] for m in meta.values()], 40)
    fv = np.isfinite(Z)
    ll, lo = np.where(fv)
    ext = (max(-180, lon_e[lo].min() - 10), min(180, lon_e[lo].max() + dlon + 10),
           max(-90, lat_e[ll].min() - 10), min(90, lat_e[ll].max() + dlat + 10))
    fig = C.new_figure(7.2, 4.4)
    ax, tf = geo_axes(fig, ext)
    pc = ax.pcolormesh(lon_e, lat_e, np.ma.masked_invalid(Z), cmap=cmap, vmin=0, vmax=vmax, shading="flat", **tf)
    fig.colorbar(pc, ax=ax, shrink=0.8, label="median ROTI (TECU min$^{-1}$)")
    for c, m in meta.items():
        ax.plot(m["lon"], m["lat"], "k^", ms=5, mfc="w", **tf); ax.text(m["lon"] + 0.5, m["lat"] + 0.5, c, fontsize=6.5, **tf)
    ax.set_title(f"ROTI at IPPs  {pd.Timestamp(t0):%Y-%m-%d %H:%M} – {pd.Timestamp(t1):%H:%M} UTC", loc="left")
    C.annotate_footer(fig, f"{dlat:g}°×{dlon:g}° bins, median, ≥{min_count} samples/bin, el ≥ {el_min:g}°; blank = no data (not zero)")
    return fig


@C.publication
def plot_roti_lt_doy(obs_by, meta, *, window="5min", el_min=30.0, threshold=0.5, metric="occurrence", lt_bin_h=1.0,
                     min_days=3, min_count=5):
    """ROTI local time (IPP) vs day of year. metric='occurrence' = fraction of samples with ROTI ≥ threshold,
    or 'median'. One panel per station, shared colour scale. Requires ≥ min_days distinct days."""
    panels = {}
    for c, o in obs_by.items():
        if not len(o):
            continue
        o = _with_roti(o, window)
        o = o[(o.el >= el_min) & o[ROTI_COL].notna()].copy()
        if o.empty:
            continue
        t = pd.to_datetime(o.time)
        o["doy"] = t.dt.day_of_year + 1000 * t.dt.year          # unique across years
        o["lt"] = local_time_hours(o.time, o.lon_ipp)
        if o.doy.nunique() < min_days:
            continue
        o["ltb"] = (o["lt"] // lt_bin_h) * lt_bin_h
        g = o.groupby(["doy", "ltb"])[ROTI_COL]
        agg = pd.DataFrame({"n": g.size(), "v": g.apply(lambda s: (s >= threshold).mean()) if metric == "occurrence" else g.median()})
        agg.loc[agg.n < min_count, "v"] = np.nan
        panels[c] = agg["v"].unstack("ltb")
    if not panels:
        raise C.PlotInputError(f"needs ≥ {min_days} days of data per station (and ROTI above {el_min:g}° elevation)")
    codes = C.order_by_lat(meta, list(panels))
    fig = C.new_figure(7.2, min(5.0, max(3.4, 0.55 * len(codes) + 0.9)))
    axs = np.atleast_1d(fig.subplots(len(codes), 1, sharex=True))
    vmax = 1.0 if metric == "occurrence" else max(1.0, max(np.nanpercentile(p.values, 98) for p in panels.values()))
    for ax, c in zip(axs, codes):
        p = panels[c]
        im = ax.pcolormesh(p.columns.values + lt_bin_h / 2, np.arange(len(p.index)), np.ma.masked_invalid(p.values), cmap="viridis",
                           vmin=0, vmax=vmax, shading="nearest")
        ax.set_yticks(np.arange(len(p.index))[:: max(1, len(p.index) // 8)])
        ax.set_yticklabels([str(int(d) % 1000) for d in p.index[:: max(1, len(p.index) // 8)]])
        ax.set_ylabel("Day of year"); ax.text(0.01, 0.88, C.label(meta, c), transform=ax.transAxes, fontsize=8, color="w", fontweight="bold")
    axs[-1].set_xlabel("Local time at IPP (h)"); axs[-1].set_xlim(0, 24)
    fig.colorbar(im, ax=axs, shrink=0.8, label=f"fraction ROTI ≥ {threshold:g} TECU/min" if metric == "occurrence" else "median ROTI (TECU/min)")
    axs[0].set_title("ROTI occurrence – local time vs day of year" if metric == "occurrence" else "ROTI – local time vs day of year", loc="left")
    return fig
