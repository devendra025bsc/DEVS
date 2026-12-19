"""Native reader and local launcher for Gopi Seemala GPS-TEC products.

Supported inputs
----------------
* .CMN: three-line metadata/header followed by Jdatet/MJdatet, UT Time, PRN,
  Az, Ele, IPP Lat/Lon, STEC, VTEC and optional S4.
* .STD: UT Time, mean VTEC, standard deviation and station latitude.
* .ini: sectioned INI or legacy flat KEY=VALUE settings.

Times in both GPS_TEC text formats are already UT.  This reader deliberately does
not apply the GNSS-system-time to UTC leap-second correction.
"""
from __future__ import annotations

import configparser
import datetime as dt
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


class GPSTECFormatError(ValueError):
    """Raised when a GPS_TEC text file cannot be interpreted safely."""


_SENTINELS = (-99.0, -99.9, 999.99, 9999.0, 99999.0)
_MJD_EPOCH = pd.Timestamp("1858-11-17T00:00:00")
_MAX_ARC_GAP_S = 90.0


def _source_text(source: Any) -> tuple[str, str]:
    """Return (text, filename) for paths, Streamlit UploadedFile, bytes, or text."""
    name = str(getattr(source, "name", "") or getattr(source, "filename", "") or "upload.txt")
    if hasattr(source, "getvalue"):
        raw = source.getvalue()
        if isinstance(raw, str):
            return raw, name
        return bytes(raw).decode("utf-8-sig", errors="replace"), name
    if isinstance(source, bytes):
        return source.decode("utf-8-sig", errors="replace"), name
    if hasattr(source, "read"):
        raw = source.read()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8-sig", errors="replace")
        return str(raw), name
    if isinstance(source, (str, os.PathLike)):
        p = Path(source)
        if p.exists() and p.is_file():
            return p.read_text(encoding="utf-8-sig", errors="replace"), p.name
        # Treat a non-existing string as literal text only when it contains newlines.
        if "\n" in str(source) or "\r" in str(source):
            return str(source), name
        raise FileNotFoundError(p)
    raise TypeError(f"unsupported file input type: {type(source).__name__}")


def _tokens(line: str) -> list[str]:
    return [x for x in re.split(r"[\s,;]+", line.strip()) if x]


def _normalise_header(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.strip().lower())


def _float_or_nan(value: Any) -> float:
    if value is None:
        return float("nan")
    s = str(value).strip().replace(",", "")
    if s in {"", "-", "--", "NA", "N/A", "nan", "NaN", "None"}:
        return float("nan")
    try:
        v = float(s)
    except (TypeError, ValueError):
        return float("nan")
    if any(math.isclose(v, sentinel, abs_tol=1e-6) for sentinel in _SENTINELS):
        return float("nan")
    return v


def _station_from_header(lines: list[str], filename: str, override: str | None = None) -> str:
    if override and str(override).strip():
        return str(override).strip().upper()
    if lines:
        first = lines[0].strip().strip('"')
        if first and not first.lower().startswith(("unknown_station", "unknown station")):
            # Standard GPS_TEC header starts with station name, then country.
            token = first.split(",", 1)[0].strip().strip('"')
            code = re.sub(r"[^A-Za-z0-9]", "", token).upper()
            if code and code not in {"STATIONNAME", "STATION"}:
                return code[:12]
    stem = Path(filename).stem
    # Names such as PIMO315-2025-11-12 or PIMO_2025-11-12.
    token = re.split(r"[-_]\d{3,4}(?:[-_]|$)|[-_]20\d{2}", stem, maxsplit=1, flags=re.I)[0]
    token = re.sub(r"[^A-Za-z0-9]", "", token).upper()
    return token[:12] or "UNKNOWN"


def _station_metadata(lines: list[str]) -> dict[str, float]:
    """Read the second GPS_TEC header line: latitude, longitude, altitude (m)."""
    if len(lines) < 2:
        return {"lat": float("nan"), "lon": float("nan"), "height_m": float("nan")}
    vals = [_float_or_nan(t) for t in _tokens(lines[1])]
    vals = [v for v in vals if np.isfinite(v)]
    if len(vals) >= 2 and -90 <= vals[0] <= 90 and -360 <= vals[1] <= 360:
        return {"lat": float(vals[0]), "lon": float(((vals[1] + 180) % 360) - 180),
                "height_m": float(vals[2]) if len(vals) > 2 else float("nan")}
    return {"lat": float("nan"), "lon": float("nan"), "height_m": float("nan")}


def _date_from_name(filename: str) -> pd.Timestamp | None:
    # Prefer an explicit YYYY-MM-DD / YYYY_MM_DD / YYYYMMDD anywhere in the name.
    m = re.search(r"(?<!\d)(20\d{2})[-_]?([01]\d)[-_]?([0-3]\d)(?!\d)", filename)
    if m:
        try:
            return pd.Timestamp(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    # Common station/DOY names may contain YYYYDDD.
    m = re.search(r"(?<!\d)(20\d{2})[-_]?([0-3]\d\d)(?!\d)", filename)
    if m:
        year, doy = int(m.group(1)), int(m.group(2))
        if 1 <= doy <= (366 if pd.Timestamp(year, 12, 31).dayofyear == 366 else 365):
            return pd.Timestamp(year, 1, 1) + pd.Timedelta(days=doy - 1)
    return None


def _date_from_header(lines: list[str]) -> pd.Timestamp | None:
    for line in lines[:8]:
        d = _date_from_name(line)
        if d is not None:
            return d
    return None


def _base_day_from_jdate(values: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Return MJD day number and fractional day from MJD or Julian date values."""
    x = pd.to_numeric(values, errors="coerce")
    good = x[np.isfinite(x)]
    if good.empty:
        raise GPSTECFormatError("Jdatet/MJdatet column contains no valid dates")
    med = float(good.median())
    if med > 2_000_000:             # astronomical Julian Date -> Modified Julian Date
        mjd = x - 2_400_000.5
    elif 10_000 <= med <= 100_000:  # Modified Julian Date, as used in current .CMN files
        mjd = x
    elif 19_000_101 <= med <= 21_001_231:  # compact YYYYMMDD values seen in some exports
        dates = pd.to_datetime(x.astype("Int64").astype(str), format="%Y%m%d", errors="coerce")
        day = (dates - _MJD_EPOCH).dt.total_seconds() / 86400.0
        mjd = day
    else:
        raise GPSTECFormatError(f"unrecognised Jdatet/MJdatet numeric range (median={med:g})")
    day = np.floor(mjd)
    frac = mjd - day
    return day, frac


def _timestamps_from_ut(df: pd.DataFrame, filename: str, default_date=None) -> pd.Series:
    time_col = next((c for c in ("time", "ut", "universal_time", "uthour") if c in df.columns), None)
    j_col = next((c for c in ("mjdatet", "jdatet", "mjd", "jd", "julian_date") if c in df.columns), None)
    if j_col:
        day, fraction = _base_day_from_jdate(df[j_col])
        base = pd.Series([_MJD_EPOCH + pd.Timedelta(days=float(x)) if np.isfinite(x) else pd.NaT for x in day], index=df.index)
        if time_col:
            hours = pd.to_numeric(df[time_col], errors="coerce")
            # GPS_TEC Time is already decimal UT hours. Do not apply a GPST-UTC correction.
            return base + pd.to_timedelta(hours, unit="h")
        return base + pd.to_timedelta(fraction * 24.0, unit="h")

    day = _date_from_name(filename) or _date_from_header([])
    if day is None and default_date is not None:
        day = pd.Timestamp(default_date).normalize()
    if day is None:
        raise GPSTECFormatError("file has no usable Jdatet/MJdatet column or date in its filename; provide a fallback date")
    if not time_col:
        raise GPSTECFormatError("file has no UT Time column")
    hours = pd.to_numeric(df[time_col], errors="coerce")
    return pd.Timestamp(day).normalize() + pd.to_timedelta(hours, unit="h")


def _find_cmn_header(lines: list[str]) -> tuple[int, list[str]]:
    for i, line in enumerate(lines):
        cols = [_normalise_header(x) for x in _tokens(line)]
        has_prn = "prn" in cols or "sv" in cols
        has_tec = "vtec" in cols and "stec" in cols
        has_time = any(x in cols for x in ("time", "mjdatet", "jdatet"))
        if has_prn and has_tec and has_time:
            return i, cols
    raise GPSTECFormatError("could not find the .CMN header (expected Jdatet/MJdatet, Time, PRN, ..., STEC, VTEC)")


def _canonical_cmn_columns(header: list[str]) -> list[str]:
    aliases = {
        "mjdatet": "mjdatet", "jdatet": "jdatet", "mjd": "mjd", "jd": "jd",
        "time": "time", "ut": "time", "universal_time": "time", "prn": "prn", "sv": "prn",
        "az": "az", "azimuth": "az", "ele": "ele", "elevation": "ele",
        "lat": "lat_ipp", "latitude": "lat_ipp", "ipp_lat": "lat_ipp", "lon": "lon_ipp",
        "longitude": "lon_ipp", "ipp_lon": "lon_ipp", "stec": "stec", "vtec": "vtec", "s4": "s4",
    }
    return [aliases.get(x, x) for x in header]


def _normalise_prn(value: Any) -> str | None:
    s = str(value).strip().upper()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.0+)?", s):
        n = int(float(s))
        return f"G{n:02d}" if 1 <= n <= 32 else None
    m = re.fullmatch(r"([A-Z])\s*0*(\d{1,3})", s)
    if m:
        return f"{m.group(1)}{int(m.group(2)):02d}"
    return None


def reconstruct_arcs(obs: pd.DataFrame, station: str = "UNKNOWN", max_gap_s: float = _MAX_ARC_GAP_S) -> pd.DataFrame:
    """Sort samples, split PRNs at gaps, and assign station/date-unique arc_uid values."""
    if obs.empty:
        return obs.copy()
    o = obs.sort_values(["sv", "time"], kind="stable").reset_index(drop=True).copy()
    o["time"] = pd.to_datetime(o["time"], errors="coerce")
    o = o.dropna(subset=["time", "sv"]).reset_index(drop=True)
    if o.empty:
        raise GPSTECFormatError("no rows have both valid time and PRN")
    o["arc"] = -1
    o["arc_uid"] = ""
    global_arc = 0
    for sv, idx in o.groupby("sv", sort=False).groups.items():
        loc = np.asarray(list(idx), dtype=int)
        times = pd.DatetimeIndex(o.loc[loc, "time"])
        dt_s = np.r_[np.inf, np.diff(times.values) / np.timedelta64(1, "s")]
        starts = np.flatnonzero((dt_s > max_gap_s) | (dt_s <= 0))
        if not len(starts) or starts[0] != 0:
            starts = np.r_[0, starts]
        starts = np.unique(starts)
        stops = np.r_[starts[1:], len(loc)]
        for st, en in zip(starts, stops):
            seg_idx = loc[st:en]
            t0 = pd.Timestamp(o.loc[seg_idx[0], "time"])
            daytag = t0.strftime("%Y%m%d")
            uid = f"{station.upper()}:{sv}:{daytag}:{t0.strftime('%H%M%S%f')}:{global_arc}"
            o.loc[seg_idx, "arc"] = global_arc
            o.loc[seg_idx, "arc_uid"] = uid
            global_arc += 1
    # ROT is the first difference of STEC within the same uninterrupted satellite arc.
    o["rot"] = np.nan
    o["roti"] = np.nan
    for _, idx in o.groupby("arc_uid", sort=False).groups.items():
        loc = np.asarray(list(idx), dtype=int)
        t = pd.DatetimeIndex(o.loc[loc, "time"])
        st = pd.to_numeric(o.loc[loc, "stec"], errors="coerce").to_numpy(float)
        dt_min = np.r_[np.nan, np.diff(t.values) / np.timedelta64(1, "m")]
        rot = np.r_[np.nan, np.diff(st) / np.where(dt_min[1:] > 0, dt_min[1:], np.nan)]
        rot[np.r_[False, (dt_min[1:] * 60.0) > max_gap_s]] = np.nan
        o.loc[loc, "rot"] = rot
        cad = np.diff(t.values) / np.timedelta64(1, "s")
        cad = cad[np.isfinite(cad) & (cad > 0) & (cad <= max_gap_s)]
        if not cad.size:
            continue
        cadence_s = float(np.median(cad))
        win_s = 300.0
        min_periods = max(3, int(np.ceil(0.6 * win_s / cadence_s)))
        series = pd.Series(rot, index=t)
        try:
            rolled = series.rolling("5min", center=True, min_periods=min_periods).std(ddof=0)
            o.loc[loc, "roti"] = rolled.to_numpy(float)
        except (ValueError, TypeError):
            # Duplicate timestamps cannot form a monotonic time rolling index; use sample-based fallback.
            win_n = max(3, int(np.ceil(win_s / cadence_s)))
            o.loc[loc, "roti"] = series.rolling(win_n, center=True, min_periods=min_periods).std(ddof=0).to_numpy(float)
    return o


def read_cmn(source: Any, *, default_date=None, station: str | None = None, max_gap_s: float = _MAX_ARC_GAP_S) -> tuple[pd.DataFrame, dict]:
    """Parse one GPS_TEC .CMN file into DEVS observation columns and station metadata."""
    text, filename = _source_text(source)
    lines = text.splitlines()
    header_i, header = _find_cmn_header(lines)
    raw_names = _canonical_cmn_columns(header)
    rows = []
    for line in lines[header_i + 1:]:
        s = line.strip()
        if not s or s.startswith(("#", "%", "!")):
            continue
        parts = _tokens(s)
        # Some software versions omit the optional final S4 value on missing-data lines.
        if len(parts) < 9:
            continue
        row = {name: parts[j] if j < len(parts) else "" for j, name in enumerate(raw_names)}
        rows.append(row)
    if not rows:
        raise GPSTECFormatError(f"{filename}: no data rows found after the .CMN header")
    frame = pd.DataFrame(rows)
    for c in ("mjdatet", "jdatet", "mjd", "jd", "time", "az", "ele", "lat_ipp", "lon_ipp", "stec", "vtec", "s4"):
        if c in frame:
            frame[c] = pd.to_numeric(frame[c].map(_float_or_nan), errors="coerce")
    if "prn" not in frame:
        raise GPSTECFormatError(f"{filename}: PRN column is missing")
    frame["sv"] = frame["prn"].map(_normalise_prn)
    frame["time"] = _timestamps_from_ut(frame, filename, default_date)
    for c in ("az", "ele", "lat_ipp", "lon_ipp", "stec", "vtec", "s4"):
        if c not in frame:
            frame[c] = np.nan
    frame["az"] = pd.to_numeric(frame["az"], errors="coerce") % 360.0
    frame["lon_ipp"] = ((pd.to_numeric(frame["lon_ipp"], errors="coerce") + 180.0) % 360.0) - 180.0
    frame["el"] = pd.to_numeric(frame["ele"], errors="coerce")
    meta = _station_metadata(lines)
    station_code = _station_from_header(lines, filename, station)
    out = frame[["time", "sv", "az", "el", "lat_ipp", "lon_ipp", "stec", "vtec", "s4"]].copy()
    out = out.dropna(subset=["time", "sv", "vtec"]).reset_index(drop=True)
    if out.empty:
        raise GPSTECFormatError(f"{filename}: no valid PRN VTEC samples remain after sentinel screening")
    out = reconstruct_arcs(out, station_code, max_gap_s=max_gap_s)
    meta.update({"station": station_code, "source": "GPS_TEC .CMN", "data_kind": "cmn"})
    return out, meta


def _std_numeric_rows(lines: list[str]) -> list[list[str]]:
    result = []
    for line in lines:
        parts = _tokens(line)
        if len(parts) < 3:
            continue
        # Keep only numeric-like rows, accepting '-' as a missing value.
        vals = [_float_or_nan(p) for p in parts[:4]]
        if len(parts) >= 3 and np.isfinite(vals[0]) and (np.isfinite(vals[1]) or parts[1] in {"-", "--"}):
            result.append(parts[:4])
    return result


def read_std(source: Any, *, default_date=None, station: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Parse a GPS_TEC .STD file. Time is decimal UT hours, not GPST."""
    text, filename = _source_text(source)
    lines = text.splitlines()
    rows = _std_numeric_rows(lines)
    if not rows:
        raise GPSTECFormatError(f"{filename}: no numeric .STD rows found (expected UT, mean VTEC, Std, station latitude)")
    # Most .STD files have four values. Some older exports omit the repeated latitude.
    width = max(len(r) for r in rows)
    if width < 3:
        raise GPSTECFormatError(f"{filename}: .STD rows need at least three columns")
    records = []
    for r in rows:
        records.append({"time_ut": _float_or_nan(r[0]), "vtec": _float_or_nan(r[1]),
                        "std": _float_or_nan(r[2]), "station_lat": _float_or_nan(r[3]) if len(r) > 3 else np.nan})
    frame = pd.DataFrame(records)
    day = _date_from_name(filename) or _date_from_header(lines)
    if day is None and default_date is not None:
        day = pd.Timestamp(default_date).normalize()
    if day is None:
        raise GPSTECFormatError(f"{filename}: .STD has UT-only time; date not found in filename/header. Provide a fallback date.")
    frame["time"] = pd.Timestamp(day).normalize() + pd.to_timedelta(frame["time_ut"], unit="h")
    frame = frame.dropna(subset=["time", "vtec"]).sort_values("time").reset_index(drop=True)
    if frame.empty:
        raise GPSTECFormatError(f"{filename}: no usable VTEC values remain after sentinel screening")
    meta = _station_metadata(lines)
    finite_lat = frame["station_lat"].dropna()
    if not np.isfinite(meta["lat"]) and len(finite_lat):
        meta["lat"] = float(finite_lat.median())
    station_code = _station_from_header(lines, filename, station)
    meta.update({"station": station_code, "source": "GPS_TEC .STD", "data_kind": "std"})
    return frame[["time", "time_ut", "vtec", "std", "station_lat"]], meta


def read_ini(source: Any) -> dict[str, dict[str, str]]:
    """Read sectioned INI or legacy flat KEY=VALUE settings into a section dictionary."""
    text, _ = _source_text(source)
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
        if parser.sections():
            return {section: dict(parser.items(section)) for section in parser.sections()}
    except configparser.Error:
        pass
    flat: dict[str, str] = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ";", "[")) or "=" not in s:
            continue
        k, v = s.split("=", 1)
        flat[k.strip().lower()] = v.strip().strip('"').strip("'")
    return {"legacy": flat}


def write_ini(config: dict[str, dict[str, Any]]) -> str:
    parser = configparser.ConfigParser(interpolation=None)
    for section, values in config.items():
        parser[section] = {str(k): str(v) for k, v in values.items()}
    from io import StringIO
    buf = StringIO(); parser.write(buf)
    return buf.getvalue()


def normalise_app_config(raw: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Map either DEVS.ini or GPS_TEC.ini settings to safe DEVS defaults."""
    flat: dict[str, str] = {}
    for values in raw.values():
        flat.update({str(k).lower(): str(v) for k, v in values.items()})
    try:
        max_gap = float(flat.get("max_arc_gap_s", "90") or 90)
    except (TypeError, ValueError):
        max_gap = 90.0
    if not np.isfinite(max_gap) or max_gap <= 0:
        max_gap = 90.0
    return {
        "gps_tec_exe": flat.get("gps_tec_exe", flat.get("exepath", "")),
        "last_input_dir": flat.get("last_input_dir", flat.get("datadir", "")),
        "output_dir": flat.get("output_dir", flat.get("targetdir", str(Path.home() / "DEVS_Results"))),
        "max_arc_gap_s": max_gap,
    }


def load_app_config(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return normalise_app_config({})
    return normalise_app_config(read_ini(p))


def launch_gps_tec_exe(exe_path: str | Path) -> int:
    """Open the locally installed GPS_TEC.exe GUI on Windows, without shell execution."""
    if sys.platform != "win32":
        raise OSError("GPS_TEC.exe can only be launched on Windows. DEVS can still read .CMN/.STD files on other systems.")
    exe = Path(exe_path).expanduser().resolve()
    if not exe.is_file() or exe.suffix.lower() != ".exe":
        raise FileNotFoundError(f"GPS_TEC executable not found: {exe}")
    proc = subprocess.Popen([str(exe)], cwd=str(exe.parent), shell=False, close_fds=True)
    return int(proc.pid)


def load_local_collection(files, *, default_date=None, max_gap_s: float = _MAX_ARC_GAP_S) -> dict:
    """Load an upload collection and group observations / .STD aggregates by station."""
    obs_parts: dict[str, list[pd.DataFrame]] = {}
    std_parts: dict[str, list[pd.DataFrame]] = {}
    meta: dict[str, dict] = {}
    kinds: dict[str, set[str]] = {}
    errors: list[str] = []
    for src in files or []:
        name = str(getattr(src, "name", "upload.txt"))
        ext = Path(name).suffix.lower()
        try:
            if ext == ".cmn":
                obs, info = read_cmn(src, default_date=default_date, max_gap_s=max_gap_s)
                code = info["station"]
                obs_parts.setdefault(code, []).append(obs)
                kinds.setdefault(code, set()).add("cmn")
            elif ext == ".std":
                values, info = read_std(src, default_date=default_date)
                code = info["station"]
                std_parts.setdefault(code, []).append(values)
                kinds.setdefault(code, set()).add("std")
            else:
                errors.append(f"{name}: unsupported extension {ext or '(none)'}; choose .CMN or .STD")
                continue
            old = meta.get(code, {})
            for key in ("lat", "lon", "height_m"):
                if np.isfinite(info.get(key, np.nan)):
                    old[key] = info[key]
                else:
                    old.setdefault(key, np.nan)
            old.update({"station": code, "source": "GPS_TEC", "data_kind": "+".join(sorted(kinds[code]))})
            meta[code] = old
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    obs_by: dict[str, pd.DataFrame] = {}
    for code, parts in obs_parts.items():
        joined = pd.concat(parts, ignore_index=True).sort_values(["sv", "time"], kind="stable")
        # Rebuild arc identities after cross-file concatenation so a midnight/file boundary
        # never reuses an arc ID and a continuous pass is split only where its real gap requires it.
        joined = reconstruct_arcs(joined.drop(columns=["arc", "arc_uid", "rot", "roti"], errors="ignore"), code, max_gap_s=max_gap_s)
        obs_by[code] = joined.reset_index(drop=True)
    std_by = {}
    for code, parts in std_parts.items():
        x = pd.concat(parts, ignore_index=True).sort_values("time")
        x = x.drop_duplicates("time", keep="last").set_index("time")
        std_by[code] = x
    # For a station with only .STD files, create a station-average placeholder observation
    # table. It enables the shared time-series workflow but deliberately has no PRN geometry.
    for code in std_by:
        if code not in obs_by:
            x = std_by[code].reset_index()
            m = meta.get(code, {})
            lat = m.get("lat", np.nan)
            if not np.isfinite(lat) and "station_lat" in x:
                lat = float(x.station_lat.dropna().median()) if x.station_lat.notna().any() else np.nan
            pseudo = pd.DataFrame({
                "time": x.time, "sv": "AVG", "az": np.nan, "el": 90.0,
                "lat_ipp": lat, "lon_ipp": m.get("lon", np.nan), "stec": np.nan,
                "vtec": x.vtec, "s4": np.nan, "arc": 0,
                "arc_uid": [f"{code}:STD:{pd.Timestamp(t):%Y%m%d}" for t in x.time],
                "rot": np.nan, "roti": np.nan,
            })
            obs_by[code] = pseudo
            meta[code]["data_kind"] = "std"
    # Stable per-collection results; caller combines storm and quiet collections.
    return {"obs_by": obs_by, "std_by": std_by, "meta": meta, "kinds": {k: sorted(v) for k, v in kinds.items()}, "errors": errors}


def load_local_dataset(storm_files, quiet_files=(), *, default_date=None, max_gap_s: float = _MAX_ARC_GAP_S):
    """Create a PlottingManager-compatible data bundle from storm and quiet .CMN/.STD uploads."""
    storm = load_local_collection(storm_files, default_date=default_date, max_gap_s=max_gap_s)
    quiet = load_local_collection(quiet_files, default_date=default_date, max_gap_s=max_gap_s)
    meta = dict(storm["meta"])
    for code, value in quiet["meta"].items():
        meta.setdefault(code, value)
        for key in ("lat", "lon", "height_m"):
            if not np.isfinite(meta[code].get(key, np.nan)) and np.isfinite(value.get(key, np.nan)):
                meta[code][key] = value[key]
    storm_dates = [pd.Timestamp(t) for obs in storm["obs_by"].values() for t in pd.to_datetime(obs.time, errors="coerce").dropna()]
    if not storm_dates:
        raise GPSTECFormatError("no usable storm/event .CMN or .STD files were loaded")
    start = min(storm_dates).normalize()
    end = max(storm_dates).normalize() + pd.Timedelta(days=1)
    return {
        "obs_storm": storm["obs_by"], "obs_quiet": quiet["obs_by"], "meta": meta,
        "std_storm": storm["std_by"], "std_quiet": quiet["std_by"],
        "quiet": sorted({pd.Timestamp(t).date() for obs in quiet["obs_by"].values() for t in pd.to_datetime(obs.time, errors="coerce").dropna()}),
        "kinds": storm["kinds"], "errors": storm["errors"] + quiet["errors"], "window": (start, end),
    }
