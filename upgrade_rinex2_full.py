from pathlib import Path
import ast
import py_compile
import re
import shutil

root = Path.cwd()
assert (root / "tec_processor.py").is_file() and (root / "data_fetcher.py").is_file(), (
    f"Run this from the DEVS folder (cwd={root})"
)

bak_dir = root / "_backup_before_rinex2_full"
def backup_once(rel: str) -> None:
    src = root / rel
    dst = bak_dir / rel
    if src.is_file() and not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

# 1) Upgrade tec_processor.py if not already upgraded by upgrade_rinex2_pairs.py
tp_path = root / "tec_processor.py"
tp_raw = tp_path.read_bytes().decode("utf-8")
tp_eol = "\r\n" if "\r\n" in tp_raw else "\n"
tp_text = tp_raw.replace("\r\n", "\n")

NEW_TP_BLOCK = """_RINEX2_TO_BIAS_CODE = {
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
    for idx, pair in enumerate((("C1W", "C2W"), ("C1P", "C2P"), ("P1", "P2"))):
        if pair[0] in col_set and pair[1] in col_set:
            ranked_codes.append((0, idx, 0, pair, True, len(pair[0]) == 2))
    for idx, pair in enumerate((("C1C", "C2W"), ("C1C", "C2P"), ("C1", "P2"))):
        if pair[0] in col_set and pair[1] in col_set:
            ranked_codes.append((1, idx, 0, pair, False, len(pair[0]) == 2))
    r3_c1_rank = {c: i for i, c in enumerate(r3_c1)}
    r3_c2_rank = {c: i for i, c in enumerate(r3_c2)}
    seen_pairs = {item[3] for item in ranked_codes}
    for c1 in r3_c1:
        for c2 in r3_c2:
            pair = (c1, c2)
            if pair not in seen_pairs:
                ranked_codes.append((2, r3_c1_rank[c1], r3_c2_rank[c2], pair, False, False))
                seen_pairs.add(pair)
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
    return out, rx"""

if "_RINEX2_TO_BIAS_CODE" not in tp_text:
    backup_once("tec_processor.py")
    s_idx = tp_text.find("_OBSERVABLE_CANDIDATES = (")
    end_m = '    out.attrs["dcb_mode"] = _dcb_mode(code_pair)\n    return out, rx'
    e_idx = tp_text.find(end_m)
    if s_idx != -1 and e_idx != -1 and e_idx > s_idx:
        tp_text = tp_text[:s_idx] + NEW_TP_BLOCK + tp_text[e_idx + len(end_m):]
        repls = [
            ('    mode = dcb_mode or ("P1P2" if dcb_compatible else "BSX_ONLY")\n'
             '    if code_pair is None:\n'
             '        code_pair = ("C1W", "C2W") if mode == "P1P2" else (("C1C", "C2W") if mode == "C1P2" else ("", ""))\n'
             '    c1_code, c2_code = code_pair',
             '    mode = dcb_mode or ("P1P2" if dcb_compatible else "BSX_ONLY")\n'
             '    if code_pair is None:\n'
             '        code_pair = ("C1W", "C2W") if mode == "P1P2" else (("C1C", "C2W") if mode == "C1P2" else ("", ""))\n'
             '    c1_code, c2_code = _canonical_bias_pair(code_pair)',
             'c1_code, c2_code = _canonical_bias_pair(code_pair)'),
            ('    else:\n'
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
             'has ambiguous C2 code'),
            ('            "dcb_mode": mode, "dcb_source": dcb_source, "dcb_reason": dcb_reason,',
             '            "dcb_mode": mode, "dcb_source": dcb_source, "dcb_reason": dcb_reason,\n'
             '            "bias_code_pair": f"{c1_code}/{c2_code}" if (c1_code and c2_code) else "",',
             '"bias_code_pair":'),
            ('    code_pair = raw.attrs.get("code_pair")\n'
             '    obs_pair = raw.attrs.get("observable_pair", "unknown")',
             '    code_pair = raw.attrs.get("code_pair")\n'
             '    obs_pair = raw.attrs.get("observable_pair", "unknown")\n'
             '    rinex_version = raw.attrs.get("rinex_version")',
             'rinex_version = raw.attrs.get("rinex_version")'),
            ('    info["observable_pair"] = obs_pair\n'
             '    info["dcb_compatible"] = bool(info.get("dcb_signal_pair_compatible", dcb_compatible))',
             '    info["observable_pair"] = obs_pair\n'
             '    info["rinex_version"] = rinex_version\n'
             '    info["dcb_compatible"] = bool(info.get("dcb_signal_pair_compatible", dcb_compatible))',
             'info["rinex_version"] = rinex_version'),
        ]
        for old, new, marker in repls:
            if marker not in tp_text and tp_text.count(old) == 1:
                tp_text = tp_text.replace(old, new, 1)
        tp_path.write_bytes(tp_text.replace("\n", tp_eol).encode("utf-8"))
        print("[OK] Upgraded tec_processor.py with RINEX-2 + all GPS L1/L2 mixed pairs")
    else:
        print("[WARN] Could not auto-patch _OBSERVABLE_CANDIDATES block in tec_processor.py")
else:
    print("[SKIP] tec_processor.py already has RINEX-2 & mixed-pair selector")

# 2) Auto-decompress local .gz/.Z/Hatanaka (.d) RINEX-2 files inside read_rinex_obs
tp_raw = tp_path.read_bytes().decode("utf-8")
tp_eol = "\r\n" if "\r\n" in tp_raw else "\n"
tp_text = tp_raw.replace("\r\n", "\n")
if "_r2c.materialize_rinex_obs" not in tp_text:
    target_line = '    import georinex as gr\n    rinex_ver = _detect_rinex_version(path)'
    replacement = (
        '    import georinex as gr\n'
        '    try:\n'
        '        import rinex2_compat as _r2c\n'
        '        try:\n'
        '            import data_fetcher as _dfx\n'
        '            _zdec = getattr(_dfx, "_decompress_unix_compress_z", None)\n'
        '        except Exception:\n'
        '            _zdec = None\n'
        '        path = _r2c.materialize_rinex_obs(path, z_decompressor=_zdec)\n'
        '    except Exception as _r2_exc:\n'
        '        raise ProcessingError(f"cannot prepare RINEX {path}: {_r2_exc}") from _r2_exc\n'
        '    rinex_ver = _detect_rinex_version(path)'
    )
    if tp_text.count(target_line) == 1:
        backup_once("tec_processor.py")
        tp_text = tp_text.replace(target_line, replacement, 1)
        tp_path.write_bytes(tp_text.replace("\n", tp_eol).encode("utf-8"))
        print("[OK] Added local .gz/.Z/Hatanaka (.d) auto-decompression to read_rinex_obs")
    else:
        print("[INFO] Could not locate read_rinex_obs entry hook for local decompression")
else:
    print("[SKIP] read_rinex_obs already handles local .gz/.Z/Hatanaka (.d)")

# 3) Fallback load without meas= if georinex rejects meas= on a legacy RINEX-2 file
tp_raw = tp_path.read_bytes().decode("utf-8")
tp_eol = "\r\n" if "\r\n" in tp_raw else "\n"
tp_text = tp_raw.replace("\r\n", "\n")
old_load = (
    '    try:\n'
    '        ds = gr.load(str(path), use="G", meas=meas_list)\n'
    '    except Exception as exc:\n'
    '        raise ProcessingError(f"cannot parse RINEX {path}: {exc}") from exc'
)
new_load = (
    '    try:\n'
    '        ds = gr.load(str(path), use="G", meas=meas_list)\n'
    '    except Exception as exc:\n'
    '        if rinex_ver is None or rinex_ver < 3.0:\n'
    '            try:\n'
    '                ds = gr.load(str(path), use="G")\n'
    '            except Exception as exc2:\n'
    '                raise ProcessingError(f"cannot parse RINEX {path}: {exc2}") from exc2\n'
    '        else:\n'
    '            raise ProcessingError(f"cannot parse RINEX {path}: {exc}") from exc'
)
if 'ds = gr.load(str(path), use="G")' not in tp_text and tp_text.count(old_load) == 1:
    backup_once("tec_processor.py")
    tp_text = tp_text.replace(old_load, new_load, 1)
    tp_path.write_bytes(tp_text.replace("\n", tp_eol).encode("utf-8"))
    print("[OK] Added RINEX-2 georinex fallback load (without meas= filter)")
else:
    print("[SKIP] RINEX-2 georinex fallback load already applied")

# 4) Wrap data_fetcher's RINEX observation fetcher with automatic RINEX-2 fallback
df_path = root / "data_fetcher.py"
df_raw = df_path.read_bytes().decode("utf-8")
df_eol = "\r\n" if "\r\n" in df_raw else "\n"
df_text = df_raw.replace("\r\n", "\n")

WRAPPER_MARKER = "# === DEVS RINEX-2 FALLBACK WRAPPER ==="
if WRAPPER_MARKER in df_text:
    print("[SKIP] data_fetcher.py RINEX-2 fallback wrapper already installed")
else:
    tree = ast.parse(df_text)
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    obs_candidates = []
    for n in funcs:
        low = n.name.lower()
        if any(x in low for x in ("nav", "dcb", "bias", "p1c1", "ion", "giro", "omni", "kp", "dst", "meta", "list", "search")):
            continue
        if low in ("fetch_rinex", "fetch_rinex_obs", "fetch_obs", "download_rinex", "get_rinex"):
            obs_candidates.insert(0, n)
        elif ("rinex" in low or ("obs" in low and "fetch" in low)) and low.startswith(("fetch_", "download_", "get_")):
            obs_candidates.append(n)

    print("[INFO] data_fetcher.py observation fetcher candidates:",
          [f"{n.name}({', '.join(a.arg for a in n.args.args)})" for n in obs_candidates])

    if len(obs_candidates) == 1 or (
        len(obs_candidates) > 1 and obs_candidates[0].name in ("fetch_rinex", "fetch_rinex_obs")
    ):
        target_fn = obs_candidates[0].name
        backup_once("data_fetcher.py")
        wrapper = (
            f"\n\n{WRAPPER_MARKER}\n"
            "def _install_rinex2_fallback():\n"
            "    import functools\n"
            "    import inspect\n"
            "    import rinex2_compat as _r2c\n\n"
            f'    _orig = globals().get("{target_fn}")\n'
            '    if _orig is None or getattr(_orig, "_devs_r2_wrapped", False):\n'
            "        return\n\n"
            "    _sig = inspect.signature(_orig)\n\n"
            "    def _extract_req(args, kwargs):\n"
            "        try:\n"
            "            bound = _sig.bind_partial(*args, **kwargs)\n"
            "            vals = bound.arguments\n"
            "        except Exception:\n"
            "            vals = dict(kwargs)\n"
            "        station = day = source = None\n"
            '        for k in ("station", "code", "site", "sta", "stn", "name"):\n'
            "            if k in vals and vals[k] is not None:\n"
            "                station = vals[k]\n"
            "                break\n"
            '        for k in ("d", "day", "date", "dt", "target_date"):\n'
            "            if k in vals and vals[k] is not None:\n"
            "                day = vals[k]\n"
            "                break\n"
            '        for k in ("source", "archive", "provider", "mirror"):\n'
            "            if k in vals and vals[k] is not None:\n"
            "                source = vals[k]\n"
            "                break\n"
            "        if station is None and len(args) >= 1:\n"
            "            station = args[0]\n"
            "        if day is None and len(args) >= 2:\n"
            "            day = args[1]\n"
            "        return station, day, source\n\n"
            "    @functools.wraps(_orig)\n"
            "    def _with_rinex2_fallback(*args, **kwargs):\n"
            "        orig_exc = None\n"
            "        res = None\n"
            "        try:\n"
            "            res = _orig(*args, **kwargs)\n"
            "            if res is not None:\n"
            "                if isinstance(res, (str, Path)):\n"
            "                    p = Path(res)\n"
            '                    if p.is_file() and p.suffix.lower() in (".gz", ".z", ".d", ".crx"):\n'
            "                        return _r2c.materialize_rinex_obs(\n"
            '                            p, out_dir=CACHE_DIR / "rinex",\n'
            '                            z_decompressor=globals().get("_decompress_unix_compress_z"),\n'
            "                        )\n"
            "                return res\n"
            "        except Exception as exc:\n"
            "            orig_exc = exc\n\n"
            "        station, day, source = _extract_req(args, kwargs)\n"
            "        if station is not None and day is not None:\n"
            "            r2_path = _r2c.fetch_rinex2_fallback(\n"
            "                station, day,\n"
            "                cache_dir=CACHE_DIR,\n"
            '                download_fn=globals()["_download"],\n'
            '                z_decompressor=globals().get("_decompress_unix_compress_z"),\n'
            "                source=source,\n"
            "            )\n"
            "            if r2_path is not None:\n"
            '                log.info("RINEX-3 unavailable for %s %s; using RINEX-2 %s", station, day, r2_path.name)\n'
            "                return r2_path\n\n"
            "        if orig_exc is not None:\n"
            "            raise orig_exc\n"
            "        return res\n\n"
            "    _with_rinex2_fallback._devs_r2_wrapped = True\n"
            f'    globals()["{target_fn}"] = _with_rinex2_fallback\n\n'
            "_install_rinex2_fallback()\n"
        )
        df_text = df_text.rstrip() + wrapper
        df_path.write_bytes(df_text.replace("\n", df_eol).encode("utf-8"))
        print(f"[OK] Wrapped data_fetcher.{target_fn} with automatic RINEX-2 cache + download fallback")
    else:
        print("[WARN] Could not unambiguously pick a single RINEX fetcher in data_fetcher.py.")
        print("       Fetch/download functions found:")
        for n in funcs:
            if any(k in n.name.lower() for k in ("fetch", "download", "rinex", "obs")):
                print(f"         L{n.lineno}: def {n.name}({', '.join(a.arg for a in n.args.args)})")

# 5) Extend app.py file_uploader extensions if restricted to rnx
app_path = root / "app.py"
if app_path.is_file():
    app_raw = app_path.read_bytes().decode("utf-8")
    app_eol = "\r\n" if "\r\n" in app_raw else "\n"
    app_text = app_raw.replace("\r\n", "\n")
    uploader_hits = list(re.finditer(r'type\s*=\s*\[([^\]]*["\']rnx["\'][^\]]*)\]', app_text, re.IGNORECASE))
    if uploader_hits:
        r2_exts = ["rnx", "crx", "gz", "Z", "o", "obs", "d"]
        changed_app = False
        for m in reversed(uploader_hits):
            existing = re.findall(r'["\']([^"\']+)["\']', m.group(1))
            low_existing = {e.lower() for e in existing}
            extras = [e for e in r2_exts if e.lower() not in low_existing]
            if extras:
                repl = "type=[" + ", ".join(f'"{e}"' for e in (existing + extras)) + "]"
                app_text = app_text[:m.start()] + repl + app_text[m.end():]
                changed_app = True
        if changed_app:
            backup_once("app.py")
            app_path.write_bytes(app_text.replace("\n", app_eol).encode("utf-8"))
            print("[OK] Extended app.py file uploader types for RINEX-2 (.o, .obs, .d, .crx, .gz, .Z)")
        else:
            print("[SKIP] app.py file uploader already accepts RINEX-2 extensions")
    else:
        print("[INFO] No restricted file_uploader(type=[...rnx...]) found in app.py")

# 6) Bundle rinex2_compat.py in installer/DEVS.spec
spec_path = root / "installer" / "DEVS.spec"
if spec_path.is_file():
    spec_raw = spec_path.read_bytes().decode("utf-8")
    spec_eol = "\r\n" if "\r\n" in spec_raw else "\n"
    spec_text = spec_raw.replace("\r\n", "\n")
    spec_changed = False
    if '"rinex2_compat.py"' not in spec_text and '(str(ROOT / "data_fetcher.py"), "."),' in spec_text:
        backup_once("installer/DEVS.spec")
        spec_text = spec_text.replace(
            '(str(ROOT / "data_fetcher.py"), "."),',
            '(str(ROOT / "data_fetcher.py"), "."),\n    (str(ROOT / "rinex2_compat.py"), "."),',
            1,
        )
        spec_changed = True
    if '"rinex2_compat"' not in spec_text and '    "data_fetcher",' in spec_text:
        backup_once("installer/DEVS.spec")
        spec_text = spec_text.replace(
            '    "data_fetcher",',
            '    "data_fetcher",\n    "rinex2_compat",',
            1,
        )
        spec_changed = True
    if spec_changed:
        spec_path.write_bytes(spec_text.replace("\n", spec_eol).encode("utf-8"))
        print("[OK] Added rinex2_compat.py to installer/DEVS.spec")
    else:
        print("[SKIP] installer/DEVS.spec already includes rinex2_compat.py")

for fn in ("rinex2_compat.py", "tec_processor.py", "data_fetcher.py"):
    py_compile.compile(str(root / fn), doraise=True)
    print(f"[OK] Syntax valid: {fn}")
if app_path.is_file():
    py_compile.compile(str(app_path), doraise=True)
    print("[OK] Syntax valid: app.py")