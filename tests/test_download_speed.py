import gzip
from pathlib import Path

import data_fetcher as dfx


def test_verified_gzip_cache_is_not_decompressed_again(tmp_path, monkeypatch):
    archive = tmp_path / "sample.rnx.gz"
    with gzip.open(archive, "wb") as fh:
        fh.write(b"RINEX test data" * 100)

    calls = {"validate": 0}
    real_validate = dfx._validate_gzip

    def counted(path):
        calls["validate"] += 1
        return real_validate(path)

    monkeypatch.setattr(dfx, "_validate_gzip", counted)
    first = dfx._download_gzip("https://example.invalid/sample.rnx.gz", archive)
    assert first == archive
    assert calls["validate"] == 1

    second = dfx._download_gzip("https://example.invalid/sample.rnx.gz", archive)
    assert second == archive
    assert calls["validate"] == 1


def test_changed_gzip_cache_is_revalidated(tmp_path, monkeypatch):
    archive = tmp_path / "sample.rnx.gz"
    with gzip.open(archive, "wb") as fh:
        fh.write(b"first payload")
    marker = dfx._gzip_marker_path(archive)
    dfx._write_gzip_marker(archive, marker)

    with gzip.open(archive, "wb") as fh:
        fh.write(b"changed payload with different length")
    assert not dfx._gzip_validation_is_current(archive, marker)


def test_download_uses_larger_stream_chunks(tmp_path, monkeypatch):
    seen = {}
    class Response:
        status_code = 200
        headers = {"Content-Length": "4"}
        def iter_content(self, chunk_size):
            seen["chunk_size"] = chunk_size
            yield b"data"
        def close(self):
            pass
    class Session:
        def get(self, *args, **kwargs):
            return Response()
    dest = tmp_path / "fast.bin"
    dfx._download("https://example.invalid/fast.bin", dest, Session())
    assert seen["chunk_size"] == 1 << 20
    assert dest.read_bytes() == b"data"
