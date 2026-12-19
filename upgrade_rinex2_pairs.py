from pathlib import Path
import py_compile
import shutil

p = Path("tec_processor.py")
if not p.is_file():
    raise FileNotFoundError(f"tec_processor.py not found in {Path.cwd()}")

bak = Path("_backup_before_rinex2") / "tec_processor.py"
if not bak.exists():
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, bak)
    print(f"[OK] Backed up current tec_processor.py to {bak}")

raw = p.read_bytes().decode("utf-8")
eol = "\r\n" if "\r\n" in raw else "\n"
text = raw.replace("\r\n", "\n")

NEW_BLOCK = '''_RINEX2_TO_BIAS_CODE = {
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
    return out, rx'''

def replace_once(label, old, new, marker):
    global text
    if marker in text:
        print(f"[SKIP] {label} already applied")
        return
    cnt = text.count(old)
    if cnt != 1:
        raise RuntimeError(f"[{label}] expected 1 match, got {cnt}")
    text = text.replace(old, new, 1)
    print(f"[OK] Patched {label}")

if "_RINEX2_TO_BIAS_CODE" in text:
    print("[SKIP] observable selector & read_rinex_obs already applied")
else:
    s_idx = text.find("_OBSERVABLE_CANDIDATES = (")
    end_m = '    out.attrs["dcb_mode"] = _dcb_mode(code_pair)\n    return out, rx'
    e_idx = text.find(end_m)
    if s_idx == -1 or e_idx == -1 or e_idx <= s_idx:
        raise RuntimeError(
            f"Could not locate _OBSERVABLE_CANDIDATES..read_rinex_obs block ({s_idx}, {e_idx}). "
            "Ensure upgrade_dcb_osb.py was applied first."
        )
    text = text[:s_idx] + NEW_BLOCK + text[e_idx + len(end_m):]
    print("[OK] Patched observable selector & read_rinex_obs")

replace_once(
    "canonical bias pair in compute_tec",
    '    mode = dcb_mode or ("P1P2" if dcb_compatible else "BSX_ONLY")\n'
    '    if code_pair is None:\n'
    '        code_pair = ("C1W", "C2W") if mode == "P1P2" else (("C1C", "C2W") if mode == "C1P2" else ("", ""))\n'
    '    c1_code, c2_code = code_pair',
    '    mode = dcb_mode or ("P1P2" if dcb_compatible else "BSX_ONLY")\n'
    '    if code_pair is None:\n'
    '        code_pair = ("C1W", "C2W") if mode == "P1P2" else (("C1C", "C2W") if mode == "C1P2" else ("", ""))\n'
    '    c1_code, c2_code = _canonical_bias_pair(code_pair)',
    "c1_code, c2_code = _canonical_bias_pair(code_pair)",
)

replace_once(
    "RINEX-2 ambiguous C2 diagnostic",
    '    else:\n'
    '        if sat_bias_table:\n'
    '            dcb_reason = f"Bias-SINEX missing {c1_code}/{c2_code} for {\', \'.join(bsx_missing)}"\n'
    '        else:\n'
    '            dcb_reason = f"{c1_code}/{c2_code} requires a Bias-SINEX OSB/DSB file in <DEVS_CACHE>/bias"',
    '    else:\n'
    '        if tuple(code_pair) in {("C1", "C2"), ("P1", "C2")} or c2_code == "C2":\n'
    '            dcb_reason = (\n'
    '                f"RINEX-2 {code_pair[0]}/{code_pair[1]} has ambiguous C2 code "\n'
    '                "(could be C2L/C2S/C2X); relative VTEC only"\n'
    '            )\n'
    '        elif sat_bias_table:\n'
    '            dcb_reason = f"Bias-SINEX missing {c1_code}/{c2_code} for {\', \'.join(bsx_missing)}"\n'
    '        else:\n'
    '            dcb_reason = f"{c1_code}/{c2_code} requires a Bias-SINEX OSB/DSB file in <DEVS_CACHE>/bias"',
    "has ambiguous C2 code",
)

replace_once(
    "bias_code_pair in info",
    '            "dcb_mode": mode, "dcb_source": dcb_source, "dcb_reason": dcb_reason,',
    '            "dcb_mode": mode, "dcb_source": dcb_source, "dcb_reason": dcb_reason,\n'
    '            "bias_code_pair": f"{c1_code}/{c2_code}" if (c1_code and c2_code) else "",',
    '"bias_code_pair":',
)

replace_once(
    "rinex_version in process_station_day",
    '    code_pair = raw.attrs.get("code_pair")\n'
    '    obs_pair = raw.attrs.get("observable_pair", "unknown")',
    '    code_pair = raw.attrs.get("code_pair")\n'
    '    obs_pair = raw.attrs.get("observable_pair", "unknown")\n'
    '    rinex_version = raw.attrs.get("rinex_version")',
    'rinex_version = raw.attrs.get("rinex_version")',
)

replace_once(
    "info rinex_version in process_station_day",
    '    info["observable_pair"] = obs_pair\n'
    '    info["dcb_compatible"] = bool(info.get("dcb_signal_pair_compatible", dcb_compatible))',
    '    info["observable_pair"] = obs_pair\n'
    '    info["rinex_version"] = rinex_version\n'
    '    info["dcb_compatible"] = bool(info.get("dcb_signal_pair_compatible", dcb_compatible))',
    'info["rinex_version"] = rinex_version',
)

p.write_bytes(text.replace("\n", eol).encode("utf-8"))
py_compile.compile(str(p), doraise=True)
print("[OK] tec_processor.py compiled cleanly")