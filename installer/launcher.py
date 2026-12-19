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
