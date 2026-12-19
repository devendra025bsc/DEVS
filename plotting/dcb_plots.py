"""
dcb_plots.py -- satellite DCB (CODE monthly P1-P2) and estimated receiver bias.

Units: ns (1 ns = 2.85 TECU for GPS L1/L2).  Error bars are drawn ONLY if an uncertainty (RMS) is supplied.
Receiver 'bias' is the min-scalloping estimate that also absorbs the mean satellite bias convention; it is shown
per day to document stability, not as an absolute hardware delay.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tec_processor as tp

from . import common as C


@C.publication
def plot_dcb(sat_dcb_ns: dict | None, rx_by_day: dict | None, *, sat_rms_ns: dict | None = None, unit="ns", title="DCB"):
    """rx_by_day: {station: {date: bias_tecu}}"""
    if not sat_dcb_ns and not rx_by_day:
        raise C.PlotInputError("no DCB information (satellite DCB product unavailable and no receiver-bias estimates)")
    ncol = int(bool(sat_dcb_ns)) + int(bool(rx_by_day))
    fig = C.new_figure(7.4, 3.6)
    axs = np.atleast_1d(fig.subplots(1, ncol, width_ratios=[2, 1.4][:ncol] if ncol == 2 else None))
    i = 0
    f = 1.0 if unit == "ns" else tp.TECU_PER_NS
    ul = "ns" if unit == "ns" else "TECU"
    if sat_dcb_ns:
        ax = axs[i]; i += 1
        svs = sorted(sat_dcb_ns); v = np.array([sat_dcb_ns[s] for s in svs]) * f
        err = np.array([sat_rms_ns.get(s, np.nan) for s in svs]) * f if sat_rms_ns else None
        ax.bar(range(len(svs)), v, color=[C.prn_color(s) for s in svs], yerr=err if err is not None and np.isfinite(err).any() else None,
               capsize=1.5, error_kw=dict(lw=0.6))
        ax.set_xticks(range(len(svs))); ax.set_xticklabels([s[1:] for s in svs], fontsize=6)
        ax.axhline(0, color="k", lw=0.5); ax.set_xlabel("GPS PRN"); ax.set_ylabel(f"Satellite DCB P1–P2 ({ul})")
        ax.set_title("Satellite DCB (CODE)", loc="left")
    if rx_by_day:
        ax = axs[i]; codes = sorted(rx_by_day); sty = C.station_style(codes)
        for c in codes:
            d = pd.Series(rx_by_day[c]).sort_index()
            ax.plot(pd.to_datetime(d.index), d.values / (tp.TECU_PER_NS if unit == "ns" else 1.0), "o", ms=3, lw=0.8,
                    color=sty[c]["color"], ls=sty[c]["ls"], label=c)
        ax.set_ylabel(f"Receiver bias estimate ({ul})"); ax.set_title("Daily receiver bias", loc="left")
        ax.legend(ncol=2, fontsize=6.5); fig.autofmt_xdate(rotation=30)
    C.annotate_footer(fig, "1 ns = 2.85 TECU (GPS L1/L2); error bars only where an RMS was supplied")
    return fig
