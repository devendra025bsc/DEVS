"""
fft_analysis.py -- 3-D (kx, ky, f) spectral analysis of detrended-TEC maps: wavelength, period, propagation direction
and phase speed of travelling ionospheric disturbances (TIDs).

Approach (cf. Tsugawa et al. 2007 maps; Fourier-domain TID parameter estimation as used e.g. in MSTID studies):
  1. IPP dTEC -> local Cartesian plane (km) -> regular (t, y, x) cube, MEDIAN per cell.
  2. Remove the mean, Hann-window all axes, fill empty cells with 0 (the window mean) -- coverage is REPORTED and gated.
  3. FFT over (x, y); inverse FFT over t, so that dTEC ~ cos(k·x - ωt) peaks at (+k, +f): the propagation direction
     is the direction of k (bearing clockwise from north), phase speed v = λ/P = ω/|k|.
Scientific gating: this is NOT run on a handful of stations; the function raises InsufficientCoverage when the network
cannot support a spatial spectrum (min stations, min cell coverage, min frames) instead of producing a spurious peak.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import common as C


class InsufficientCoverage(C.PlotInputError):
    pass


@dataclass
class TidSpectrum:
    wavelength_km: float
    period_min: float
    bearing_deg: float          # direction of propagation, clockwise from north (0-360)
    phase_speed_m_s: float
    snr: float                  # peak power / median power in the search band
    coverage: float
    n_stations: int
    kx: np.ndarray; ky: np.ndarray; kpow: np.ndarray        # 2-D spectrum summed over the period band
    theta_edges: np.ndarray; v_edges: np.ndarray; dir_speed: np.ndarray


def _local_xy(lat, lon, lat0, lon0, r=6371.0):
    x = np.radians(lon - lon0) * r * np.cos(np.radians(lat0)); y = np.radians(lat - lat0) * r
    return x, y


def tid_spectrum(d: pd.DataFrame, t0, t1, *, cell_km=25.0, dt_s=60.0, wl_km=(100, 600), period_min=(10, 60),
                 min_stations=10, min_coverage=0.25, min_frames=16) -> TidSpectrum:
    """d: DataFrame[time, lat_ipp, lon_ipp, dtec, stn]."""
    for c in ("time", "lat_ipp", "lon_ipp", "dtec", "stn"):
        if c not in d:
            raise C.PlotInputError(f"needs column '{c}'")
    d = d[(pd.to_datetime(d.time) >= pd.Timestamp(t0)) & (pd.to_datetime(d.time) < pd.Timestamp(t1)) & d.dtec.notna()]
    ns = d.stn.nunique()
    if ns < min_stations:
        raise InsufficientCoverage(f"{ns} receivers: a spatial wavenumber spectrum needs a spatially distributed network "
                                   f"(≥ {min_stations}); select more stations or use a dense regional network")
    lat0, lon0 = d.lat_ipp.median(), d.lon_ipp.median()
    x, y = _local_xy(d.lat_ipp.values, d.lon_ipp.values, lat0, lon0)
    tmin = ((pd.to_datetime(d.time) - pd.Timestamp(t0)) / pd.Timedelta(seconds=1)).values
    nx = int(np.ceil((x.max() - x.min()) / cell_km)) + 1; ny = int(np.ceil((y.max() - y.min()) / cell_km)) + 1
    nt = int(np.ceil((pd.Timestamp(t1) - pd.Timestamp(t0)).total_seconds() / dt_s))
    if nt < min_frames:
        raise InsufficientCoverage(f"{nt} time frames < {min_frames}: lengthen the window or reduce dt")
    ix = ((x - x.min()) // cell_km).astype(int); iy = ((y - y.min()) // cell_km).astype(int); it = np.clip((tmin // dt_s).astype(int), 0, nt - 1)
    g = pd.DataFrame({"t": it, "y": iy, "x": ix, "v": d.dtec.values}).groupby(["t", "y", "x"]).v.median()
    cube = np.full((nt, ny, nx), np.nan); a = np.array(list(g.index)); cube[a[:, 0], a[:, 1], a[:, 2]] = g.values
    cov = float(np.isfinite(cube).mean())
    if cov < min_coverage:
        raise InsufficientCoverage(f"only {cov:.0%} of space-time cells contain data (< {min_coverage:.0%}); the spectrum would be "
                                   "dominated by sampling geometry")
    cube = np.where(np.isfinite(cube), cube - np.nanmean(cube), 0.0)
    cube = cube * np.hanning(nt)[:, None, None] * np.hanning(ny)[None, :, None] * np.hanning(nx)[None, None, :]
    pad = 2                                                                      # zero-pad ×2 for smoother peaks
    S = np.fft.fft2(cube, s=(ny * pad, nx * pad), axes=(1, 2))
    S = np.fft.ifft(S, n=nt * pad, axis=0)
    P = np.abs(S) ** 2
    f = np.fft.fftfreq(nt * pad, d=dt_s); ky = np.fft.fftfreq(ny * pad, d=cell_km); kx = np.fft.fftfreq(nx * pad, d=cell_km)
    FK, KY, KX = np.meshgrid(f, ky, kx, indexing="ij")
    kk = np.hypot(KX, KY)
    with np.errstate(divide="ignore", invalid="ignore"):
        wl = 1.0 / kk; per = 1.0 / FK / 60.0
    band = (FK > 0) & (wl >= wl_km[0]) & (wl <= wl_km[1]) & (per >= period_min[0]) & (per <= period_min[1])
    if not band.any():
        raise InsufficientCoverage("search band contains no resolvable (k, f) bins for this window/grid")
    Pb = np.where(band, P, 0.0)
    imax = np.unravel_index(np.argmax(Pb), P.shape)
    snr = float(P[imax] / np.median(P[band]))
    kxp, kyp, fp = KX[imax], KY[imax], FK[imax]
    bearing = float(np.degrees(np.arctan2(kxp, kyp)) % 360)
    lam, Pm = 1 / np.hypot(kxp, kyp), 1 / fp
    # 2-D spectrum (summed over the period band) and direction/speed map
    kpow = np.where(band, P, 0.0).sum(axis=0)
    with np.errstate(divide='ignore', invalid='ignore'):
        th = (np.degrees(np.arctan2(KX, KY)) % 360)[band]; sp = (wl / (per * 60.0) * 1000.0)[band]
    w = P[band]
    theta_edges = np.arange(0, 361, 10); v_edges = np.arange(0, 401, 20)
    H, _, _ = np.histogram2d(th, sp, bins=[theta_edges, v_edges], weights=w)
    sx = np.fft.fftshift
    return TidSpectrum(float(lam), float(Pm / 60), bearing, float(lam * 1000 / Pm), snr, cov, int(ns),
                       sx(kx), sx(ky), sx(kpow), theta_edges, v_edges, H)


@C.publication
def plot_tid_spectrum(sp: TidSpectrum, *, title="Directional slowness / wavenumber spectrum"):
    fig = C.new_figure(7.4, 3.8)
    a0 = fig.add_subplot(121)
    P = sp.kpow / sp.kpow.max()
    a0.pcolormesh(sp.kx * 1000, sp.ky * 1000, P, cmap="magma", shading="auto", rasterized=True)
    for lam in (100, 200, 400):
        th = np.linspace(0, 2 * np.pi, 200); a0.plot(1000 / lam * np.cos(th), 1000 / lam * np.sin(th), "w:", lw=0.6)
        a0.text(1000 / lam * 0.71, 1000 / lam * 0.71, f"{lam} km", color="w", fontsize=6)
    lim = 1000 / 60; a0.set_xlim(-lim, lim); a0.set_ylim(-lim, lim); a0.set_aspect("equal")
    a0.set_xlabel("$k_x$ east (1000/km)"); a0.set_ylabel("$k_y$ north (1000/km)"); a0.set_title("(k$_x$,k$_y$) power", loc="left")
    a1 = fig.add_subplot(122, projection="polar")
    a1.set_theta_zero_location("N"); a1.set_theta_direction(-1)
    Th, V = np.meshgrid(np.radians(sp.theta_edges), sp.v_edges, indexing="ij")
    a1.pcolormesh(Th, V, sp.dir_speed / sp.dir_speed.max(), cmap="magma", shading="flat", rasterized=True)
    a1.plot(np.radians(sp.bearing_deg), sp.phase_speed_m_s, "c+", ms=10, mew=1.5)
    a1.set_title("direction (bearing) / phase speed (m s$^{-1}$)", fontsize=8)
    fig.suptitle(f"{title}: λ={sp.wavelength_km:.0f} km, P={sp.period_min:.0f} min, toward {sp.bearing_deg:.0f}°, v={sp.phase_speed_m_s:.0f} m/s", fontsize=9)
    C.annotate_footer(fig, f"{sp.n_stations} receivers, cell coverage {sp.coverage:.0%}, peak SNR {sp.snr:.1f}; empty cells set to 0 after windowing")
    return fig
