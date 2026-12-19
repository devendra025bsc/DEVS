"""
wavelet_plots.py -- Continuous wavelet transform scalogram.

Method: Torrence & Compo (1998), BAMS 79(1) 61-78, doi:10.1175/1520-0477(1998)079<0061:APGTWA>2.0.CO;2
  * Morlet wavelet, w0 = 6  (Fourier period = 1.033 x scale), FFT implementation, zero padding to 2^n
  * cone of influence: e-folding time sqrt(2) x scale  (values inside are edge-affected)
  * significance: local power vs a lag-1 red-noise background, chi-square (2 dof), 95 %
Pre-processing (documented on the figure): contiguous gap-free segment, mean removed; the input is normally dTEC
(VTEC minus a 60-min running mean per arc), which removes the diurnal trend that would otherwise dominate.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import chi2

from . import common as C
from .analysis import add_derived, ensure_arc_uid


def cwt_morlet(y, dt, dj=0.125, s0=None, w0=6.0):
    y = np.asarray(y, float); n = len(y)
    s0 = s0 or 2 * dt
    J = int(np.floor(np.log2(n * dt / s0) / dj))
    scales = s0 * 2.0 ** (dj * np.arange(J + 1))
    npad = int(2 ** np.ceil(np.log2(n)))
    yf = np.fft.fft(np.r_[y - y.mean(), np.zeros(npad - n)])
    k = 2 * np.pi * np.fft.fftfreq(npad, d=dt)
    ff = 4 * np.pi / (w0 + np.sqrt(2 + w0 ** 2))
    W = np.empty((J + 1, n), complex)
    for i, s in enumerate(scales):
        psi = np.pi ** -0.25 * np.sqrt(2 * np.pi * s / dt) * np.exp(-0.5 * (s * k - w0) ** 2) * (k > 0)
        W[i] = np.fft.ifft(yf * psi)[:n]
    periods = ff * scales
    idx = np.minimum(np.arange(n), n - 1 - np.arange(n)) + 1e-5
    coi = ff / np.sqrt(2) * dt * idx
    return {"W": W, "power": np.abs(W) ** 2, "periods": periods, "scales": scales, "coi": coi, "dt": dt, "w0": w0, "dj": dj,
            "variance": float(np.var(y))}


def significance(res, y, level=0.95):
    """Power / (red-noise significance level); > 1 means significant at `level`."""
    y = np.asarray(y, float) - np.mean(y)
    a1 = np.corrcoef(y[:-1], y[1:])[0, 1] if len(y) > 3 else 0.0
    if not np.isfinite(a1):
        a1 = 0.0
    # AR(1) red-noise backgrounds allow either positive or negative lag-1 correlation.
    a = float(np.clip(a1, -0.99, 0.99))
    f = res["dt"] / res["periods"]
    red = (1 - a ** 2) / (1 + a ** 2 - 2 * a * np.cos(2 * np.pi * f))
    sig = red * res["variance"] * chi2.ppf(level, 2) / 2
    return res["power"] / sig[:, None], a


def longest_segment(s: pd.Series, max_gap_factor=1.5):
    """Longest run of consecutive samples with no gap > max_gap_factor × cadence (no interpolation)."""
    s = s.dropna()
    if len(s) < 3:
        return s
    d = np.diff(s.index.values) / np.timedelta64(1, "s")
    cad = np.median(d)
    cuts = np.where(d > max_gap_factor * cad)[0] + 1
    segs = np.split(np.arange(len(s)), cuts)
    best = max(segs, key=len)
    return s.iloc[best]


def pick_arc_series(obs, *, prn=None, quantity="dtec", el_min=20.0, detrend_window="60min"):
    """Longest valid dTEC (or other) series from one PRN arc: the natural input for a single-receiver scalogram."""
    o = obs if quantity not in ("dtec", "dstec") or quantity in obs else add_derived(obs, detrend_window=detrend_window)
    o = ensure_arc_uid(o)
    o = o[(o.el >= el_min) & o[quantity].notna()]
    if prn:
        o = o[o.sv == prn]
    if o.empty:
        raise C.PlotInputError("no valid arc for the scalogram (dTEC needs arcs longer than the detrend window)")
    best = max(((u, g) for u, g in o.groupby("arc_uid")), key=lambda ug: len(longest_segment(pd.Series(ug[1][quantity].values, index=pd.DatetimeIndex(ug[1].time.values)))))
    g = best[1]
    seg = longest_segment(pd.Series(g[quantity].values, index=pd.DatetimeIndex(g.time.values)))
    return seg, g.sv.iloc[0]


@C.publication
def plot_cwt_scalogram(series: pd.Series, *, title="", units="TECU", min_samples=64, dj=0.125, w0=6.0, pmin_min=None, pmax_min=None):
    seg = longest_segment(series)
    if len(seg) < min_samples:
        raise C.PlotInputError(f"longest gap-free segment has {len(seg)} samples; ≥ {min_samples} required for a wavelet analysis")
    dt = float(np.median(np.diff(seg.index.values) / np.timedelta64(1, "s")))
    y = seg.values.astype(float)
    res = cwt_morlet(y, dt, dj=dj, w0=w0)
    sig, a = significance(res, y)
    per_min = res["periods"] / 60.0
    t = seg.index
    fig = C.new_figure(6.8, 5.0)
    gs = fig.add_gridspec(2, 2, width_ratios=[4, 1], height_ratios=[1, 3])
    a0 = fig.add_subplot(gs[0, 0]); a1 = fig.add_subplot(gs[1, 0], sharex=a0); a2 = fig.add_subplot(gs[1, 1], sharey=a1)
    a0.plot(t, y, "k", lw=0.8); a0.set_ylabel(f"({units})"); a0.set_title(title or "Input series", loc="left")
    pc = a1.pcolormesh(t, per_min, res["power"], cmap="viridis", shading="auto", rasterized=True)
    a1.contour(t, per_min, sig, levels=[1.0], colors="w", linewidths=0.8)
    coi_min = res["coi"] / 60.0
    a1.fill_between(t, coi_min, per_min.max() * 1.2, color="none", hatch="//", edgecolor="0.85", lw=0)
    a1.plot(t, coi_min, "w--", lw=0.8)
    a1.set_yscale("log", base=2); a1.set_ylim(per_min.max(), per_min.min())
    lo = pmin_min or per_min.min(); hi = pmax_min or min(per_min.max(), (t[-1] - t[0]).total_seconds() / 60 / 2)
    a1.set_ylim(hi, lo)
    a1.set_ylabel("Period (min)"); C.time_axis(a1, t[0], t[-1])
    fig.colorbar(pc, ax=a1, location="bottom", pad=0.12, shrink=0.8, label=f"Wavelet power ({units}$^2$)")
    gws = res["power"].mean(axis=1)
    a2.plot(gws, per_min, "k", lw=0.9); a2.set_xlabel(f"Global power"); a2.tick_params(labelleft=False)
    a0.tick_params(labelbottom=False)
    C.annotate_footer(fig, f"Morlet ω0={w0:g}, dj={dj:g}, dt={dt:g} s, N={len(y)}, zero-padded; white contour = 95% vs red noise (lag-1 α={a:.2f}); "
                           "hatched = cone of influence (Torrence & Compo 1998)")
    fig.cwt_result = {"periods_min": per_min, "power": res["power"], "global": gws}
    return fig
