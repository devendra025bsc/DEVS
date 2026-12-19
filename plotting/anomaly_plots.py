"""anomaly_plots.py -- VTEC anomaly box-and-whisker plots (Tukey 1977: box = Q1-Q3, whiskers = 1.5 IQR, points beyond = outliers)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C


@C.publication
def plot_vtec_anomaly_box(ts_by, meta, *, by="hour", mode="abs", min_n=3, whis=1.5, title=None):
    """ΔVTEC distribution per UT hour (by='hour') or per day (by='day'); multi-station boxes side by side."""
    col = "dvtec" if mode == "abs" else "dvtec_pct"
    data = {c: t[col].dropna() for c, t in ts_by.items() if col in t and t[col].notna().any()}
    if not data:
        raise C.PlotInputError("needs ΔVTEC (storm days processed with a quiet-day baseline)")
    codes = C.order_by_lat(meta, list(data)); sty = C.station_style(codes)
    key = (lambda s: s.index.hour) if by == "hour" else (lambda s: s.index.normalize())
    groups = sorted(set().union(*[set(key(s)) for s in data.values()]))
    fig = C.new_figure(7.4, 3.8); ax = fig.add_subplot(111)
    w = 0.8 / len(codes)
    for i, c in enumerate(codes):
        s = data[c]; k = key(s)
        arrays, pos = [], []
        for j, g in enumerate(groups):
            v = s[k == g].values
            if len(v) >= min_n:
                arrays.append(v); pos.append(j - 0.4 + w * (i + 0.5))
        if not arrays:
            continue
        bp = ax.boxplot(arrays, positions=pos, widths=w * 0.9, whis=whis, patch_artist=True, manage_ticks=False,
                        flierprops=dict(marker=".", ms=2, mfc=sty[c]["color"], mec="none", alpha=0.5),
                        medianprops=dict(color="k", lw=0.9), whiskerprops=dict(lw=0.6), capprops=dict(lw=0.6),
                        boxprops=dict(lw=0.6))
        for b in bp["boxes"]:
            b.set_facecolor(sty[c]["color"]); b.set_alpha(0.75)
        ax.plot([], [], "s", color=sty[c]["color"], label=C.label(meta, c))
    ax.axhline(0, color="k", lw=0.6)
    step = 1 if len(groups) <= 24 else max(1, len(groups) // 12)
    ax.set_xticks(range(0, len(groups), step))
    ax.set_xticklabels([f"{g:02d}" if by == "hour" else f"{g:%d %b}" for g in groups[::step]], rotation=0 if by == "hour" else 45)
    ax.set_xlabel("Hour of day (UT)" if by == "hour" else "Date (UTC)")
    ax.set_ylabel("$\\Delta$VTEC (TECU)" if mode == "abs" else "$\\Delta$VTEC (% of quiet)")
    C.legend_below(fig, ax, min(3, len(codes)))
    ax.set_title(title or "VTEC anomaly distribution", loc="left")
    C.annotate_footer(fig, f"box = Q1–Q3, median line, whiskers {whis:g}×IQR (Tukey), points = outliers; bins with <{min_n} samples omitted")
    return fig
