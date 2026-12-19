import re
from pathlib import Path
import data_fetcher


def test_code_dcb_uses_official_https_monthly_z_endpoint():
    url = data_fetcher.CODE_DCB.format(year=2025, yy="25", mm="11")
    assert url == "https://www.aiub.unibe.ch/download/CODE/2025/P1P22511.DCB.Z"
    assert url.startswith("https://")
    assert "ftp.aiub.unibe.ch" not in url


def test_code_dcb_filename_cache_is_compressed():
    url = data_fetcher.CODE_DCB.format(year=2025, yy="25", mm="11")
    assert Path(url).name.endswith(".DCB.Z")
