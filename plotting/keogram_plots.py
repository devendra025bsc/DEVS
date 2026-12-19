"""
keogram_plots.py -- latitude-time and longitude-time keograms and hodochron.

All binning uses the MEDIAN of IPP samples per cell. Cells without data stay blank (NaN); gaps are filled ONLY when
`interpolate=True` is chosen explicitly (then only gaps ≤ max_gap_deg are bridged, and the figure says so).
dTEC follows Tsugawa et al. (2007) (60-min running mean per arc). Quiet-day reference (ΔVTEC): median per
(coordinate bin, UT time-of-day bin) over the quiet days.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C
from .analysis import add_derived, haversine_km
from .geo import auto_extent


def _grid(df, coord, c_edges, t_edges_num, tcol, vcol):
    tb = np.digitize(df[tcol].values, t_edges_num) - 1; cb = np.digitize(df[coord].values, c_edges) - 1
    nt, nc = len(t_edges_num) - 1, len(c_edges) - 1
    ok = (tb >= 0) & (tb < nt) & (cb >= 0) & (cb < nc) & np.isfinite(df[vcol].values)
    g = pd.DataFrame({"c": cb[ok], "t": tb[ok], "v": df[vcol].values[ok]}).groupby(["c", "t"]).v.median()
    Z = np.full((nc, nt), np.nan)
    if len(g):
        c, t = np.array(list(g.index)).T; Z[c, t] = g.values
    return Z


def _fill_gaps(Z, centres, max_gap):
    out = Z.copy()
    for j in range(Z.shape[1]):
        v = np.isfinite(Z[:, j])
        if v.sum() < 2:
            continue
        f = np.interp(centres, centres[v], Z[v, j], left=np.nan, right=np.nan)
        vl = centres[v]; idx = np.searchsorted(vl, centres)
        gap = (vl[np.clip(idx, 0, len(vl) - 1)] - vl[np.clip(idx - 1, 0, len(vl) - 1)]) > max_gap
        f[gap & ~v] = np.nan
        out[:, j] = np.where(v, Z[:, j], f)
    return out


def keogram_data(obs_by, start, end, *, axis="lat", band=None, quantity="vtec", step_deg=2.0, t_step_min=10, el_min=30.0,
                 quiet_obs_by=None, interpolate=False, max_gap_deg=6.0, detrend_window="60min"):
    """Returns (time_centres, coord_centres, Z, info). axis='lat' (band=lon range) or 'lon' (band=lat range)."""
    coord, other = ("lat_ipp", "lon_ipp") if axis == "lat" else ("lon_ipp", "lat_ipp")
    qty = {"vtec": "vtec", "dvtec": "vtec", "dtec": "dtec"}[quantity]

    def prep(by):
        parts = []
        for c, o in by.items():
            if not len(o):
                continue
            if qty == "dtec" and "dtec" not in o:
                o = add_derived(o, detrend_window=detrend_window)
            o = o[(o.el >= el_min) & o[qty].notna()]
            if band:
                o = o[(o[other] >= band[0]) & (o[other] <= band[1])]
            parts.append(o[["time", "lat_ipp", "lon_ipp", qty]])
        return pd.concat(parts) if parts else pd.DataFrame(columns=["time", "lat_ipp", "lon_ipp", qty])
    d = prep(obs_by)
    if d.empty:
        raise C.PlotInputError("no IPP samples in the selected band/elevation mask")
    lim = (-90, 90) if axis == "lat" else (-180, 180)
    c_edges = np.arange(lim[0], lim[1] + step_deg, step_deg)
    t0 = pd.Timestamp(start); t_edges = pd.date_range(t0, pd.Timestamp(end), freq=f"{t_step_min}min")
    num = lambda s: ((pd.to_datetime(s) - t0) / pd.Timedelta(minutes=1)).values
    d = d.assign(tn=num(d.time))
    Z = _grid(d, coord, c_edges, num(t_edges), "tn", qty)
    if quantity == "dvtec":
        if not quiet_obs_by:
            raise C.PlotInputError("ΔVTEC keogram needs quiet-day observations")
        q = prep(quiet_obs_by)
        if q.empty:
            raise C.PlotInputError("quiet-day observations have no samples in the band")
        q = q.assign(tn=(pd.to_datetime(q.time).dt.hour * 60 + pd.to_datetime(q.time).dt.minute).astype(float))
        tod_edges = np.arange(0, 1440 + t_step_min, t_step_min, dtype=float)
        Q = _grid(q, coord, c_edges, tod_edges, "tn", qty)
        Z = Z - Q[:, ((num(t_edges[:-1]) % 1440) // t_step_min).astype(int)]
    centres = 0.5 * (c_edges[:-1] + c_edges[1:])
    if interpolate:
        Z = _fill_gaps(Z, centres, max_gap_deg)
    tc = (t_edges[:-1] + (t_edges[1] - t_edges[0]) / 2).values
    return tc, centres, Z, {"interpolated": bool(interpolate), "max_gap_deg": max_gap_deg if interpolate else None,
                            "coverage": float(np.isfinite(Z).mean())}


def _keo_fig(tc, cc, Z, start, end, quantity, axis, band, info, meta, vlim, cmap):
    fig = C.new_figure(7.4, 4.0); ax = fig.add_subplot(111)
    if quantity == "vtec":
        vmax = vlim or float(np.nanpercentile(Z, 99)); kw = dict(vmin=0, vmax=vmax, cmap=cmap or "turbo")
    else:
        vm = vlim or C.symmetric_limits(Z, pct=98, floor=0.5); kw = dict(vmin=-vm, vmax=vm, cmap=cmap or "RdBu_r")
    pc = ax.pcolormesh(tc, cc, np.ma.masked_invalid(Z), shading="nearest", rasterized=True, **kw)
    lab = {"vtec": "VTEC (TECU)", "dvtec": "$\\Delta$VTEC (TECU)", "dtec": "dTEC (TECU)"}[quantity]
    fig.colorbar(pc, ax=ax, label=lab)
    C.time_axis(ax, start, end)
    ax.set_ylabel("IPP geographic latitude (°)" if axis == "lat" else "IPP geographic longitude (°)")
    valid = np.where(np.isfinite(Z).any(axis=1))[0]
    if len(valid):
        ax.set_ylim(cc[valid[0]] - 2, cc[valid[-1]] + 2)
    if meta:
        k = "lat" if axis == "lat" else "lon"
        for c, m in meta.items():
            ax.plot([pd.Timestamp(start)], [m[k]], ">", color="k", ms=4, clip_on=False)
    bt = f", {'lon' if axis == 'lat' else 'lat'} band {band[0]:g}…{band[1]:g}°" if band else ""
    ax.set_title(f"{'Latitude' if axis == 'lat' else 'Longitude'}–time keogram: {lab}{bt}", loc="left")
    C.annotate_footer(fig, "median per cell; blank = no data" + (f"; gaps ≤{info['max_gap_deg']:g}° linearly interpolated (user-selected)" if info["interpolated"] else "; no interpolation"))
    return fig


@C.publication
def plot_keogram_lat(obs_by, meta, start, end, *, lon_band=None, quantity="vtec", step_deg=2.0, t_step_min=10, el_min=30.0,
                     quiet_obs_by=None, interpolate=False, max_gap_deg=6.0, vlim=None, cmap=None):
    tc, cc, Z, info = keogram_data(obs_by, start, end, axis="lat", band=lon_band, quantity=quantity, step_deg=step_deg,
                                   t_step_min=t_step_min, el_min=el_min, quiet_obs_by=quiet_obs_by, interpolate=interpolate,
                                   max_gap_deg=max_gap_deg)
    return _keo_fig(tc, cc, Z, start, end, quantity, "lat", lon_band, info, meta, vlim, cmap)


@C.publication
def plot_keogram_lon(obs_by, meta, start, end, *, lat_band=None, quantity="vtec", step_deg=2.0, t_step_min=10, el_min=30.0,
                     quiet_obs_by=None, interpolate=False, max_gap_deg=6.0, vlim=None, cmap=None):
    tc, cc, Z, info = keogram_data(obs_by, start, end, axis="lon", band=lat_band, quantity=quantity, step_deg=step_deg,
                                   t_step_min=t_step_min, el_min=el_min, quiet_obs_by=quiet_obs_by, interpolate=interpolate,
                                   max_gap_deg=max_gap_deg)
    return _keo_fig(tc, cc, Z, start, end, quantity, "lon", lat_band, info, meta, vlim, cmap)


# ------------------------------------------------------------------------------------------------
def hodochron_data(obs_by, ref_lat, ref_lon, t_start, t_end, *, el_min=30.0, dist_step_km=50.0, t_step_min=2.0,
                   detrend_window="60min"):
    parts = []
    for c, o in obs_by.items():
        if not len(o):
            continue
        o = add_derived(o, detrend_window=detrend_window) if "dtec" not in o else o
        t = pd.to_datetime(o.time)
        m = (t >= pd.Timestamp(t_start)) & (t < pd.Timestamp(t_end)) & (o.el >= el_min) & o.dtec.notna()
        parts.append(o.loc[m, ["time", "lat_ipp", "lon_ipp", "dtec"]])
    d = pd.concat(parts) if parts else pd.DataFrame()
    if d.empty:
        raise C.PlotInputError("no dTEC samples in the hodochron window")
    d["dist"] = haversine_km(ref_lat, ref_lon, d.lat_ipp.values, d.lon_ipp.values)
    d["tmin"] = (pd.to_datetime(d.time) - pd.Timestamp(t_start)) / pd.Timedelta(minutes=1)
    return d


def propagation_speed(d, event_time, t_start, *, min_bins=6, snr_min=3.0, t_step_min=2.0, dist_step_km=50.0):
    """
    Leading-disturbance speed: per distance bin, time of the largest |median dTEC| after the event; Theil–Sen fit of
    distance vs time. Returns dict or None (with reason) when the data cannot support a velocity.
    """
    if event_time is None:
        return {"speed_m_s": None, "reason": "no event time supplied"}
    t_ev = (pd.Timestamp(event_time) - pd.Timestamp(t_start)) / pd.Timedelta(minutes=1)
    pre = d[d.tmin < t_ev].dtec
    noise = pre.std() if len(pre) > 20 else np.nan
    if not np.isfinite(noise) or noise <= 0:
        return {"speed_m_s": None, "reason": "insufficient pre-event data for a noise estimate"}
    post = d[d.tmin >= t_ev].copy()
    post["db"] = (post.dist // dist_step_km).astype(int); post["tb"] = (post.tmin // t_step_min).astype(int)
    peaks = []
    for db, g in post.groupby("db"):
        m = g.groupby("tb").dtec.median()
        if len(m) >= 3 and m.abs().max() >= snr_min * noise:
            tb = m.abs().idxmax(); peaks.append(((db + 0.5) * dist_step_km, (tb + 0.5) * t_step_min - t_ev))
    if len(peaks) < min_bins:
        return {"speed_m_s": None, "reason": f"only {len(peaks)} distance bins with a ≥{snr_min:g}σ arrival (need {min_bins})"}
    dist, dt_min = np.array(peaks).T
    from scipy.stats import theilslopes
    sl, ic, lo, hi = theilslopes(dist, dt_min * 60.0)
    r = np.corrcoef(dist, dt_min)[0, 1]
    return {"speed_m_s": float(sl * 1000), "ci_m_s": (float(lo * 1000), float(hi * 1000)), "r": float(r), "n_bins": len(peaks),
            "peaks": (dist, dt_min), "reason": "ok"}


@C.publication
def plot_hodochron(obs_by, t_start, t_end, *, ref_lat, ref_lon, event_time=None, el_min=30.0, dist_step_km=50.0,
                   t_step_min=2.0, vlim=None, detrend_window="60min", ref_name="reference"):
    d = hodochron_data(obs_by, ref_lat, ref_lon, t_start, t_end, el_min=el_min)
    d["db"] = (d.dist // dist_step_km); d["tb"] = (d.tmin // t_step_min)
    g = d.groupby(["db", "tb"]).dtec.median().unstack("tb")
    fig = C.new_figure(7.2, 4.2); ax = fig.add_subplot(111)
    vm = vlim or C.symmetric_limits(g.values, pct=98, floor=0.2)
    t0 = pd.Timestamp(t_start)
    X = t0 + pd.to_timedelta((g.columns.values + 0.5) * t_step_min, unit="min")
    Y = (g.index.values + 0.5) * dist_step_km
    pc = ax.pcolormesh(X, Y, np.ma.masked_invalid(g.values), cmap="RdBu_r", vmin=-vm, vmax=vm, shading="nearest", rasterized=True)
    fig.colorbar(pc, ax=ax, label="dTEC (TECU)")
    C.time_axis(ax, t_start, t_end); ax.set_ylabel(f"Distance from {ref_name} (km)")
    res = propagation_speed(d, event_time, t_start, t_step_min=t_step_min, dist_step_km=dist_step_km)
    if event_time is not None:
        ax.axvline(pd.Timestamp(event_time), color="k", ls="--", lw=0.9)
    txt = "velocity not estimated: " + res["reason"]
    if res.get("speed_m_s") is not None:
        dist, dtm = res["peaks"]
        ax.plot(pd.Timestamp(event_time) + pd.to_timedelta(dtm, unit="min"), dist, "ko", ms=3, mfc="none")
        tt = np.linspace(0, dtm.max(), 10); ax.plot(pd.Timestamp(event_time) + pd.to_timedelta(tt, unit="min"), res["speed_m_s"] * tt * 60 / 1000, "k-", lw=0.9)
        txt = f"apparent speed {res['speed_m_s']:.0f} m/s (Theil–Sen 95% CI {res['ci_m_s'][0]:.0f}–{res['ci_m_s'][1]:.0f}; n={res['n_bins']}; r={res['r']:.2f})"
    ax.set_title("Hodochron: dTEC vs distance and time", loc="left"); C.annotate_footer(fig, txt)
    fig.hodochron_result = res
    return fig
