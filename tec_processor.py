"""
tec_processor.py  --  DEVS (Dynamic Earth & Ionosphere Visualization System)

Pure-computation layer (no network, no plotting):
  * RINEX-3 observation / broadcast-navigation reading (georinex)
  * GPS satellite positions from broadcast ephemerides (IS-GPS-200 Kepler model)
  * Geometry: azimuth/elevation, thin-shell IPP at 350 km, mapping function
  * STEC (dual-frequency, carrier-phase levelled to code), receiver-bias estimation
    (minimum-scalloping, closed form), VTEC, ROT / ROTI
  * Station aggregation, quiet-day baseline (mean +/- 1 sigma), keogram gridding
  * Dip latitude / dip equator / EIA-crest lines (IGRF via ppigrf, dipole fallback)

Conventions: all times are naive numpy/pandas datetime64 in UTC unless stated
(RINEX time is GPST and is converted with the historical GPST-UTC leap-second table).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

log = logging.getLogger("devs.tec")

# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------
C = 299_792_458.0
F1, F2 = 1575.42e6, 1227.60e6                      # GPS L1 / L2
L1_WL, L2_WL = C / F1, C / F2
A_TECU = F1**2 * F2**2 / (40.3 * (F1**2 - F2**2)) / 1e16   # TECU per metre of (P2-P1) ~ 9.52
TECU_PER_NS = A_TECU * C * 1e-9                    # ~2.85 TECU per ns of DCB
RE_KM = 6371.0
GPS_EPOCH = np.datetime64("1980-01-06T00:00:00")
GPS_UTC_LEAP_S = 18                                # current offset; retained for legacy/current-era fixtures
# UTC effective date of each GPS-UTC increment. The GPST threshold is each UTC
# effective date plus the *previous* offset, because the input time tag is GPST.
_GPS_UTC_EFFECTIVE = (
    "1981-07-01", "1982-07-01", "1983-07-01", "1985-07-01", "1988-01-01",
    "1990-01-01", "1991-01-01", "1992-07-01", "1993-07-01", "1994-07-01",
    "1996-01-01", "1997-07-01", "1999-01-01", "2006-01-01", "2009-01-01",
    "2012-07-01", "2015-07-01", "2017-01-01",
)
MU = 3.986005e14
OMEGA_E = 7.2921151467e-5
WGS_A, WGS_F = 6378137.0, 1 / 298.257223563
WGS_E2 = WGS_F * (2 - WGS_F)
DCB_SIGN = +1.0   # CODE DCB(P1-P2) convention; flip here if a vendor file uses the opposite sign


class ProcessingError(RuntimeError):
    pass


@dataclass
class TecConfig:
    shell_km: float = 350.0          # thin-shell height
    el_cut_deg: float = 15.0         # discard observations below this when building arcs
    bias_el_deg: float = 20.0        # elevation used for receiver-bias estimation
    min_arc_s: float = 900.0         # discard arcs shorter than this
    gap_s: float = 90.0              # gap that starts a new arc (>= 3 epochs at 30 s)
    slip_tecu: float = 3.0           # |dSTEC_phase| between epochs flagged as cycle slip
    roti_window: str = "5min"

    def key(self) -> str:
        return (f"h{self.shell_km:.0f}_e{self.el_cut_deg:.0f}_b{self.bias_el_deg:.0f}_a{self.min_arc_s:.0f}"
                f"_g{self.gap_s:.0f}_s{self.slip_tecu:.1f}_r{self.roti_window}")


def gps_utc_offset_seconds(gpst):
    """Return the applicable GPS−UTC leap-second offset for GPST timestamps.

    The function accepts scalar or array-like ``datetime64``/pandas-compatible
    values and returns integer seconds with the same shape. This avoids applying
    the modern 18-second offset to pre-2017 RINEX data.
    """
    t = np.asarray(gpst, dtype="datetime64[ns]")
    previous = 0
    thresholds, offsets = [], []
    for effective_utc in _GPS_UTC_EFFECTIVE:
        thresholds.append(np.datetime64(effective_utc, "ns") + np.timedelta64(previous, "s"))
        previous += 1
        offsets.append(previous)
    threshold_ns = np.asarray(thresholds, dtype="datetime64[ns]").view("i8")
    time_ns = t.view("i8")
    ix = np.searchsorted(threshold_ns, time_ns, side="right") - 1
    offset_table = np.asarray(offsets, dtype=np.int16)
    out = np.zeros(t.shape, dtype=np.int16)
    valid = ix >= 0
    out[valid] = offset_table[ix[valid]]
    return out


# ----------------------------------------------------------------------------
# Geometry
# ----------------------------------------------------------------------------
def ecef_to_geodetic(x, y, z):
    """WGS-84 ECEF (m) -> (lat deg, lon deg, h m)."""
    x, y, z = map(np.asarray, (x, y, z))
    lon = np.arctan2(y, x)
    p = np.hypot(x, y)
    lat = np.arctan2(z, p * (1 - WGS_E2))
    h = 0.0
    for _ in range(6):
        n = WGS_A / np.sqrt(1 - WGS_E2 * np.sin(lat) ** 2)
        h = p / np.cos(lat) - n
        lat = np.arctan2(z, p * (1 - WGS_E2 * n / (n + h)))
    return np.degrees(lat), np.degrees(lon), h


def geodetic_to_ecef(lat_deg, lon_deg, h=0.0):
    lat, lon = np.radians(lat_deg), np.radians(lon_deg)
    n = WGS_A / np.sqrt(1 - WGS_E2 * np.sin(lat) ** 2)
    return np.array([(n + h) * np.cos(lat) * np.cos(lon),
                     (n + h) * np.cos(lat) * np.sin(lon),
                     (n * (1 - WGS_E2) + h) * np.sin(lat)])


def sat_azel(rx_xyz, sat_xyz):
    """Elevation/azimuth (radians) of satellites (n,3) seen from receiver."""
    lat, lon, _ = ecef_to_geodetic(*rx_xyz)
    phi, lam = np.radians(lat), np.radians(lon)
    d = np.asarray(sat_xyz) - np.asarray(rx_xyz)
    e = -np.sin(lam) * d[:, 0] + np.cos(lam) * d[:, 1]
    n = -np.sin(phi) * np.cos(lam) * d[:, 0] - np.sin(phi) * np.sin(lam) * d[:, 1] + np.cos(phi) * d[:, 2]
    u = np.cos(phi) * np.cos(lam) * d[:, 0] + np.cos(phi) * np.sin(lam) * d[:, 1] + np.sin(phi) * d[:, 2]
    return np.arctan2(u, np.hypot(e, n)), np.arctan2(e, n) % (2 * np.pi)


def ipp_location(lat_deg, lon_deg, el, az, shell_km=350.0):
    """Ionospheric pierce point on a thin shell. el/az in radians -> (lat, lon) deg."""
    phi, lam = np.radians(lat_deg), np.radians(lon_deg)
    psi = np.pi / 2 - el - np.arcsin(RE_KM / (RE_KM + shell_km) * np.cos(el))
    lat_i = np.arcsin(np.sin(phi) * np.cos(psi) + np.cos(phi) * np.sin(psi) * np.cos(az))
    lon_i = lam + np.arctan2(np.sin(az) * np.sin(psi) * np.cos(phi),
                             np.cos(psi) - np.sin(phi) * np.sin(lat_i))
    return np.degrees(lat_i), (np.degrees(lon_i) + 180) % 360 - 180


def inv_mapping(el, shell_km=350.0):
    """cos(chi') = 1/M(el): VTEC = STEC * cos(chi') (single-layer model)."""
    return np.sqrt(1 - (RE_KM / (RE_KM + shell_km) * np.cos(el)) ** 2)


# ----------------------------------------------------------------------------
# RINEX / navigation I/O
# ----------------------------------------------------------------------------
_CODE1 = ["C1C", "C1W", "C1P", "C1X"]
_CODE2 = ["C2W", "C2L", "C2X", "C2P", "C2S"]
_PH1 = ["L1C", "L1W", "L1P", "L1X"]
_PH2 = ["L2W", "L2L", "L2X", "L2P", "L2S"]


def _pick(df, prefs):
    out = pd.Series(np.nan, index=df.index)
    for c in prefs:
        if c in df:
            out = out.fillna(df[c])
    return out


_RINEX2_TO_BIAS_CODE = {
    "P1": "C1W",
    "P2": "C2W",
    "C1": "C1C",
    "C2": "C2",  # Ambiguous in RINEX-2 (could be C2L/C2S/C2X); do not guess an OSB code.
}
_R3_C1_PRIORITY = ("C1W", "C1P", "C1C", "C1X", "C1L", "C1S", "C1Y", "C1M")
_R3_C2_PRIORITY = ("C2W", "C2P", "C2L", "C2S", "C2X", "C2D", "C2C", "C2Y", "C2M")
_R3_L1_PRIORITY = ("L1W", "L1P", "L1C", "L1X", "L1L", "L1S", "L1Y", "L1M", "L1N")
_R3_L2_PRIORITY = ("L2W", "L2P", "L2L", "L2S", "L2X", "L2D", "L2C", "L2Y", "L2M", "L2N")

_P1P2_CODE_PAIRS = {("C1W", "C2W"), ("C1P", "C2P"), ("P1", "P2")}
_C1P2_CODE_PAIRS = {("C1C", "C2W"), ("C1C", "C2P"), ("C1", "P2")}


def _canonical_bias_pair(code_pair) -> tuple[str, str]:
    c1, c2 = tuple(code_pair)
    return (_RINEX2_TO_BIAS_CODE.get(c1, c1), _RINEX2_TO_BIAS_CODE.get(c2, c2))


def _dcb_mode(code_pair) -> str:
    pair = tuple(code_pair)
    if pair in _P1P2_CODE_PAIRS:
        return "P1P2"
    if pair in _C1P2_CODE_PAIRS:
        return "C1P2"
    return "BSX_ONLY"


def _col_series(df: pd.DataFrame, name: str) -> pd.Series:
    s = df[name]
    return s.iloc[:, 0] if isinstance(s, pd.DataFrame) else s


def _sort_r3_codes(cols, prefix: str, priority: tuple[str, ...]) -> list[str]:
    rank = {c: i for i, c in enumerate(priority)}
    found = [c for c in cols if len(c) == 3 and c.startswith(prefix) and c[2].isalpha() and c[2].isupper()]
    return sorted(dict.fromkeys(found), key=lambda c: (rank.get(c, len(priority)), c))


def _phase_order(code: str, avail: list[str], priority: tuple[str, ...]) -> list[str]:
    # Prefer the carrier phase matching the chosen code's tracking attribute first
    # (e.g., C1W -> L1W, C2L -> L2L), then fall back by signal priority.
    match = ("L" + code[1:]) if len(code) == 3 else ""
    base_rank = {c: i for i, c in enumerate(priority)}
    return sorted(avail, key=lambda l: (0 if l == match else 1, base_rank.get(l, len(priority)), l))


def _candidate_observable_pairs(columns) -> list[tuple[tuple[str, str], tuple[str, str], bool]]:
    col_set = set(columns)
    r3_c1 = _sort_r3_codes(columns, "C1", _R3_C1_PRIORITY)
    r3_c2 = _sort_r3_codes(columns, "C2", _R3_C2_PRIORITY)
    r3_l1 = _sort_r3_codes(columns, "L1", _R3_L1_PRIORITY)
    r3_l2 = _sort_r3_codes(columns, "L2", _R3_L2_PRIORITY)

    ranked_codes: list[tuple[int, int, int, tuple[str, str], bool, bool]] = []
    # Tier 0: Exact P1/P2-equivalent code pairs (RINEX-3 first, then RINEX-2)
    for idx, pair in enumerate((("C1W", "C2W"), ("C1P", "C2P"), ("P1", "P2"))):
        if pair[0] in col_set and pair[1] in col_set:
            ranked_codes.append((0, idx, 0, pair, True, len(pair[0]) == 2))
    # Tier 1: Mixed C1C + P2 code pairs (Bias-SINEX or monthly P1-P2 + P1-C1)
    for idx, pair in enumerate((("C1C", "C2W"), ("C1C", "C2P"), ("C1", "P2"))):
        if pair[0] in col_set and pair[1] in col_set:
            ranked_codes.append((1, idx, 0, pair, False, len(pair[0]) == 2))
    # Tier 2: All remaining RINEX-3 GPS L1/L2 code pairs (calibrated via Bias-SINEX OSB/DSB)
    r3_c1_rank = {c: i for i, c in enumerate(r3_c1)}
    r3_c2_rank = {c: i for i, c in enumerate(r3_c2)}
    seen_pairs = {item[3] for item in ranked_codes}
    for c1 in r3_c1:
        for c2 in r3_c2:
            pair = (c1, c2)
            if pair not in seen_pairs:
                ranked_codes.append((2, r3_c1_rank[c1], r3_c2_rank[c2], pair, False, False))
                seen_pairs.add(pair)
    # Tier 3: Remaining RINEX-2 code pairs (readable for dual-freq TEC; C2 is ambiguous for OSB)
    for idx, pair in enumerate((("P1", "C2"), ("C1", "C2"))):
        if pair[0] in col_set and pair[1] in col_set and pair not in seen_pairs:
            ranked_codes.append((3, idx, 0, pair, False, True))
            seen_pairs.add(pair)

    candidates: list[tuple[tuple[str, str], tuple[str, str], bool]] = []
    for _, _, _, code_pair, dcb_ok, is_r2 in ranked_codes:
        if is_r2:
            if "L1" in col_set and "L2" in col_set:
                candidates.append((code_pair, ("L1", "L2"), dcb_ok))
        else:
            if not r3_l1 or not r3_l2:
                continue
            l1_opts = _phase_order(code_pair[0], r3_l1, _R3_L1_PRIORITY)
            l2_opts = _phase_order(code_pair[1], r3_l2, _R3_L2_PRIORITY)
            for l1 in l1_opts:
                for l2 in l2_opts:
                    candidates.append((code_pair, (l1, l2), dcb_ok))
    return candidates


def _select_observable_pair(df):
    "Select the highest-priority complete GPS L1/L2 pair (RINEX-3 or RINEX-2)."
    obs_cols = [c for c in dict.fromkeys(df.columns) if c.startswith(("C1", "C2", "P1", "P2", "L1", "L2"))]
    if len(df) == 0:
        present = _candidate_observable_pairs(obs_cols)
    else:
        nonempty = [c for c in obs_cols if bool(_col_series(df, c).notna().any())]
        present = _candidate_observable_pairs(nonempty)
        if not present:
            present = _candidate_observable_pairs(obs_cols)

    if not present:
        raise ProcessingError(
            "no complete dual-frequency GPS observable pair found; available fields: "
            + (", ".join(obs_cols) if obs_cols else "none")
        )
    if len(df) == 0:
        return present[0]

    used_cols = {c for cp, pp, _ in present for c in (*cp, *pp)}
    notna_mask = {c: _col_series(df, c).notna().to_numpy(dtype=bool, copy=False) for c in used_cols}

    counts = []
    best_n = 0
    for code_pair, phase_pair, dcb_ok in present:
        c1, c2 = code_pair
        l1, l2 = phase_pair
        n = int((notna_mask[c1] & notna_mask[c2] & notna_mask[l1] & notna_mask[l2]).sum())
        counts.append((n, code_pair, phase_pair, dcb_ok))
        if n > best_n:
            best_n = n

    if best_n == 0:
        return present[0]
    min_keep = max(1, int(0.5 * best_n))
    for n, code_pair, phase_pair, dcb_ok in counts:
        if n >= min_keep:
            return code_pair, phase_pair, dcb_ok
    return present[0]


def _detect_rinex_version(path) -> float | None:
    import georinex as gr
    try:
        hdr = gr.rinexheader(str(path))
        ver = hdr.get("version")
        if ver is None:
            return None
        return float(str(ver).strip().split()[0])
    except Exception:
        return None


def read_rinex_obs(path):
    "Read RINEX-2 or RINEX-3 GPS observations using one coherent dual-frequency pair."
    import georinex as gr
    try:
        import rinex2_compat as _r2c
        try:
            import data_fetcher as _dfx
            _zdec = getattr(_dfx, "_decompress_unix_compress_z", None)
        except Exception:
            _zdec = None
        path = _r2c.materialize_rinex_obs(path, z_decompressor=_zdec)
    except Exception as _r2_exc:
        raise ProcessingError(f"cannot prepare RINEX {path}: {_r2_exc}") from _r2_exc
    rinex_ver = _detect_rinex_version(path)
    if rinex_ver is not None and rinex_ver < 3.0:
        meas_list = ["C1", "C2", "P1", "P2", "L1", "L2"]
    elif rinex_ver is not None:
        meas_list = ["C1", "C2", "L1", "L2"]
    else:
        meas_list = ["C1", "C2", "P1", "P2", "L1", "L2"]
    try:
        ds = gr.load(str(path), use="G", meas=meas_list)
    except Exception as exc:
        if rinex_ver is None or rinex_ver < 3.0:
            try:
                ds = gr.load(str(path), use="G")
            except Exception as exc2:
                raise ProcessingError(f"cannot parse RINEX {path}: {exc2}") from exc2
        else:
            raise ProcessingError(f"cannot parse RINEX {path}: {exc}") from exc
    if ds is None or "time" not in ds.dims or ds.sizes.get("time", 0) == 0:
        raise ProcessingError(f"RINEX {path} has no GPS observations")
    if rinex_ver is None:
        raw_ver = ds.attrs.get("version")
        if raw_ver is not None:
            try:
                rinex_ver = float(str(raw_ver).strip().split()[0])
            except Exception:
                rinex_ver = None
    df = ds.to_dataframe().reset_index()
    code_pair, phase_pair, dcb_ok = _select_observable_pair(df)
    out = pd.DataFrame({
        "time": df["time"],
        "sv": df["sv"],
        "c1": _col_series(df, code_pair[0]),
        "c2": _col_series(df, code_pair[1]),
        "l1": _col_series(df, phase_pair[0]),
        "l2": _col_series(df, phase_pair[1]),
    }).dropna()
    if out.empty:
        raise ProcessingError(
            f"RINEX {path} contains no complete observations for {code_pair}/{phase_pair}"
        )
    pos = ds.attrs.get("position")
    rx = np.asarray(pos, float) if pos is not None and np.linalg.norm(pos) > 1e6 else None
    out = out.reset_index(drop=True)
    out.attrs["observable_pair"] = f"{code_pair[0]}/{code_pair[1]} + {phase_pair[0]}/{phase_pair[1]}"
    out.attrs["code_pair"] = tuple(code_pair)
    out.attrs["bias_code_pair"] = _canonical_bias_pair(code_pair)
    out.attrs["rinex_version"] = rinex_ver
    out.attrs["dcb_compatible"] = bool(dcb_ok)
    out.attrs["dcb_mode"] = _dcb_mode(code_pair)
    return out, rx


_NAV_COLS = ["sqrtA", "Eccentricity", "M0", "DeltaN", "Omega0", "OmegaDot", "Io", "IDOT",
             "omega", "Cuc", "Cus", "Crc", "Crs", "Cic", "Cis", "Toe"]


def read_broadcast_nav(path) -> pd.DataFrame:
    import georinex as gr
    try:
        nav = gr.load(str(path), use="G")
    except Exception as exc:
        raise ProcessingError(f"cannot parse navigation file {path}: {exc}") from exc
    if nav is None or not getattr(nav, "sizes", {}).get("time", 0):
        raise ProcessingError(f"navigation file {path} contains no GPS ephemerides")
    ndf = nav.to_dataframe().reset_index()
    miss = [c for c in _NAV_COLS if c not in ndf]
    if miss:
        raise ProcessingError(f"navigation file lacks fields {miss}")
    ndf = ndf.dropna(subset=["sqrtA", "Toe"])
    if ndf.empty:
        raise ProcessingError(f"navigation file {path} has no usable GPS ephemerides")
    if "health" in ndf:
        ndf = ndf[(ndf["health"].fillna(0) == 0)]
    return ndf.sort_values(["sv", "time"]).reset_index(drop=True)


def kepler_ecef(e: dict, tk):
    """Satellite ECEF position from broadcast Keplerian elements; tk = t - Toe (s)."""
    A = e["sqrtA"] ** 2
    ecc = e["Eccentricity"]
    n = np.sqrt(MU / A**3) + e["DeltaN"]
    M = e["M0"] + n * tk
    E = M.copy()
    for _ in range(10):
        E = M + ecc * np.sin(E)
    nu = np.arctan2(np.sqrt(1 - ecc**2) * np.sin(E), np.cos(E) - ecc)
    phi = nu + e["omega"]
    s2, c2 = np.sin(2 * phi), np.cos(2 * phi)
    u = phi + e["Cus"] * s2 + e["Cuc"] * c2
    r = A * (1 - ecc * np.cos(E)) + e["Crs"] * s2 + e["Crc"] * c2
    i = e["Io"] + e["IDOT"] * tk + e["Cis"] * s2 + e["Cic"] * c2
    xp, yp = r * np.cos(u), r * np.sin(u)
    om = e["Omega0"] + (e["OmegaDot"] - OMEGA_E) * tk - OMEGA_E * e["Toe"]
    return np.column_stack([xp * np.cos(om) - yp * np.cos(i) * np.sin(om),
                            xp * np.sin(om) + yp * np.cos(i) * np.cos(om),
                            yp * np.sin(i)])


def rotate_satellite_ecef_to_reception(position_ecef, flight_time_s):
    """Rotate transmit-epoch satellite ECEF coordinates into the receive-epoch ECEF frame.

    This is the conventional GPS ICD R3(omega_e * tau) frame transformation. The
    satellite position is propagated to signal-transmission time first; the ECEF
    axes are then rotated through the signal flight time before receiver geometry
    (azimuth/elevation and IPP) is evaluated.
    """
    xyz = np.asarray(position_ecef, dtype=float)
    if xyz.shape[-1] != 3:
        raise ValueError("satellite ECEF coordinates must have a final dimension of 3")
    tau = np.asarray(flight_time_s, dtype=float)
    if np.any(~np.isfinite(tau)) or np.any(tau < 0):
        raise ValueError("signal flight time must be finite and non-negative")
    angle = OMEGA_E * tau
    c, s = np.cos(angle), np.sin(angle)
    out = np.array(xyz, copy=True)
    out[..., 0] = c * xyz[..., 0] + s * xyz[..., 1]
    out[..., 1] = -s * xyz[..., 0] + c * xyz[..., 1]
    return out


def sat_positions(nav: pd.DataFrame, df: pd.DataFrame, tx_delay_s=0.075, max_age_h=4.0):
    """Attach receive-epoch ECEF satellite x,y,z to df (time in GPST).

    When dual-frequency pseudoranges are available, use their mean divided by c
    for per-observation signal flight time; otherwise use the documented 75-ms
    approximation. Rows without a valid ephemeris get NaN.
    """
    xyz = np.full((len(df), 3), np.nan)
    tvals = df["time"].values
    for sv, idx in df.groupby("sv").indices.items():
        ne = nav[nav["sv"] == sv]
        if ne.empty:
            continue
        toc = ne["time"].values
        t = tvals[idx]
        k = np.clip(np.searchsorted(toc, t), 1, len(toc) - 1) if len(toc) > 1 else np.zeros(len(t), int)
        if len(toc) > 1:  # nearest of the two neighbours
            left_closer = np.abs(t - toc[k - 1]) <= np.abs(t - toc[k])
            k = np.where(left_closer, k - 1, k)
        age = np.abs(t - toc[k]) / np.timedelta64(1, "h")
        ok = age <= max_age_h
        eph = {c: ne[c].values[k] for c in _NAV_COLS}

        # Pseudorange is already available in the selected RINEX observation pair.
        # Use it as a row-wise propagation-time estimate; malformed values fall back
        # to tx_delay_s instead of poisoning an entire satellite arc.
        tau = np.full(len(t), float(tx_delay_s), dtype=float)
        if "c1" in df.columns and "c2" in df.columns:
            p1 = pd.to_numeric(df["c1"].iloc[idx], errors="coerce").to_numpy(float)
            p2 = pd.to_numeric(df["c2"].iloc[idx], errors="coerce").to_numpy(float)
            pr = np.nanmean(np.vstack([p1, p2]), axis=0)
            valid_pr = np.isfinite(pr) & (pr >= 1.0e7) & (pr <= 4.0e7)
            tau[valid_pr] = pr[valid_pr] / C
        sow = ((t - GPS_EPOCH) / np.timedelta64(1, "s") - tau) % 604800.0
        tk = (sow - eph["Toe"] + 302400.0) % 604800.0 - 302400.0
        pos_tx = kepler_ecef(eph, tk)
        pos = rotate_satellite_ecef_to_reception(pos_tx, tau)
        pos[~ok] = np.nan
        xyz[idx] = pos
    out = df.copy()
    out[["x", "y", "z"]] = xyz
    return out.dropna(subset=["x"])


# ----------------------------------------------------------------------------
# STEC / VTEC / ROTI
# ----------------------------------------------------------------------------
def level_phase_to_code(sp, sl, elevation_rad, arc, clip_passes=2):
    """Level phase geometry-free TEC to code TEC per arc using sin²(elevation) weights.

    A robust sigma-clipping mask is estimated, then the final offset is recomputed
    from the final retained observations (rather than from the preceding mask).
    Returns (levelled_STEC, keep_mask, arc_offsets).
    """
    sp = np.asarray(sp, dtype=float)
    sl = np.asarray(sl, dtype=float)
    el = np.asarray(elevation_rad, dtype=float)
    arc = np.asarray(arc, dtype=int)
    if not (sp.shape == sl.shape == el.shape == arc.shape):
        raise ValueError("code, phase, elevation and arc arrays must have matching shapes")
    if sp.ndim != 1 or not len(sp) or np.any(arc < 0):
        raise ValueError("leveling inputs must be non-empty one-dimensional arrays with non-negative arc IDs")
    w = np.sin(el) ** 2
    finite = np.isfinite(sp) & np.isfinite(sl) & np.isfinite(w) & (w > 0)
    if not finite.any():
        raise ProcessingError("no finite observations available for carrier-to-code leveling")
    n_arc = int(arc.max()) + 1
    keep = finite.copy()
    for _ in range(max(0, int(clip_passes))):
        den = np.bincount(arc, weights=w * keep, minlength=n_arc)
        num = np.bincount(arc, weights=w * keep * (sp - sl), minlength=n_arc)
        off = num / np.maximum(den, 1e-12)
        residual = (sp - sl) - off[arc]
        variance = np.bincount(arc, weights=w * keep * residual**2, minlength=n_arc) / np.maximum(den, 1e-12)
        sigma = np.sqrt(np.maximum(variance, 0.0))
        new_keep = finite & (np.abs(residual) < np.maximum(3.0 * sigma[arc], 1.0))
        # Never allow clipping to discard every observation in an otherwise valid arc.
        for arc_id in np.unique(arc):
            indices = np.flatnonzero(arc == arc_id)
            if not new_keep[indices].any():
                best = indices[np.nanargmin(np.abs(residual[indices]))]
                new_keep[best] = True
        if np.array_equal(new_keep, keep):
            keep = new_keep
            break
        keep = new_keep
    den = np.bincount(arc, weights=w * keep, minlength=n_arc)
    num = np.bincount(arc, weights=w * keep * (sp - sl), minlength=n_arc)
    off = num / np.maximum(den, 1e-12)
    return sl + off[arc], keep, off


def estimate_receiver_bias(stec, m, el, time, el_min_deg=20.0, bin_="5min"):
    """
    Minimum-scalloping receiver bias b (TECU, on STEC) such that VTEC_i=(S_i-b)*m_i
    has minimum inter-satellite variance in every time bin.  Closed form:
        b = sum_bins n*Cov(a,m) / sum_bins n*Var(m),  a = S*m.
    Returns NaN if geometry is degenerate.
    """
    d = pd.DataFrame({"S": stec, "m": m, "el": np.degrees(el), "t": pd.to_datetime(time)})
    d = d[d.el >= el_min_deg]
    if d.empty:
        return np.nan
    d["a"] = d.S * d.m
    d["am"], d["mm"] = d.a * d.m, d.m * d.m
    d["tb"] = d.t.dt.floor(bin_)
    g = d.groupby("tb").agg(n=("m", "size"), sa=("a", "sum"), sm=("m", "sum"), sam=("am", "sum"), smm=("mm", "sum"))
    g = g[g.n >= 3]
    if g.empty:
        return np.nan
    cov = g.sam / g.n - (g.sa / g.n) * (g.sm / g.n)
    var = g.smm / g.n - (g.sm / g.n) ** 2
    den = float((g.n * var).sum())
    return float((g.n * cov).sum() / den) if den > 1e-9 else np.nan



def estimate_relative_vtec_pin(stec, mapping_cos, *, elevation_deg=None, el_min_deg=30.0, percentile=2.0, target_vtec=1.0):
    """Return a STEC offset whose selected VTEC percentile equals ``target_vtec``.

    This is only a reproducible relative-level convention; it is not an absolute
    receiver DCB calibration.  It solves percentile((STEC - b) * cos(chi')) = target
    by bisection, accounting for the sample-dependent mapping factor exactly.
    If no samples meet the requested elevation threshold, all finite samples are
    used and the caller should record that fallback.
    """
    S = np.asarray(stec, dtype=float)
    m = np.asarray(mapping_cos, dtype=float)
    if S.shape != m.shape:
        raise ValueError("STEC and mapping arrays must have the same shape")
    valid = np.isfinite(S) & np.isfinite(m) & (m > 0)
    used_fallback = False
    if elevation_deg is not None:
        el = np.asarray(elevation_deg, dtype=float)
        if el.shape != S.shape:
            raise ValueError("elevation and STEC arrays must have the same shape")
        high = valid & np.isfinite(el) & (el >= float(el_min_deg))
        if high.any():
            valid = high
        else:
            used_fallback = True
    if not valid.any():
        raise ProcessingError("cannot establish a relative VTEC reference: no finite positive-mapping samples")
    s, mm = S[valid], m[valid]
    q = float(percentile)
    target = float(target_vtec)
    if not (0.0 <= q <= 100.0) or not np.isfinite(target):
        raise ValueError("percentile must be 0–100 and target VTEC must be finite")
    # At b_i = S_i - target/m_i, that sample maps exactly to the target.  The
    # minimum and maximum bracket the monotonic percentile function.
    candidates = s - target / mm
    lo, hi = float(np.min(candidates)), float(np.max(candidates))
    if np.isclose(lo, hi, rtol=0.0, atol=1e-12):
        return lo, used_fallback
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        pval = float(np.percentile((s - mid) * mm, q))
        if pval > target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi), used_fallback

def compute_tec(
    df: pd.DataFrame,
    rx_xyz,
    cfg: TecConfig,
    sat_dcb_ns: dict | None = None,
    dcb_compatible=True,
    sat_p1c1_ns: dict | None = None,
    dcb_mode: str | None = None,
    sat_bias_table: dict | None = None,
    code_pair: tuple[str, str] | None = None,
):
    """
    df: columns time(GPST), sv, c1,c2 (m), l1,l2 (cycles), x,y,z (sat ECEF, m).
    Returns (obs DataFrame in UTC, info dict).
    obs columns: time, sv, el, az, lat_ipp, lon_ipp, arc, stec, vtec, rot, roti
    """
    rx_xyz = np.asarray(rx_xyz, float)
    lat, lon, _ = ecef_to_geodetic(*rx_xyz)
    d = df.sort_values(["sv", "time"]).reset_index(drop=True).copy()
    el, az = sat_azel(rx_xyz, d[["x", "y", "z"]].values)
    d["el"], d["az"] = el, az
    d = d[d.el >= np.radians(cfg.el_cut_deg)].reset_index(drop=True)
    if d.empty:
        raise ProcessingError("no observations above elevation cut")
    el, az = d["el"].values, d["az"].values

    # geometry-free combinations in TECU (phase has an unknown constant per arc)
    sp = A_TECU * (d.c2.values - d.c1.values)
    sl = A_TECU * (d.l1.values * L1_WL - d.l2.values * L2_WL)

    # --- arc segmentation: satellite change, data gap, or phase jump (cycle slip)
    t_s = (d.time.values - GPS_EPOCH) / np.timedelta64(1, "s")
    sv_codes = pd.factorize(d.sv)[0]
    dt = np.r_[np.inf, np.diff(t_s)]
    dsl = np.r_[0.0, np.abs(np.diff(sl))]
    new = (np.r_[True, sv_codes[1:] != sv_codes[:-1]]) | (dt > cfg.gap_s) | (dsl > cfg.slip_tecu)
    arc = np.cumsum(new) - 1

    # --- carrier-to-code leveling with sin²(elevation) weights and robust clipping
    stec, keep, off = level_phase_to_code(sp, sl, el, arc, clip_passes=2)

    # --- drop short arcs
    dur = pd.Series(t_s).groupby(arc).agg(lambda s: s.max() - s.min()).reindex(range(arc.max() + 1)).values
    ok = (dur[arc] >= cfg.min_arc_s) & keep
    d = d[ok].reset_index(drop=True)
    stec, arc, t_s, el, az = stec[ok], arc[ok], t_s[ok], el[ok], az[ok]
    if d.empty:
        raise ProcessingError("no arcs survived quality screening")

    # --- satellite DCB then receiver bias
    # CODE monthly P1-P2 DCB values are added to the P2-P1 geometry-free
    # combination (equivalently, -0.647*T_GD for GPS L1/L2).  Do not apply a
    # partial satellite set: mixed corrected/uncorrected PRNs corrupt the VTEC
    # level and must remain explicitly relative.
    mode = dcb_mode or ("P1P2" if dcb_compatible else "BSX_ONLY")
    if code_pair is None:
        code_pair = ("C1W", "C2W") if mode == "P1P2" else (("C1C", "C2W") if mode == "C1P2" else ("", ""))
    c1_code, c2_code = _canonical_bias_pair(code_pair)

    unique_sv = sorted(pd.Series(d.sv.astype(str)).unique())
    sv_str = d.sv.astype(str)
    sat_dcb_applied = False
    p1c1_dcb_applied = False
    p1c1_missing_sv = []
    p1c1_coverage = None
    dcb_effective_compat = bool(mode == "P1P2")
    dcb_source = ""
    dcb_reason = ""
    method = "min-scalloping + complete CODE satellite DCB set"

    bsx_resolved, bsx_missing, bsx_tags = {}, unique_sv, set()
    if sat_bias_table and c1_code and c2_code:
        import bias_sinex as bsx
        bsx_resolved, bsx_missing, bsx_tags = bsx.resolve_all_sv(sat_bias_table, unique_sv, c1_code, c2_code)

    monthly_missing_sv = [
        sv for sv in unique_sv
        if not sat_dcb_ns or sv not in sat_dcb_ns or not np.isfinite(float(sat_dcb_ns[sv]))
    ]
    sat_dcb_coverage = (len(unique_sv) - len(monthly_missing_sv)) / len(unique_sv) if unique_sv else 0.0
    dcb_missing_sv = monthly_missing_sv

    if bsx_resolved and not bsx_missing:
        dcb_arr = sv_str.map(bsx_resolved).to_numpy(dtype=float)
        stec = stec + DCB_SIGN * dcb_arr * TECU_PER_NS
        sat_dcb_applied = True
        dcb_effective_compat = True
        dcb_missing_sv = []
        sat_dcb_coverage = 1.0
        tag_str = "+".join(sorted(bsx_tags))
        dcb_source = str(sat_bias_table.get("source_name") or "Bias-SINEX")
        method = f"min-scalloping + Bias-SINEX {tag_str} ({dcb_source})"
    elif mode == "P1P2" and sat_dcb_ns and not monthly_missing_sv:
        dcb_arr = sv_str.map(sat_dcb_ns).to_numpy(dtype=float)
        stec = stec + DCB_SIGN * dcb_arr * TECU_PER_NS
        sat_dcb_applied = True
        dcb_effective_compat = True
        dcb_source = "CODE P1-P2 monthly"
        method = "min-scalloping + complete CODE satellite DCB set"
    elif mode == "C1P2":
        p1c1_missing_sv = [
            sv for sv in unique_sv
            if not sat_p1c1_ns or sv not in sat_p1c1_ns or not np.isfinite(float(sat_p1c1_ns[sv]))
        ]
        p1c1_coverage = (len(unique_sv) - len(p1c1_missing_sv)) / len(unique_sv) if unique_sv else 0.0
        if sat_dcb_ns and sat_p1c1_ns and not monthly_missing_sv and not p1c1_missing_sv:
            dcb_p1p2 = sv_str.map(sat_dcb_ns).to_numpy(dtype=float)
            dcb_p1c1 = sv_str.map(sat_p1c1_ns).to_numpy(dtype=float)
            stec = stec + DCB_SIGN * (dcb_p1p2 - dcb_p1c1) * TECU_PER_NS
            sat_dcb_applied = True
            p1c1_dcb_applied = True
            dcb_effective_compat = True
            dcb_source = "CODE P1-P2 + P1-C1 monthly"
            method = "min-scalloping + complete CODE P1-P2 & P1-C1 satellite DCB set"
        elif sat_bias_table:
            dcb_reason = f"Bias-SINEX missing {c1_code}/{c2_code} for {', '.join(bsx_missing)}; monthly P1-P2/P1-C1 incomplete"
        elif not sat_dcb_ns:
            dcb_reason = "no Bias-SINEX file and CODE P1-P2 monthly DCB unavailable"
        elif monthly_missing_sv:
            dcb_reason = f"CODE P1-P2 missing PRN(s): {', '.join(monthly_missing_sv)}"
        elif not sat_p1c1_ns:
            dcb_reason = "no Bias-SINEX file and CODE P1-C1 monthly DCB unavailable"
        else:
            dcb_reason = f"CODE P1-C1 missing PRN(s): {', '.join(p1c1_missing_sv)}"
    elif mode == "P1P2":
        if sat_bias_table:
            dcb_reason = f"Bias-SINEX missing {c1_code}/{c2_code} for {', '.join(bsx_missing)}; monthly P1-P2 incomplete"
        elif not sat_dcb_ns:
            dcb_reason = "CODE P1-P2 monthly DCB file unavailable"
        else:
            dcb_reason = f"CODE P1-P2 missing PRN(s): {', '.join(monthly_missing_sv)}"
    else:
        if tuple(code_pair) in {("C1", "C2"), ("P1", "C2")} or c2_code == "C2":
            dcb_reason = (
                f"RINEX-2 {code_pair[0]}/{code_pair[1]} has ambiguous C2 code "
                "(could be C2L/C2S/C2X); relative VTEC only"
            )
        elif sat_bias_table:
            dcb_reason = f"Bias-SINEX missing {c1_code}/{c2_code} for {', '.join(bsx_missing)}"
        else:
            dcb_reason = f"{c1_code}/{c2_code} requires a Bias-SINEX OSB/DSB file in <DEVS_CACHE>/bias"

    m = inv_mapping(el, cfg.shell_km)
    utc_offsets = gps_utc_offset_seconds(d.time.values)
    tu = d.time.values - utc_offsets.astype("timedelta64[s]")
    b = estimate_receiver_bias(stec, m, el, tu, cfg.bias_el_deg) if sat_dcb_applied else np.nan
    relative_pin_fallback_el = False
    absolute_vtec_valid = bool(sat_dcb_applied and np.isfinite(b))
    if not absolute_vtec_valid:
        if sat_dcb_applied and not np.isfinite(b):
            dcb_reason = "minimum-scalloping receiver-bias geometry was degenerate (NaN)"
        b, relative_pin_fallback_el = estimate_relative_vtec_pin(
            stec, m, elevation_deg=np.degrees(el), el_min_deg=max(30.0, cfg.el_cut_deg),
            percentile=2.0, target_vtec=1.0)
        method = "exact 2nd-percentile 1 TECU pin (relative VTEC only)"
    stec = stec - b
    vtec = stec * m

    # --- ROT (TECU/min) per arc and ROTI (std of ROT in a sliding window)
    rot = np.full(len(d), np.nan)
    dtm = np.r_[np.nan, np.diff(t_s)] / 60.0
    drop = np.r_[np.nan, np.diff(stec)] / dtm
    same = np.r_[False, (arc[1:] == arc[:-1]) & (dtm[1:] > 0) & (dtm[1:] <= cfg.gap_s / 60.0)]
    rot[same] = drop[same]
    # Centred, cadence-aware population ROTI (Pi et al. 1997). A fixed min_periods=5
    # makes 1-Hz and 30-s inputs use radically different effective windows; derive the
    # minimum sample count from each arc's measured cadence instead.
    roti = np.full(len(d), np.nan, dtype=float)
    win = pd.Timedelta(cfg.roti_window)
    win_s = win.total_seconds()
    for arc_id in np.unique(arc):
        ix = np.flatnonzero(arc == arc_id)
        if len(ix) < 3:
            continue
        ti = pd.DatetimeIndex(tu[ix])
        cadence = np.diff(ti.values) / np.timedelta64(1, "s")
        cadence = cadence[np.isfinite(cadence) & (cadence > 0) & (cadence <= cfg.gap_s)]
        if not cadence.size:
            continue
        min_periods = max(3, int(np.ceil(0.6 * win_s / float(np.median(cadence)))))
        series = pd.Series(rot[ix], index=ti)
        try:
            roti[ix] = series.rolling(win, center=True, min_periods=min_periods).std(ddof=0).to_numpy(float)
        except (ValueError, TypeError):
            # Duplicate timestamps can make time-based rolling undefined. This fallback
            # retains a centred window with the same cadence-derived sample requirement.
            nwin = max(3, int(np.ceil(win_s / float(np.median(cadence)))))
            roti[ix] = series.rolling(nwin, center=True, min_periods=min_periods).std(ddof=0).to_numpy(float)

    lat_i, lon_i = ipp_location(lat, lon, el, az, cfg.shell_km)
    arc_uid = np.empty(len(d), dtype=object)
    for arc_id in np.unique(arc):
        ix = np.flatnonzero(arc == arc_id)
        first_time = pd.Timestamp(tu[ix[0]])
        site_token = f"{lat:+.5f},{lon:+.5f}"
        arc_uid[ix] = f"{site_token}:{d.sv.iloc[ix[0]]}:{first_time:%Y%m%dT%H%M%S%f}:{int(arc_id)}"
    obs = pd.DataFrame({"time": tu, "sv": d.sv.values, "el": np.degrees(el), "az": np.degrees(az),
                        "lat_ipp": lat_i, "lon_ipp": lon_i, "arc": arc, "arc_uid": arc_uid, "stec": stec,
                        "vtec": vtec, "rot": rot, "roti": roti})
    info = {"lat": float(lat), "lon": float(lon), "rx_bias_tecu": float(b), "bias_method": method,
            "n_arcs": int(len(np.unique(arc))), "dcb_applied": bool(absolute_vtec_valid),
            "sat_dcb_applied": bool(sat_dcb_applied), "sat_dcb_coverage": float(sat_dcb_coverage),
            "sat_dcb_missing_sv": dcb_missing_sv, "dcb_signal_pair_compatible": bool(dcb_effective_compat),
            "dcb_mode": mode, "dcb_source": dcb_source, "dcb_reason": dcb_reason,
            "bias_code_pair": f"{c1_code}/{c2_code}" if (c1_code and c2_code) else "",
            "p1c1_dcb_applied": bool(p1c1_dcb_applied),
            "p1c1_dcb_coverage": p1c1_coverage, "p1c1_dcb_missing_sv": p1c1_missing_sv,
            "absolute_vtec_valid": bool(absolute_vtec_valid),
            "relative_pin_percentile": 2.0 if not absolute_vtec_valid else None,
            "relative_pin_target_tecu": 1.0 if not absolute_vtec_valid else None,
            "relative_pin_used_fallback_elevation_mask": bool(relative_pin_fallback_el)}
    return obs, info


def process_station_day(
    rinex_path,
    nav_path,
    cfg: TecConfig,
    sat_dcb_ns=None,
    rx_fallback=None,
    sat_p1c1_ns=None,
    sat_bias_table=None,
):
    """Full chain for one station-day file pair."""
    raw, rx = read_rinex_obs(rinex_path)
    dcb_compatible = bool(raw.attrs.get("dcb_compatible", False))
    dcb_mode = raw.attrs.get("dcb_mode", "P1P2" if dcb_compatible else "BSX_ONLY")
    code_pair = raw.attrs.get("code_pair")
    obs_pair = raw.attrs.get("observable_pair", "unknown")
    rinex_version = raw.attrs.get("rinex_version")
    if rx is None:
        if rx_fallback is None:
            raise ProcessingError("RINEX header has no approximate position and none was supplied")
        rx = geodetic_to_ecef(*rx_fallback)
    nav = read_broadcast_nav(nav_path)
    raw = sat_positions(nav, raw)
    if raw.empty:
        raise ProcessingError("no satellite positions could be computed (ephemeris mismatch?)")
    obs, info = compute_tec(
        raw, rx, cfg, sat_dcb_ns,
        dcb_compatible=dcb_compatible,
        sat_p1c1_ns=sat_p1c1_ns,
        dcb_mode=dcb_mode,
        sat_bias_table=sat_bias_table,
        code_pair=code_pair,
    )
    info["observable_pair"] = obs_pair
    info["rinex_version"] = rinex_version
    info["dcb_compatible"] = bool(info.get("dcb_signal_pair_compatible", dcb_compatible))
    return obs, info


# ----------------------------------------------------------------------------
# Aggregation, baseline
# ----------------------------------------------------------------------------
def aggregate_station(obs: pd.DataFrame, el_min=30.0, bin_min=5, roti_el_min=30.0) -> pd.DataFrame:
    """Station time series on a regular grid: median VTEC/STEC, mean/max ROTI, #sats."""
    m = obs[obs.el >= el_min].copy()
    if m.empty:
        return pd.DataFrame(columns=["vtec", "stec", "roti", "roti_max", "n_sat"])
    m["tb"] = pd.to_datetime(m.time).dt.floor(f"{bin_min}min")
    g = m.groupby("tb")
    ts = pd.DataFrame({"vtec": g.vtec.median(), "stec": g.stec.median(), "n_sat": g.sv.nunique()})
    r = obs[(obs.el >= roti_el_min) & obs.roti.notna()].copy()
    r["tb"] = pd.to_datetime(r.time).dt.floor(f"{bin_min}min")
    gr_ = r.groupby("tb").roti
    ts["roti"], ts["roti_max"] = gr_.mean(), gr_.max()
    ts.index.name = "time"
    return ts


def quiet_baseline(ts_quiet: pd.DataFrame, bin_min=5) -> pd.DataFrame:
    """Mean/std of VTEC by UT time-of-day across the quiet days."""
    if ts_quiet is None or ts_quiet.empty:
        return pd.DataFrame(columns=["mean", "std", "n"])
    tod = ts_quiet.index.hour * 60 + ts_quiet.index.minute
    g = ts_quiet.groupby(tod).vtec
    out = pd.DataFrame({"mean": g.mean(), "std": g.std(ddof=1).fillna(0.0), "n": g.count()})
    out.index.name = "tod_min"
    return out


def apply_baseline(ts: pd.DataFrame, base: pd.DataFrame, min_quiet_vtec: float = 5.0) -> pd.DataFrame:
    """Add quiet baseline and storm anomalies.

    Percentage anomalies are undefined when the quiet reference is too small.
    Such samples are masked (not clipped); absolute dVTEC remains available.
    ``min_quiet_vtec`` is in TECU and should be reported in figure methods/captions.
    """
    out = ts.copy()
    if base is None or base.empty:
        for c in ("vtec_q", "sigma_q", "dvtec", "dvtec_pct"):
            out[c] = np.nan
        return out
    tod = out.index.hour * 60 + out.index.minute
    out["vtec_q"] = base["mean"].reindex(tod).values
    out["sigma_q"] = base["std"].reindex(tod).values
    out["dvtec"] = out.vtec - out.vtec_q
    if not np.isfinite(min_quiet_vtec) or min_quiet_vtec <= 0:
        raise ValueError("min_quiet_vtec must be a finite positive value in TECU")
    valid_reference = out.vtec_q >= float(min_quiet_vtec)
    out["dvtec_pct"] = 100.0 * out.dvtec / out.vtec_q.where(valid_reference)
    out.attrs["dvtec_pct_min_quiet_tecu"] = float(min_quiet_vtec)
    out.attrs["dvtec_pct_masked_count"] = int((~valid_reference & out.vtec_q.notna()).sum())
    return out


def local_time_shift(lon_deg):
    return pd.Timedelta(hours=float(lon_deg) / 15.0)


# ----------------------------------------------------------------------------
# Keogram (latitude-time) gridding on IPPs
# ----------------------------------------------------------------------------
def _grid(df, lat_edges, t_edges_num, col):
    """Median of IPP samples per latitude-time cell; unobserved cells stay NaN."""
    tb = np.digitize(df["tnum"].values, t_edges_num) - 1
    lb = np.digitize(df.lat_ipp.values, lat_edges) - 1
    nt, nl = len(t_edges_num) - 1, len(lat_edges) - 1
    ok = (tb >= 0) & (tb < nt) & (lb >= 0) & (lb < nl) & np.isfinite(df[col].values)
    Z = np.full((nl, nt), np.nan, dtype=float)
    if ok.any():
        grouped = pd.DataFrame({"lat_bin": lb[ok], "time_bin": tb[ok], "value": df[col].values[ok]}).groupby(
            ["lat_bin", "time_bin"], sort=False).value.median()
        for (lat_bin, time_bin), value in grouped.items():
            Z[int(lat_bin), int(time_bin)] = float(value)
    return Z


def keogram(obs_all: pd.DataFrame, start, end, lat_step=2.0, t_step_min=10, el_min=30.0,
            lon_range=None, quiet_obs: pd.DataFrame | None = None, delta=False, max_gap_deg=12.0,
            interpolate=False):
    """
    Latitude-time map of IPP VTEC (or dVTEC vs the quiet-day mean on the same grid).
    Returns (t_centres[datetime64], lat_centres, Z[lat,time]). Missing bins remain NaN
    unless the caller explicitly opts into interpolation; gaps wider than max_gap_deg
    remain blank even when interpolation is enabled.
    """
    def prep(o):
        o = o[(o.el >= el_min)]
        if lon_range:
            lo, hi = lon_range
            o = o[(o.lon_ipp >= lo) & (o.lon_ipp <= hi)]
        return o.copy()

    lat_edges = np.arange(-90, 90 + lat_step, lat_step)
    t0, t1 = pd.Timestamp(start), pd.Timestamp(end)
    t_edges = pd.date_range(t0, t1, freq=f"{t_step_min}min")
    num = lambda s: (pd.to_datetime(s) - t0) / pd.Timedelta(minutes=1)
    o = prep(obs_all)
    o["tnum"] = num(o.time).values
    Z = _grid(o, lat_edges, num(t_edges).values, "vtec")
    if delta:
        if quiet_obs is None or quiet_obs.empty:
            raise ValueError("delta keogram needs quiet-day observations")
        q = prep(quiet_obs)
        q["tnum"] = (q.time.dt.hour * 60 + q.time.dt.minute).values.astype(float)
        tod_edges = np.arange(0, 1440 + t_step_min, t_step_min, dtype=float)
        Q = _grid(q, lat_edges, tod_edges, "vtec")
        tod_of_bin = ((num(t_edges[:-1]).values) % 1440 // t_step_min).astype(int)
        Z = Z - Q[:, tod_of_bin]
    # Optional fill of narrow latitude gaps. Default is strict NaN preservation.
    lat_c = 0.5 * (lat_edges[:-1] + lat_edges[1:])
    if interpolate:
        for j in range(Z.shape[1]):
            col = Z[:, j]; v = np.isfinite(col)
            if v.sum() < 2:
                continue
            filled = np.interp(lat_c, lat_c[v], col[v], left=np.nan, right=np.nan)
            vl = lat_c[v]
            idx = np.searchsorted(vl, lat_c)
            lo = vl[np.clip(idx - 1, 0, len(vl) - 1)]; hi = vl[np.clip(idx, 0, len(vl) - 1)]
            filled[(hi - lo) > max_gap_deg] = np.nan
            Z[:, j] = filled
    return (t_edges[:-1] + (t_edges[1] - t_edges[0]) / 2).values, lat_c, Z


# ----------------------------------------------------------------------------
# Magnetic geometry: dip latitude, dip equator, EIA crests
# ----------------------------------------------------------------------------
def dip_latitude(lat, lon, date, alt_km=350.0):
    """Modified dip latitude-like quantity atan(tan(I)/2) in degrees (IGRF; dipole fallback)."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    try:
        import ppigrf
        be, bn, bu = ppigrf.igrf(lon.ravel(), lat.ravel(), alt_km, pd.Timestamp(date).to_pydatetime())
        be, bn, bu = (np.asarray(x).reshape(-1) for x in (be, bn, bu))
        inc = np.arctan2(-bu, np.hypot(be, bn))
        return np.degrees(np.arctan(np.tan(inc) / 2.0)).reshape(lat.shape)
    except Exception as exc:  # ppigrf missing or date outside model range
        log.warning("IGRF unavailable (%s); using centred-dipole magnetic latitude", exc)
        plat, plon = np.radians(80.7), np.radians(-72.7)
        la, lo = np.radians(lat), np.radians(lon)
        return np.degrees(np.arcsin(np.sin(la) * np.sin(plat) + np.cos(la) * np.cos(plat) * np.cos(lo - plon)))


def dip_features(date, crest_deg=15.0, lon_step=3.0, alt_km=350.0):
    """Lines (lon, lat) of the dip equator and the +/-crest_deg dip-latitude contours (nominal EIA crests)."""
    lons = np.arange(-180, 180 + lon_step, lon_step)
    lats = np.arange(-85, 85.5, 1.0)
    LON, LAT = np.meshgrid(lons, lats)
    dl = dip_latitude(LAT, LON, date, alt_km)
    out = {}
    for name, tgt in (("equator", 0.0), ("north_crest", crest_deg), ("south_crest", -crest_deg)):
        ll = np.full(lons.shape, np.nan)
        for j in range(len(lons)):
            col = dl[:, j]
            s = np.where(np.diff(np.sign(col - tgt)) != 0)[0]
            if len(s):
                i = s[np.argmin(np.abs(lats[s]))]
                ll[j] = lats[i] + (tgt - col[i]) * (lats[i + 1] - lats[i]) / (col[i + 1] - col[i])
        out[name] = (lons, ll)
    return out
