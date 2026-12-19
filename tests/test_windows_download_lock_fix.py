from pathlib import Path
import data_fetcher


def test_parallel_download_attempts_get_distinct_temp_paths(tmp_path):
    dest = tmp_path / "sample.crx.gz"
    a = data_fetcher._unique_part_path(dest)
    b = data_fetcher._unique_part_path(dest)
    assert a != b
    assert a.parent == dest.parent
    assert a.name.endswith(".part")


def test_atomic_replace_retries_permission_error(tmp_path, monkeypatch):
    src = tmp_path / "source.part"
    dst = tmp_path / "destination"
    src.write_bytes(b"downloaded")
    original = Path.replace
    calls = {"n": 0}

    def flaky_replace(self, target):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("simulated Windows file lock")
        return original(self, target)

    monkeypatch.setattr(Path, "replace", flaky_replace)
    monkeypatch.setattr(data_fetcher.time, "sleep", lambda _: None)
    data_fetcher._replace_with_retry(src, dst)
    assert dst.read_bytes() == b"downloaded"
    assert calls["n"] == 3
