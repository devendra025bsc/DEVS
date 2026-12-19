"""
space_weather_plots.py -- vertically aligned multi-parameter panel on ONE shared UTC axis.

Rows (each optional): VTEC, ΔVTEC, ROTI, IMF Bz (GSM), solar-wind speed, Dst, Kp, AE.
Cadence is respected and shown: SYM-H/AE/Bz/Vsw are 1-min OMNI; Dst is HOURLY (plotted as a step, one sample per hour);
Kp is 3-hourly (bars).  Missing OMNI intervals are shaded and the missing fraction is printed on the row.
OMNI fill values were converted to NaN at parse time, so unavailable ≠ zero.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C
from .roti_plots import roti_station_series

ROWS = ("vtec", "dvtec", "roti", "bz", "vsw", "dst", "kp", "ae")


def _missing_note(ax, s, start, end):
    frac = float(s.isna().mean()) if len(s) else 1.0
    C.shade_missing(ax, s.dropna().index, start, end, "15min", color="0.88")
    if frac > 0:
        ax.text(0.995, 0.04, f"OMNI missing {frac:.0%}", transform=ax.transAxes, ha="right", fontsize=6.5, color="0.35")


@C.publication
def plot_space_weather_panel(omni, ts_by, meta, start, end, *, obs_by=None, rows=ROWS, roti_window="5min", el_min=30.0, phases=None,
                             max_gap="30min"):
    rows = [r for r in rows if r in ROWS]
    have = {"vtec": bool(ts_by) and any("vtec" in t for t in ts_by.values()),
            "dvtec": bool(ts_by) and any(("dvtec" in t and t.dvtec.notna().any()) for t in ts_by.values()),
            "roti": bool(obs_by), "bz": omni is not None and "bz_gsm" in omni, "vsw": omni is not None and "vsw" in omni,
            "dst": omni is not None and "dst" in omni and omni.dst.notna().any(),
            "kp": omni is not None and "kp" in omni and omni.kp.notna().any(),
            "ae": omni is not None and "ae" in omni}
    skipped = [r for r in rows if not have[r]]
    rows = [r for r in rows if have[r]]
    if not rows:
        raise C.PlotInputError("none of the requested panels has data")
    codes = C.order_by_lat(meta, list(ts_by)) if ts_by else []
    sty = C.station_style(codes)
    fig = C.new_figure(7.2, 4.8)
    axs = np.atleast_1d(fig.subplots(len(rows), 1, sharex=True))
    for ax, r in zip(axs, rows):
        if r in ("vtec", "dvtec"):
            col = "vtec" if r == "vtec" else "dvtec"
            for c in codes:
                if col in ts_by[c] and ts_by[c][col].notna().any():
                    x, y = C.break_gaps(ts_by[c].index, ts_by[c][col].values, max_gap)
                    ax.plot(x, y, lw=0.8, color=sty[c]["color"], ls=sty[c]["ls"], label=c)
            ax.set_ylabel("VTEC\n(TECU)" if r == "vtec" else "$\\Delta$VTEC\n(TECU)")
            if r == "dvtec":
                ax.axhline(0, color="k", lw=0.5)
            if r == "vtec" and len(codes) > 1:
                ax.legend(ncol=min(5, len(codes)), loc="upper left", fontsize=6.5)
        elif r == "roti":
            for c in codes:
                if c in obs_by and len(obs_by[c]):
                    s = roti_station_series(obs_by[c], window=roti_window, el_min=el_min)
                    x, y = C.break_gaps(s.index, s.values, max_gap); ax.plot(x, y, lw=0.7, color=sty[c]["color"], ls=sty[c]["ls"])
            ax.axhline(0.5, color="0.4", ls=":", lw=0.6); ax.set_ylabel("ROTI\n(TECU/min)"); ax.set_ylim(bottom=0)
        elif r == "bz":
            s = omni["bz_gsm"]; ax.plot(s.index, s.values, color="#0072B2", lw=0.6); ax.axhline(0, color="k", lw=0.5)
            ax.set_ylabel("IMF $B_z$\n(nT)"); _missing_note(ax, s, start, end)
        elif r == "vsw":
            s = omni["vsw"]; ax.plot(s.index, s.values, color="#D55E00", lw=0.6); ax.set_ylabel("$V_{sw}$\n(km/s)"); _missing_note(ax, s, start, end)
        elif r == "dst":
            s = omni["dst"].dropna(); h = s[s.index.minute == 0]
            ax.step(h.index, h.values, where="post", color="k", lw=0.9); ax.axhline(0, color="0.5", lw=0.5)
            ax.set_ylabel("Dst\n(nT, hourly)"); _missing_note(ax, omni["dst"], start, end)
        elif r == "kp":
            s = omni["kp"].dropna(); k3 = s[(s.index.hour % 3 == 0) & (s.index.minute == 0)]
            ax.bar(k3.index, k3.values, width=3 / 24, align="edge", color="#555555"); ax.set_ylim(0, 9); ax.set_ylabel("Kp\n(3-hourly)")
            _missing_note(ax, omni["kp"], start, end)
        elif r == "ae":
            s = omni["ae"]; ax.plot(s.index, s.values, color="#009E73", lw=0.6); ax.set_ylabel("AE\n(nT)"); _missing_note(ax, s, start, end)
        ax.set_xlim(pd.Timestamp(start), pd.Timestamp(end))
        for k, t in (phases or {}).items():
            ax.axvline(t, color="0.5", ls="--", lw=0.6)
    C.time_axis(axs[-1], start, end)
    if skipped:
        C.annotate_footer(fig, "panels omitted (no data): " + ", ".join(skipped))
    return fig
