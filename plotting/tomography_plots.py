"""
tomography_plots.py -- NOT IMPLEMENTED (by design).

A defensible electron-density cross-section needs (i) hundreds of crossing STEC rays from a dense, synchronised network,
(ii) an explicit regularised inversion (e.g. MART / Tikhonov with a background model), and (iii) validation against
independent data (ionosonde / radio occultation).  None of that is available from a handful of stations, and the
project rules forbid fabricating density values.  `check_tomography_inputs` reports precisely why the plot is disabled.
"""
from __future__ import annotations

from . import common as C

MIN_RECEIVERS = 30


def check_tomography_inputs(obs_by) -> list[str]:
    problems = ["tomographic inversion is not implemented in DEVS (no validated algorithm / background model bundled)"]
    if len(obs_by) < MIN_RECEIVERS:
        problems.append(f"{len(obs_by)} receivers selected; a regional tomography needs a dense network (≳{MIN_RECEIVERS}) with crossing rays")
    problems.append("no independent validation data (ionosonde / COSMIC / Swarm) supplied")
    return problems


def plot_tomography(*a, **k):
    raise C.PlotInputError("; ".join(check_tomography_inputs(a[0] if a else {})))
