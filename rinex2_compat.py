"""RINEX-2 observation detection, decompression, cache lookup, and download fallback."""
from __future__ import annotations

from datetime import date, datetime
import gzip
import importlib.util
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

log = logging.getLogger(__name__)

# Daily RINEX-2 filename pattern: {ssss}{doy:03d}0.{yy}{o|d}[.gz|.Z]
CDDIS_RINEX2_PLAIN_URLS = (
    "https://cddis.nasa.gov/archive/gnss/data/daily/{year}/{doy:03d}/{yy}o/{ssss}{doy:03d}0.{yy}o.gz",
    "https://cddis.nasa.gov/archive/gnss/data/daily/{year}/{doy:03d}/{yy}o/{ssss}{doy:03d}0.{yy}o.Z",
)
CDDIS_RINEX2_CRX_URLS = (
    "https://cddis.nasa.gov/archive/gnss/data/daily/{year}/{doy:03d}/{yy}d/{ssss}{doy:03d}0.{yy}d.gz",
    "https://cddis.nasa.gov/archive/gnss/data/daily/{year}/{doy:03d}/{yy}d/{ssss}{doy:03d}0.{yy}d.Z",
)
BKG_RINEX2_PLAIN_URLS = (
    "https://igs.bkg.bund.de/root_ftp/IGS/obs/{year}/{doy:03d}/{ssss}{doy:03d}0.{yy}o.gz",
    "https://igs.bkg.bund.de/root_ftp/IGS/obs/{year}/{doy:03d}/{ssss}{doy:03d}0.{yy}o.Z",
)
BKG_RINEX2_CRX_URLS = (
    "https://igs.bkg.bund.de/root_ftp/IGS/obs/{year}/{doy:03d}/{ssss}{doy:03d}0.{yy}d.gz",
    "https://igs.bkg.bund.de/root_ftp/IGS/obs/{year}/{doy:03d}/{ssss}{doy:03d}0.{yy}d.Z",
)


def has_hatanaka_decoder() -> bool:
    """Return True if either the Python 'hatanaka' package or CRX2RNX binary is available."""
    if importlib.util.find_spec("hatanaka") is not None:
        return True
    return bool(shutil.which("crx2rnx") or shutil.which("CRX2RNX"))


def _is_valid_rinex_obs_bytes(head: bytes) -> bool:
    if not head:
        return False
    upper = head[:1024].upper()
    if b"RINEX VERSION / TYPE" not in upper:
        return False
    if b"COMPACT RINEX FORMAT" in upper:
        return False
    return (b"OBSERVATION DATA" in upper) or (b"OBS" in upper)


def is_valid_rinex_obs_file(path: Path | str) -> bool:
    p = Path(path)
    if not p.is_file() or p.stat().st_size < 80:
        return False
    try:
        with p.open("rb") as fh:
            head = fh.read(1024)
        return _is_valid_rinex_obs_bytes(head)
    except OSError:
        return False


def _is_crx_bytes(head: bytes) -> bool:
    return b"COMPACT RINEX FORMAT" in head[:512].upper()


def _decompress_crx_bytes(raw: bytes) -> bytes:
    """Convert Hatanaka compact RINEX bytes to plain RINEX bytes."""
    if importlib.util.find_spec("hatanaka") is not None:
        import hatanaka  # type: ignore
        out = hatanaka.decompress(raw)
        if isinstance(out, str):
            out = out.encode("latin-1", errors="replace")
        return bytes(out)

    exe = shutil.which("crx2rnx") or shutil.which("CRX2RNX")
    if exe:
        proc = subprocess.run([exe, "-"], input=raw, capture_output=True, check=False)
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
        msg = (proc.stderr or b"").decode("latin-1", errors="replace").strip()
        raise RuntimeError(f"CRX2RNX failed (exit {proc.returncode}): {msg or 'unknown error'}")

    raise RuntimeError(
        "Hatanaka-compressed RINEX (.d/.crx) requires the 'hatanaka' package "
        "(run: pip install hatanaka) or CRX2RNX on PATH"
    )


def _atomic_write_bytes(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, dst)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _decompress_z_bytes(src: Path, z_decompressor=None) -> bytes:
    if z_decompressor is not None:
        fd, tmp_name = tempfile.mkstemp(prefix=".zdec_", dir=str(src.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            z_decompressor(src, tmp_path)
            return tmp_path.read_bytes()
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    if importlib.util.find_spec("unlzw3") is not None:
        import unlzw3  # type: ignore
        return unlzw3.unlzw(src.read_bytes())
    raise RuntimeError(f"Cannot decompress Unix .Z file {src.name} (missing _decompress_unix_compress_z/unlzw3)")


def _plain_obs_target_name(src: Path) -> str:
    name = src.name
    low = name.lower()
    for ext in (".gz", ".z"):
        if low.endswith(ext):
            name = name[: -len(ext)]
            low = name.lower()
            break
    if low.endswith(".crx"):
        return name[:-4] + ".rnx"
    if len(name) >= 2 and name[-2] == "." and name[-1] in ("d", "D"):
        return name[:-1] + ("O" if name[-1] == "D" else "o")
    if len(name) >= 4 and name[-4] == "." and name[-1] in ("d", "D") and name[-3:-1].isdigit():
        return name[:-1] + ("O" if name[-1] == "D" else "o")
    return name


def materialize_rinex_obs(src: Path | str, out_dir: Path | str | None = None, z_decompressor=None) -> Path:
    """Return a plain uncompressed RINEX-2/3 observation file from plain/.gz/.Z/Hatanaka input."""
    p = Path(src)
    if not p.is_file():
        raise FileNotFoundError(f"RINEX observation file not found: {p}")

    low = p.name.lower()
    is_gz = low.endswith(".gz")
    is_z = low.endswith(".z")
    stem_no_cmp = low[:-3] if is_gz else (low[:-2] if is_z else low)
    is_crx_ext = stem_no_cmp.endswith(".crx") or (
        len(stem_no_cmp) >= 4
        and stem_no_cmp[-4] == "."
        and stem_no_cmp[-3:-1].isdigit()
        and stem_no_cmp[-1] == "d"
    )

    if not is_gz and not is_z and not is_crx_ext:
        with p.open("rb") as fh:
            head = fh.read(512)
        if not _is_crx_bytes(head):
            return p

    target_dir = Path(out_dir) if out_dir is not None else p.parent
    target_path = target_dir / _plain_obs_target_name(p)
    if target_path != p and is_valid_rinex_obs_file(target_path):
        return target_path

    if is_gz:
        data = gzip.decompress(p.read_bytes())
    elif is_z:
        data = _decompress_z_bytes(p, z_decompressor=z_decompressor)
    else:
        data = p.read_bytes()

    if is_crx_ext or _is_crx_bytes(data):
        data = _decompress_crx_bytes(data)

    if not _is_valid_rinex_obs_bytes(data):
        raise RuntimeError(f"Decoded file from {p.name} is not a valid RINEX observation file")

    _atomic_write_bytes(target_path, data)
    return target_path


def _parse_day(d) -> date:
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    return datetime.strptime(str(d).strip()[:10], "%Y-%m-%d").date()


def find_cached_rinex2(cache_dir: Path, station: str, d, z_decompressor=None) -> Path | None:
    """Look for an already-cached RINEX-2 observation file for (station, day)."""
    rinex_dir = Path(cache_dir) / "rinex"
    if not rinex_dir.is_dir():
        return None
    day = _parse_day(d)
    doy = day.timetuple().tm_yday
    yy = f"{day.year % 100:02d}"
    ssss = str(station).strip()[:4].lower()
    if len(ssss) != 4:
        return None

    stem = f"{ssss}{doy:03d}0.{yy}"
    candidates = [
        f"{stem}o", f"{stem}O", f"{stem.upper()}o", f"{stem.upper()}O",
        f"{stem}o.gz", f"{stem}o.Z", f"{stem.upper()}o.gz", f"{stem.upper()}O.Z",
        f"{stem}d", f"{stem}D", f"{stem}d.gz", f"{stem}d.Z",
        f"{stem.upper()}d.gz", f"{stem.upper()}D.Z",
    ]
    seen = set()
    for name in candidates:
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        p = rinex_dir / name
        if not p.is_file():
            continue
        try:
            plain = materialize_rinex_obs(p, out_dir=rinex_dir, z_decompressor=z_decompressor)
            if is_valid_rinex_obs_file(plain):
                return plain
        except Exception as exc:
            log.warning("Skipping unusable cached RINEX-2 file %s: %s", p.name, exc)
    return None


def _build_rinex2_urls(source: str | None) -> list[str]:
    extra = [u.strip() for u in os.environ.get("DEVS_RINEX2_URLS", "").split(";") if u.strip()]
    crx_ok = has_hatanaka_decoder()
    src_up = str(source or "").upper()

    if "BKG" in src_up:
        groups = (
            [BKG_RINEX2_CRX_URLS, BKG_RINEX2_PLAIN_URLS, CDDIS_RINEX2_CRX_URLS, CDDIS_RINEX2_PLAIN_URLS]
            if crx_ok else
            [BKG_RINEX2_PLAIN_URLS, CDDIS_RINEX2_PLAIN_URLS]
        )
    else:
        groups = (
            [CDDIS_RINEX2_CRX_URLS, CDDIS_RINEX2_PLAIN_URLS, BKG_RINEX2_CRX_URLS, BKG_RINEX2_PLAIN_URLS]
            if crx_ok else
            [CDDIS_RINEX2_PLAIN_URLS, BKG_RINEX2_PLAIN_URLS]
        )

    urls: list[str] = list(extra)
    for grp in groups:
        urls.extend(grp)
    return urls


def fetch_rinex2_fallback(
    station: str,
    d,
    *,
    cache_dir: Path,
    download_fn,
    z_decompressor=None,
    source: str | None = None,
) -> Path | None:
    """Check cache and mirrors for a daily RINEX-2 observation file and return its plain .YYo Path."""
    if os.environ.get("DEVS_DISABLE_RINEX2", "").strip() in ("1", "true", "TRUE", "yes"):
        return None

    ssss = str(station).strip()[:4].lower()
    if len(ssss) != 4:
        return None
    day = _parse_day(d)
    year = day.year
    doy = day.timetuple().tm_yday
    yy = f"{year % 100:02d}"
    yyyyddd = f"{year}{doy:03d}"

    rinex_dir = Path(cache_dir) / "rinex"
    rinex_dir.mkdir(parents=True, exist_ok=True)

    cached = find_cached_rinex2(cache_dir, station, day, z_decompressor=z_decompressor)
    if cached is not None:
        log.info("using cached RINEX-2 file %s for %s %s", cached.name, station, day)
        return cached

    fmt_ctx = {
        "year": year,
        "yy": yy,
        "doy": doy,
        "yyyyddd": yyyyddd,
        "ssss": ssss,
        "SSSS": ssss.upper(),
        "station": str(station).strip(),
        "STATION": str(station).strip().upper(),
    }
    plain_dst = rinex_dir / f"{ssss}{doy:03d}0.{yy}o"
    urls = _build_rinex2_urls(source)
    if not has_hatanaka_decoder():
        log.info("Hatanaka decoder not installed; trying plain RINEX-2 .o.gz/.o.Z mirrors only "
                 "(install 'hatanaka' for .d.gz/.d.Z compact RINEX support)")

    for tpl in urls:
        try:
            url = tpl.format(**fmt_ctx)
        except Exception as exc:
            log.warning("invalid DEVS_RINEX2_URLS template %r: %s", tpl, exc)
            continue
        raw_name = Path(url.split("?", 1)[0]).name or f"{ssss}{doy:03d}0.{yy}o.gz"
        tmp_dst = rinex_dir / f".r2dl_{raw_name}"
        try:
            download_fn(url, tmp_dst)
            if not tmp_dst.is_file() or tmp_dst.stat().st_size == 0:
                continue
            plain = materialize_rinex_obs(tmp_dst, out_dir=rinex_dir, z_decompressor=z_decompressor)
            if not is_valid_rinex_obs_file(plain):
                plain.unlink(missing_ok=True)
                continue
            if plain != plain_dst:
                os.replace(plain, plain_dst)
            log.info("downloaded RINEX-2 fallback %s from %s", plain_dst.name, url)
            return plain_dst
        except Exception as exc:
            log.debug("RINEX-2 fallback unavailable at %s: %s", url, exc)
            continue
        finally:
            try:
                tmp_dst.unlink(missing_ok=True)
            except OSError:
                pass
    return None