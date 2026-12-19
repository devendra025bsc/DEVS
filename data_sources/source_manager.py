"""
source_manager.py -- provider registry, validated downloads, download history.

Only endpoints that were verified (documentation / archive listings, or that DEVS already uses successfully) are
registered as IMPLEMENTED.  Providers whose public endpoints could not be verified are registered as
NOT_IMPLEMENTED with the reason, and can still be used through the manual-URL path (generic validated download).
Nothing here invents a URL.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

import data_fetcher as dfx

HISTORY_FILE = dfx.CACHE_DIR / "download_history.jsonl"
_LOCK = threading.Lock()
IMPLEMENTED, NOT_IMPLEMENTED = "implemented", "not_implemented"


@dataclass
class Provider:
    key: str
    name: str
    portal: str
    status: str
    products: dict = field(default_factory=dict)       # product -> description of what is wired
    needs_auth: bool = False
    note: str = ""


REGISTRY = {
    "GPS_TEC": Provider("GPS_TEC", "GPS_TEC local files", "offline://gps-tec", IMPLEMENTED,
                        {".CMN": "Native parser: per-PRN UT, geometry, STEC/VTEC and optional S4",
                         ".STD": "Native parser: station-level UT mean VTEC and standard deviation",
                         ".ini": "Reads sectioned or legacy GPS_TEC.ini / DEVS.ini settings"},
                        needs_auth=False, note="Offline local source; no account or network access required."),
    "CDDIS": Provider("CDDIS", "NASA CDDIS", "https://cddis.nasa.gov/", IMPLEMENTED,
                      {"RINEX3 daily obs": "gnss/data/daily/YYYY/DDD/YYd/",
                       "broadcast nav (BRDC)": "gnss/data/daily/YYYY/DDD/YYp/",
                       "IONEX GIM": "gnss/products/ionex/YYYY/DDD/"},
                      needs_auth=True, note="Requires NASA Earthdata username and password. Credentials are session-only."),
    "BKG": Provider("BKG", "BKG IGS data centre", "https://igs.bkg.bund.de/", IMPLEMENTED,
                    {"RINEX3 daily obs": "root_ftp/IGS/obs/YYYY/DDD/",
                     "broadcast nav (BRDC)": "root_ftp/IGS/BRDC/YYYY/DDD/"},
                    needs_auth=False, note="Open HTTPS access. NTRIP real-time streams are not part of this adapter."),
    "CODE": Provider("CODE", "CODE / AIUB", "https://www.aiub.unibe.ch/", IMPLEMENTED,
                     {"satellite DCB": "Monthly P1P2YYMM.DCB.Z product",
                      "IONEX GIM": "CODE final/rapid global ionosphere maps"},
                     needs_auth=False, note="Products adapter: DCB and IONEX. CODE is not a station RINEX observation archive."),
    "IGN": Provider("IGN", "IGN France (RGP / IGS)", "https://rgpdata.ign.fr/", IMPLEMENTED,
                    {"RINEX3 observations": "RGP data_v3/YYYY/DDD/data_30 (daily or hourly files)",
                     "GPS navigation": "RGP directory navigation files, daily when available or assembled from hourly files"},
                    needs_auth=False, note="Public HTTPS archive. Anonymous email may be supplied if the server requests it; hourly RINEX files are merged by DEVS."),
    "EARTHSCOPE": Provider("EARTHSCOPE", "EarthScope Consortium", "https://data.earthscope.org/", IMPLEMENTED,
                           {"RINEX3 observations": "archive/gnss/rinex3/obs/YYYY/DDD (daily/hourly where listed)",
                            "RINEX3 navigation": "archive/gnss/rinex3/nav/YYYY/DDD"},
                           needs_auth=True, note="Uses an EarthScope Bearer access token. Token-based authentication is required for archive downloads from 15 Dec 2026; tokens typically expire after 24 hours."),
    "SOPAC": Provider("SOPAC", "SOPAC (Scripps)", "https://sopac.ucsd.edu/", IMPLEMENTED,
                      {"RINEX2 observations": "Legacy daily station files (compressed .Z/.gz and Hatanaka .d supported)",
                       "GPS navigation": "Legacy daily broadcast navigation files"},
                      needs_auth=True, note="Anonymous archive login: username 'anonymous' and your email address as password. Availability depends on archive retention."),
}


def record(provider, product, status, *, date=None, station=None, url=None, path=None, nbytes=None, message=""):
    row = {"ts": dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"), "provider": provider, "product": product, "date": str(date) if date else "",
           "station": station or "", "status": status, "url": url or "", "path": str(path or ""), "bytes": nbytes, "message": message}
    with _LOCK:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(HISTORY_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    return row


def history(limit=500) -> pd.DataFrame:
    if not HISTORY_FILE.exists():
        return pd.DataFrame(columns=["ts", "provider", "product", "date", "station", "status", "url", "path", "bytes", "message"])
    rows = [json.loads(l) for l in HISTORY_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    return pd.DataFrame(rows).tail(limit)


def validate_file(path: Path, *, min_bytes=1024, kind=None) -> list[str]:
    """Size / completeness checks. gzip integrity is verified by reading to the end."""
    p = Path(path); problems = []
    if not p.exists():
        return ["file missing"]
    if p.stat().st_size < min_bytes:
        problems.append(f"file too small ({p.stat().st_size} B)")
    if p.suffix == ".gz":
        try:
            with gzip.open(p, "rb") as fh:
                while fh.read(1 << 20):
                    pass
        except (OSError, EOFError) as exc:
            problems.append(f"gzip corrupt/truncated: {exc}")
    if kind == "ionex" and not problems:
        from .ionex import read_ionex
        try:
            read_ionex(p)
        except Exception as exc:
            problems.append(f"IONEX unreadable: {exc}")
    return problems


def download_manual(url, dest_dir=None, *, kind=None, expected_sha256=None, earthdata=False, credential_id="default") -> Path:
    """Generic validated download of a user-supplied URL (HTTPS/HTTP only; resumable when the server supports Range)."""
    if not url.lower().startswith(("https://", "http://")):
        raise dfx.FetchError("only http(s) URLs are supported (FTP/FTPS endpoints must be provided by the source as HTTPS)")
    dest = Path(dest_dir or dfx.CACHE_DIR / "manual") / url.rstrip("/").rsplit("/", 1)[-1]
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not validate_file(dest, kind=kind):
        record("manual", kind or "file", "cached", url=url, path=dest, nbytes=dest.stat().st_size, message="already downloaded; skipped")
        return dest
    try:
        dfx._download(url, dest, dfx._session(earthdata=earthdata, credential_id=credential_id), force=True)
        problems = validate_file(dest, kind=kind)
        if expected_sha256 and hashlib.sha256(dest.read_bytes()).hexdigest().lower() != expected_sha256.lower():
            problems.append("sha256 mismatch")
        if problems:
            dest.unlink(missing_ok=True)
            raise dfx.FetchError("; ".join(problems))
        record("manual", kind or "file", "ok", url=url, path=dest, nbytes=dest.stat().st_size)
        return dest
    except dfx.FetchError as exc:
        record("manual", kind or "file", "failed", url=url, message=str(exc))
        raise


def gim_candidates(date, product="FIN", centre="COD"):
    """URLs to try for a GIM (long names verified). CDDIS first (listed archive), AIUB second."""
    d = pd.Timestamp(date)
    name = f"{centre}0OPS{product}_{d.year}{d.dayofyear:03d}0000_01D_01H_GIM.INX.gz"
    out = [("CDDIS", f"https://cddis.nasa.gov/archive/gnss/products/ionex/{d.year}/{d.dayofyear:03d}/{name}", True)]
    if centre == "COD":
        out.append(("CODE", f"https://www.aiub.unibe.ch/download/CODE/{d.year}/{name}", False))
    return name, out


def fetch_gim(date, product="FIN", centre="COD", credential_id="default"):
    """Download + validate + parse a GIM; tries each candidate, records every attempt. Returns the parsed dict."""
    from .ionex import read_ionex
    name, cands = gim_candidates(date, product, centre)
    last = None
    for prov, url, auth in cands:
        dest = dfx.CACHE_DIR / "ionex" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not (dest.exists() and not validate_file(dest, kind="ionex")):
                dfx._download(url, dest, dfx._session(earthdata=auth, credential_id=credential_id), force=True)
                bad = validate_file(dest, kind="ionex")
                if bad:
                    dest.unlink(missing_ok=True); raise dfx.FetchError("; ".join(bad))
            record(prov, "IONEX GIM", "ok", date=date, url=url, path=dest, nbytes=dest.stat().st_size)
            return read_ionex(dest, source=f"{centre} {product} via {prov}")
        except dfx.FetchError as exc:
            record(prov, "IONEX GIM", "failed", date=date, url=url, message=str(exc)); last = exc
    raise dfx.FetchError(f"GIM {name} unavailable from all candidate sources ({last})")
