"""
data_fetcher.py  --  DEVS network layer (all I/O, no science).

Design:
  Stage 1  list_stations()  -> reads *directory listings* + the IGS station catalogue only
                               (kilobytes; no RINEX is downloaded).
  Stage 2  download_rinex() / download_nav() / fetch_omni() ... on demand, cached on disk.

Sources
  * RINEX 3 daily obs : BKG open mirror of IGS (no login)  [default]
                        NASA CDDIS (needs Earthdata login: env EARTHDATA_USER / EARTHDATA_PASS)
  * Station metadata  : files.igs.org IGSNetwork.csv (+ bundled fallback table)
  * Space weather     : NASA SPDF OMNIWeb 1-min (SYM-H, AE, IMF Bz, Vsw) + OMNI2 hourly (Kp, Dst)
  * Ionosonde         : GIRO/DIDBase (optional; foF2, hmF2)
  * Satellite DCB     : CODE (AIUB) monthly P1-P2 files (optional but strongly recommended)

Every call has timeouts, retries with back-off and raises FetchError with a readable
message, so the UI can show it and carry on with the remaining stations.
"""
from __future__ import annotations

import datetime as dt
import gzip
import io
import json
import logging
import os
import re
import shutil
import time
import threading
import uuid
import hashlib
from pathlib import Path
from filelock import FileLock, Timeout as FileLockTimeout
from urllib.parse import urlparse

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger("devs.fetch")

CACHE_DIR = Path(os.environ.get("DEVS_CACHE", Path.home() / ".devs_cache"))
for _s in ("rinex", "nav", "dcb", "omni", "meta", "processed", "misc"):
    (CACHE_DIR / _s).mkdir(parents=True, exist_ok=True)

BKG_ROOT = "https://igs.bkg.bund.de/root_ftp/IGS"
CDDIS_ROOT = "https://cddis.nasa.gov/archive/gnss/data/daily"
EARTHSCOPE_ROOT = "https://data.earthscope.org/archive/gnss"
IGN_ROOT = "https://rgpdata.ign.fr/pub/data_v3"
SOPAC_ROOTS = ("https://sopac-ftp.ucsd.edu/pub/rinex", "http://garner.ucsd.edu/pub/rinex")
IGS_NETWORK_URLS = ("https://files.igs.org/pub/station/general/IGSNetwork.json",   # current catalogue (the old .csv was retired)
                    "https://files.igs.org/pub/station/general/IGSNetworkWithFormer.json")
OMNI_1MIN = "https://spdf.gsfc.nasa.gov/pub/data/omni/high_res_omni/monthly_1min/omni_min{ym}.asc"
OMNI2_HOURLY = "https://spdf.gsfc.nasa.gov/pub/data/omni/low_res_omni/omni2_{year}.dat"
# The modern AIUB file browser resolves these public product files under /download/CODE/YYYY/.
CODE_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1P2{yy}{mm}.DCB.Z"
CODE_P1C1_DCB = "https://www.aiub.unibe.ch/download/CODE/{year}/P1C1{yy}{mm}.DCB.Z"
CODE_OSB_URLS = (
    "https://www.aiub.unibe.ch/download/CODE/{year}/COD0OPSFIN_{year}{doy:03d}0000_01D_01D_OSB.BIA.gz",
    "https://www.aiub.unibe.ch/download/CODE/{year}/COD0MGXFIN_{year}{doy:03d}0000_01D_01D_OSB.BIA.gz",
)
GIRO_DIDB = "https://lgdc.uml.edu/common/DIDBGetValues"


class FetchError(RuntimeError):
    """Any recoverable network / parsing problem. Message is safe to show to the user."""


# ----------------------------------------------------------------------------
# HTTP plumbing
# ----------------------------------------------------------------------------
class _EarthdataSession(requests.Session):
    """Keeps the Authorization header across the redirect to urs.earthdata.nasa.gov (NASA's recipe)."""
    AUTH_HOST = "urs.earthdata.nasa.gov"

    def rebuild_auth(self, prepared_request, response):
        h = prepared_request.headers
        if "Authorization" in h:
            a, b = urlparse(response.request.url).hostname, urlparse(prepared_request.url).hostname
            if a != b and b != self.AUTH_HOST and a != self.AUTH_HOST:
                del h["Authorization"]


# Credentials are keyed by the Streamlit session ID supplied by the UI. They are
# memory-only and intentionally never written to DEVS.ini, JSON, logs, or cache.
# A default scope remains for backwards compatibility with scripts/environment variables.
_EARTHDATA = {"user": None, "pass": None}
_PROVIDER_CREDENTIALS: dict[str, dict[str, dict[str, str | None]]] = {}
_CREDENTIALS_LOCK = threading.RLock()


def set_provider_credentials(provider, *, credential_id="default", username=None, password=None, token=None, email=None):
    """Store provider credentials in process memory, scoped to one DEVS UI session."""
    key = str(provider).strip().upper()
    cid = str(credential_id or "default")
    values = {"username": username or None, "password": password or None,
              "token": token or None, "email": email or None}
    with _CREDENTIALS_LOCK:
        if any(values.values()):
            _PROVIDER_CREDENTIALS.setdefault(cid, {})[key] = values
        else:
            _PROVIDER_CREDENTIALS.get(cid, {}).pop(key, None)
            if cid in _PROVIDER_CREDENTIALS and not _PROVIDER_CREDENTIALS[cid]:
                _PROVIDER_CREDENTIALS.pop(cid, None)
    _mem_listing.clear()
    with _LISTING_GUARD:
        _PROVIDER_LISTING_CACHE.clear()


def get_provider_credentials(provider, credential_id="default"):
    with _CREDENTIALS_LOCK:
        return dict(_PROVIDER_CREDENTIALS.get(str(credential_id or "default"), {}).get(str(provider).upper(), {}))


def set_earthdata_credentials(user, password, credential_id="default"):
    """Store NASA Earthdata login for this UI session; pass empty strings to clear."""
    key = str(credential_id or "default")
    with _CREDENTIALS_LOCK:
        if user or password:
            _PROVIDER_CREDENTIALS.setdefault(key, {})["CDDIS"] = {
                "username": user or None, "password": password or None, "token": None, "email": None}
        else:
            _PROVIDER_CREDENTIALS.get(key, {}).pop("CDDIS", None)
            if key in _PROVIDER_CREDENTIALS and not _PROVIDER_CREDENTIALS[key]:
                _PROVIDER_CREDENTIALS.pop(key, None)
        if key == "default":
            _EARTHDATA["user"], _EARTHDATA["pass"] = (user or None), (password or None)
    _mem_listing.clear()
    with _LISTING_GUARD:
        _PROVIDER_LISTING_CACHE.clear()


def set_earthscope_token(token, credential_id="default"):
    set_provider_credentials("EARTHSCOPE", credential_id=credential_id, token=token)


def test_earthdata_login(d, credential_id="default") -> str:
    """Try one CDDIS directory listing; returns 'ok' or raises FetchError with the reason."""
    url, _ = _day_urls(d, "CDDIS")
    session = _session(earthdata=True, credential_id=credential_id)
    try:
        n = len(_OBS_RE.findall(_get(url, session).text))
    finally:
        session.close()
    if n == 0:
        raise FetchError("login accepted but no RINEX files listed (check the date, or accept the CDDIS EULA on your Earthdata profile)")
    return f"ok - {n} stations listed"


def _session(earthdata=False, provider=None, credential_id="default") -> requests.Session:
    provider_key = str(provider or ("CDDIS" if earthdata else "")).strip().upper()
    s = _EarthdataSession() if earthdata else requests.Session()
    retry = Retry(total=3, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET", "HEAD"))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = "DEVS/2.2 (GNSS/ionosphere research; provider adapter)"
    creds = get_provider_credentials(provider_key, credential_id) if provider_key else {}
    if earthdata or provider_key == "CDDIS":
        # Legacy globals/environment variables are only consulted by the default
        # non-UI scope. Streamlit sessions must never inherit another session's login.
        legacy_scope = str(credential_id or "default") == "default"
        u = creds.get("username") or (_EARTHDATA["user"] if legacy_scope else None) or (os.environ.get("EARTHDATA_USER") if legacy_scope else None)
        p = creds.get("password") or (_EARTHDATA["pass"] if legacy_scope else None) or (os.environ.get("EARTHDATA_PASS") if legacy_scope else None)
        if not (u and p):
            raise FetchError("CDDIS requires a NASA Earthdata username and password. Open Data-server credentials to enter them.")
        s.auth = (u, p)
    elif provider_key == "EARTHSCOPE":
        legacy_scope = str(credential_id or "default") == "default"
        token = creds.get("token") or (os.environ.get("EARTHSCOPE_TOKEN") if legacy_scope else None)
        if token:
            s.headers["Authorization"] = f"Bearer {token.strip()}"
        # Anonymous listing/downloads may work until the archive-wide auth deadline;
        # the server will return a clear 401/403 once authentication is enforced.
    elif provider_key in {"IGN", "SOPAC"}:
        legacy_scope = str(credential_id or "default") == "default"
        email = creds.get("email") or (os.environ.get(f"DEVS_{provider_key}_EMAIL") if legacy_scope else None)
        # Both archives document anonymous archive credentials (user=anonymous,
        # password=email). IGN's HTTPS archive may allow unauthenticated read access;
        # SOPAC explicitly asks anonymous clients to supply an email address.
        if email:
            s.auth = ("anonymous", email)
        elif provider_key == "SOPAC":
            s.close()
            raise FetchError("SOPAC requires an email address for anonymous archive access. Open Data-server credentials and enter your email.")
    return s


def _get(url, session=None, timeout=(10, 90), stream=False) -> requests.Response:
    s = session or _session()
    try:
        r = s.get(url, timeout=timeout, stream=stream)
    except requests.exceptions.Timeout as exc:
        raise FetchError(f"timeout contacting {urlparse(url).netloc}: {exc}") from exc
    except requests.exceptions.SSLError as exc:
        raise FetchError(f"TLS error contacting {urlparse(url).netloc}: {exc}") from exc
    except requests.exceptions.RequestException as exc:  # includes ConnectionError / blocked CORS-like proxies
        raise FetchError(f"network error for {url}: {type(exc).__name__}: {exc}") from exc
    if r.status_code == 404:
        r.close(); raise FetchError(f"not found (404): {url}")
    if r.status_code in (401, 403):
        r.close(); raise FetchError(f"access denied ({r.status_code}) for {url} - check credentials")
    if r.status_code >= 400:
        code = r.status_code; r.close(); raise FetchError(f"HTTP {code} for {url}")
    return r


def _unique_part_path(dest: Path) -> Path:
    """Return a per-attempt temporary path; safe when several workers download together."""
    return dest.with_name(
        f"{dest.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.part"
    )


def _windows_safe_unlink(path: Path, attempts: int = 5) -> None:
    """Best-effort cleanup; Windows scanners may briefly hold a just-written file."""
    for i in range(attempts):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if i == attempts - 1:
                log.warning("could not remove temporary file yet (it may be locked): %s", path)
                return
            time.sleep(0.25 * (i + 1))
        except FileNotFoundError:
            return


def _replace_with_retry(src: Path, dst: Path, attempts: int = 6) -> None:
    """Retry atomic rename when Windows/antivirus briefly locks the source or destination."""
    last = None
    for i in range(attempts):
        try:
            src.replace(dst)
            return
        except PermissionError as exc:
            last = exc
            if i == attempts - 1:
                break
            time.sleep(0.3 * (i + 1))
    raise FetchError(
        f"Windows temporarily locked the downloaded file while saving {dst.name}; "
        f"close programs using the cache and retry. ({last})"
    ) from last


def _download(url, dest: Path, session=None, force=False) -> Path:
    """Cross-process locked, validated, atomic download with unique temporary files."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(dest) + ".lock", timeout=300)
    own_session = session is None
    sess = session or _session()
    try:
        with lock:
            if not force and dest.exists() and dest.stat().st_size > 0:
                return dest
            last_error = None
            for attempt in range(1, 4):
                tmp = _unique_part_path(dest)
                response = None
                try:
                    response = _get(url, sess, timeout=(15, 120), stream=True)
                    expected = response.headers.get("Content-Length")
                    written = 0
                    with open(tmp, "xb") as fh:
                        for chunk in response.iter_content(1 << 20):
                            if chunk:
                                fh.write(chunk)
                                written += len(chunk)
                        fh.flush()
                        os.fsync(fh.fileno())
                    response.close()
                    response = None
                    if written == 0 or not tmp.exists() or tmp.stat().st_size != written:
                        raise FetchError(f"empty or incomplete download from {url}")
                    if expected and expected.isdigit() and written != int(expected):
                        raise FetchError(f"incomplete download from {url}: received {written} of {expected} bytes")
                    _replace_with_retry(tmp, dest)
                    return dest
                except (requests.exceptions.RequestException, OSError, FetchError) as exc:
                    last_error = exc
                    _windows_safe_unlink(tmp)
                    if attempt < 3:
                        delay = 2 ** (attempt - 1)
                        log.warning("download attempt %d/3 failed for %s: %s; retrying in %ds",
                                    attempt, url, exc, delay)
                        time.sleep(delay)
                finally:
                    if response is not None:
                        response.close()
            if isinstance(last_error, FetchError):
                raise last_error
            raise FetchError(
                f"download failed after 3 attempts for {url}: "
                f"{type(last_error).__name__ if last_error else 'unknown error'}: {last_error}"
            ) from last_error
    except FileLockTimeout as exc:
        raise FetchError(f"timed out waiting for another DEVS task to finish using {dest.name}") from exc
    finally:
        if own_session:
            sess.close()


def doy(d) -> int:
    return pd.Timestamp(d).dayofyear


def daterange(start, end):
    return [d.date() for d in pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D")]


# ----------------------------------------------------------------------------
# Stage 1: station discovery (metadata only)
# ----------------------------------------------------------------------------
_OBS_RE = re.compile(r"([A-Z0-9]{4}\d{2}[A-Z]{3}_[RS]_\d{11}_01D_(?:30S|15S|10S|05S|01S)_MO\.(?:crx|rnx)\.gz)", re.I)
_RINEX3_OBS_RE = re.compile(r"([A-Z0-9]{4}\d{2}[A-Z]{3}_[RS]_\d{11}_(?:01D|01H)_(?:30S|15S|10S|05S|01S)_MO\.(?:crx|rnx)\.gz)", re.I)
_NAV_RE = re.compile(r"(BRDC00IGS_R_\d{11}_01D_MN\.rnx\.gz|BRDM00DLR_S_\d{11}_01D_MN\.rnx\.gz)", re.I)
_RINEX3_NAV_RE = re.compile(r"([A-Z0-9]{4}\d{2}[A-Z]{3}_[RS]_\d{11}_(?:01D|01H)_[A-Z]{2}\.rnx\.gz|BRDC[A-Z0-9]{5}_[RS]_\d{11}_01D_MN\.rnx\.gz|BRDM[A-Z0-9]{5}_[RS]_\d{11}_01D_MN\.rnx\.gz)", re.I)
_SOPAC_OBS_RE = re.compile(r"^([A-Z0-9]{4})(\d{3})0\.(\d{2})[od](?:\.(?:Z|gz))?$", re.I)
_SOPAC_NAV_RE = re.compile(r"^([A-Z0-9]{4})(\d{3})0\.(\d{2})n(?:\.(?:Z|gz))?$", re.I)
_mem_listing: dict = {}
_LISTING_GUARD = threading.RLock()
_PROVIDER_LISTING_CACHE: dict[tuple[str, str], list[str]] = {}


def _day_urls(d, source):
    d = pd.Timestamp(d); y, n = d.year, d.dayofyear
    source = str(source).upper()
    if source == "BKG":
        return f"{BKG_ROOT}/obs/{y}/{n:03d}/", f"{BKG_ROOT}/BRDC/{y}/{n:03d}/"
    return f"{CDDIS_ROOT}/{y}/{n:03d}/{y % 100:02d}d/", f"{CDDIS_ROOT}/{y}/{n:03d}/{y % 100:02d}p/"


def _listing(url, source, regex, tag, d, credential_id="default"):
    key = (url, tag)
    cache = CACHE_DIR / "meta" / f"ls_{source}_{tag}_{pd.Timestamp(d):%Y%j}.json"
    with _LISTING_GUARD:
        if key in _mem_listing:
            return _mem_listing[key]
        lock = FileLock(str(cache) + ".lock", timeout=180)
        try:
            with lock:
                recent = (pd.Timestamp.utcnow().tz_localize(None) - pd.Timestamp(d)).days < 3
                if cache.exists() and not recent:
                    names = json.loads(cache.read_text())
                else:
                    sess = _session(earthdata=(source == "CDDIS"), provider=source, credential_id=credential_id)
                    try:
                        response = _get(url, sess)
                        try:
                            names = sorted(set(regex.findall(response.text)))
                        finally:
                            response.close()
                    finally:
                        sess.close()
                    if not recent:
                        tmp = _unique_part_path(cache)
                        try:
                            tmp.write_text(json.dumps(names))
                            _replace_with_retry(tmp, cache)
                        finally:
                            _windows_safe_unlink(tmp)
        except FileLockTimeout as exc:
            raise FetchError(f"timed out waiting for directory listing cache {cache.name}") from exc
        _mem_listing[key] = names
        return names


def _href_names(html_text: str) -> list[str]:
    """Extract safe basenames from Apache-style directory listings."""
    from html import unescape
    from urllib.parse import unquote, urlsplit
    found = set()
    for href in re.findall(r"href\s*=\s*['\"]([^'\"]+)['\"]", html_text, flags=re.I):
        value = unquote(unescape(href)).split("?", 1)[0].split("#", 1)[0].rstrip("/")
        name = urlsplit(value).path.rsplit("/", 1)[-1]
        if name and name not in {".", ".."}:
            found.add(name)
    # Some simple server pages render names as text as well as hrefs.
    found.update(re.findall(r"[A-Z0-9]{4}\d{2}[A-Z]{3}_[RS]_\d{11}_(?:01D|01H)_[A-Z0-9]+_[A-Z]{2}\.(?:crx|rnx)\.gz", html_text, flags=re.I))
    found.update(re.findall(r"[A-Z0-9]{4}\d{3}0\.\d{2}[odn](?:\.(?:Z|gz))?", html_text, flags=re.I))
    return sorted(found)


def _provider_dir_names(url: str, provider: str, credential_id="default") -> list[str]:
    cache_key = (str(provider).upper(), url)
    with _LISTING_GUARD:
        if cache_key in _PROVIDER_LISTING_CACHE:
            return list(_PROVIDER_LISTING_CACHE[cache_key])
    session = _session(provider=provider, credential_id=credential_id)
    try:
        response = _get(url, session)
        try:
            names = _href_names(response.text)
        finally:
            response.close()
    finally:
        session.close()
    with _LISTING_GUARD:
        _PROVIDER_LISTING_CACHE[cache_key] = list(names)
    return names


def _ign_directory(d):
    d = pd.Timestamp(d)
    return f"{IGN_ROOT}/{d.year}/{d.dayofyear:03d}/data_30/"


def _earthscope_directory(d, kind="obs"):
    d = pd.Timestamp(d)
    y, doy_ = d.year, d.dayofyear
    if kind == "obs":
        return [f"{EARTHSCOPE_ROOT}/rinex3/obs/{y}/{doy_:03d}/",
                f"{EARTHSCOPE_ROOT}/data/daily/rinex3/obs/{y}/{doy_:03d}/",
                f"{EARTHSCOPE_ROOT}/rinex/obs/{y}/{doy_:03d}/"]
    return [f"{EARTHSCOPE_ROOT}/rinex3/nav/{y}/{doy_:03d}/",
            f"{EARTHSCOPE_ROOT}/data/daily/rinex3/nav/{y}/{doy_:03d}/",
            f"{EARTHSCOPE_ROOT}/rinex/nav/{y}/{doy_:03d}/"]


def _earthscope_names(d, kind="obs", credential_id="default"):
    errs = []
    for url in _earthscope_directory(d, kind):
        try:
            names = _provider_dir_names(url, "EARTHSCOPE", credential_id)
            if names:
                return url, names
        except FetchError as exc:
            errs.append(str(exc))
    if errs:
        raise FetchError("EarthScope archive listing failed: " + " | ".join(errs[:2]))
    raise FetchError(f"EarthScope has no {kind} listing for {pd.Timestamp(d):%Y-%m-%d}")


def _ign_obs_names(d, credential_id="default"):
    url = _ign_directory(d)
    names = _provider_dir_names(url, "IGN", credential_id)
    return url, [n for n in names if _RINEX3_OBS_RE.fullmatch(n)]


def _sopac_filename_matches_day(name: str, d, kind="obs") -> bool:
    """Validate the DOY and two-digit year in a legacy SOPAC RINEX-2 name."""
    pattern = _SOPAC_OBS_RE if kind == "obs" else _SOPAC_NAV_RE
    match = pattern.fullmatch(str(name))
    if not match:
        return False
    stamp = pd.Timestamp(d)
    return int(match.group(2)) == stamp.dayofyear and int(match.group(3)) == (stamp.year % 100)


def _sopac_day_listing(d, credential_id="default"):
    stamp = pd.Timestamp(d)
    errs = []
    for root in SOPAC_ROOTS:
        url = f"{root}/{stamp.year}/{stamp.dayofyear:03d}/"
        try:
            names = _provider_dir_names(url, "SOPAC", credential_id)
            if names:
                return url, names
        except FetchError as exc:
            errs.append(str(exc))
    raise FetchError("SOPAC archive could not be listed. Enter an email for anonymous access and check archive availability. " + " | ".join(errs[:2]))


def list_remote_obs(d, source="BKG", credential_id="default") -> dict:
    """Return station-to-file map from an IGS/RGP/SOPAC archive for one UTC day.

    IGN supplies hourly RINEX-3 data; its station entry points to the first file,
    while download_rinex() gathers and merges that station's complete daily set.
    SOPAC is a legacy RINEX-2 archive. BKG and CDDIS retain their daily RINEX-3 path.
    """
    source = str(source).upper()
    if source == "IGN":
        _, names = _ign_obs_names(d, credential_id)
        names = sorted(names)
        return {n[:4].upper(): n for n in names}
    if source == "EARTHSCOPE":
        _, names = _earthscope_names(d, "obs", credential_id)
        obs = [n for n in names if _RINEX3_OBS_RE.fullmatch(n)]
        if not obs:
            raise FetchError(f"EarthScope has no supported RINEX-3 observation files for {pd.Timestamp(d):%Y-%m-%d}")
        return {n[:4].upper(): n for n in sorted(obs)}
    if source == "SOPAC":
        _, names = _sopac_day_listing(d, credential_id)
        stamp = pd.Timestamp(d)
        out = {}
        for n in names:
            m = _SOPAC_OBS_RE.fullmatch(n)
            if m and _sopac_filename_matches_day(n, stamp, "obs"):
                out[m.group(1).upper()] = n
        if not out:
            raise FetchError(f"SOPAC has no supported daily RINEX-2 observation files for {stamp:%Y-%m-%d}")
        return out
    url, _ = _day_urls(d, source)
    names = _listing(url, source, _OBS_RE, "obs", d, credential_id=credential_id)
    return {n[:4].upper(): n for n in names}


# small offline table so the app still works when the catalogue cannot be fetched (approximate)
_FALLBACK = {
    "BRUX": ("Brussels", "BEL", 50.80, 4.36), "ALGO": ("Algonquin Park", "CAN", 45.96, -78.07),
    "ACRG": ("Accra", "GHA", 5.64, -0.21), "ADIS": ("Addis Ababa", "ETH", 9.03, 38.77),
    "ALIC": ("Alice Springs", "AUS", -23.67, 133.89), "AREQ": ("Arequipa", "PER", -16.47, -71.49),
    "CAS1": ("Casey", "ATA", -66.28, 110.52), "ARHT": ("Arrival Heights", "ATA", -77.84, 166.67),
    "KIRU": ("Kiruna", "SWE", 67.86, 20.97), "NYA2": ("Ny-Alesund", "NOR", 78.93, 11.87),
}


def _parse_igs_json(path) -> pd.DataFrame:
    """IGSNetwork.json: {"ABMF00GLP": {"CountryOrRegion":..,"Latitude":"16.262","Longitude":"-61.528","Height":..}, ...}"""
    data = json.loads(Path(path).read_text())
    rows = []
    for site9, v in data.items():
        try:
            rows.append(dict(code=site9[:4].upper(), name=site9, country=v.get("CountryOrRegion", ""),
                             lat=float(v["Latitude"]), lon=float(v["Longitude"]),
                             height=float(v.get("Height") or np.nan), last_data=v.get("LastData", "")))
        except (KeyError, ValueError, TypeError):
            continue                      # entry without usable coordinates
    if not rows:
        raise FetchError("IGS catalogue parsed but contained no stations")
    # a 4-char code can map to several monuments (e.g. AREG/AREQ are different codes, but BHR3/BHR4 share a site):
    # keep the entry with the most recent data
    return (pd.DataFrame(rows).sort_values("last_data", ascending=False)
            .drop_duplicates("code").sort_values("code").reset_index(drop=True))


def load_igs_network() -> pd.DataFrame:
    """IGS station catalogue -> DataFrame[code, name, country, lat, lon, height]. Never raises."""
    path = CACHE_DIR / "meta" / "IGSNetwork.json"
    try:
        if not path.exists() or time.time() - path.stat().st_mtime > 7 * 86400:
            last = None
            for url in IGS_NETWORK_URLS:
                try:
                    _download_force(url, path)
                    _parse_igs_json(path)          # validate before trusting the cache entry
                    last = None
                    break
                except (FetchError, ValueError) as exc:
                    path.unlink(missing_ok=True); last = exc
            if last:
                raise last
        return _parse_igs_json(path)
    except Exception as exc:
        log.warning("IGS catalogue unavailable (%s); using bundled fallback table (10 stations)", exc)
        return pd.DataFrame([dict(code=k, name=v[0], country=v[1], lat=v[2], lon=v[3], height=np.nan)
                             for k, v in _FALLBACK.items()])


def _download_force(url, dest):
    # Preserve the old cache until the replacement has downloaded completely.
    return _download(url, dest, force=True)


def list_stations(start, end, source="BKG", progress=None, credential_id="default") -> pd.DataFrame:
    """
    STAGE 1. Which stations have a daily RINEX file on *every/any* day in [start, end]?
    Only directory listings are fetched.  Returns DataFrame with one row per station:
    code, name, country, network, lat, lon, n_days, days_total.
    """
    days = daterange(start, end)
    counts: dict = {}
    errs = []
    for i, d in enumerate(days):
        try:
            for code in list_remote_obs(d, source, credential_id=credential_id):
                counts[code] = counts.get(code, 0) + 1
        except FetchError as exc:
            errs.append(f"{d}: {exc}")
        if progress:
            progress((i + 1) / len(days), f"listing {d}")
    if not counts:
        raise FetchError("no station files found for the requested dates. " + "; ".join(errs[:3]))
    df = pd.DataFrame({"code": list(counts), "n_days": list(counts.values())})
    df["days_total"] = len(days)
    df = df.merge(load_igs_network(), on="code", how="left")
    network_labels = {"BKG": "IGS/BKG", "CDDIS": "IGS/CDDIS", "IGN": "IGN RGP", "EARTHSCOPE": "EarthScope/NGF", "SOPAC": "SOPAC/CSRC"}
    df["network"] = network_labels.get(str(source).upper(), str(source))
    df["name"] = df["name"].fillna(df["code"])
    df.attrs["errors"] = errs
    return df.sort_values("code").reset_index(drop=True)


# ----------------------------------------------------------------------------
# Stage 2: heavy downloads
# ----------------------------------------------------------------------------
def _validate_gzip(path: Path) -> bool:
    """Read a gzip stream to EOF so CRC/truncation errors are detected before caching."""
    try:
        with gzip.open(path, "rb") as fh:
            while fh.read(1 << 20):
                pass
        return True
    except (OSError, EOFError, gzip.BadGzipFile):
        return False


def _gzip_marker_path(path: Path) -> Path:
    return path.with_name(path.name + ".gzip-ok.json")


def _gzip_validation_is_current(path: Path, marker: Path) -> bool:
    """Avoid decompressing multi-megabyte cached archives on every application run."""
    try:
        stat = path.stat()
        record = json.loads(marker.read_text(encoding="utf-8"))
        return (record.get("size") == stat.st_size and
                record.get("mtime_ns") == stat.st_mtime_ns and stat.st_size > 0)
    except (OSError, ValueError, TypeError):
        return False


def _write_gzip_marker(path: Path, marker: Path) -> None:
    stat = path.stat()
    record = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    tmp = _unique_part_path(marker)
    try:
        with open(tmp, "x", encoding="utf-8") as fh:
            json.dump(record, fh)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp, marker)
    finally:
        _windows_safe_unlink(tmp)


def _download_gzip(url, dest: Path, session=None) -> Path:
    """Download gzip once, validate once, and reuse a verified cache without rescanning it."""
    path = _download(url, dest, session)
    marker = _gzip_marker_path(path)
    lock = FileLock(str(path) + ".gzipcheck.lock", timeout=300)
    try:
        with lock:
            if _gzip_validation_is_current(path, marker):
                return path
            if _validate_gzip(path):
                _write_gzip_marker(path, marker)
                return path
            _windows_safe_unlink(marker)
            # _download(force=True) preserves the old file until the new transfer completes.
            path = _download(url, dest, session, force=True)
            if not _validate_gzip(path):
                _windows_safe_unlink(marker)
                raise FetchError(f"server returned a corrupt or truncated gzip archive: {path.name}")
            _write_gzip_marker(path, marker)
            return path
    except FileLockTimeout as exc:
        raise FetchError(f"timed out validating cached gzip archive {path.name}") from exc


def _gunzip(src: Path, dst: Path) -> Path:
    """Validate and atomically decompress gzip data under a cross-process lock."""
    src, dst = Path(src), Path(dst)
    lock = FileLock(str(dst) + ".lock", timeout=300)
    try:
        with lock:
            if dst.exists() and dst.stat().st_size > 0 and _valid_rinex_text(dst):
                return dst
            if dst.exists():
                _windows_safe_unlink(dst)
            tmp = _unique_part_path(dst)
            try:
                with FileLock(str(src) + ".lock", timeout=300):
                    with gzip.open(src, "rb") as fi, open(tmp, "xb") as fo:
                        shutil.copyfileobj(fi, fo)
                        fo.flush(); os.fsync(fo.fileno())
                if not tmp.exists() or tmp.stat().st_size == 0:
                    raise FetchError(f"decompressed file is empty: {src.name}")
                _replace_with_retry(tmp, dst)
            except (OSError, EOFError, gzip.BadGzipFile) as exc:
                _windows_safe_unlink(tmp)
                try:
                    with FileLock(str(src) + ".lock", timeout=30):
                        _windows_safe_unlink(src)
                except Exception:
                    pass
                raise FetchError(f"corrupt gzip archive {src.name}: {exc}; cached copy invalidated") from exc
            finally:
                _windows_safe_unlink(tmp)
            return dst
    except FileLockTimeout as exc:
        raise FetchError(f"timed out waiting to decompress {dst.name}; another DEVS task may be using it") from exc



def _valid_rinex_text(path: Path) -> bool:
    """Quick structural check that a decompressed cache file is actually RINEX."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8192)
        return b"RINEX VERSION / TYPE" in head and len(head) >= 80
    except OSError:
        return False

def _download_rinex3_file(url_dir, name, provider, credential_id="default", category="rinex") -> Path:
    """Download and unpack one RINEX-3 .gz / Hatanaka .crx.gz file."""
    if category not in {"rinex", "nav"}:
        raise ValueError("category must be 'rinex' or 'nav'")
    target_dir = CACHE_DIR / category
    target_dir.mkdir(parents=True, exist_ok=True)
    session = _session(provider=provider, credential_id=credential_id)
    try:
        gz = _download_gzip(url_dir + name, target_dir / name, session)
    finally:
        session.close()
    if name.lower().endswith(".crx.gz"):
        import hatanaka
        out = target_dir / (name[:-7] + ".rnx")
        lock = FileLock(str(out) + ".lock", timeout=300)
        try:
            with lock:
                if out.exists() and _valid_rinex_text(out):
                    return out
                if out.exists():
                    _windows_safe_unlink(out)
                work = CACHE_DIR / "rinex" / f".hatanaka_{uuid.uuid4().hex}"
                work.mkdir(parents=True, exist_ok=False)
                try:
                    temp_gz = work / name
                    with FileLock(str(gz) + ".lock", timeout=300):
                        shutil.copy2(gz, temp_gz)
                    hatanaka.decompress_on_disk(temp_gz, delete=False)
                    temp_out = work / (name[:-7] + ".rnx")
                    if not temp_out.exists() or not _valid_rinex_text(temp_out):
                        raise FetchError(f"Hatanaka decompression produced invalid RINEX for {name}")
                    _replace_with_retry(temp_out, out)
                finally:
                    shutil.rmtree(work, ignore_errors=True)
        except FileLockTimeout as exc:
            raise FetchError(f"timed out waiting for RINEX decompression lock: {out.name}") from exc
        return out
    out = _gunzip(gz, target_dir / name[:-3])
    if not _valid_rinex_text(out):
        raise FetchError(f"decompressed file {out.name} is not valid RINEX text")
    return out


def _merge_rinex_files(paths, output: Path) -> Path:
    """Merge hourly RINEX-3 files while retaining one header and all epoch records."""
    paths = [Path(x) for x in paths]
    if not paths:
        raise FetchError("no hourly RINEX files were available to merge")
    lock = FileLock(str(output) + ".lock", timeout=300)
    try:
        with lock:
            if output.exists() and _valid_rinex_text(output) and output.stat().st_size > 1000:
                # The merge is deterministic by ordered source filenames; rebuild only when source set changes.
                manifest = output.with_suffix(output.suffix + ".sources")
                signature = "\n".join(f"{x.name}:{x.stat().st_size}:{x.stat().st_mtime_ns}" for x in paths)
                if manifest.exists() and manifest.read_text(encoding="utf-8") == signature:
                    return output
            header = None
            body = []
            for path in paths:
                text = path.read_text(encoding="latin-1", errors="replace").splitlines()
                try:
                    end_i = next(i for i, line in enumerate(text) if "END OF HEADER" in line)
                except StopIteration:
                    raise FetchError(f"RINEX file has no END OF HEADER: {path.name}")
                if header is None:
                    header = text[:end_i + 1]
                body.extend(text[end_i + 1:])
            if not header or not body:
                raise FetchError("hourly RINEX files contain no data records")
            tmp = _unique_part_path(output)
            try:
                with open(tmp, "x", encoding="ascii", errors="replace", newline="\n") as fh:
                    fh.write("\n".join(header + body) + "\n")
                    fh.flush(); os.fsync(fh.fileno())
                if not _valid_rinex_text(tmp):
                    raise FetchError("merged hourly data failed the RINEX header check")
                _replace_with_retry(tmp, output)
                manifest = output.with_suffix(output.suffix + ".sources")
                manifest.write_text("\n".join(f"{x.name}:{x.stat().st_size}:{x.stat().st_mtime_ns}" for x in paths), encoding="utf-8")
            finally:
                _windows_safe_unlink(tmp)
            return output
    except FileLockTimeout as exc:
        raise FetchError(f"timed out merging hourly RINEX files to {output.name}") from exc


def _download_legacy_v2_file(url, name, provider, credential_id="default", category="rinex") -> Path:
    """Download a legacy RINEX-2 file (.Z/.gz optional) and decode Hatanaka data."""
    if category not in {"rinex", "nav"}:
        raise ValueError("category must be 'rinex' or 'nav'")
    target_dir = CACHE_DIR / category
    target_dir.mkdir(parents=True, exist_ok=True)
    session = _session(provider=provider, credential_id=credential_id)
    try:
        if name.lower().endswith(".gz"):
            packed = _download_gzip(url, target_dir / name, session)
            plain = _gunzip(packed, target_dir / name[:-3])
        elif name.endswith(".Z") or name.endswith(".z"):
            packed = _download(url, target_dir / name, session)
            plain = _decompress_unix_compress_z(packed, target_dir / name[:-2])
        else:
            plain = _download(url, target_dir / name, session)
    finally:
        session.close()
    if plain.suffix.lower() == ".d":
        import hatanaka
        out = plain.with_name(plain.name[:-1] + "o")
        if out.exists() and _valid_rinex_text(out):
            return out
        work = target_dir / f".hatanaka_v2_{uuid.uuid4().hex}"
        work.mkdir(parents=True, exist_ok=False)
        try:
            copy = work / plain.name
            shutil.copy2(plain, copy)
            hatanaka.decompress_on_disk(copy, delete=False)
            result = work / (copy.name[:-1] + "o")
            if not result.exists() or not _valid_rinex_text(result):
                raise FetchError(f"Hatanaka decompression failed for legacy RINEX file {name}")
            _replace_with_retry(result, out)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return out
    if not _valid_rinex_text(plain):
        raise FetchError(f"downloaded legacy file {name} is not valid RINEX text")
    return plain


def _ign_nav_files(d, station, credential_id="default"):
    url = _ign_directory(d)
    names = _provider_dir_names(url, "IGN", credential_id)
    prefix = (str(station or "").upper()[:4])
    gps_nav = [n for n in names if n.upper().startswith(prefix) and re.search(r"_01H_GN\.rnx\.gz$", n, re.I)]
    if not gps_nav:
        # Some RGP days offer one common daily navigation file rather than per-station hourly files.
        gps_nav = [n for n in names if re.search(r"_01D_MN\.rnx\.gz$", n, re.I)]
    return url, sorted(gps_nav)


def _earthscope_nav_files(d, credential_id="default"):
    url, names = _earthscope_names(d, "nav", credential_id)
    selected = [n for n in names if _RINEX3_NAV_RE.fullmatch(n)]
    return url, sorted(selected)


def _sopac_nav_file(d, credential_id="default"):
    url, names = _sopac_day_listing(d, credential_id)
    stamp = pd.Timestamp(d)
    for n in sorted(names):
        if _sopac_filename_matches_day(n, stamp, "nav"):
            return url, n
    raise FetchError(f"SOPAC broadcast navigation file not found for {stamp:%Y-%m-%d}")


def download_rinex(code, d, source="BKG", credential_id="default") -> Path:
    """Download, validate and safely decompress one station-day RINEX file.

    BKG/CDDIS provide daily RINEX-3 files. IGN's verified RGP RINEX-3 archive
    currently exposes hourly files, which are merged into a day file. EarthScope
    supports daily or hourly RINEX-3. SOPAC provides legacy daily RINEX-2.
    """
    source = str(source).upper()
    if source == "IGN":
        url_dir, names = _ign_obs_names(d, credential_id)
        matches = [n for n in names if n[:4].upper() == str(code).upper()]
        if not matches:
            raise FetchError(f"{code}: no RGP RINEX-3 observation files on {pd.Timestamp(d):%Y-%m-%d}")
        daily = [n for n in matches if "_01D_" in n]
        if daily:
            return _download_rinex3_file(url_dir, sorted(daily)[0], "IGN", credential_id, category="rinex")
        hourly = sorted(n for n in matches if "_01H_" in n)
        paths = [_download_rinex3_file(url_dir, n, "IGN", credential_id) for n in hourly]
        out = CACHE_DIR / "rinex" / f"{str(code).upper()}_{pd.Timestamp(d):%Y%j}_IGN_merged.rnx"
        return _merge_rinex_files(paths, out)
    if source == "EARTHSCOPE":
        url_dir, names = _earthscope_names(d, "obs", credential_id)
        matches = [n for n in names if _RINEX3_OBS_RE.fullmatch(n) and n[:4].upper() == str(code).upper()]
        if not matches:
            raise FetchError(f"{code}: no EarthScope RINEX-3 observation file on {pd.Timestamp(d):%Y-%m-%d}")
        daily = [n for n in matches if "_01D_" in n]
        if daily:
            return _download_rinex3_file(url_dir, sorted(daily)[0], "EARTHSCOPE", credential_id)
        hourly = sorted(n for n in matches if "_01H_" in n)
        if not hourly:
            raise FetchError(f"{code}: EarthScope listing had no supported daily/hourly observation files")
        paths = [_download_rinex3_file(url_dir, n, "EARTHSCOPE", credential_id) for n in hourly]
        out = CACHE_DIR / "rinex" / f"{str(code).upper()}_{pd.Timestamp(d):%Y%j}_EARTHSCOPE_merged.rnx"
        return _merge_rinex_files(paths, out)
    if source == "SOPAC":
        url_dir, names = _sopac_day_listing(d, credential_id)
        stamp = pd.Timestamp(d)
        matches = [n for n in names if _SOPAC_OBS_RE.fullmatch(n) and n[:4].upper() == str(code).upper()
                   and _sopac_filename_matches_day(n, stamp, "obs")]
        if not matches:
            raise FetchError(f"{code}: no SOPAC daily RINEX-2 observation file on {stamp:%Y-%m-%d}")
        return _download_legacy_v2_file(url_dir + sorted(matches)[0], sorted(matches)[0], "SOPAC", credential_id)

    files = list_remote_obs(d, source, credential_id=credential_id)
    if code not in files:
        raise FetchError(f"{code}: no RINEX file on {pd.Timestamp(d):%Y-%m-%d} at {source}")
    name = files[code]
    url_dir, _ = _day_urls(d, source)
    session = _session(earthdata=(source == "CDDIS"), provider=source, credential_id=credential_id)
    try:
        gz = _download_gzip(url_dir + name, CACHE_DIR / "rinex" / name, session)
    finally:
        session.close()
    if name.endswith(".crx.gz"):
        import hatanaka
        out = CACHE_DIR / "rinex" / name.replace(".crx.gz", ".rnx")
        lock = FileLock(str(out) + ".lock", timeout=300)
        try:
            with lock:
                if out.exists() and _valid_rinex_text(out):
                    return out
                if out.exists():
                    _windows_safe_unlink(out)
                work = CACHE_DIR / "rinex" / f".hatanaka_{uuid.uuid4().hex}"
                work.mkdir(parents=True, exist_ok=False)
                try:
                    temp_gz = work / name
                    with FileLock(str(gz) + ".lock", timeout=300):
                        shutil.copy2(gz, temp_gz)
                    hatanaka.decompress_on_disk(temp_gz, delete=False)
                    temp_out = work / name.replace(".crx.gz", ".rnx")
                    if not temp_out.exists() or not _valid_rinex_text(temp_out):
                        raise FetchError(f"Hatanaka decompression produced an invalid RINEX file for {name}")
                    _replace_with_retry(temp_out, out)
                finally:
                    shutil.rmtree(work, ignore_errors=True)
        except FileLockTimeout as exc:
            raise FetchError(f"timed out waiting for RINEX decompression lock: {out.name}") from exc
        except FetchError:
            raise
        except Exception as exc:
            raise FetchError(f"{code}: Hatanaka decompression failed for {name}: {exc}") from exc
        return out
    out = _gunzip(gz, CACHE_DIR / "rinex" / name[:-3])
    if not _valid_rinex_text(out):
        raise FetchError(f"decompressed observation file {out.name} does not have a valid RINEX header")
    return out


def download_nav(d, source="BKG", station=None, credential_id="default") -> Path:
    """Download/assemble GPS broadcast navigation for a station-day."""
    source = str(source).upper()
    if source == "IGN":
        url_dir, names = _ign_nav_files(d, station, credential_id)
        if not names:
            raise FetchError(f"IGN RGP GPS navigation files unavailable for {pd.Timestamp(d):%Y-%m-%d} / {station}")
        daily = [n for n in names if "_01D_" in n]
        if daily:
            return _download_rinex3_file(url_dir, sorted(daily)[0], "IGN", credential_id, category="nav")
        paths = [_download_rinex3_file(url_dir, n, "IGN", credential_id, category="nav") for n in names]
        out = CACHE_DIR / "nav" / f"{str(station or 'RGP').upper()}_{pd.Timestamp(d):%Y%j}_IGN_nav.rnx"
        return _merge_rinex_files(paths, out)
    if source == "EARTHSCOPE":
        url_dir, names = _earthscope_nav_files(d, credential_id)
        if not names:
            raise FetchError(f"EarthScope GPS broadcast navigation unavailable for {pd.Timestamp(d):%Y-%m-%d}")
        candidates = [n for n in names if n.upper().startswith("BRDC") or n.upper().startswith("BRDM")]
        if not candidates:
            candidates = names
        direct = [n for n in candidates if "_01D_" in n]
        if direct:
            return _download_rinex3_file(url_dir, sorted(direct)[0], "EARTHSCOPE", credential_id, category="nav")
        paths = [_download_rinex3_file(url_dir, n, "EARTHSCOPE", credential_id, category="nav") for n in candidates]
        out = CACHE_DIR / "nav" / f"{pd.Timestamp(d):%Y%j}_EARTHSCOPE_nav.rnx"
        return _merge_rinex_files(paths, out)
    if source == "SOPAC":
        url_dir, name = _sopac_nav_file(d, credential_id)
        return _download_legacy_v2_file(url_dir + name, name, "SOPAC", credential_id, category="nav")

    _, nav_dir = _day_urls(d, source)
    names = _listing(nav_dir, source, _NAV_RE, "nav", d, credential_id=credential_id)
    if not names:
        raise FetchError(f"no broadcast navigation file for {pd.Timestamp(d):%Y-%m-%d}")
    name = names[0]
    session = _session(earthdata=(source == "CDDIS"), provider=source, credential_id=credential_id)
    try:
        gz = _download_gzip(nav_dir + name, CACHE_DIR / "nav" / name, session)
    finally:
        session.close()
    out = _gunzip(gz, CACHE_DIR / "nav" / name[:-3])
    if not _valid_rinex_text(out):
        raise FetchError(f"decompressed navigation file {out.name} does not have a valid RINEX header")
    return out


def _decompress_unix_compress_z(src: Path, dst: Path) -> Path:
    """Decompress a Unix .Z (LZW) file atomically under a per-target lock."""
    src, dst = Path(src), Path(dst)
    try:
        from unlzw3 import unlzw
    except ImportError as exc:
        raise FetchError("CODE DCB is .Z-compressed; install with: python -m pip install unlzw3") from exc
    lock = FileLock(str(dst) + ".lock", timeout=300)
    try:
        with lock:
            if dst.exists() and dst.stat().st_size > 0:
                return dst
            tmp = _unique_part_path(dst)
            try:
                raw = unlzw(src.read_bytes())
                if not raw:
                    raise FetchError(f"decompressed DCB file is empty: {src.name}")
                with open(tmp, "xb") as fh:
                    fh.write(raw); fh.flush(); os.fsync(fh.fileno())
                _replace_with_retry(tmp, dst)
            finally:
                _windows_safe_unlink(tmp)
            return dst
    except FileLockTimeout as exc:
        raise FetchError(f"timed out waiting to decompress {dst.name}") from exc


def _fetch_code_dcb_product(url_template: str, year, month, label: str) -> dict:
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
    return {}


# ----------------------------------------------------------------------------
# OMNIWeb
# ----------------------------------------------------------------------------
_OMNI_COLS = ["year", "doy", "hour", "minute", "id_imf", "id_sw", "n_imf", "n_sw", "pct_interp", "timeshift",
              "rms_ts", "rms_pf", "dt_obs", "b_mag", "bx_gse", "by_gse", "bz_gse", "by_gsm", "bz_gsm", "rms_b",
              "rms_bvec", "vsw", "vx", "vy", "vz", "np", "tp", "pdyn", "e_field", "beta", "mach_a", "x_gse",
              "y_gse", "z_gse", "bsn_x", "bsn_y", "bsn_z", "ae", "al", "au", "sym_d", "sym_h", "asy_d",
              "asy_h", "pc_n", "mach_ms"]
_OMNI_FILL = {"bz_gsm": 9999, "by_gsm": 9999, "b_mag": 9999, "vsw": 99999, "np": 999, "pdyn": 99,
              "ae": 99999, "al": 99999, "au": 99999, "sym_h": 99999, "asy_h": 99999}


def _omni_time(df):
    base = pd.to_datetime(df["year"].astype(int).astype(str), format="%Y")
    return base + pd.to_timedelta(df["doy"] - 1, "D") + pd.to_timedelta(df["hour"], "h") + pd.to_timedelta(df["minute"], "min")


def parse_omni_1min(text: str) -> pd.DataFrame:
    df = pd.read_csv(io.StringIO(text), sep=r"\s+", header=None, names=_OMNI_COLS, engine="python")
    df.index = pd.DatetimeIndex(_omni_time(df))
    for c, f in _OMNI_FILL.items():
        df.loc[df[c].abs() >= f * 0.99, c] = np.nan
    return df[["bz_gsm", "by_gsm", "vsw", "np", "pdyn", "ae", "al", "au", "sym_h", "asy_h"]]


def parse_omni2_hourly(text: str) -> pd.DataFrame:
    df = pd.read_csv(io.StringIO(text), sep=r"\s+", header=None, usecols=[0, 1, 2, 38, 40],
                     names=["year", "doy", "hour", "kp10", "dst"], engine="python")
    df["minute"] = 0
    df.index = pd.DatetimeIndex(_omni_time(df))
    df["kp"] = df.kp10.where(df.kp10 < 99) / 10.0
    df["dst"] = df.dst.where(df.dst.abs() < 99999)
    return df[["kp", "dst"]]


def _cached_text(url, name) -> str:
    p = CACHE_DIR / "omni" / name
    stale = p.exists() and "cur" in name and time.time() - p.stat().st_mtime > 6 * 3600   # recent months keep growing
    if not p.exists() or stale:
        _download_force(url, p)
    return p.read_text(errors="ignore")


def fetch_omni(start, end):
    """
    High-resolution OMNI for [start, end+1day): 1-min SYM-H, AE, IMF Bz, Vsw and (hourly, held) Kp, Dst.
    Returns (DataFrame, [warnings]); Kp/Dst failure is non-fatal.
    """
    t0, t1 = pd.Timestamp(start), pd.Timestamp(end) + pd.Timedelta(days=1)
    warns, parts = [], []
    now = pd.Timestamp.utcnow().tz_localize(None)
    for ym in pd.period_range(t0, t1 - pd.Timedelta(minutes=1), freq="M"):
        tag = "cur" if (now - ym.to_timestamp()).days < 62 else "old"
        try:
            parts.append(parse_omni_1min(_cached_text(OMNI_1MIN.format(ym=f"{ym.year}{ym.month:02d}"),
                                                      f"omni_min{ym.year}{ym.month:02d}_{tag}.asc")))
        except FetchError as exc:
            warns.append(f"OMNI 1-min {ym}: {exc}")
    if not parts:
        raise FetchError("OMNIWeb 1-min data unavailable: " + "; ".join(warns))
    om = pd.concat(parts)
    om = om[(om.index >= t0) & (om.index < t1)]
    try:
        hr = pd.concat([parse_omni2_hourly(_cached_text(OMNI2_HOURLY.format(year=y), f"omni2_{y}_cur.dat"))
                        for y in range(t0.year, t1.year + 1)])
        om = om.join(hr.reindex(om.index, method="ffill", tolerance=pd.Timedelta(hours=3)))
    except FetchError as exc:
        warns.append(f"Kp/Dst unavailable: {exc}")
        om["kp"] = np.nan; om["dst"] = np.nan
    return om, warns


def quiet_days(year, month, n=5, exclude=()):
    """
    The n quietest days of a month (excluding `exclude` dates) from OMNI2 Kp, ranked by (sum Kp, sum Kp^2, max Kp).
    This approximates (but is not identical to) the GFZ international quiet-day (Q-day) list.
    """
    kp = parse_omni2_hourly(_cached_text(OMNI2_HOURLY.format(year=year), f"omni2_{year}_cur.dat")).kp
    kp = kp[(kp.index.year == year) & (kp.index.month == month) & (kp.index.hour % 3 == 0)].dropna()
    if kp.empty:
        raise FetchError(f"no Kp for {year}-{month:02d}")
    g = kp.groupby(kp.index.date)
    rank = pd.DataFrame({"s": g.sum(), "q": g.apply(lambda x: (x**2).sum()), "m": g.max()}).sort_values(["s", "q", "m"])
    ranked = [d for d in rank.index if d not in set(exclude)]
    return sorted(ranked[:n])


# ----------------------------------------------------------------------------
# Ionosonde (optional)
# ----------------------------------------------------------------------------
def fetch_ionosonde(ursi, start, end) -> pd.DataFrame:
    """
    foF2/hmF2 from GIRO DIDBase for a station URSI code (e.g. 'AA00N' style codes; see
    https://giro.uml.edu).  Best-effort: if the text format differs from the parser's
    expectation use the CSV upload in the app instead.
    """
    t0, t1 = pd.Timestamp(start), pd.Timestamp(end) + pd.Timedelta(days=1)
    params = {"ursiCode": ursi, "charName": "foF2,hmF2", "DMUF": 3000,
              "fromDate": t0.strftime("%Y.%m.%d %H:%M:%S"), "toDate": t1.strftime("%Y.%m.%d %H:%M:%S")}
    try:
        with _session() as sess:
            r = sess.get(GIRO_DIDB, params=params, timeout=(10, 60))
            r.raise_for_status()
    except requests.exceptions.RequestException as exc:
        raise FetchError(f"GIRO request failed: {type(exc).__name__}: {exc}") from exc
    header, rows = None, []
    for line in r.text.splitlines():
        if line.startswith("#"):
            if "foF2" in line and header is None:
                header = line.lstrip("# ").split()
            continue
        tok = line.split()
        if len(tok) >= 3:
            rows.append(tok)
    if not rows or header is None:
        raise FetchError("no ionosonde data returned (check URSI code / date range)")
    def col(name):
        # each characteristic is followed by qualifier columns; locate by header name
        i = header.index(name)
        return pd.to_numeric(pd.Series([t[i] if i < len(t) else "nan" for t in rows]), errors="coerce")
    out = pd.DataFrame({"time": pd.to_datetime([t[0] for t in rows], errors="coerce").tz_localize(None),
                        "foF2": col("foF2"), "hmF2": col("hmF2") if "hmF2" in header else np.nan})
    return out.dropna(subset=["time"]).set_index("time").sort_index()

# === DEVS RINEX-2 FALLBACK WRAPPER ===
def _install_rinex2_fallback():
    import functools
    import inspect
    import rinex2_compat as _r2c

    _orig = globals().get("download_rinex")
    if _orig is None or getattr(_orig, "_devs_r2_wrapped", False):
        return

    _sig = inspect.signature(_orig)

    def _extract_req(args, kwargs):
        try:
            bound = _sig.bind_partial(*args, **kwargs)
            vals = bound.arguments
        except Exception:
            vals = dict(kwargs)
        station = day = source = None
        for k in ("station", "code", "site", "sta", "stn", "name"):
            if k in vals and vals[k] is not None:
                station = vals[k]
                break
        for k in ("d", "day", "date", "dt", "target_date"):
            if k in vals and vals[k] is not None:
                day = vals[k]
                break
        for k in ("source", "archive", "provider", "mirror"):
            if k in vals and vals[k] is not None:
                source = vals[k]
                break
        if station is None and len(args) >= 1:
            station = args[0]
        if day is None and len(args) >= 2:
            day = args[1]
        return station, day, source

    @functools.wraps(_orig)
    def _with_rinex2_fallback(*args, **kwargs):
        orig_exc = None
        res = None
        try:
            res = _orig(*args, **kwargs)
            if res is not None:
                if isinstance(res, (str, Path)):
                    p = Path(res)
                    if p.is_file() and p.suffix.lower() in (".gz", ".z", ".d", ".crx"):
                        return _r2c.materialize_rinex_obs(
                            p, out_dir=CACHE_DIR / "rinex",
                            z_decompressor=globals().get("_decompress_unix_compress_z"),
                        )
                return res
        except Exception as exc:
            orig_exc = exc

        station, day, source = _extract_req(args, kwargs)
        if station is not None and day is not None:
            r2_path = _r2c.fetch_rinex2_fallback(
                station, day,
                cache_dir=CACHE_DIR,
                download_fn=globals()["_download"],
                z_decompressor=globals().get("_decompress_unix_compress_z"),
                source=source,
            )
            if r2_path is not None:
                log.info("RINEX-3 unavailable for %s %s; using RINEX-2 %s", station, day, r2_path.name)
                return r2_path

        if orig_exc is not None:
            raise orig_exc
        return res

    _with_rinex2_fallback._devs_r2_wrapped = True
    globals()["download_rinex"] = _with_rinex2_fallback

_install_rinex2_fallback()
