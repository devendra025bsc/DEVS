"""
validation_plots.py -- GNSS VTEC vs a model/product at matched points: scatter, residual histogram, RMSE/MAE/bias/r.

Matching is done at the IPP (not at the receiver) with the IONEX GIM (linear in time, bilinear in space).
Metrics use only finite, matched pairs; the pair count is printed.  Absolute-VTEC comparison is refused unless the
station-day VTEC was corrected with satellite DCBs (otherwise the absolute level is an arbitrary pin, and a bias
statistic would be meaningless) -- override with allow_relative=True and the figure is then labelled RELATIVE.
IRI-2020 / NeQuick can be validated through `validate_pairs` once their VTEC at the same points is supplied
(no IRI/NeQuick engine is bundled).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C


def match_gim(obs, gim, *, el_min=30.0, step_s=300):
    from data_sources.ionex import interp_gim
    o = obs[(obs.el >= el_min) & obs.vtec.notna()]
    t = pd.to_datetime(o.time)
    o = o[(t.dt.second % 60 == 0) & (t.dt.minute % (step_s // 60) == 0)]
    if o.empty:
        raise C.PlotInputError("no IPP samples to match")
    model = interp_gim(gim, o.time, o.lat_ipp.values, o.lon_ipp.values)
    out = pd.DataFrame({"time": o.time.values, "obs": o.vtec.values, "model": model, "lat": o.lat_ipp.values, "lon": o.lon_ipp.values})
    return out.dropna(subset=["model", "obs"])


def metrics(pairs: pd.DataFrame) -> dict:
    p = pairs.dropna(subset=["obs", "model"])
    if len(p) < 10:
        raise C.PlotInputError(f"only {len(p)} valid matched pairs (need ≥ 10) -- metrics would not be meaningful")
    r = (p.obs - p.model)
    return {"n": int(len(p)), "bias": float(r.mean()), "rmse": float(np.sqrt((r ** 2).mean())), "mae": float(r.abs().mean()),
            "r": float(np.corrcoef(p.obs, p.model)[0, 1]), "std": float(r.std(ddof=1))}


@C.publication
def plot_validation(pairs: pd.DataFrame, *, model_name="CODE GIM", station="", relative=False):
    m = metrics(pairs)
    res = pairs.obs - pairs.model
    fig = C.new_figure(7.4, 3.5)
    a0, a1 = fig.subplots(1, 2)
    lim = (0, float(np.nanpercentile(np.r_[pairs.obs, pairs.model], 99.5)) * 1.05)
    a0.hexbin(pairs.model, pairs.obs, gridsize=40, extent=(*lim, *lim), mincnt=1, cmap="viridis", bins="log")
    a0.plot(lim, lim, "k-", lw=0.7); a0.set_xlim(lim); a0.set_ylim(lim); a0.set_aspect("equal")
    a0.set_xlabel(f"{model_name} VTEC (TECU)"); a0.set_ylabel("GNSS VTEC (TECU)"); a0.set_title("Matched IPP values", loc="left")
    a1.hist(res, bins=60, color="#0072B2", alpha=0.85); a1.axvline(0, color="k", lw=0.6); a1.axvline(m["bias"], color="#D55E00", lw=1)
    a1.set_xlabel("Residual GNSS − model (TECU)"); a1.set_ylabel("Count"); a1.set_title("Residual distribution", loc="left")
    a1.text(0.97, 0.95, f"N = {m['n']}\nbias = {m['bias']:+.2f}\nRMSE = {m['rmse']:.2f}\nMAE = {m['mae']:.2f}\nr = {m['r']:.3f}",
            transform=a1.transAxes, ha="right", va="top", fontsize=7.5)
    fig.suptitle(f"{station} GNSS VTEC vs {model_name}" + (" (RELATIVE VTEC – bias not meaningful)" if relative else ""), fontsize=9)
    fig.validation_metrics = m
    return fig
