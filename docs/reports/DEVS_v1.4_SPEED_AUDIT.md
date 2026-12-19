# DEVS v1.4 — download performance update

## Changes

1. Increased streamed HTTP write chunks from 64 KiB to 1 MiB to reduce Python/file-write overhead for large RINEX archives.
2. Added a sidecar record for successfully validated gzip archives. It records file size and nanosecond modification time; unchanged cache entries skip repeated full gzip decompression/CRC validation. A changed archive is validated again.
3. Increased the default station-day worker count from three to four.
4. Added `DEVS_DOWNLOAD_WORKERS` environment override, clamped to 1–6. Suggested values: 2–3 on unstable/slow networks, 4 default, 5 on fast stable networks.
5. Added tests that verify cached gzip validation is not repeated, changed archives invalidate the validation record, and the downloader uses 1 MiB stream chunks.

## Validation

- Python syntax compilation: passed.
- Focused download, concurrency, DCB, Windows lock, synthetic processor and plotting tests: 9 passed.
- Full test collection including Streamlit headless integration could not run because Streamlit is not installed in this audit runtime.
- No live BKG/CDDIS network benchmark was performed. Therefore no numerical speedup percentage is claimed.

## Notes

The cache is preserved. Existing compressed RINEX archives receive a validation marker the first time they are encountered under v1.4; later runs can skip the repeated full archive scan if size and modification timestamp are unchanged. Network speed remains dependent on the data provider and user's connection.
