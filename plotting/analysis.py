"""
analysis.py -- numerical building blocks shared by the plot modules.

References
  Pi et al. (1997) GRL 24(18) 2283-2286, doi:10.1029/97GL02273 : ROT = dTEC/dt (TECU/min);
        ROTI = sqrt(<ROT^2> - <ROT>^2) over 5 min  (population moments, ddof = 0).
  Tsugawa et al. (2007) GRL 34 L22101, doi:10.1029/2007GL031663 : detrended TEC (dTEC) = vertical TEC minus a
        60-min running average along each satellite-receiver arc; mapped to a thin shell (300 km there).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .common import PlotInputError

REQUIRED_OBS = ("time", "sv", "el", "az", "lat_ipp", "lon_ipp", "arc", "stec", "vtec", "rot")


def check_obs(obs: pd.DataFrame, cols=REQUIRED_OBS, name="obs"):
    miss = [c for c in cols if c not in obs.columns]
    if miss:
        raise PlotInputError(f"{name}: missing columns {miss}")
    if obs.empty:
        raise PlotInputError(f"{name}: no rows")


def ensure_arc_uid(obs: pd.DataFrame, gap_s=90.0) -> pd.DataFrame:
    """Unique arc id across days/stations: processing restarts `arc` numbering for every RINEX file, so
    concatenated multi-day tables would otherwise merge unrelated arcs."""
    if "arc_uid" in obs.columns:
        return obs
    o = obs.sort_values(["sv", "time"]).reset_index(drop=True)
    t = pd.to_datetime(o["time"]).values
    new = np.r_[True, (o.sv.values[1:] != o.sv.values[:-1]) | (o.arc.values[1:] != o.arc.values[:-1])
                | (np.diff(t) > np.timedelta64(int(gap_s * 1e9), "ns"))]
    o["arc_uid"] = np.cumsum(new) - 1
    return o


def _cadence_s(times) -> float:
    d = np.diff(pd.to_datetime(times).values) / np.timedelta64(1, "s")
    d = d[d > 0]
    return float(np.median(d)) if d.size else np.nan


def roti_from_obs(obs: pd.DataFrame, window="5min", center=True, min_frac=0.6, ddof=0) -> pd.Series:
    """
    ROTI per sample (TECU/min) from the ROT column, per arc.
    * window: ROTI interval (Pi et al. 1997: 5 min). Configurable.
    * center: True aligns the value with the middle of its window (avoids a half-window time shift).
    * min_frac: fraction of the nominal samples in the window that must exist (cadence-aware; the old fixed
      `min_periods=5` was wrong for 1 Hz data).
    """
    o = ensure_arc_uid(obs)
    win_s = pd.Timedelta(window).total_seconds()
    out = pd.Series(np.nan, index=o.index)
    for _, g in o.groupby("arc_uid"):
        cad = _cadence_s(g.time)
        if not np.isfinite(cad):
            continue
        need = max(3, int(np.ceil(min_frac * win_s / cad)))
        s = pd.Series(g.rot.values, index=pd.DatetimeIndex(g.time.values))
        out.loc[g.index] = s.rolling(window, center=center, min_periods=need).std(ddof=ddof).values
    return out


def detrend_per_arc(obs: pd.DataFrame, col="vtec", window="60min", min_cover=0.8) -> pd.Series:
    """
    dTEC = col - centred running mean over `window` along each arc (Tsugawa et al. 2007: 60 min).
    Samples whose window is less than `min_cover` filled (arc edges, short arcs) are NaN -- never extrapolated.
    """
    o = ensure_arc_uid(obs)
    win_s = pd.Timedelta(window).total_seconds()
    out = pd.Series(np.nan, index=o.index)
    for _, g in o.groupby("arc_uid"):
        cad = _cadence_s(g.time)
        if not np.isfinite(cad) or g.time.iloc[-1] - g.time.iloc[0] < pd.Timedelta(window) * 0.5:
            continue
        need = max(3, int(np.ceil(min_cover * win_s / cad)))
        s = pd.Series(g[col].values, index=pd.DatetimeIndex(g.time.values))
        out.loc[g.index] = (s - s.rolling(window, center=True, min_periods=need).mean()).values
    return out


def add_derived(obs: pd.DataFrame, roti_window="5min", detrend_window="60min") -> pd.DataFrame:
    """Return a copy with arc_uid, roti_dev (Pi 1997, ddof=0, centred), dtec and dstec columns."""
    o = ensure_arc_uid(obs)
    o["roti_dev"] = roti_from_obs(o, roti_window)
    o["dtec"] = detrend_per_arc(o, "vtec", detrend_window)
    o["dstec"] = detrend_per_arc(o, "stec", detrend_window)
    return o


def local_time_hours(time, lon):
    """Local solar time (h) = UT + lon/15 (mean solar time; equation of time ignored)."""
    t = pd.to_datetime(time)
    return (t.dt.hour + t.dt.minute / 60 + t.dt.second / 3600 + np.asarray(lon) / 15.0) % 24


def haversine_km(lat1, lon1, lat2, lon2, r=6371.0):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi, dl = p2 - p1, np.radians(np.asarray(lon2) - lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(a))


def running_stats(ts: pd.Series, window="60min", min_frac=0.5, cadence_s=None):
    """Time-based running median and quartiles (centred). Returns DataFrame[median,q25,q75]."""
    cad = cadence_s or _cadence_s(ts.dropna().index)
    need = max(3, int(np.ceil(min_frac * pd.Timedelta(window).total_seconds() / cad))) if np.isfinite(cad) else 3
    r = ts.rolling(window, center=True, min_periods=need)
    return pd.DataFrame({"median": r.median(), "q25": r.quantile(0.25), "q75": r.quantile(0.75)})
