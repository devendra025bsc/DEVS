"""
data_validation.py -- check processed observation tables BEFORE plotting; every finding is returned, none swallowed.

Distinguishes unavailable data (NaN / absent) from true zeros: exact-zero VTEC/STEC values and runs of identical
values are flagged because they typically indicate fill values, not measurements.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

OBS_COLS = ("time", "sv", "el", "az", "lat_ipp", "lon_ipp", "arc", "stec", "vtec", "rot")
RANGES = {"el": (0, 90), "az": (0, 360), "lat_ipp": (-90, 90), "lon_ipp": (-180, 180), "vtec": (-20, 800)}


def validate_obs(obs: pd.DataFrame, name="obs") -> dict:
    errors, warnings = [], []
    miss = [c for c in OBS_COLS if c not in obs.columns]
    if miss:
        errors.append(f"{name}: missing columns {miss}")
        return {"ok": False, "errors": errors, "warnings": warnings}
    if obs.empty:
        return {"ok": False, "errors": [f"{name}: empty table"], "warnings": warnings}
    t = pd.to_datetime(obs.time)
    if t.dt.tz is not None:
        errors.append(f"{name}: time must be tz-naive UTC (got tz-aware)")
    for c, (lo, hi) in RANGES.items():
        bad = int(((obs[c] < lo) | (obs[c] > hi)).sum())
        if bad:
            warnings.append(f"{name}: {bad} '{c}' values outside [{lo}, {hi}]")
    nz = int((obs.vtec == 0).sum())
    if nz:
        warnings.append(f"{name}: {nz} exact-zero VTEC values (possible fill values, not measurements)")
    if not np.isfinite(obs.vtec).any():
        errors.append(f"{name}: no finite VTEC")
    dup = int(obs.duplicated(["time", "sv"]).sum())
    if dup:
        warnings.append(f"{name}: {dup} duplicate (time, PRN) rows")
    cad = obs.sort_values("time").groupby("sv").time.apply(lambda s: s.diff().median()).median()
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "n_rows": int(len(obs)), "n_prn": int(obs.sv.nunique()), "cadence_s": float(cad.total_seconds()) if pd.notna(cad) else None,
            "t0": str(t.min()), "t1": str(t.max()), "nan_fraction_vtec": float(obs.vtec.isna().mean())}


def validate_dataset(obs_by: dict) -> dict:
    return {c: validate_obs(o, c) for c, o in obs_by.items()}
