from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
import time
import data_fetcher as dfx


class FakeResponse:
    status_code = 200
    headers = {"Content-Length": "9"}
    def iter_content(self, chunk_size):
        yield b"1234"
        yield b"56789"
    def close(self):
        pass


class FakeSession:
    def __init__(self):
        self.calls = 0
        self.guard = threading.Lock()
    def get(self, url, timeout=None, stream=False):
        with self.guard:
            self.calls += 1
        time.sleep(0.03)
        return FakeResponse()


def test_same_destination_is_downloaded_once_across_threads(tmp_path):
    dest = tmp_path / "same-file.bin"
    sess = FakeSession()
    with ThreadPoolExecutor(max_workers=6) as pool:
        paths = list(pool.map(lambda _: dfx._download("https://example.invalid/file", dest, sess), range(6)))
    assert sess.calls == 1
    assert all(Path(p).read_bytes() == b"123456789" for p in paths)
    assert not list(tmp_path.glob("*.part"))


def test_force_download_does_not_remove_old_cache_before_success(tmp_path, monkeypatch):
    dest = tmp_path / "cached.bin"
    dest.write_bytes(b"old-valid-cache")
    def fail_get(*args, **kwargs):
        raise OSError("simulated network failure")
    class BadSession:
        get = staticmethod(fail_get)
    monkeypatch.setattr(dfx.time, "sleep", lambda _: None)
    try:
        dfx._download("https://example.invalid/file", dest, BadSession(), force=True)
    except dfx.FetchError:
        pass
    else:
        raise AssertionError("expected FetchError")
    assert dest.read_bytes() == b"old-valid-cache"
