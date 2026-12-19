"""
publication_export.py -- one figure -> one independent file.

* Figures are built on matplotlib.figure.Figure (no pyplot global registry), so nothing is
  left open after saving and there is no figure-leak between plots.
* Separate PREVIEW (low dpi, in-memory) and PUBLICATION (2100 dpi, on disk) paths.
* Memory guard: an RGBA Agg canvas needs 4 bytes/pixel; a request that would exceed
  `max_pixels` fails with an explicit ExportError (it is reported, never skipped silently).
* PNG text metadata (software, stations, dates, processing configuration) is embedded for reproducibility.
"""
from __future__ import annotations

import gc
import json
import matplotlib
from dataclasses import dataclass, field
from pathlib import Path

PUBLICATION_DPI = 2100
DPI_CHOICES = (PUBLICATION_DPI,)
PREVIEW_DPI = 110


class ExportError(RuntimeError):
    pass


@dataclass
class ExportConfig:
    dpi: int = PUBLICATION_DPI
    fmt: str = "png"
    max_pixels: float = 1.6e8          # ~640 MB RGBA; raise deliberately for very large figures
    metadata: dict = field(default_factory=dict)

    def validate(self):
        if self.fmt != "png":
            raise ExportError("publication export is PNG (one figure per file); use plotter.fig_bytes for PDF/SVG")
        if self.dpi != PUBLICATION_DPI:
            raise ExportError(f"publication PNGs must be exported at {PUBLICATION_DPI} dpi; got {self.dpi}")


def pixel_count(fig, dpi) -> float:
    w, h = fig.get_size_inches()
    return float(w * dpi) * float(h * dpi)


def save_figure(fig, path, cfg: ExportConfig) -> dict:
    """Write one PNG (white background) and return a record of what was written."""
    cfg.validate()
    px = pixel_count(fig, cfg.dpi)
    if px > cfg.max_pixels:
        rgba_gib = px * 4 / (1024 ** 3)
        raise ExportError(f"{Path(path).name}: {px / 1e6:.0f} MP at {cfg.dpi} dpi (about {rgba_gib:.2f} GiB for one RGBA buffer) "
                          f"exceeds the {cfg.max_pixels / 1e6:.0f} MP safety limit. Reduce the figure dimensions or export plots separately.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".png.part")
    meta = {"Software": "DEVS GNSS Data Downloader and TEC Processing Software",
            **{k: (v if isinstance(v, str) else json.dumps(v, default=str)) for k, v in cfg.metadata.items()}}
    # The legacy application may set savefig.bbox='tight' globally.  Reset it here so
    # publication PNG dimensions correspond exactly to the declared figure inches × DPI.
    with matplotlib.rc_context({"savefig.bbox": None}):
        fig.savefig(tmp, format="png", dpi=cfg.dpi, bbox_inches=None,
                    facecolor="white", edgecolor="white", metadata=meta)
    tmp.replace(path)
    gc.collect()
    return {"path": str(path), "dpi": cfg.dpi, "pixels": int(px), "bytes": path.stat().st_size}


def preview_png(fig, dpi=PREVIEW_DPI) -> bytes:
    """In-memory low-resolution preview (never written to disk, never the publication path)."""
    import io
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="white")
    return buf.getvalue()
