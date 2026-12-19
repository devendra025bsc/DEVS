from pathlib import Path
import ast, shutil

root = Path.cwd()
assert (root / "data_fetcher.py").is_file(), f"data_fetcher.py not found in {root}"
backup = root / "_backup_before_v4"
make_backup = not backup.exists()

def patch(rel, pairs):
    p = root / rel
    raw = p.read_bytes().decode("utf-8")
    eol = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    changed = False
    for old, new in pairs:
        if new in text:
            continue
        cnt = text.count(old)
        if cnt != 1:
            raise RuntimeError(f"{rel}: expected 1 match, got {cnt}")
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

for bat in ("build_protected_exe.bat", "build_public_release_zip.bat"):
    patch(bat, [(
        "python -m pip install --upgrade pyinstaller pyarmor\n",
        "python -m pip install --upgrade pyinstaller pyarmor certifi truststore\n",
    )])

for bat in ("build_single_exe.bat", "build_windows_exe.bat"):
    patch(bat, [(
        "python -m pip install --upgrade pyinstaller\n",
        "python -m pip install --upgrade pyinstaller certifi truststore\n",
    )])

patch("installer/build_windows.bat", [
    (
        "python -m pip install --upgrade pyinstaller\n",
        "python -m pip install --upgrade pyinstaller certifi truststore\n",
    ),
    (
        "--collect-all streamlit --collect-all cartopy --collect-all georinex --collect-all hatanaka --collect-all ppigrf ^",
        "--collect-all streamlit --collect-all cartopy --collect-all georinex --collect-all hatanaka --collect-all ppigrf --collect-all certifi --collect-all truststore --collect-all requests --collect-all urllib3 --collect-all charset_normalizer --collect-all idna ^",
    ),
])

patch("requirements.txt", [(
    "requests>=2.31\n",
    "requests>=2.31\ncertifi>=2024.2.2\ntruststore>=0.9\n",
)])

patch("data_fetcher.py", [
    (
        """\
    except requests.exceptions.Timeout as exc:
        raise FetchError(f"timeout contacting {urlparse(url).netloc}") from exc
    except requests.exceptions.SSLError as exc:
        raise FetchError(f"TLS error contacting {urlparse(url).netloc}") from exc
    except requests.exceptions.RequestException as exc:  # includes ConnectionError / blocked CORS-like proxies
        raise FetchError(f"network error for {url}: {type(exc).__name__}") from exc""",
        """\
    except requests.exceptions.Timeout as exc:
        raise FetchError(f"timeout contacting {urlparse(url).netloc}: {exc}") from exc
    except requests.exceptions.SSLError as exc:
        raise FetchError(f"TLS error contacting {urlparse(url).netloc}: {exc}") from exc
    except requests.exceptions.RequestException as exc:  # includes ConnectionError / blocked CORS-like proxies
        raise FetchError(f"network error for {url}: {type(exc).__name__}: {exc}") from exc""",
    ),
    (
        """\
    try:
        r = requests.get(GIRO_DIDB, params=params, timeout=(10, 60))
        r.raise_for_status()
    except requests.exceptions.RequestException as exc:
        raise FetchError(f"GIRO request failed: {type(exc).__name__}") from exc""",
        """\
    try:
        with _session() as sess:
            r = sess.get(GIRO_DIDB, params=params, timeout=(10, 60))
            r.raise_for_status()
    except requests.exceptions.RequestException as exc:
        raise FetchError(f"GIRO request failed: {type(exc).__name__}: {exc}") from exc""",
    ),
])

patch("installer/DEVS.spec", [
    (
        '    "certifi",\n    "PIL",',
        '    "certifi",\n    "truststore",\n    "requests",\n    "urllib3",\n    "charset_normalizer",\n    "idna",\n    "ssl",\n    "_ssl",\n    "http.client",\n    "PIL",',
    ),
    (
        """\
for pkg in ("streamlit", "georinex", "hatanaka", "ppigrf", "cartopy", "certifi"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass

for meta_pkg in ("streamlit", "numpy", "pandas", "scipy", "matplotlib", "georinex", "hatanaka"):
    try:
        datas += copy_metadata(meta_pkg)
    except Exception:
        pass""",
        """\
_REQUIRED_NET_PKGS = {"certifi", "requests", "urllib3", "charset_normalizer", "idna"}
for pkg in (
    "streamlit",
    "georinex",
    "hatanaka",
    "ppigrf",
    "cartopy",
    "certifi",
    "truststore",
    "requests",
    "urllib3",
    "charset_normalizer",
    "idna",
    "filelock",
    "unlzw3",
):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception as exc:
        if pkg in _REQUIRED_NET_PKGS:
            raise RuntimeError(f"Required networking package {pkg!r} could not be collected: {exc}") from exc
        print(f"[DEVS.spec] WARNING: collect_all({pkg!r}) failed: {exc}")

for meta_pkg in (
    "streamlit",
    "numpy",
    "pandas",
    "scipy",
    "matplotlib",
    "georinex",
    "hatanaka",
    "certifi",
    "truststore",
    "requests",
    "urllib3",
    "charset_normalizer",
    "idna",
):
    try:
        datas += copy_metadata(meta_pkg)
    except Exception as exc:
        print(f"[DEVS.spec] WARNING: copy_metadata({meta_pkg!r}) failed: {exc}")""",
    ),
])

LAUNCHER_V4 = '''\
"""Entry point for the single-file frozen Windows executable (DEVS.exe)."""
import os
import sys
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[1]


def _configure_tls() -> None:
    try:
        import certifi
        ca_path = certifi.where()
        if ca_path and Path(ca_path).is_file():
            os.environ.setdefault("SSL_CERT_FILE", ca_path)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_path)
    except Exception as exc:
        print(f"[DEVS] Warning: could not configure certifi CA bundle: {exc}", file=sys.stderr)

    # Trust Windows system certificates (fixes antivirus / university / corporate HTTPS proxies)
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception as exc:
        print(f"[DEVS] Warning: truststore not active: {exc}", file=sys.stderr)


if __name__ == "__main__":
    base = _base_dir()
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))
    _configure_tls()
    os.environ.setdefault("STREAMLIT_BROWSER_GATHER_USAGE_STATS", "false")

    from streamlit.web import cli as stcli

    app_script = str(base / "app.py")
    sys.argv = [
        "streamlit",
        "run",
        app_script,
        "--global.developmentMode=false",
        "--server.address=127.0.0.1",
        "--server.headless=false",
        "--browser.gatherUsageStats=false",
    ]
    sys.exit(stcli.main())
'''

lp = root / "installer/launcher.py"
if lp.read_bytes().decode("utf-8").replace("\r\n", "\n") != LAUNCHER_V4:
    if make_backup:
        dst = backup / "installer/launcher.py"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lp, dst)
    lp.write_bytes(LAUNCHER_V4.encode("utf-8"))
    print("[OK] Updated installer/launcher.py")
else:
    print("[SKIP] Already updated installer/launcher.py")

for rel in ("data_fetcher.py", "installer/launcher.py", "installer/DEVS.spec"):
    ast.parse((root / rel).read_text(encoding="utf-8"), filename=rel)
print("[OK] Syntax check passed. Originals backed up in _backup_before_v4")