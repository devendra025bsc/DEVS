"""
spatial_plots.py -- IPP trajectories, skyplot, detrended-TEC map, GIM / differential maps, polar (MLAT/MLT) TEC.

Geometry follows the thin-shell model: IPP at the configured shell height (default 350 km), elevation-dependent
mapping cos(χ') = sqrt(1-(Re/(Re+h) cos E)^2).  dTEC maps follow Tsugawa et al. (2007).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C
from .analysis import add_derived, check_obs
from .geo import auto_extent, geo_axes


@C.publication
def plot_ipp_trajectory(obs_by, meta, *, el_min=15.0, prns=None, shell_km=350.0, color_by=None):
    """IPP tracks. Single station: coloured by PRN. Several stations: ONE map, coloured by station."""
    codes = C.order_by_lat(meta, [c for c in obs_by if len(obs_by[c])])
    if not codes:
        raise C.PlotInputError("no observations")
    sty = C.station_style(codes)
    by_station = len(codes) > 1 if color_by is None else color_by == "station"
    lats, lons = [], []
    for c in codes:
        check_obs(obs_by[c], ("sv", "el", "lat_ipp", "lon_ipp"))
        o = obs_by[c]; lats += list(o.lat_ipp); lons += list(o.lon_ipp)
    ext = auto_extent(lats + [meta[c]["lat"] for c in codes], lons + [meta[c]["lon"] for c in codes], 4)
    fig = C.new_figure(6.8, 5.2)
    ax, tf = geo_axes(fig, ext)
    for c in codes:
        o = obs_by[c]; o = o[o.el >= el_min]
        if prns:
            o = o[o.sv.isin(prns)]
        if by_station:
            ax.plot(o.lon_ipp.values, o.lat_ipp.values, ".", ms=1.2, color=sty[c]["color"], rasterized=True, **tf)
            ax.plot([], [], "o", color=sty[c]["color"], label=C.label(meta, c))
        else:
            for sv, g in o.groupby("sv"):
                g = g.sort_values("time")
                ax.plot(g.lon_ipp.values, g.lat_ipp.values, "-", lw=0.9, color=C.prn_color(sv), **tf)
                ax.text(g.lon_ipp.iloc[0], g.lat_ipp.iloc[0], sv[1:], fontsize=5.5, color=C.prn_color(sv), **tf)
        ax.plot(meta[c]["lon"], meta[c]["lat"], "k*", ms=9, mfc="gold", **tf)
        ax.text(meta[c]["lon"] + 0.4, meta[c]["lat"] + 0.4, c, fontsize=7, fontweight="bold", **tf)
    if by_station:
        ax.legend(loc="lower left", fontsize=7)
    ax.set_title(f"IPP trajectories at {shell_km:g} km shell (el ≥ {el_min:g}°); ★ = receiver", loc="left")
    return fig


@C.publication
def plot_skyplot(obs, code, *, el_min=0.0, prns=None, color_by="prn", roti_window="5min", lat=None, lon=None):
    """Azimuth/elevation tracks (N up, clockwise). color_by: prn | stec | roti."""
    check_obs(obs, ("sv", "el", "az", "stec", "time"))
    o = obs if color_by != "roti" else add_derived(obs, roti_window=roti_window)
    o = o[o.el >= el_min]
    if prns:
        o = o[o.sv.isin(prns)]
    if color_by == "roti":
        o = o[o["roti_dev"].notna()]
    if o.empty:
        raise C.PlotInputError("no samples for skyplot selection")
    fig = C.new_figure(5.6, 5.4); ax = fig.add_subplot(111, projection="polar")
    ax.set_theta_zero_location("N"); ax.set_theta_direction(-1)
    ax.set_rlim(0, 90); ax.set_yticks([0, 30, 60, 90]); ax.set_yticklabels(["90°", "60°", "30°", "0°"])
    th = np.radians(o.az.values); r = 90 - o.el.values
    if color_by == "prn":
        for sv, g in o.groupby("sv"):
            g = g.sort_values("time")
            ax.plot(np.radians(g.az), 90 - g.el, ".", ms=1.5, color=C.prn_color(sv))
            mid = g.iloc[len(g) // 2]; ax.text(np.radians(mid.az), 90 - mid.el, sv[1:], fontsize=6, ha="center", va="bottom")
    else:
        col = "stec" if color_by == "stec" else "roti_dev"
        sc = ax.scatter(th, r, c=o[col].values, s=2, cmap="viridis" if col == "stec" else "turbo", rasterized=True,
                        vmin=None if col == "stec" else 0, vmax=None if col == "stec" else 1.0)
        fig.colorbar(sc, ax=ax, shrink=0.75, pad=0.08, label="STEC (TECU)" if col == "stec" else "ROTI (TECU/min)")
        for sv, g in o.groupby("sv"):
            mid = g.sort_values("time").iloc[len(g) // 2]; ax.text(np.radians(mid.az), 90 - mid.el, sv[1:], fontsize=6, ha="center")
    pos = f" ({lat:+.1f}°, {lon:+.1f}°)" if lat is not None else ""
    ax.set_title(f"{code}{pos} – skyplot", va="bottom")
    return fig


@C.publication
def plot_dtec_map(obs_by, meta, t0, t1, *, window="60min", el_min=30.0, vlim=None, cmap="RdBu_r"):
    """dTEC (Tsugawa et al. 2007: VTEC minus `window` running mean per arc) at IPPs in [t0, t1). Receivers marked."""
    parts = []
    for c, o in obs_by.items():
        if not len(o):
            continue
        o = add_derived(o, detrend_window=window) if "dtec" not in o else o
        t = pd.to_datetime(o.time)
        m = (t >= pd.Timestamp(t0)) & (t < pd.Timestamp(t1)) & (o.el >= el_min) & o.dtec.notna()
        parts.append(o.loc[m, ["lat_ipp", "lon_ipp", "dtec"]])
    d = pd.concat(parts) if parts else pd.DataFrame()
    if d.empty:
        raise C.PlotInputError(f"no detrended samples in the interval: dTEC needs arcs spanning ≥ {window} (arc edges are masked)")
    vm = vlim or C.symmetric_limits(d.dtec, pct=98, floor=0.2)
    ext = auto_extent(list(d.lat_ipp) + [m["lat"] for m in meta.values()], list(d.lon_ipp) + [m["lon"] for m in meta.values()], 3)
    fig = C.new_figure(6.8, 5.0); ax, tf = geo_axes(fig, ext)
    sc = ax.scatter(d.lon_ipp, d.lat_ipp, c=d.dtec, s=6, cmap=cmap, vmin=-vm, vmax=vm, rasterized=True, **tf)
    fig.colorbar(sc, ax=ax, shrink=0.8, label="dTEC (TECU)")
    for c, m in meta.items():
        ax.plot(m["lon"], m["lat"], "k^", ms=6, mfc="w", **tf); ax.text(m["lon"] + 0.3, m["lat"] + 0.3, c, fontsize=7, **tf)
    ax.set_title(f"Detrended TEC ({window}) {pd.Timestamp(t0):%Y-%m-%d %H:%M}–{pd.Timestamp(t1):%H:%M} UTC", loc="left")
    return fig


@C.publication
def plot_gim_map(gim, when, *, vmax=None, cmap="jet", title=None):
    """Global ionosphere map (IONEX), VTEC in TECU at the nearest map epoch (no time interpolation unless asked)."""
    from data_sources.ionex import nearest_map
    t, Z = nearest_map(gim, when)
    fig = C.new_figure(7.4, 3.9); ax, tf = geo_axes(fig, None, projection="PlateCarree")
    pc = ax.pcolormesh(gim["lons"], gim["lats"], np.ma.masked_invalid(Z), cmap=cmap, vmin=0, vmax=vmax or np.nanpercentile(Z, 99.5),
                       shading="nearest", **tf)
    fig.colorbar(pc, ax=ax, shrink=0.75, label="VTEC (TECU)")
    ax.set_title(title or f"Global ionosphere map  {pd.Timestamp(t):%Y-%m-%d %H:%M} UTC  ({gim.get('source', 'IONEX')})", loc="left")
    return fig


@C.publication
def plot_diff_vtec_map(gim_storm, gim_quiet_list, when, *, vlim=None, pct=False):
    """Storm GIM minus mean of quiet-day GIMs at the same UT epoch. Zero-centred diverging scale."""
    from data_sources.ionex import nearest_map
    if not gim_quiet_list:
        raise C.PlotInputError("needs IONEX maps for ≥1 quiet day (reference)")
    t, S = nearest_map(gim_storm, when)
    ref = []
    for g in gim_quiet_list:
        if not (np.array_equal(g["lats"], gim_storm["lats"]) and np.array_equal(g["lons"], gim_storm["lons"])):
            raise C.PlotInputError("storm and quiet IONEX grids differ; not resampling silently")
        tq = pd.Timestamp(t).replace(year=pd.Timestamp(g["times"][0]).year, month=pd.Timestamp(g["times"][0]).month,
                                      day=pd.Timestamp(g["times"][0]).day)
        ref.append(nearest_map(g, tq)[1])
    Q = np.nanmean(ref, axis=0)
    D = 100 * (S - Q) / np.where(Q > 2, Q, np.nan) if pct else S - Q
    vm = vlim or C.symmetric_limits(D, pct=99, floor=2.0)
    fig = C.new_figure(7.4, 3.9); ax, tf = geo_axes(fig, None)
    pc = ax.pcolormesh(gim_storm["lons"], gim_storm["lats"], np.ma.masked_invalid(D), cmap="RdBu_r", vmin=-vm, vmax=vm, shading="nearest", **tf)
    fig.colorbar(pc, ax=ax, shrink=0.75, label="$\\Delta$VTEC (%)" if pct else "$\\Delta$VTEC (TECU)")
    ax.set_title(f"VTEC difference  storm {pd.Timestamp(t):%Y-%m-%d %H:%M} UT − mean of {len(ref)} quiet days", loc="left")
    return fig


# ----------------------------------------------------------------------------------------------
# Magnetic coordinates (centred dipole). NOT AACGM/apex: accurate to a few degrees; stated on the figure.
# ----------------------------------------------------------------------------------------------
POLE_LAT, POLE_LON = 80.7, -72.7          # IGRF-13 centred-dipole pole, epoch ~2020 (approximate)


def _vec(lat_deg, lon_deg):
    la, lo = np.radians(lat_deg), np.radians(lon_deg)
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1)


def dipole_mlat_mlt(lat, lon, time):
    """Centred-dipole magnetic latitude and magnetic local time.
    Geomagnetic frame: z' = dipole axis p, y' = z x p (normalised), x' = y' x p (so lon' = 0 on the meridian through the
    geographic south pole); MLT = 12 h + (lon' - lon'_subsolar)/15°."""
    p = _vec(POLE_LAT, POLE_LON)
    yp = np.cross([0.0, 0.0, 1.0], p); yp /= np.linalg.norm(yp); xp = np.cross(yp, p)
    r = _vec(np.asarray(lat, float), np.asarray(lon, float))
    mlat = np.degrees(np.arcsin(np.clip(r @ p, -1, 1)))
    t = pd.to_datetime(pd.Series(time)).reset_index(drop=True)
    doy = t.dt.day_of_year.values; ut = (t.dt.hour + t.dt.minute / 60 + t.dt.second / 3600).values
    decl = 23.44 * np.sin(2 * np.pi * (doy - 81) / 365.0)                          # approx solar declination (deg)
    sun = _vec(decl, -15.0 * (ut - 12.0))                                          # subsolar point (equation of time ignored)
    mlon = np.degrees(np.arctan2(r @ yp, r @ xp)); mlon_s = np.degrees(np.arctan2(sun @ yp, sun @ xp))
    return mlat, ((mlon - mlon_s) / 15.0 + 12.0) % 24


@C.publication
def plot_polar_tec(obs_by, t0, t1, *, hemisphere="N", mlat_min=50.0, quantity="vtec", el_min=30.0, min_points=200, cmap="viridis"):
    """Polar (MLAT, MLT) map of IPP VTEC or dTEC. Dipole coordinates are used and labelled as such."""
    parts = []
    for c, o in obs_by.items():
        if not len(o):
            continue
        o = add_derived(o) if (quantity == "dtec" and "dtec" not in o) else o
        t = pd.to_datetime(o.time)
        m = (t >= pd.Timestamp(t0)) & (t < pd.Timestamp(t1)) & (o.el >= el_min) & o[quantity].notna()
        parts.append(o.loc[m, ["time", "lat_ipp", "lon_ipp", quantity]])
    d = pd.concat(parts) if parts else pd.DataFrame()
    if d.empty:
        raise C.PlotInputError("no samples in interval")
    ml, mt = dipole_mlat_mlt(d.lat_ipp.values, d.lon_ipp.values, d.time)
    sign = 1 if hemisphere == "N" else -1
    sel = sign * ml >= mlat_min
    if sel.sum() < min_points:
        raise C.PlotInputError(f"only {int(sel.sum())} IPPs poleward of {mlat_min:g}° magnetic latitude (need ≥ {min_points}); "
                               "select high-latitude stations")
    fig = C.new_figure(5.8, 5.4); ax = fig.add_subplot(111, projection="polar")
    ax.set_theta_zero_location("N"); ax.set_theta_direction(1)
    th = np.radians((mt[sel] - 12.0) * 15.0)                                   # 12 MLT at top
    r = 90 - sign * ml[sel]
    vals = d[quantity].values[sel]
    kw = dict(vmin=-C.symmetric_limits(vals, pct=98, floor=0.3), vmax=C.symmetric_limits(vals, pct=98, floor=0.3), cmap="RdBu_r") if quantity == "dtec" else dict(cmap=cmap)
    sc = ax.scatter(th, r, c=vals, s=4, rasterized=True, **kw)
    ax.set_rlim(0, 90 - mlat_min); ax.set_yticks([10, 20, 30, 40][: int((90 - mlat_min) // 10)])
    ax.set_yticklabels([f"{int(90 - v)}°" for v in ax.get_yticks()])
    ax.set_xticks(np.radians([0, 90, 180, 270])); ax.set_xticklabels(["12", "18", "00", "06"])
    fig.colorbar(sc, ax=ax, shrink=0.75, pad=0.1, label="dTEC (TECU)" if quantity == "dtec" else "VTEC (TECU)")
    ax.set_title(f"{'Northern' if hemisphere == 'N' else 'Southern'} polar {quantity.upper()} (MLAT/MLT)\n"
                 f"{pd.Timestamp(t0):%Y-%m-%d %H:%M}–{pd.Timestamp(t1):%H:%M} UT", fontsize=9)
    C.annotate_footer(fig, "centred-dipole coordinates (approximate; not AACGM/apex)")
    return fig
