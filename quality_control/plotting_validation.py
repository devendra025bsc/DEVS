"""plotting_validation.py -- verify a written figure: file exists, correct pixel size for the dpi, not blank, station legend complete."""
from __future__ import annotations

from pathlib import Path

import numpy as np


def png_info(path):
    from PIL import Image
    with Image.open(path) as im:
        dpi = im.info.get("dpi")
        arr = np.asarray(im.convert("L").resize((min(im.width, 400), min(im.height, 300))))
        return {"size": im.size, "dpi": tuple(round(x) for x in dpi) if dpi else None,
                "nonblank": bool(arr.std() > 1.0), "text": dict(getattr(im, "text", {}) or {})}


def check_png(path, expected_dpi, fig_size_in=None, tol=0.02) -> list[str]:
    p = Path(path); problems = []
    if not p.exists() or p.stat().st_size == 0:
        return [f"{p.name}: file missing or empty"]
    info = png_info(p)
    if not info["nonblank"]:
        problems.append(f"{p.name}: image is blank")
    if info["dpi"] and abs(info["dpi"][0] - expected_dpi) > 1:
        problems.append(f"{p.name}: dpi metadata {info['dpi']} != {expected_dpi}")
    if fig_size_in:
        ew, eh = fig_size_in[0] * expected_dpi, fig_size_in[1] * expected_dpi
        if abs(info["size"][0] - ew) > tol * ew or abs(info["size"][1] - eh) > tol * eh:
            problems.append(f"{p.name}: size {info['size']} != expected ~{int(ew)}x{int(eh)}")
    return problems


def legend_labels(fig) -> set:
    labs = set()
    for ax in fig.axes:
        leg = ax.get_legend()
        if leg:
            labs |= {t.get_text() for t in leg.get_texts()}
    for leg in fig.legends:
        labs |= {t.get_text() for t in leg.get_texts()}
    return labs


def figure_contains_stations(fig, codes) -> list[str]:
    """Return the station codes that appear in no legend / text of the figure (empty list = all present)."""
    texts = legend_labels(fig)
    for ax in fig.axes:
        texts |= {t.get_text() for t in ax.texts}
    blob = " ".join(texts)
    return [c for c in codes if c not in blob]
