# Auto-generated startup wrapper for Devs (animated black hole welcome screen)
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TARGET_MODULE = 'launcher'


def _pyinstaller_static_trace() -> None:
    # Never called at runtime; lets PyInstaller statically bundle TARGET_MODULE imports.
    import launcher  # noqa: F401


def _resolve_welcome_html() -> Path | None:
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "devs_welcome.html")
        candidates.append(Path(sys.executable).resolve().parent / "assets" / "devs_welcome.html")
    here = Path(__file__).resolve().parent
    candidates.append(here / "assets" / "devs_welcome.html")
    candidates.append(here.parent / "assets" / "devs_welcome.html")
    for path in candidates:
        if path.is_file():
            return path
    return None


def _inject_bridge_script(html: str) -> bytes:
    bridge = (
        "\n<script>\n"
        "(function () {\n"
        "  window.DEVS_HOME_URL = '';\n"
        "  var started = false;\n"
        "  window.onDevsGetStarted = function () {\n"
        "    if (started) return;\n"
        "    started = true;\n"
        "    fetch('/__devs_start', { method: 'POST', keepalive: true })\n"
        "      .catch(function () {})\n"
        "      .finally(function () {\n"
        "        setTimeout(function () { try { window.close(); } catch (_) {} }, 120);\n"
        "      });\n"
        "  };\n"
        "  window.addEventListener('pagehide', function () {\n"
        "    if (!started && navigator.sendBeacon) {\n"
        "      navigator.sendBeacon('/__devs_closed', '1');\n"
        "    }\n"
        "  });\n"
        "  setInterval(function () {\n"
        "    if (!started) fetch('/__devs_ping', { method: 'POST' }).catch(function () {});\n"
        "  }, 2000);\n"
        "})();\n"
        "</script>\n"
    )
    low = html.lower()
    idx = low.rfind("</body>")
    patched = (html[:idx] + bridge + html[idx:]) if idx != -1 else (html + bridge)
    return patched.encode("utf-8")


def _find_app_browser() -> str | None:
    candidates = []
    for exe in ("msedge.exe", "msedge", "chrome.exe", "google-chrome", "brave.exe"):
        found = shutil.which(exe)
        if found:
            candidates.append(found)
    if os.name == "nt":
        for base in (
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("ProgramFiles"),
            os.environ.get("LocalAppData"),
        ):
            if not base:
                continue
            candidates.extend([
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(base, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ])
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return None


def _show_welcome_splash(html_path: Path, connect_timeout_s: float = 12.0, close_grace_s: float = 0.45) -> bool:
    browser = _find_app_browser()
    if not browser:
        return True

    payload = _inject_bridge_script(html_path.read_text(encoding="utf-8", errors="replace"))
    state_lock = threading.Lock()
    state = {
        "connected": False,
        "action": None,
        "closed_at": None,
        "last_seen": time.monotonic(),
    }
    done = threading.Event()

    class _SplashHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send_bytes(self, code: int, body: bytes, ctype: str):
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path).path
            if parsed in ("/", "/index.html", "/devs_welcome.html"):
                with state_lock:
                    state["connected"] = True
                    state["last_seen"] = time.monotonic()
                    if state["action"] == "closed":
                        state["action"] = None
                        state["closed_at"] = None
                self._send_bytes(200, payload, "text/html; charset=utf-8")
            elif parsed == "/favicon.ico":
                self._send_bytes(204, b"", "image/x-icon")
            else:
                self._send_bytes(404, b"Not found", "text/plain; charset=utf-8")

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path).path
            now = time.monotonic()
            with state_lock:
                state["connected"] = True
                state["last_seen"] = now
                if parsed == "/__devs_start":
                    state["action"] = "start"
                    done.set()
                elif parsed == "/__devs_closed":
                    if state["action"] is None:
                        state["action"] = "closed"
                        state["closed_at"] = now
                elif parsed == "/__devs_ping":
                    if state["action"] == "closed":
                        state["action"] = None
                        state["closed_at"] = None
            self._send_bytes(200, b"ok", "text/plain; charset=utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", 0), _SplashHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    tmp_profile = Path(tempfile.mkdtemp(prefix="devs_splash_"))
    url = f"http://127.0.0.1:{port}/"
    cmd = [
        browser,
        f"--app={url}",
        "--window-size=1220,760",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={tmp_profile}",
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except Exception:
        server.shutdown()
        server.server_close()
        shutil.rmtree(tmp_profile, ignore_errors=True)
        return True

    t0 = time.monotonic()
    should_launch = True
    try:
        while not done.is_set():
            time.sleep(0.1)
            now = time.monotonic()
            with state_lock:
                connected = state["connected"]
                action = state["action"]
                closed_at = state["closed_at"]
            if action == "start":
                should_launch = True
                break
            if action == "closed" and closed_at is not None and (now - closed_at) >= close_grace_s:
                should_launch = False
                break
            if not connected and (now - t0) >= connect_timeout_s:
                should_launch = True
                break
            if connected and proc.poll() is not None and (now - t0) >= 2.5:
                with state_lock:
                    if state["action"] is None and (now - state["last_seen"]) >= 1.5:
                        should_launch = False
                        break
        if should_launch and done.is_set():
            time.sleep(0.18)
    finally:
        server.shutdown()
        server.server_close()
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp_profile, ignore_errors=True)
    return should_launch


def _run_target_module() -> None:
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    spec = importlib.util.find_spec(TARGET_MODULE)
    main_mod = sys.modules["__main__"]
    if spec is not None and spec.loader is not None and hasattr(spec.loader, "get_code"):
        code = spec.loader.get_code(TARGET_MODULE)
        if code is not None:
            origin = getattr(spec, "origin", None)
            if origin and origin not in ("built-in", "frozen"):
                main_mod.__file__ = origin
            elif getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
                main_mod.__file__ = str(Path(sys._MEIPASS) / f"{TARGET_MODULE}.py")
            main_mod.__package__ = None
            exec(code, main_mod.__dict__)
            return
    raise ImportError(f"Could not locate target entry module {TARGET_MODULE!r}")


def _devs_main() -> None:
    import multiprocessing
    multiprocessing.freeze_support()

    skip = os.environ.get("DEVS_SKIP_SPLASH") == "1"
    if "--skip-splash" in sys.argv:
        sys.argv.remove("--skip-splash")
        skip = True

    if not skip:
        welcome_html = _resolve_welcome_html()
        if welcome_html is not None and not _show_welcome_splash(welcome_html):
            return

    os.environ["DEVS_SKIP_SPLASH"] = "1"
    _run_target_module()


if __name__ == "__main__":
    _devs_main()
