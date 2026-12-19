"""
ionex.py -- IONEX 1.x reader (Schaer, Gurtner & Feltens 1998, "IONEX: The IONosphere Map EXchange Format Version 1").

Format facts used: header records EXPONENT, LAT1/LAT2/DLAT, LON1/LON2/DLON, HGT1/HGT2/DHGT, INTERVAL;
each "START OF TEC MAP" holds an epoch and, for every latitude, a 'LAT/LON1/LON2/DLON/H' record followed by
values in 16I5 format; value*10^EXPONENT = TECU; 9999 = no value (kept as NaN, never as zero).
"""
from __future__ import annotations

import gzip
import re
from pathlib import Path

import numpy as np
import pandas as pd


class IonexError(RuntimeError):
    pass


def _open_text(path):
    p = Path(path)
    if p.suffix == ".gz":
        return gzip.open(p, "rt", errors="ignore")
    if p.suffix == ".Z":
        import unlzw3
        return iter(unlzw3.unlzw(p.read_bytes()).decode(errors="ignore").splitlines(True))
    return open(p, "rt", errors="ignore")


def read_ionex(path, source="IONEX") -> dict:
    """Returns {'times': datetime64[n], 'lats': (nlat,), 'lons': (nlon,), 'tec': (n,nlat,nlon) TECU, 'height_km', 'source'}."""
    fh = _open_text(path)
    lines = [ln.rstrip("\n") for ln in fh]
    if hasattr(fh, "close"):
        fh.close()
    exp, lat1, lat2, dlat, lon1, lon2, dlon, hgt = -1, None, None, None, None, None, None, None
    i = 0
    while i < len(lines):
        ln = lines[i]; lab = ln[60:].strip()
        if lab == "EXPONENT":
            exp = int(ln[:6])
        elif lab == "LAT1 / LAT2 / DLAT":
            lat1, lat2, dlat = (float(x) for x in ln[:60].split())
        elif lab == "LON1 / LON2 / DLON":
            lon1, lon2, dlon = (float(x) for x in ln[:60].split())
        elif lab == "HGT1 / HGT2 / DHGT":
            hgt = float(ln[:60].split()[0])
        elif lab == "END OF HEADER":
            i += 1
            break
        i += 1
    if None in (lat1, lon1, dlat, dlon):
        raise IonexError("IONEX header lacks LAT/LON grid definition")
    lats = np.arange(lat1, lat2 + np.sign(dlat) * 1e-6, dlat)
    lons = np.arange(lon1, lon2 + np.sign(dlon) * 1e-6, dlon)
    nlon = len(lons)
    maps, times = [], []
    while i < len(lines):
        if lines[i][60:].strip() == "START OF TEC MAP":
            cur = np.full((len(lats), nlon), np.nan); t = None; i += 1
            while lines[i][60:].strip() != "END OF TEC MAP":
                lab = lines[i][60:].strip()
                if lab == "EPOCH OF CURRENT MAP":
                    y, mo, d, h, mi, s = (int(x) for x in lines[i][:60].split()[:6])
                    t = np.datetime64(f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}")
                elif lab == "LAT/LON1/LON2/DLON/H":
                    la = float(lines[i][2:8]); row = int(round((la - lat1) / dlat))
                    vals = []
                    i += 1
                    while len(vals) < nlon:
                        ln = lines[i]; vals += [int(ln[k:k + 5]) for k in range(0, len(ln.rstrip()), 5) if ln[k:k + 5].strip()]
                        i += 1
                    v = np.array(vals[:nlon], float); v[v == 9999] = np.nan
                    cur[row] = v * 10.0 ** exp
                    continue
                i += 1
            if t is None:
                raise IonexError("TEC map without epoch")
            maps.append(cur); times.append(t)
        i += 1
    if not maps:
        raise IonexError("no TEC maps found")
    order = np.argsort(times)
    return {"times": np.array(times)[order], "lats": lats, "lons": lons, "tec": np.array(maps)[order],
            "height_km": hgt, "source": source}


def nearest_map(gim, when):
    """Nearest map epoch (no temporal interpolation). Returns (epoch, 2-D array)."""
    k = int(np.argmin(np.abs(gim["times"] - np.datetime64(pd.Timestamp(when)))))
    return gim["times"][k], gim["tec"][k]


def interp_gim(gim, time, lat, lon) -> np.ndarray:
    """GIM VTEC at points (time, lat, lon) by linear interpolation in time and bilinear in space (IONEX recommendation
    is rotation-aware time interpolation; plain linear is used here and stated in the report). NaN outside the file."""
    from scipy.interpolate import RegularGridInterpolator
    t = pd.to_datetime(pd.Series(time)).values.astype("datetime64[s]").astype(float)
    tg = gim["times"].astype("datetime64[s]").astype(float)
    lats, lons, tec = gim["lats"], gim["lons"], gim["tec"]
    if lats[0] > lats[-1]:
        lats, tec = lats[::-1], tec[:, ::-1, :]
    f = RegularGridInterpolator((tg, lats, lons), tec, bounds_error=False, fill_value=np.nan)
    lon = (np.asarray(lon, float) - lons[0]) % 360 + lons[0]
    return f(np.column_stack([t, np.asarray(lat, float), lon]))
