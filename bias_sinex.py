"""Bias-SINEX 1.00 reader and automatic satellite DCB/OSB resolver for GPS L1/L2."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import math
from pathlib import Path
import re

_EPOCH_RE = re.compile(r"^(\d{2,4}):(\d{3}):(\d{5})$")
_OBS_RE = re.compile(r"^[CL][1-9][A-Z]$")
_PRN_RE = re.compile(r"^[GREJC]\d{2}$")


def _parse_epoch(token: str) -> datetime | None:
    m = _EPOCH_RE.match(token.strip())
    if not m:
        return None
    year_s, doy_s, sod_s = m.groups()
    year, doy, sod = int(year_s), int(doy_s), int(sod_s)
    if year == 0 and doy == 0:
        return None
    if len(year_s) == 2:
        year = 2000 + year if year < 80 else 1900 + year
    return datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=doy - 1, seconds=sod)


def _covers(start_dt: datetime | None, end_dt: datetime | None, target_dt: datetime | None) -> bool:
    if target_dt is None:
        return True
    if start_dt is not None and target_dt < start_dt:
        return False
    if end_dt is not None and target_dt > end_dt:
        return False
    return True


def parse_bias_sinex_text(
    text: str,
    *,
    target_dt: datetime | None = None,
    source_name: str = "",
    fingerprint: str = "",
) -> dict:
    """Parse satellite-only code OSB and DSB entries (in ns) from Bias-SINEX 1.00 text.

    Supports both 2-digit and 4-digit year epoch formats and ignores station-specific rows
    and carrier-phase biases. When overlapping records cover target_dt, the shortest
    validity window (e.g., daily over weekly/monthly) wins.
    """
    osb: dict[str, dict[str, float]] = {}
    dsb: dict[str, dict[tuple[str, str], float]] = {}
    osb_span: dict[tuple[str, str], float] = {}
    dsb_span: dict[tuple[str, str, str], float] = {}
    in_block = False

    for raw in text.splitlines():
        if raw.startswith("+BIAS/SOLUTION"):
            in_block = True
            continue
        if raw.startswith("-BIAS/SOLUTION"):
            in_block = False
            continue
        if not in_block or not raw.strip() or raw.startswith(("*", "-")):
            continue

        parts = raw.split()
        if len(parts) < 8 or parts[0] not in ("OSB", "DSB"):
            continue
        bias_type = parts[0]
        prn = parts[2]
        if not _PRN_RE.match(prn):
            continue

        ep_i = None
        for idx in range(3, min(len(parts), 8)):
            if _EPOCH_RE.match(parts[idx]):
                ep_i = idx
                break
        if ep_i is None or ep_i + 3 >= len(parts):
            continue

        # Strip SINEX dash-only placeholders; any remaining station token increases len(mid)
        # beyond the satellite-only count (1 for OSB, 2 for DSB) and is skipped.
        mid = [tok for tok in parts[3:ep_i] if not (tok and set(tok) <= {"-"})]
        unit = parts[ep_i + 2].lower()
        if unit != "ns":
            continue

        val_text = parts[ep_i + 3].replace("D", "E").replace("d", "e")
        try:
            val = float(val_text)
        except ValueError:
            continue
        if not math.isfinite(val):
            continue

        start_dt = _parse_epoch(parts[ep_i])
        end_dt = _parse_epoch(parts[ep_i + 1])
        if not _covers(start_dt, end_dt, target_dt):
            continue
        span_s = (end_dt - start_dt).total_seconds() if (start_dt and end_dt) else math.inf

        if bias_type == "OSB":
            if len(mid) != 1 or not _OBS_RE.match(mid[0]) or not mid[0].startswith("C"):
                continue
            obs1 = mid[0]
            key = (prn, obs1)
            if span_s < osb_span.get(key, math.inf):
                osb_span[key] = span_s
                osb.setdefault(prn, {})[obs1] = val
        else:
            if len(mid) != 2:
                continue
            obs1, obs2 = mid
            if not (_OBS_RE.match(obs1) and _OBS_RE.match(obs2)):
                continue
            if not (obs1.startswith("C") and obs2.startswith("C")):
                continue
            key = (prn, obs1, obs2)
            if span_s < dsb_span.get(key, math.inf):
                dsb_span[key] = span_s
                dsb.setdefault(prn, {})[(obs1, obs2)] = val

    return {
        "osb": osb,
        "dsb": dsb,
        "source_name": source_name,
        "fingerprint": fingerprint,
    }


def load_bias_file(path: Path | str, *, target_dt: datetime | None = None) -> dict:
    """Load a plain or gzip-compressed Bias-SINEX (.BIA/.BSX/.gz) file."""
    p = Path(path)
    raw = p.read_bytes()
    fp = hashlib.sha256(raw).hexdigest()[:10]
    if p.suffix.lower() == ".gz":
        text = gzip.decompress(raw).decode("latin-1", errors="replace")
    else:
        text = raw.decode("latin-1", errors="replace")
    return parse_bias_sinex_text(text, target_dt=target_dt, source_name=p.name, fingerprint=fp)


def resolve_pair_dcb_ns(table: dict | None, sv: str, c1_code: str, c2_code: str) -> tuple[float | None, str]:
    """Return satellite DCB(c1 - c2) in ns from OSB or DSB (direct, flipped, or chained)."""
    if not table:
        return None, ""
    sv_osb = table.get("osb", {}).get(sv, {})
    if c1_code in sv_osb and c2_code in sv_osb:
        return float(sv_osb[c1_code] - sv_osb[c2_code]), "OSB"

    sv_dsb = table.get("dsb", {}).get(sv, {})
    if (c1_code, c2_code) in sv_dsb:
        return float(sv_dsb[(c1_code, c2_code)]), "DSB"
    if (c2_code, c1_code) in sv_dsb:
        return float(-sv_dsb[(c2_code, c1_code)]), "DSB"

    adj: dict[str, list[tuple[str, float]]] = {}
    for (a, b), val in sv_dsb.items():
        v = float(val)
        adj.setdefault(a, []).append((b, v))
        adj.setdefault(b, []).append((a, -v))

    if c1_code in adj:
        q: deque[tuple[str, float]] = deque([(c1_code, 0.0)])
        seen = {c1_code}
        while q:
            node, total = q.popleft()
            for nxt, w in adj.get(node, ()):
                if nxt == c2_code:
                    return float(total + w), "DSB-chain"
                if nxt not in seen:
                    seen.add(nxt)
                    q.append((nxt, total + w))
    return None, ""


def resolve_all_sv(
    table: dict | None,
    unique_sv: list[str],
    c1_code: str,
    c2_code: str,
) -> tuple[dict[str, float], list[str], set[str]]:
    """Resolve satellite DCB(c1 - c2) for every observed PRN; report missing PRNs and tags."""
    resolved: dict[str, float] = {}
    missing: list[str] = []
    tags: set[str] = set()
    for sv in unique_sv:
        val, tag = resolve_pair_dcb_ns(table, sv, c1_code, c2_code)
        if val is not None and math.isfinite(val):
            resolved[sv] = val
            tags.add(tag)
        else:
            missing.append(sv)
    return resolved, missing, tags