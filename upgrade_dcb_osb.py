from pathlib import Path
import py_compile
import shutil

root = Path.cwd()
compat_bak = root / "_backup_before_compat"
osb_bak = root / "_backup_before_osb"

if compat_bak.is_dir():
    for rel in ("data_fetcher.py", "tec_processor.py", "app.py"):
        src = compat_bak / rel
        if src.is_file():
            shutil.copy2(src, root / rel)
    print("[OK] Restored base files from _backup_before_compat")
elif not osb_bak.is_dir():
    for rel in ("data_fetcher.py", "tec_processor.py", "app.py", "installer/DEVS.spec"):
        dst = osb_bak / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, dst)
    print("[OK] Backed up files to _backup_before_osb")

def patch(rel: str, pairs: list[tuple[str, str, str]]) -> None:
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
        p.write_bytes(text.replace("\n", eol).encode("utf-8"))
        print(f"[OK] Patched {rel}")
    else:
        print(f"[SKIP] Already patched {rel}")

patch("data_fetcher.py", [
    (
        "DCB and Bias-SINEX URL constants",
        r'''CODE_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1P2{yy}{mm}.DCB.Z"
GIRO_DIDB = "https://lgdc.uml.edu/common/DIDBGetValues"''',
        r'''CODE_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1P2{yy}{mm}.DCB.Z"
CODE_P1C1_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1C1{yy}{mm}.DCB.Z"
CODE_OSB_URLS = (
    "https://www.aiub.unibe.ch/download/CODE/{year}/COD0OPSFIN_{year}{doy:03d}0000_01D_01D_OSB.BIA.gz",
    "https://www.aiub.unibe.ch/download/CODE/{year}/COD0MGXFIN_{year}{doy:03d}0000_01D_01D_OSB.BIA.gz",
)
GIRO_DIDB = "https://lgdc.uml.edu/common/DIDBGetValues"''',
    ),
    (
        "fetch_sat_dcb + fetch_p1c1_dcb + fetch_bias_sinex",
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
    """Return CODE monthly P1-C1 satellite DCB values in ns."""
    return _fetch_code_dcb_product(CODE_P1C1_DCB, year, month, "CODE P1-C1")


def _try_load_bias_path(path: Path, target_dt) -> dict:
    import bias_sinex as bsx
    p = Path(path)
    try:
        if p.name.upper().endswith(".Z"):
            out_path = CACHE_DIR / "bias" / p.name[:-2]
            out_path.parent.mkdir(parents=True, exist_ok=True)
            _decompress_unix_compress_z(p, out_path)
            p = out_path
        table = bsx.load_bias_file(p, target_dt=target_dt)
        if table.get("osb") or table.get("dsb"):
            return table
    except Exception as exc:
        log.warning("could not parse Bias-SINEX file %s: %s", p.name, exc)
    return {}


def fetch_bias_sinex(d) -> dict:
    """Return a Bias-SINEX 1.00 OSB/DSB table for date d from local cache or HTTPS mirrors.

    Drop any CODE/CAS/DLR .BIA, .BSX, .gz, or .Z file into <DEVS_CACHE>/bias to use it
    automatically. Override or extend remote URLs via semicolon-separated DEVS_BIAS_URLS.
    """
    from datetime import datetime, timezone
    day = datetime.strptime(str(d)[:10], "%Y-%m-%d").date()
    year = day.year
    doy = day.timetuple().tm_yday
    yyyyddd = f"{year}{doy:03d}"
    target_dt = datetime(year, day.month, day.day, 12, 0, 0, tzinfo=timezone.utc)

    bias_dir = CACHE_DIR / "bias"
    bias_dir.mkdir(parents=True, exist_ok=True)

    exts = (".bia", ".bia.gz", ".bia.z", ".bsx", ".bsx.gz", ".bsx.z")
    local_files = []
    for folder in (bias_dir, CACHE_DIR / "dcb"):
        if folder.is_dir():
            for p in folder.iterdir():
                if p.is_file() and p.name.lower().endswith(exts):
                    local_files.append(p)

    # Prefer exact day match, then same year, then any multi-day/yearly BSX/BIA file.
    local_files.sort(key=lambda p: (
        0 if yyyyddd in p.name else (1 if str(year) in p.name else 2),
        p.name.lower(),
    ))
    for p in local_files:
        table = _try_load_bias_path(p, target_dt)
        if table:
            log.info("loaded Bias-SINEX %s for %s (osb=%d, dsb=%d PRNs)",
                     p.name, day, len(table["osb"]), len(table["dsb"]))
            return table

    extra = [u.strip() for u in os.environ.get("DEVS_BIAS_URLS", "").split(";") if u.strip()]
    for tpl in (*extra, *CODE_OSB_URLS):
        try:
            url = tpl.format(year=year, doy=doy, yyyyddd=yyyyddd)
        except Exception as exc:
            log.warning("invalid DEVS_BIAS_URLS template %r: %s", tpl, exc)
            continue
        dst = bias_dir / Path(url).name
        try:
            _download(url, dst)
        except FetchError as exc:
            log.warning("Bias-SINEX unavailable at %s: %s", url, exc)
            continue
        table = _try_load_bias_path(dst, target_dt)
        if table:
            log.info("loaded remote Bias-SINEX %s for %s (osb=%d, dsb=%d PRNs)",
                     dst.name, day, len(table["osb"]), len(table["dsb"]))
            return table
    return {}''',
    ),
])

patch("tec_processor.py", [
    (
        "all GPS L1/L2 pairs + read_rinex_obs",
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
    # Exact P1/P2 code pairs (compatible with P1-P2 DCB and Bias-SINEX OSB/DSB).
    (("C1W", "C2W"), ("L1W", "L2W"), True),
    (("C1W", "C2W"), ("L1C", "L2W"), True),
    (("C1W", "C2W"), ("L1W", "L2L"), True),
    (("C1W", "C2W"), ("L1C", "L2L"), True),
    (("C1W", "C2W"), ("L1C", "L2X"), True),
    (("C1P", "C2P"), ("L1P", "L2P"), True),
    (("C1P", "C2P"), ("L1C", "L2P"), True),
    # Mixed C1C + P2 pairs (compatible with Bias-SINEX OSB/DSB or monthly P1-P2 + P1-C1).
    (("C1C", "C2W"), ("L1C", "L2W"), False),
    (("C1C", "C2W"), ("L1C", "L2L"), False),
    (("C1C", "C2W"), ("L1C", "L2X"), False),
    (("C1C", "C2P"), ("L1C", "L2P"), False),
    # Modern GPS L2C / semi-codeless pairs (calibrated automatically via Bias-SINEX OSB/DSB).
    (("C1C", "C2L"), ("L1C", "L2L"), False),
    (("C1C", "C2S"), ("L1C", "L2S"), False),
    (("C1C", "C2X"), ("L1C", "L2X"), False),
    (("C1C", "C2D"), ("L1C", "L2D"), False),
    (("C1X", "C2X"), ("L1X", "L2X"), False),
    (("C1L", "C2L"), ("L1L", "L2L"), False),
    (("C1S", "C2S"), ("L1S", "L2S"), False),
)


def _dcb_mode(code_pair) -> str:
    pair = tuple(code_pair)
    if pair in {("C1W", "C2W"), ("C1P", "C2P")}:
        return "P1P2"
    if pair in {("C1C", "C2W"), ("C1C", "C2P")}:
        return "C1P2"
    return "BSX_ONLY"


def _select_observable_pair(df):
    """Select the highest-priority complete GPS L1/L2 pair (at least 50% of max rows)."""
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
    out.attrs["code_pair"] = tuple(code_pair)
    out.attrs["dcb_compatible"] = bool(dcb_ok)
    out.attrs["dcb_mode"] = _dcb_mode(code_pair)
    return out, rx''',
    ),
    (
        "compute_tec signature",
        r'''def compute_tec(df: pd.DataFrame, rx_xyz, cfg: TecConfig, sat_dcb_ns: dict | None = None, dcb_compatible=True):''',
        r'''def compute_tec(
    df: pd.DataFrame,
    rx_xyz,
    cfg: TecConfig,
    sat_dcb_ns: dict | None = None,
    dcb_compatible=True,
    sat_p1c1_ns: dict | None = None,
    dcb_mode: str | None = None,
    sat_bias_table: dict | None = None,
    code_pair: tuple[str, str] | None = None,
):''',
    ),
    (
        "automatic OSB/DSB/P1P2/P1C1 waterfall",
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
        r'''    mode = dcb_mode or ("P1P2" if dcb_compatible else "BSX_ONLY")
    if code_pair is None:
        code_pair = ("C1W", "C2W") if mode == "P1P2" else (("C1C", "C2W") if mode == "C1P2" else ("", ""))
    c1_code, c2_code = code_pair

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
        if sat_bias_table:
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
            "dcb_mode": mode, "dcb_source": dcb_source, "dcb_reason": dcb_reason,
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
    info["dcb_compatible"] = bool(info.get("dcb_signal_pair_compatible", dcb_compatible))
    return obs, info''',
    ),
])

patch("app.py", [
    (
        "cached_p1c1_dcb + cached_bias_sinex + process_one",
        r'''@st.cache_data(ttl=86400, show_spinner=False)
def cached_dcb(year, month):
    return dfx.fetch_sat_dcb(year, month)


def process_one(code, d, source, cfg, dcb, fallback, credential_id="default"):
    """Locked, atomic station-day processing cache; never expose a partial pickle."""
    dcb_token = hashlib.sha256(repr(sorted((dcb or {}).items())).encode()).hexdigest()[:10]''',
        r'''@st.cache_data(ttl=86400, show_spinner=False)
def cached_dcb(year, month):
    return dfx.fetch_sat_dcb(year, month)


@st.cache_data(ttl=86400, show_spinner=False)
def cached_p1c1_dcb(year, month):
    return dfx.fetch_p1c1_dcb(year, month)


@st.cache_data(ttl=86400, show_spinner=False)
def cached_bias_sinex(d):
    return dfx.fetch_bias_sinex(d)


def process_one(code, d, source, cfg, dcb, fallback, credential_id="default", p1c1=None, bias_table=None):
    """Locked, atomic station-day processing cache; never expose a partial pickle."""
    bsx_fp = (bias_table or {}).get("fingerprint", "")
    dcb_payload = ("dcbv3", bsx_fp, sorted((dcb or {}).items()), sorted((p1c1 or {}).items()))
    dcb_token = hashlib.sha256(repr(dcb_payload).encode()).hexdigest()[:10]''',
    ),
    (
        "pass bias_table + p1c1 to process_station_day",
        r'''            out = tp.process_station_day(rin, nav, cfg, dcb, fallback)''',
        r'''            out = tp.process_station_day(
                rin, nav, cfg, dcb, fallback,
                sat_p1c1_ns=p1c1, sat_bias_table=bias_table,
            )''',
    ),
    (
        "fetch p1c1_by_month and bias_by_day in run_pipeline",
        r'''    dcb_by_month = {}
    for d in days:
        ym = (d.year, d.month)
        if ym not in dcb_by_month:
            dcb_by_month[ym] = cached_dcb(*ym) if use_dcb else {}     # ROTI/dTEC-type products do not need DCBs''',
        r'''    dcb_by_month = {}
    p1c1_by_month = {}
    bias_by_day = {}
    for d in days:
        ym = (d.year, d.month)
        if ym not in dcb_by_month:
            dcb_by_month[ym] = cached_dcb(*ym) if use_dcb else {}
            p1c1_by_month[ym] = cached_p1c1_dcb(*ym) if use_dcb else {}
        bias_by_day[d] = cached_bias_sinex(d) if use_dcb else {}''',
    ),
    (
        "submit bias_by_day to ThreadPoolExecutor",
        r'''        futs = {ex.submit(process_one, c, d, source, cfg, dcb_by_month[(d.year, d.month)], fb.get(c), credential_id): (c, d)
                for c, d in jobs}''',
        r'''        futs = {
            ex.submit(
                process_one, c, d, source, cfg,
                dcb_by_month[(d.year, d.month)], fb.get(c), credential_id,
                p1c1_by_month[(d.year, d.month)], bias_by_day[d],
            ): (c, d)
            for c, d in jobs
        }''',
    ),
    (
        "show per-station-day DCB/OSB status details",
        r'''methods = {item.get("bias_method", "") for item in res.get("info", {}).values()}
if res.get("requested", {}).get("dcb", True) and any("percentile" in method for method in methods):
    st.warning(
        "A complete compatible satellite DCB set or receiver-bias solution was unavailable "
        "for at least one station-day. The corresponding VTEC is relative-only, not an "
        "absolute calibrated measurement."
    )''',
        r'''methods = {item.get("bias_method", "") for item in res.get("info", {}).values()}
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

patch("installer/DEVS.spec", [
    (
        "bundle bias_sinex.py in datas",
        r'''    (str(ROOT / "data_fetcher.py"), "."),''',
        r'''    (str(ROOT / "data_fetcher.py"), "."),
    (str(ROOT / "bias_sinex.py"), "."),''',
    ),
    (
        "add bias_sinex hiddenimport",
        r'''    "data_fetcher",''',
        r'''    "data_fetcher",
    "bias_sinex",''',
    ),
])

for fn in ("bias_sinex.py", "data_fetcher.py", "tec_processor.py", "app.py"):
    py_compile.compile(fn, doraise=True)
    print(f"[OK] Syntax valid: {fn}")