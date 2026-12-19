"""Entry point for the single-file frozen Windows executable (DEVS.exe)."""
import os
import sys
from pathlib import Path
from streamlit.web import cli as stcli


def _base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[1]


if __name__ == "__main__":
    base = _base_dir()
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))
    os.environ.setdefault("STREAMLIT_BROWSER_GATHER_USAGE_STATS", "false")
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
