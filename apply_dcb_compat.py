from pathlib import Path
import ast, shutil

root = Path.cwd()
for req in ("data_fetcher.py", "tec_processor.py", "app.py"):
    assert (root / req).is_file(), f"{req} not found in {root}"

backup = root / "_backup_before_compat"
make_backup = not backup.exists()

def patch(rel, pairs):
    p = root / rel
    raw = p.read_bytes().decode("utf-8")
    eol = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    changed = False
    for label, old, new in pairs:
        if new in text:
            continue
        cnt = text.count(old)
        if cnt != 1:
            raise RuntimeError(f"{rel} [{label}]: expected 1 match, got {cnt}")
        text = text.replace(old, new, 1)
        changed = True
    if changed:
        if make_backup:
            dst = backup / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
        p.write_bytes(text.replace("\n", eol).encode("utf-8"))
        print(f"[OK] Patched {rel}")
    else:
        print(f"[SKIP] Already patched {rel}")

patch("data_fetcher.py", [
    (
        "CODE_P1C1_DCB constant",
        'CODE_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1P2{yy}{mm}.DCB.Z"\nGIRO_DIDB = "https://lgdc.uml.edu/common/DIDBGetValues"',
        'CODE_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1P2{yy}{mm}.DCB.Z"\nCODE_P1C1_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1C1{yy}{mm}.DCB.Z"\nGIRO_DIDB = "https://lgdc.uml.edu/common/DIDBGetValues"',
    ),
    (
        "fetch_sat_dcb + fetch_p1c1_dcb",
        r'''def fetch_sat_dcb(year, month) -> dict:
    """Return CODE monthly P1-P2 satellite DCB values in ns.

    CODE moved away from the old ftp.aiub.unibe.ch service. The supported
    file-by-file HTTPS endpoint now serves the monthly product as .DCB.Z.
    No zero-bias fallback is used: an unavailable product returns {} and is
    logged so downstream TEC processing can mark the result as uncorrected.
    """
    url = CODE_DCB.format(year=int(year), yy=f"{int(year) % 100:02d}", mm=f"{int(month):02d}")
    compressed_path = CACHE_DIR / "dcb" / Path(url).name
    text_path = CACHE_DIR / "dcb" / Path(url).name[:-2]  # remove trailing ".Z"

    try:
        _download(url, compressed_path)
        _decompress_unix_compress_z(compressed_path, text_path)

        out = {}
        text = text_path.read_text(encoding="latin-1", errors="replace")
        for line in text.splitlines():
            # CODE Bernese DCB records: satellite PRN followed by bias and formal
            # uncertainty. Keep only satellite rows, not receiver/station rows.
            m = re.match(r"^\s*([GREJC]\d{2})\s+(-?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)", line)
            if m:
                out[m.group(1)] = float(m.group(2))

        if not out:
            raise FetchError(
                f"no satellite DCB rows parsed from CODE product {text_path.name}; "
                "the downloaded file may be an unexpected format"
            )
        log.info("loaded %d satellite DCB values from CODE %d-%02d", len(out), int(year), int(month))
        return out

    except FetchError as exc:
        log.warning("satellite DCB unavailable for %d-%02d: %s", int(year), int(month), exc)
        return {}''',
        r'''def _fetch_code_dcb_product(url_template: str, year, month, label: str) -> dict:
    """Download, decompress, and parse a CODE monthly Bernese .DCB.Z product."""
    url = url_template.format(year=int(year), yy=f"{int(year) % 100:02d}", mm=f"{int(month):02d}")
    compressed_path = CACHE_DIR / "dcb" / Path(url).name
    text_path = CACHE_DIR / "dcb" / Path(url).name[:-2]  # remove trailing ".Z"

    try:
        try:
            _download(url, compressed_path)
            _decompress_unix_compress_z(compressed_path, text_path)
        except FetchError as dl_exc:
            if text_path.exists() and text_path.stat().st_size > 0:
                log.warning("%s download failed (%s); using local cached %s", label, dl_exc, text_path.name)
            else:
                raise

        out = {}
        text = text_path.read_text(encoding="latin-1", errors="replace")
        for line in text.splitlines():
            # CODE Bernese DCB records: satellite PRN followed by bias and formal
            # uncertainty. Keep only satellite rows, not receiver/station rows.
            m = re.match(r"^\s*([GREJC]\d{2})\s+(-?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)", line)
            if m:
                out[m.group(1)] = float(m.group(2))

        if not out:
            raise FetchError(
                f"no satellite DCB rows parsed from {label} product {text_path.name}; "
                "the downloaded file may be an unexpected format"
            )
        log.info("loaded %d satellite DCB values from %s %d-%02d", len(out), label, int(year), int(month))
        return out

    except FetchError as exc:
        log.warning("%s DCB unavailable for %d-%02d: %s", label, int(year), int(month), exc)
        return {}


def fetch_sat_dcb(year, month) -> dict:
    """Return CODE monthly P1-P2 satellite DCB values in ns."""
    return _fetch_code_dcb_product(CODE_DCB, year, month, "CODE P1-P2")


def fetch_p1c1_dcb(year, month) -> dict:
    """Return CODE monthly P1-C1 satellite DCB values in ns (needed for C1C/C2W)."""
    return _fetch_code_dcb_product(CODE_P1C1_DCB, year, month, "CODE P1-C1")''',
    ),
])

patch("tec_processor.py", [
    (
        "observable pair selection + read_rinex_obs",
        r'''def _select_observable_pair(df):
    """Select a coherent L1/L2 and P1/P2-style signal pair, not mixed bands."""
    candidates = [
        (("C1W", "C2W"), ("L1W", "L2W"), True),
        (("C1P", "C2P"), ("L1P", "L2P"), True),
        # Modern mixed tracking pair is retained for relative TEC only; CODE P1-P2 DCB
        # must not be applied to a different observable definition.
        (("C1C", "C2W"), ("L1C", "L2W"), False),
        (("C1C", "C2L"), ("L1C", "L2L"), False),
        (("C1X", "C2X"), ("L1X", "L2X"), False),
    ]
    for code_pair, phase_pair, dcb_ok in candidates:
        if all(c in df.columns for c in (*code_pair, *phase_pair)):
            return code_pair, phase_pair, dcb_ok
    available = [c for c in df.columns if c.startswith(("C1", "C2", "L1", "L2"))]
    raise ProcessingError(
        "no complete dual-frequency GPS observable pair found; available fields: "
        + (", ".join(available) if available else "none")
    )


def read_rinex_obs(path):
    """Read RINEX-3 GPS observations using one coherent dual-frequency signal pair."""
    import georinex as gr
    try:
        ds = gr.load(str(path), use="G", meas=["C1", "C2", "L1", "L2"])
    except Exception as exc:
        raise ProcessingError(f"cannot parse RINEX {path}: {exc}") from exc
    if ds is None or "time" not in ds.dims or ds.sizes.get("time", 0) == 0:
        raise ProcessingError(f"RINEX {path} has no GPS observations")
    df = ds.to_dataframe().reset_index()
    code_pair, phase_pair, dcb_ok = _select_observable_pair(df)
    out = pd.DataFrame({"time": df["time"], "sv": df["sv"],
                        "c1": df[code_pair[0]], "c2": df[code_pair[1]],
                        "l1": df[phase_pair[0]], "l2": df[phase_pair[1]]}).dropna()
    if out.empty:
        raise ProcessingError(
            f"RINEX {path} contains no complete observations for {code_pair}/{phase_pair}"
        )
    pos = ds.attrs.get("position")
    rx = np.asarray(pos, float) if pos is not None and np.linalg.norm(pos) > 1e6 else None
    out = out.reset_index(drop=True)
    out.attrs["observable_pair"] = f"{code_pair[0]}/{code_pair[1]} + {phase_pair[0]}/{phase_pair[1]}"
    out.attrs["dcb_compatible"] = bool(dcb_ok)
    return out, rx''',
        r'''_OBSERVABLE_CANDIDATES = (
    # Exact P1/P2 code pairs (compatible with CODE P1-P2 DCB alone).
    # Carrier-to-code leveling absorbs constant per-arc phase offsets, so L1C/L2W
    # or L1C/L2L paired with C1W/C2W code remains P1-P2 compatible.
    (("C1W", "C2W"), ("L1W", "L2W"), True),
    (("C1W", "C2W"), ("L1C", "L2W"), True),
    (("C1W", "C2W"), ("L1C", "L2L"), True),
    (("C1W", "C2W"), ("L1C", "L2X"), True),
    (("C1P", "C2P"), ("L1P", "L2P"), True),
    (("C1P", "C2P"), ("L1C", "L2P"), True),
    # Mixed C1C + P2 code pairs require BOTH CODE P1-P2 and P1-C1 satellite DCBs.
    # dcb_compatible stays False here to indicate P1-P2 alone is NOT sufficient.
    (("C1C", "C2W"), ("L1C", "L2W"), False),
    (("C1C", "C2P"), ("L1C", "L2P"), False),
    (("C1C", "C2W"), ("L1C", "L2L"), False),
    # C2L/C2X pairs also require P2-C2/C2W-C2L bias; keep relative-only.
    (("C1C", "C2L"), ("L1C", "L2L"), False),
    (("C1X", "C2X"), ("L1X", "L2X"), False),
)


def _dcb_mode(code_pair) -> str:
    pair = tuple(code_pair)
    if pair in {("C1W", "C2W"), ("C1P", "C2P")}:
        return "P1P2"
    if pair in {("C1C", "C2W"), ("C1C", "C2P")}:
        return "C1P2"
    return "NONE"


def _select_observable_pair(df):
    """Select a coherent L1/L2 dual-frequency signal pair, preferring P1/P2 codes."""
    present = [
        (code_pair, phase_pair, dcb_ok)
        for code_pair, phase_pair, dcb_ok in _OBSERVABLE_CANDIDATES
        if all(c in df.columns for c in (*code_pair, *phase_pair))
    ]
    if not present:
        available = [c for c in df.columns if c.startswith(("C1", "C2", "L1", "L2"))]
        raise ProcessingError(
            "no complete dual-frequency GPS observable pair found; available fields: "
            + (", ".join(available) if available else "none")
        )
    if len(df) == 0:
        return present[0]
    counts = [
        (int(df[list((*code_pair, *phase_pair))].notna().all(axis=1).sum()), code_pair, phase_pair, dcb_ok)
        for code_pair, phase_pair, dcb_ok in present
    ]
    best_n = max(n for n, _, _, _ in counts)
    if best_n == 0:
        return present[0]
    min_keep = max(1, int(0.5 * best_n))
    for n, code_pair, phase_pair, dcb_ok in counts:
        if n >= min_keep:
            return code_pair, phase_pair, dcb_ok
    return present[0]


def read_rinex_obs(path):
    """Read RINEX-3 GPS observations using one coherent dual-frequency signal pair."""
    import georinex as gr
    try:
        ds = gr.load(str(path), use="G", meas=["C1", "C2", "L1", "L2"])
    except Exception as exc:
        raise ProcessingError(f"cannot parse RINEX {path}: {exc}") from exc
    if ds is None or "time" not in ds.dims or ds.sizes.get("time", 0) == 0:
        raise ProcessingError(f"RINEX {path} has no GPS observations")
    df = ds.to_dataframe().reset_index()
    code_pair, phase_pair, dcb_ok = _select_observable_pair(df)
    out = pd.DataFrame({"time": df["time"], "sv": df["sv"],
                        "c1": df[code_pair[0]], "c2": df[code_pair[1]],
                        "l1": df[phase_pair[0]], "l2": df[phase_pair[1]]}).dropna()
    if out.empty:
        raise ProcessingError(
            f"RINEX {path} contains no complete observations for {code_pair}/{phase_pair}"
        )
    pos = ds.attrs.get("position")
    rx = np.asarray(pos, float) if pos is not None and np.linalg.norm(pos) > 1e6 else None
    out = out.reset_index(drop=True)
    out.attrs["observable_pair"] = f"{code_pair[0]}/{code_pair[1]} + {phase_pair[0]}/{phase_pair[1]}"
    out.attrs["dcb_compatible"] = bool(dcb_ok)
    out.attrs["dcb_mode"] = _dcb_mode(code_pair)
    return out, rx''',
    ),
    (
        "compute_tec signature",
        'def compute_tec(df: pd.DataFrame, rx_xyz, cfg: TecConfig, sat_dcb_ns: dict | None = None, dcb_compatible=True):',
        'def compute_tec(df: pd.DataFrame, rx_xyz, cfg: TecConfig, sat_dcb_ns: dict | None = None,\n                dcb_compatible=True, sat_p1c1_ns: dict | None = None, dcb_mode: str | None = None):',
    ),
    (
        "compute_tec DCB application",
        r'''    unique_sv = sorted(pd.Series(d.sv.astype(str)).unique())
    dcb_missing_sv = [sv for sv in unique_sv
                      if not sat_dcb_ns or sv not in sat_dcb_ns or not np.isfinite(float(sat_dcb_ns[sv]))]
    sat_dcb_coverage = (len(unique_sv) - len(dcb_missing_sv)) / len(unique_sv) if unique_sv else 0.0
    sat_dcb_applied = False
    if sat_dcb_ns and dcb_compatible and not dcb_missing_sv:
        dcb = d.sv.map(sat_dcb_ns).to_numpy(dtype=float)
        stec = stec + DCB_SIGN * dcb * TECU_PER_NS
        sat_dcb_applied = True
    m = inv_mapping(el, cfg.shell_km)
    utc_offsets = gps_utc_offset_seconds(d.time.values)
    tu = d.time.values - utc_offsets.astype("timedelta64[s]")
    b = estimate_receiver_bias(stec, m, el, tu, cfg.bias_el_deg) if sat_dcb_applied else np.nan
    method = "min-scalloping + complete CODE satellite DCB set"
    relative_pin_fallback_el = False
    absolute_vtec_valid = bool(sat_dcb_applied and np.isfinite(b))
    if not absolute_vtec_valid:
        # Absolute VTEC is not observable without a complete compatible satellite
        # DCB set AND a successful receiver-bias estimate.  Set a reproducible
        # relative reference by solving for the STEC offset that makes the 2nd
        # percentile of VTEC at high elevation exactly 1 TECU.
        b, relative_pin_fallback_el = estimate_relative_vtec_pin(
            stec, m, elevation_deg=np.degrees(el), el_min_deg=max(30.0, cfg.el_cut_deg),
            percentile=2.0, target_vtec=1.0)
        method = "exact 2nd-percentile 1 TECU pin (relative VTEC only)"''',
        r'''    mode = dcb_mode or ("P1P2" if dcb_compatible else "NONE")
    unique_sv = sorted(pd.Series(d.sv.astype(str)).unique())
    dcb_missing_sv = [sv for sv in unique_sv
                      if not sat_dcb_ns or sv not in sat_dcb_ns or not np.isfinite(float(sat_dcb_ns[sv]))]
    sat_dcb_coverage = (len(unique_sv) - len(dcb_missing_sv)) / len(unique_sv) if unique_sv else 0.0
    p1c1_missing_sv = []
    p1c1_coverage = None
    p1c1_dcb_applied = False
    sat_dcb_applied = False
    dcb_effective_compat = bool(mode == "P1P2")
    dcb_reason = ""
    method = "min-scalloping + complete CODE satellite DCB set"
    if mode == "P1P2":
        if sat_dcb_ns and not dcb_missing_sv:
            dcb = d.sv.map(sat_dcb_ns).to_numpy(dtype=float)
            stec = stec + DCB_SIGN * dcb * TECU_PER_NS
            sat_dcb_applied = True
        elif not sat_dcb_ns:
            dcb_reason = "CODE P1-P2 monthly DCB file unavailable"
        else:
            dcb_reason = f"CODE P1-P2 missing PRN(s): {', '.join(dcb_missing_sv)}"
    elif mode == "C1P2":
        p1c1_missing_sv = [sv for sv in unique_sv
                           if not sat_p1c1_ns or sv not in sat_p1c1_ns or not np.isfinite(float(sat_p1c1_ns[sv]))]
        p1c1_coverage = (len(unique_sv) - len(p1c1_missing_sv)) / len(unique_sv) if unique_sv else 0.0
        if sat_dcb_ns and sat_p1c1_ns and not dcb_missing_sv and not p1c1_missing_sv:
            dcb_p1p2 = d.sv.map(sat_dcb_ns).to_numpy(dtype=float)
            dcb_p1c1 = d.sv.map(sat_p1c1_ns).to_numpy(dtype=float)
            # C1-P2 = (P1-P2) - (P1-C1) in CODE Bernese sign convention.
            stec = stec + DCB_SIGN * (dcb_p1p2 - dcb_p1c1) * TECU_PER_NS
            sat_dcb_applied = True
            p1c1_dcb_applied = True
            dcb_effective_compat = True
            method = "min-scalloping + complete CODE P1-P2 & P1-C1 satellite DCB set"
        elif not sat_dcb_ns:
            dcb_reason = "CODE P1-P2 monthly DCB file unavailable"
        elif dcb_missing_sv:
            dcb_reason = f"CODE P1-P2 missing PRN(s): {', '.join(dcb_missing_sv)}"
        elif not sat_p1c1_ns:
            dcb_reason = "C1C/C2W requires CODE P1-C1 DCB (P1C1YYMM.DCB.Z), which is unavailable"
        else:
            dcb_reason = f"CODE P1-C1 missing PRN(s): {', '.join(p1c1_missing_sv)}"
    else:
        dcb_reason = "observable pair requires P2-C2/C2W-C2L DCB (not covered by CODE P1-P2/P1-C1)"
    m = inv_mapping(el, cfg.shell_km)
    utc_offsets = gps_utc_offset_seconds(d.time.values)
    tu = d.time.values - utc_offsets.astype("timedelta64[s]")
    b = estimate_receiver_bias(stec, m, el, tu, cfg.bias_el_deg) if sat_dcb_applied else np.nan
    relative_pin_fallback_el = False
    absolute_vtec_valid = bool(sat_dcb_applied and np.isfinite(b))
    if not absolute_vtec_valid:
        if sat_dcb_applied and not np.isfinite(b):
            dcb_reason = "minimum-scalloping receiver-bias geometry was degenerate (NaN)"
        # Absolute VTEC is not observable without a complete compatible satellite
        # DCB set AND a successful receiver-bias estimate.  Set a reproducible
        # relative reference by solving for the STEC offset that makes the 2nd
        # percentile of VTEC at high elevation exactly 1 TECU.
        b, relative_pin_fallback_el = estimate_relative_vtec_pin(
            stec, m, elevation_deg=np.degrees(el), el_min_deg=max(30.0, cfg.el_cut_deg),
            percentile=2.0, target_vtec=1.0)
        method = "exact 2nd-percentile 1 TECU pin (relative VTEC only)"''',
    ),
    (
        "compute_tec info + process_station_day",
        r'''    info = {"lat": float(lat), "lon": float(lon), "rx_bias_tecu": float(b), "bias_method": method,
            "n_arcs": int(len(np.unique(arc))), "dcb_applied": bool(absolute_vtec_valid),
            "sat_dcb_applied": bool(sat_dcb_applied), "sat_dcb_coverage": float(sat_dcb_coverage),
            "sat_dcb_missing_sv": dcb_missing_sv, "dcb_signal_pair_compatible": bool(dcb_compatible),
            "absolute_vtec_valid": bool(absolute_vtec_valid),
            "relative_pin_percentile": 2.0 if not absolute_vtec_valid else None,
            "relative_pin_target_tecu": 1.0 if not absolute_vtec_valid else None,
            "relative_pin_used_fallback_elevation_mask": bool(relative_pin_fallback_el)}
    return obs, info


def process_station_day(rinex_path, nav_path, cfg: TecConfig, sat_dcb_ns=None, rx_fallback=None):
    """Full chain for one station-day file pair."""
    raw, rx = read_rinex_obs(rinex_path)
    dcb_compatible = bool(raw.attrs.get("dcb_compatible", False))
    if rx is None:
        if rx_fallback is None:
            raise ProcessingError("RINEX header has no approximate position and none was supplied")
        rx = geodetic_to_ecef(*rx_fallback)
    nav = read_broadcast_nav(nav_path)
    raw = sat_positions(nav, raw)
    if raw.empty:
        raise ProcessingError("no satellite positions could be computed (ephemeris mismatch?)")
    obs, info = compute_tec(raw, rx, cfg, sat_dcb_ns, dcb_compatible=dcb_compatible)
    info["observable_pair"] = raw.attrs.get("observable_pair", "unknown")
    info["dcb_compatible"] = dcb_compatible
    return obs, info''',
        r'''    info = {"lat": float(lat), "lon": float(lon), "rx_bias_tecu": float(b), "bias_method": method,
            "n_arcs": int(len(np.unique(arc))), "dcb_applied": bool(absolute_vtec_valid),
            "sat_dcb_applied": bool(sat_dcb_applied), "sat_dcb_coverage": float(sat_dcb_coverage),
            "sat_dcb_missing_sv": dcb_missing_sv, "dcb_signal_pair_compatible": bool(dcb_effective_compat),
            "dcb_mode": mode, "p1c1_dcb_applied": bool(p1c1_dcb_applied),
            "p1c1_dcb_coverage": p1c1_coverage, "p1c1_dcb_missing_sv": p1c1_missing_sv,
            "dcb_reason": dcb_reason,
            "absolute_vtec_valid": bool(absolute_vtec_valid),
            "relative_pin_percentile": 2.0 if not absolute_vtec_valid else None,
            "relative_pin_target_tecu": 1.0 if not absolute_vtec_valid else None,
            "relative_pin_used_fallback_elevation_mask": bool(relative_pin_fallback_el)}
    return obs, info


def process_station_day(rinex_path, nav_path, cfg: TecConfig, sat_dcb_ns=None, rx_fallback=None, sat_p1c1_ns=None):
    """Full chain for one station-day file pair."""
    raw, rx = read_rinex_obs(rinex_path)
    dcb_compatible = bool(raw.attrs.get("dcb_compatible", False))
    dcb_mode = raw.attrs.get("dcb_mode", "P1P2" if dcb_compatible else "NONE")
    obs_pair = raw.attrs.get("observable_pair", "unknown")
    if rx is None:
        if rx_fallback is None:
            raise ProcessingError("RINEX header has no approximate position and none was supplied")
        rx = geodetic_to_ecef(*rx_fallback)
    nav = read_broadcast_nav(nav_path)
    raw = sat_positions(nav, raw)
    if raw.empty:
        raise ProcessingError("no satellite positions could be computed (ephemeris mismatch?)")
    obs, info = compute_tec(raw, rx, cfg, sat_dcb_ns, dcb_compatible=dcb_compatible,
                            sat_p1c1_ns=sat_p1c1_ns, dcb_mode=dcb_mode)
    info["observable_pair"] = obs_pair
    info["dcb_compatible"] = bool(info.get("dcb_signal_pair_compatible", dcb_compatible))
    return obs, info''',
    ),
])

patch("app.py", [
    (
        "cached_p1c1_dcb + process_one signature/key",
        '''@st.cache_data(ttl=86400, show_spinner=False)
def cached_dcb(year, month):
    return dfx.fetch_sat_dcb(year, month)


def process_one(code, d, source, cfg, dcb, fallback, credential_id="default"):
    """Locked, atomic station-day processing cache; never expose a partial pickle."""
    dcb_token = hashlib.sha256(repr(sorted((dcb or {}).items())).encode()).hexdigest()[:10]''',
        '''@st.cache_data(ttl=86400, show_spinner=False)
def cached_dcb(year, month):
    return dfx.fetch_sat_dcb(year, month)


@st.cache_data(ttl=86400, show_spinner=False)
def cached_p1c1_dcb(year, month):
    return dfx.fetch_p1c1_dcb(year, month)


def process_one(code, d, source, cfg, dcb, fallback, credential_id="default", p1c1=None):
    """Locked, atomic station-day processing cache; never expose a partial pickle."""
    dcb_payload = ("dcbv2", sorted((dcb or {}).items()), sorted((p1c1 or {}).items()))
    dcb_token = hashlib.sha256(repr(dcb_payload).encode()).hexdigest()[:10]''',
    ),
    (
        "pass sat_p1c1_ns to process_station_day",
        '            out = tp.process_station_day(rin, nav, cfg, dcb, fallback)',
        '            out = (tp.process_station_day(rin, nav, cfg, dcb, fallback, sat_p1c1_ns=p1c1)\n                   if p1c1 else tp.process_station_day(rin, nav, cfg, dcb, fallback))',
    ),
    (
        "load p1c1_by_month in run_pipeline",
        '''    dcb_by_month = {}
    for d in days:
        ym = (d.year, d.month)
        if ym not in dcb_by_month:
            dcb_by_month[ym] = cached_dcb(*ym) if use_dcb else {}     # ROTI/dTEC-type products do not need DCBs''',
        '''    dcb_by_month = {}
    p1c1_by_month = {}
    for d in days:
        ym = (d.year, d.month)
        if ym not in dcb_by_month:
            dcb_by_month[ym] = cached_dcb(*ym) if use_dcb else {}     # ROTI/dTEC-type products do not need DCBs
            p1c1_by_month[ym] = cached_p1c1_dcb(*ym) if use_dcb else {}''',
    ),
    (
        "submit p1c1_by_month to ThreadPoolExecutor",
        '''        futs = {ex.submit(process_one, c, d, source, cfg, dcb_by_month[(d.year, d.month)], fb.get(c), credential_id): (c, d)
                for c, d in jobs}''',
        '''        futs = {ex.submit(process_one, c, d, source, cfg, dcb_by_month[(d.year, d.month)], fb.get(c), credential_id, p1c1_by_month[(d.year, d.month)]): (c, d)
                for c, d in jobs}''',
    ),
    (
        "show per-station-day relative-only reason",
        '''methods = {item.get("bias_method", "") for item in res.get("info", {}).values()}
if res.get("requested", {}).get("dcb", True) and any("percentile" in method for method in methods):
    st.warning(
        "A complete compatible satellite DCB set or receiver-bias solution was unavailable "
        "for at least one station-day. The corresponding VTEC is relative-only, not an "
        "absolute calibrated measurement."
    )''',
        '''methods = {item.get("bias_method", "") for item in res.get("info", {}).values()}
if res.get("requested", {}).get("dcb", True) and any("percentile" in method for method in methods):
    st.warning(
        "A complete compatible satellite DCB set or receiver-bias solution was unavailable "
        "for at least one station-day. The corresponding VTEC is relative-only, not an "
        "absolute calibrated measurement."
    )
    rel_details = []
    for (st_code, st_day), item in sorted(res.get("info", {}).items()):
        if not item.get("absolute_vtec_valid", False):
            pair = item.get("observable_pair", "unknown")
            reason = item.get("dcb_reason") or "receiver-bias solution unavailable"
            rel_details.append(f"- `{st_code} {st_day}` ({pair}): {reason}")
    if rel_details:
        with st.expander(f"Details for {len(rel_details)} relative-only station-day(s)"):
            st.markdown("\n".join(rel_details))''',
    ),
])

for rel in ("data_fetcher.py", "tec_processor.py", "app.py"):
    ast.parse((root / rel).read_text(encoding="utf-8"), filename=rel)
print("[OK] Syntax check passed. Originals backed up in _backup_before_compat")