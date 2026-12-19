"""
plotting_manager.py -- validates inputs, builds every requested figure as its OWN png, writes a report.

Workflow (spec §8): validate -> derive -> individual plots -> multi-station plots -> save independently -> report.
Nothing is skipped silently: each plot ends as 'ok', 'failed' (exception text) or 'skipped' (list of missing inputs).
Directory layout:
    <out>/Multi_Station/<Param>_All_Stations.png      one comparative figure per parameter
    <out>/Individual_Stations/<CODE>/<Param>.png      one figure per station and parameter
    <out>/Spatial/ , <out>/Analysis/                  maps, keograms, spectra (one file each)
    <out>/plot_report.json, plot_report.md
"""
from __future__ import annotations

import gc
import json
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

import tec_processor as tp

from . import __version__
from . import (anomaly_plots, dcb_plots, fft_analysis, keogram_plots, roti_plots, s4_plots, space_weather_plots, spatial_plots, stec_plots,
               tomography_plots, validation_plots, vtec_plots, wavelet_plots)
from . import common as C
from . import publication_export as pe
from .analysis import add_derived


@dataclass
class Dataset:
    obs_by: dict                                  # station -> processed observation table (storm window)
    meta: dict                                    # station -> {lat, lon}
    omni: pd.DataFrame | None = None
    quiet_obs_by: dict = field(default_factory=dict)
    ts_by: dict | None = None                     # optional pre-aggregated series (else derived here)
    sat_dcb_ns: dict | None = None
    rx_bias_by_day: dict | None = None            # station -> {date: bias_tecu}
    dcb_applied: dict | None = None               # station -> bool (absolute VTEC valid)
    gim_storm: dict | None = None
    gim_quiet: list = field(default_factory=list)
    quiet_days: list = field(default_factory=list)
    std_by: dict | None = None                 # optional GPS_TEC .STD station means
    quiet_std_by: dict | None = None           # optional .STD quiet references

    @staticmethod
    def _override_with_std(series: pd.DataFrame, std_data: pd.DataFrame | None, bin_min: int) -> pd.DataFrame:
        """Use GPS_TEC's station-level 2-sigma mean where supplied; retain per-PRN metrics."""
        if std_data is None or std_data.empty:
            return series
        x = std_data.copy()
        if "time" in x.columns:
            x = x.set_index("time")
        x.index = pd.to_datetime(x.index, errors="coerce")
        x = x[~x.index.isna()].sort_index()
        if x.empty or "vtec" not in x:
            return series
        x["tb"] = x.index.floor(f"{bin_min}min")
        agg = x.groupby("tb").agg(vtec=("vtec", "mean"), std=("std", "mean") if "std" in x else ("vtec", "std"))
        out = series.reindex(series.index.union(agg.index)).sort_index()
        out.loc[agg.index, "vtec"] = agg["vtec"]
        if "stec" not in out: out["stec"] = np.nan
        if "roti" not in out: out["roti"] = np.nan
        if "roti_max" not in out: out["roti_max"] = np.nan
        if "n_sat" not in out: out["n_sat"] = np.nan
        out["std"] = np.nan
        out.loc[agg.index, "std"] = agg["std"]
        out.index.name = "time"
        return out

    def derive(self, el_min, bin_min, min_quiet=5.0):
        ts = {}
        for c, o in self.obs_by.items():
            if not len(o):
                continue
            s = tp.aggregate_station(o, el_min, bin_min, el_min)
            s = self._override_with_std(s, (self.std_by or {}).get(c), bin_min)
            q = self.quiet_obs_by.get(c)
            if q is not None and len(q):
                qts = tp.aggregate_station(q, el_min, bin_min, el_min)
            else:
                qts = pd.DataFrame()
            qts = self._override_with_std(qts, (self.quiet_std_by or {}).get(c), bin_min)
            base = tp.quiet_baseline(qts, bin_min) if len(qts) else None
            ts[c] = tp.apply_baseline(s, base, min_quiet_vtec=min_quiet)
        self.ts_by = ts
        return ts


@dataclass
class PlotRequest:
    stations: list
    start: pd.Timestamp
    end: pd.Timestamp
    plots: list
    dpi: int = pe.PUBLICATION_DPI
    outdir: str = "Results"
    mode: str = "both"                             # combined | individual | both
    el_min: float = 30.0
    bin_min: int = 5
    roti_window: str = "5min"
    roti_threshold: float = 0.5
    dmode: str = "abs"
    min_quiet_vtec: float = 5.0
    time_axis: str = "UTC"
    detrend_window: str = "60min"
    interpolate_keogram: bool = False              # explicit user choice only
    lon_band: tuple | None = None
    lat_band: tuple | None = None
    map_t0: pd.Timestamp | None = None
    map_t1: pd.Timestamp | None = None
    event_lat: float | None = None
    event_lon: float | None = None
    event_time: pd.Timestamp | None = None
    prns: list | None = None
    shell_km: float = 350.0
    max_pixels: float = 1.6e8
    extra: dict = field(default_factory=dict)


# ------------------------------------------------------------------------------------------------
# Requirement checks (return a list of human-readable problems; empty = OK)
# ------------------------------------------------------------------------------------------------
def _has_quiet(ds):
    return bool(ds.ts_by) and any(("dvtec" in t and t.dvtec.notna().any()) for t in ds.ts_by.values())


def _needs(ds, rq, *what):
    p = []
    for w in what:
        if w == "obs" and not rq.stations:
            p.append("no stations selected")
        elif w == "quiet" and not _has_quiet(ds):
            p.append("quiet-day reference (process quiet days and enable the baseline)")
        elif w == "omni" and ds.omni is None:
            p.append("OMNIWeb data")
        elif w == "multi" and len(rq.stations) < 2:
            p.append("≥ 2 stations")
        elif w == "gim" and ds.gim_storm is None:
            p.append("IONEX global ionosphere map for the storm day")
        elif w == "gim_quiet" and not ds.gim_quiet:
            p.append("IONEX maps for the quiet days")
        elif w == "dcb" and not ds.sat_dcb_ns and not ds.rx_bias_by_day:
            p.append("DCB estimates (CODE satellite DCB or receiver-bias results)")
        elif w == "event" and None in (rq.event_lat, rq.event_lon):
            p.append("reference/event location (hodochron distance needs an origin)")
        elif w == "days" and (pd.Timestamp(rq.end) - pd.Timestamp(rq.start)) < pd.Timedelta(days=3):
            p.append("≥ 3 days of data")
        elif w == "s4" and not any("s4" in o and pd.to_numeric(o["s4"], errors="coerce").notna().any() for o in ds.obs_by.values()):
            p.append("valid S4 samples in GPS_TEC .CMN or compatible observations")
    return p


@dataclass
class Spec:
    id: str
    label: str
    kind: str                       # 'param' (combined + individual) | 'individual' | 'single'
    folder: str                     # for single: Spatial | Analysis | Multi_Station
    multi_name: str = ""            # file name of the combined figure
    ind_name: str = ""              # file name of the per-station figure
    needs: tuple = ("obs",)
    group: str = "Time series"


SPECS = {s.id: s for s in [
    Spec("vtec", "VTEC", "param", "", "VTEC_All_Stations.png", "VTEC.png"),
    Spec("dvtec", "ΔVTEC (storm − quiet)", "param", "", "dVTEC_All_Stations.png", "dVTEC.png", ("obs", "quiet")),
    Spec("vtec_diurnal", "Diurnal VTEC (running median + IQR)", "param", "", "Diurnal_VTEC_All_Stations.png", "Diurnal_VTEC.png"),
    Spec("vtec_anomaly", "VTEC anomaly box plot", "param", "", "VTEC_Anomaly_All_Stations.png", "VTEC_Anomaly.png", ("obs", "quiet")),
    Spec("roti", "ROTI", "param", "", "ROTI_All_Stations.png", "ROTI.png"),
    Spec("s4", "S4 scintillation index", "param", "", "S4_All_Stations.png", "S4.png", ("obs", "s4")),
    Spec("s4_prn", "S4 per PRN", "individual", "", "", "S4_PRN.png", ("obs", "s4")),
    Spec("stec", "STEC per PRN", "param", "", "STEC_All_Stations.png", "STEC.png"),
    Spec("dstec", "dSTEC (detrended STEC per PRN)", "individual", "", "", "dSTEC.png"),
    Spec("roti_prn", "ROTI per PRN", "individual", "", "", "ROTI_PRN.png"),
    Spec("ipp", "IPP trajectory", "param", "", "IPP_Trajectory_All_Stations.png", "IPP_Trajectory.png", group="Spatial"),
    Spec("skyplot", "Skyplot", "individual", "", "", "Skyplot.png", group="Spatial"),
    Spec("cwt", "Wavelet scalogram", "individual", "", "", "CWT_Scalogram.png", group="Signal analysis"),
    Spec("tec_residual", "TEC residual vs GIM", "individual", "", "", "TEC_Residual.png", ("obs", "gim"), "Validation"),
    Spec("dcb", "Receiver / satellite DCB", "single", "Multi_Station", "DCB_All_Stations.png", "", ("dcb",), "Validation"),
    Spec("space_weather", "Multi-parameter space-weather panel", "single", "Multi_Station", "Space_Weather_Panel.png", "", ("obs", "omni"), "Time series"),
    Spec("roti_lt_doy", "ROTI local time vs day of year", "single", "Multi_Station", "ROTI_LT_DOY_All_Stations.png", "", ("obs", "days"), "Time series"),
    Spec("roti_map", "ROTI geographic map", "single", "Spatial", "ROTI_Map.png", "", group="Spatial"),
    Spec("dtec_map", "Detrended TEC map", "single", "Spatial", "dTEC_Map.png", "", group="Spatial"),
    Spec("gim_map", "Global ionosphere map (IONEX)", "single", "Spatial", "GIM.png", "", ("gim",), "Spatial"),
    Spec("diff_vtec_map", "Differential VTEC map (GIM)", "single", "Spatial", "Differential_VTEC_Map.png", "", ("gim", "gim_quiet"), "Spatial"),
    Spec("polar_tec", "Polar MLAT/MLT TEC", "single", "Spatial", "Polar_TEC.png", "", group="Spatial"),
    Spec("keogram_lat", "Latitude–time keogram", "single", "Analysis", "Keogram_Latitude.png", "", ("obs", "multi"), "Signal analysis"),
    Spec("keogram_lon", "Longitude–time keogram", "single", "Analysis", "Keogram_Longitude.png", "", ("obs", "multi"), "Signal analysis"),
    Spec("hodochron", "Hodochron", "single", "Analysis", "Hodochron.png", "", ("obs", "event"), "Signal analysis"),
    Spec("tid_spectrum", "3-D FFT / slowness spectrum", "single", "Analysis", "TID_Slowness_Spectrum.png", "", ("obs", "multi"), "Signal analysis"),
    Spec("tomography", "Tomographic cross-section", "single", "Analysis", "Tomography.png", "", ("obs",), "Signal analysis"),
]}


def available_plots(ds: Dataset, rq: PlotRequest) -> dict:
    """{plot_id: [] if ready else [missing inputs]} -- used by the UI to enable/disable plot types."""
    # The UI asks for readiness before the user clicks Generate. Derive station
    # series here so quiet-reference checks work on the first render, including
    # GPS_TEC .STD-only uploads.
    if ds.ts_by is None:
        ds.derive(rq.el_min, rq.bin_min, rq.min_quiet_vtec)
    out = {}
    prn_ids = {"stec", "dstec", "roti", "roti_prn", "s4", "s4_prn", "ipp", "skyplot", "cwt",
               "tec_residual", "roti_map", "dtec_map", "keogram_lat", "keogram_lon", "hodochron",
               "tid_spectrum", "tomography"}
    has_prn = any(len(o) and o.sv.astype(str).str.fullmatch(r"[A-Z]\d{2}").any() for o in ds.obs_by.values() if "sv" in o)
    for i, spec in SPECS.items():
        problems = _needs(ds, rq, *spec.needs)
        if i == "tomography":
            problems = tomography_plots.check_tomography_inputs(ds.obs_by)
        elif i in prn_ids and not has_prn:
            problems.append("per-PRN observations (.CMN or RINEX); .STD-only files contain station averages, not satellite arcs")
        out[i] = problems
    return out


# ------------------------------------------------------------------------------------------------
class PlottingManager:
    def __init__(self, ds: Dataset, rq: PlotRequest, progress=None):
        self.ds, self.rq, self.progress = ds, rq, progress or (lambda f, m: None)
        self.results: list[dict] = []
        self.warnings: list[str] = []
        self.outdir = Path(rq.outdir)
        self.cfg = pe.ExportConfig(dpi=rq.dpi, max_pixels=rq.max_pixels, metadata={
            "stations": rq.stations, "start": str(rq.start), "end": str(rq.end), "dpi": rq.dpi,
            "processing": {"el_min": rq.el_min, "bin_min": rq.bin_min, "roti_window": rq.roti_window, "shell_km": rq.shell_km,
                           "detrend_window": rq.detrend_window, "time_axis": rq.time_axis}})

    # -- helpers -----------------------------------------------------------------------------
    def _sub(self, codes):
        return {c: self.ds.obs_by[c] for c in codes if c in self.ds.obs_by and len(self.ds.obs_by[c])}

    def _sel_meta(self, codes):
        return {c: self.ds.meta[c] for c in codes if c in self.ds.meta}

    def _save(self, plot_id, fig, path, label):
        t0 = time.time()
        try:
            rec = pe.save_figure(fig, path, self.cfg)
            self.results.append({"plot": plot_id, "label": label, "status": "ok", "file": rec["path"], "dpi": rec["dpi"],
                                 "pixels": rec["pixels"], "bytes": rec["bytes"], "seconds": round(time.time() - t0, 1),
                                 "extra": getattr(fig, "report_extra", None)})
        except Exception as exc:
            self.results.append({"plot": plot_id, "label": label, "status": "failed", "file": str(path), "message": f"export: {exc}"})
        finally:
            del fig
            gc.collect()

    def _fail(self, plot_id, label, exc, where=""):
        kind = "skipped" if isinstance(exc, C.PlotInputError) else "failed"
        self.results.append({"plot": plot_id, "label": label + (f" [{where}]" if where else ""), "status": kind, "message": str(exc),
                             "trace": None if kind == "skipped" else traceback.format_exc(limit=3)})

    # -- builders ----------------------------------------------------------------------------
    def _build_param(self, sid, codes, multi):
        rq, ds = self.rq, self.ds
        ts = {c: ds.ts_by[c] for c in codes if c in ds.ts_by}
        meta = self._sel_meta(codes); obs = self._sub(codes)
        s, e = rq.start, rq.end
        if sid == "vtec":
            return vtec_plots.plot_vtec_multi(ts, meta, s, e, time_axis=rq.time_axis, title=None)
        if sid == "dvtec":
            return vtec_plots.plot_dvtec_multi(ts, meta, s, e, mode=rq.dmode, min_quiet=rq.min_quiet_vtec)
        if sid == "vtec_diurnal":
            return vtec_plots.plot_vtec_diurnal(ts, meta, s, e)
        if sid == "vtec_anomaly":
            return anomaly_plots.plot_vtec_anomaly_box(ts, meta, by="hour" if (e - s) <= pd.Timedelta(days=1) else "day", mode=rq.dmode)
        if sid == "roti":
            return roti_plots.plot_roti_multi(obs, meta, s, e, window=rq.roti_window, el_min=rq.el_min, bin_min=rq.bin_min, threshold=rq.roti_threshold)
        if sid == "s4":
            return s4_plots.plot_s4_multi(obs, meta, s, e, el_min=rq.el_min)
        if sid == "stec":
            if multi:
                return stec_plots.plot_stec_multi_station(obs, meta, s, e, el_min=rq.el_min, prns=rq.prns)
            c = codes[0]
            return stec_plots.plot_stec_prn(obs[c], c, s, e, el_min=min(rq.el_min, 15.0), prns=rq.prns, lat=meta[c]["lat"], lon=meta[c]["lon"])
        if sid == "ipp":
            return spatial_plots.plot_ipp_trajectory(obs, meta, el_min=15.0, prns=rq.prns, shell_km=rq.shell_km)
        raise KeyError(sid)

    def _build_individual(self, sid, c):
        rq, ds = self.rq, self.ds
        o = ds.obs_by[c]; m = ds.meta[c]; s, e = rq.start, rq.end
        if sid == "dstec":
            return stec_plots.plot_prn_series(o, c, "dstec", f"dSTEC (TECU, {rq.detrend_window} detrend)", s, e, el_min=rq.el_min, prns=rq.prns,
                                              lat=m["lat"], lon=m["lon"], note="dSTEC = STEC − centred running mean along each arc (edges masked)")
        if sid == "roti_prn":
            return roti_plots.plot_roti_prn(o, c, s, e, window=rq.roti_window, el_min=rq.el_min, prns=rq.prns, threshold=rq.roti_threshold, lat=m.get("lat"), lon=m.get("lon"))
        if sid == "s4_prn":
            return s4_plots.plot_s4_prn(o, c, s, e, el_min=rq.el_min, prns=rq.prns, lat=m.get("lat"), lon=m.get("lon"))
        if sid == "skyplot":
            return spatial_plots.plot_skyplot(o, c, prns=rq.prns, color_by=rq.extra.get("sky_color", "prn"), roti_window=rq.roti_window, lat=m["lat"], lon=m["lon"])
        if sid == "cwt":
            seg, sv = wavelet_plots.pick_arc_series(o, prn=(rq.prns or [None])[0], detrend_window=rq.detrend_window)
            return wavelet_plots.plot_cwt_scalogram(seg, title=f"{c} {sv} – dTEC ({rq.detrend_window} detrend)")
        if sid == "tec_residual":
            if ds.dcb_applied is not None and not ds.dcb_applied.get(c, False) and not rq.extra.get("allow_relative"):
                raise C.PlotInputError(f"{c}: VTEC is relative (no satellite DCB applied); absolute validation refused")
            pairs = validation_plots.match_gim(o, ds.gim_storm, el_min=rq.el_min)
            fig = validation_plots.plot_validation(pairs, model_name=ds.gim_storm.get("source", "GIM"), station=c,
                                                   relative=bool(ds.dcb_applied is not None and not ds.dcb_applied.get(c, True)))
            fig.report_extra = fig.validation_metrics
            return fig
        raise KeyError(sid)

    def _build_single(self, sid, codes):
        rq, ds = self.rq, self.ds
        obs = self._sub(codes); meta = self._sel_meta(codes); s, e = rq.start, rq.end
        t0 = rq.map_t0 or s; t1 = rq.map_t1 or (t0 + pd.Timedelta(hours=1))
        if rq.map_t0 is None and sid in ("roti_map", "dtec_map", "gim_map", "diff_vtec_map", "polar_tec"):
            self.warnings.append(f"{sid}: no map interval chosen; defaulted to {t0} – {t1} (UTC)")
        if sid == "dcb":
            rx = {c: v for c, v in (ds.rx_bias_by_day or {}).items() if c in codes}
            return dcb_plots.plot_dcb(ds.sat_dcb_ns, rx)
        if sid == "space_weather":
            ts = {c: ds.ts_by[c] for c in codes if c in ds.ts_by}
            return space_weather_plots.plot_space_weather_panel(ds.omni, ts, meta, s, e, obs_by=obs, roti_window=rq.roti_window, el_min=rq.el_min)
        if sid == "roti_lt_doy":
            return roti_plots.plot_roti_lt_doy(obs, meta, window=rq.roti_window, el_min=rq.el_min, threshold=rq.roti_threshold)
        if sid == "roti_map":
            return roti_plots.plot_roti_map(obs, meta, t0, t1, window=rq.roti_window, el_min=rq.el_min)
        if sid == "dtec_map":
            return spatial_plots.plot_dtec_map(obs, meta, t0, t1, window=rq.detrend_window, el_min=rq.el_min)
        if sid == "gim_map":
            return spatial_plots.plot_gim_map(ds.gim_storm, t0)
        if sid == "diff_vtec_map":
            return spatial_plots.plot_diff_vtec_map(ds.gim_storm, ds.gim_quiet, t0, pct=rq.dmode == "pct")
        if sid == "polar_tec":
            return spatial_plots.plot_polar_tec(obs, t0, t1, hemisphere=rq.extra.get("hemisphere", "N"), quantity=rq.extra.get("polar_qty", "vtec"), el_min=rq.el_min)
        if sid in ("keogram_lat", "keogram_lon"):
            qty = rq.extra.get("keogram_qty", "vtec")
            qobs = {c: v for c, v in ds.quiet_obs_by.items() if c in codes}
            fn = keogram_plots.plot_keogram_lat if sid == "keogram_lat" else keogram_plots.plot_keogram_lon
            band = {"lon_band": rq.lon_band} if sid == "keogram_lat" else {"lat_band": rq.lat_band}
            return fn(obs, meta, s, e, quantity=qty, el_min=rq.el_min, quiet_obs_by=qobs, interpolate=rq.interpolate_keogram, **band)
        if sid == "hodochron":
            return keogram_plots.plot_hodochron(obs, t0, rq.map_t1 or e, ref_lat=rq.event_lat, ref_lon=rq.event_lon, event_time=rq.event_time,
                                                el_min=rq.el_min, detrend_window=rq.detrend_window, ref_name="event" if rq.event_time else "reference")
        if sid == "tid_spectrum":
            parts = []
            for c, o in obs.items():
                oo = add_derived(o, detrend_window=rq.detrend_window) if "dtec" not in o else o
                parts.append(oo[oo.el >= rq.el_min][["time", "lat_ipp", "lon_ipp", "dtec"]].assign(stn=c))
            sp = fft_analysis.tid_spectrum(pd.concat(parts), t0, t1, **rq.extra.get("tid", {}))
            fig = fft_analysis.plot_tid_spectrum(sp)
            fig.report_extra = {"wavelength_km": sp.wavelength_km, "period_min": sp.period_min, "bearing_deg": sp.bearing_deg,
                                "phase_speed_m_s": sp.phase_speed_m_s, "snr": sp.snr, "coverage": sp.coverage}
            return fig
        if sid == "tomography":
            tomography_plots.plot_tomography(obs)
        raise KeyError(sid)

    # -- orchestration --------------------------------------------------------------------------
    def run(self) -> dict:
        rq, ds = self.rq, self.ds
        t_start = time.time()
        if rq.dpi not in pe.DPI_CHOICES:
            raise pe.ExportError(f"publication output is fixed at {pe.PUBLICATION_DPI} dpi")
        codes = [c for c in rq.stations if c in ds.obs_by and len(ds.obs_by[c])]
        for c in rq.stations:
            if c not in codes:
                self.warnings.append(f"station {c}: no processed data; excluded from all plots")
        if ds.ts_by is None:
            ds.derive(rq.el_min, rq.bin_min, rq.min_quiet_vtec)
        unknown = [p for p in rq.plots if p not in SPECS]
        for p in unknown:
            self.results.append({"plot": p, "label": p, "status": "failed", "message": "unknown plot id"})
        plan = [SPECS[p] for p in rq.plots if p in SPECS]
        n_steps = sum(1 if s.kind == "single" else (len(codes) + 1 if s.kind == "param" else len(codes)) for s in plan) or 1
        done = 0
        for spec in plan:
            miss = _needs(ds, rq, *spec.needs) if spec.id != "tomography" else tomography_plots.check_tomography_inputs(ds.obs_by)
            if not codes:
                miss = ["processed observations for the selected stations"]
            if miss:
                self.results.append({"plot": spec.id, "label": spec.label, "status": "skipped", "message": "missing required input: " + "; ".join(miss)})
                done += 1; self.progress(done / n_steps, f"{spec.label}: skipped"); continue
            try:
                if spec.kind == "single":
                    fig = self._build_single(spec.id, codes)
                    self._save(spec.id, fig, self.outdir / spec.folder / spec.multi_name, spec.label)
                    done += 1; self.progress(done / n_steps, spec.label)
                    continue
                if spec.kind == "param":
                    do_multi = rq.mode in ("combined", "both") and len(codes) > 1
                    do_ind = rq.mode in ("individual", "both") or len(codes) == 1
                    if do_multi:
                        try:
                            self._save(spec.id, self._build_param(spec.id, codes, True), self.outdir / "Multi_Station" / spec.multi_name, spec.label + " (all stations)")
                        except Exception as exc:
                            self._fail(spec.id, spec.label, exc, "all stations")
                    done += 1; self.progress(done / n_steps, f"{spec.label} (combined)")
                    for c in codes:
                        if do_ind:
                            try:
                                self._save(spec.id, self._build_param(spec.id, [c], False), self.outdir / "Individual_Stations" / c / spec.ind_name, f"{spec.label} {c}")
                            except Exception as exc:
                                self._fail(spec.id, spec.label, exc, c)
                        done += 1; self.progress(done / n_steps, f"{spec.label} {c}")
                else:
                    for c in codes:
                        try:
                            self._save(spec.id, self._build_individual(spec.id, c), self.outdir / "Individual_Stations" / c / spec.ind_name, f"{spec.label} {c}")
                        except Exception as exc:
                            self._fail(spec.id, spec.label, exc, c)
                        done += 1; self.progress(done / n_steps, f"{spec.label} {c}")
            except Exception as exc:
                self._fail(spec.id, spec.label, exc)
                done += 1; self.progress(done / n_steps, f"{spec.label}: {exc}")
        self.progress(1.0, "writing report")
        return self.write_report(time.time() - t_start)

    def write_report(self, seconds) -> dict:
        rq = self.rq
        rep = {"software": "DEVS GNSS Data Downloader and TEC Processing Software", "plotting_version": __version__,
               "generated_utc": pd.Timestamp.now("UTC").isoformat(), "seconds": round(seconds, 1),
               "stations": rq.stations, "date_range": [str(rq.start), str(rq.end)], "dpi": rq.dpi, "format": "png",
               "configuration": {k: (str(v) if isinstance(v, (pd.Timestamp,)) else v) for k, v in rq.__dict__.items() if k not in ("extra",)},
               "extra": {k: v for k, v in rq.extra.items()},
               "ok": [r for r in self.results if r["status"] == "ok"],
               "failed": [r for r in self.results if r["status"] == "failed"],
               "skipped": [r for r in self.results if r["status"] == "skipped"],
               "warnings": self.warnings}
        self.outdir.mkdir(parents=True, exist_ok=True)
        (self.outdir / "plot_report.json").write_text(json.dumps(rep, indent=2, default=str))
        md = [f"# DEVS plot report", f"- software: {rep['software']} (plotting {rep['plotting_version']})",
              f"- stations: {', '.join(rq.stations)}", f"- range: {rq.start} → {rq.end} UTC", f"- export: PNG at {rq.dpi} dpi", ""]
        md.append(f"## Generated ({len(rep['ok'])})")
        md += [f"- {r['label']}: `{r['file']}` ({r['pixels'] / 1e6:.1f} MP, {r['bytes'] / 1e6:.2f} MB)" for r in rep["ok"]]
        md.append(f"\n## Failed ({len(rep['failed'])})"); md += [f"- {r['label']}: {r['message']}" for r in rep["failed"]]
        md.append(f"\n## Not generated – missing/insufficient input ({len(rep['skipped'])})"); md += [f"- {r['label']}: {r['message']}" for r in rep["skipped"]]
        md.append("\n## Warnings"); md += [f"- {w}" for w in rep["warnings"]] or ["- none"]
        (self.outdir / "plot_report.md").write_text("\n".join(md), encoding="utf-8")
        return rep


def preview(ds: Dataset, rq: PlotRequest, plot_id: str, station: str | None = None):
    """Low-resolution in-memory PNG preview of one plot (never touches the publication path / dpi)."""
    mgr = PlottingManager(ds, rq)
    if ds.ts_by is None:
        ds.derive(rq.el_min, rq.bin_min, rq.min_quiet_vtec)
    spec = SPECS[plot_id]; codes = [c for c in rq.stations if c in ds.obs_by]
    if spec.kind == "single":
        fig = mgr._build_single(plot_id, codes)
    elif spec.kind == "individual":
        fig = mgr._build_individual(plot_id, station or codes[0])
    else:
        fig = mgr._build_param(plot_id, [station] if station else codes, multi=not station and len(codes) > 1)
    try:
        return pe.preview_png(fig)
    finally:
        del fig; gc.collect()


# ------------------------------------------------------------------------------------------------
# What must be downloaded / computed for a given selection ("generate only what the user selected")
# ------------------------------------------------------------------------------------------------
LEGACY_TABS = ("Context + TEC", "Quiet vs storm", "ROTI", "Keogram", "Thermosphere")
_NEED_QUIET = {"dvtec", "vtec_anomaly"}                                   # impossible without quiet days
_USE_QUIET = {"vtec", "vtec_diurnal", "keogram_lat", "keogram_lon", "space_weather"}   # improved by a quiet baseline
_NEED_DCB = {"vtec", "dvtec", "vtec_diurnal", "vtec_anomaly", "tec_residual", "keogram_lat", "keogram_lon", "space_weather", "dcb",
             "gim_map", "diff_vtec_map"}                                    # anything that depends on ABSOLUTE VTEC (ROTI/dTEC/STEC arcs do not)
_NEED_OMNI = {"space_weather"}
_NEED_GIM = {"gim_map", "diff_vtec_map", "tec_residual"}
_LEGACY = {"Context + TEC": dict(omni=True, dcb=True, quiet_opt=True), "Quiet vs storm": dict(quiet=True, dcb=True),
           "ROTI": dict(), "Keogram": dict(dcb=True, quiet_opt=True), "Thermosphere": dict(dcb=True)}
PRESETS = {"ROTI / irregularities only": ["roti", "roti_prn", "roti_map"],
           "TEC time series": ["vtec", "roti"],
           "Storm study": ["vtec", "dvtec", "roti", "space_weather", "keogram_lat"],
           "Spatial overview": ["ipp", "dtec_map", "roti_map", "skyplot"]}


def data_needs(adv_ids=(), legacy_tabs=()) -> dict:
    """Minimal data required for the selected products. Everything else is NOT downloaded or computed.
    Returns booleans omni / quiet (required) / quiet_optional / dcb / gim plus a human-readable reason per item."""
    adv, leg = set(adv_ids), set(legacy_tabs)
    reasons = {"omni": [], "quiet": [], "quiet_optional": [], "dcb": [], "gim": []}
    for i in sorted(adv):
        for key, grp in (("omni", _NEED_OMNI), ("quiet", _NEED_QUIET), ("quiet_optional", _USE_QUIET), ("dcb", _NEED_DCB), ("gim", _NEED_GIM)):
            if i in grp:
                reasons[key].append(SPECS[i].label if i in SPECS else i)
    for t in sorted(leg):
        for key, flag in (("omni", "omni"), ("quiet", "quiet"), ("quiet_optional", "quiet_opt"), ("dcb", "dcb")):
            if _LEGACY.get(t, {}).get(flag):
                reasons[key].append(t)
    return {"omni": bool(reasons["omni"]), "quiet": bool(reasons["quiet"]), "quiet_optional": bool(reasons["quiet_optional"]) and not reasons["quiet"],
            "dcb": bool(reasons["dcb"]), "gim": bool(reasons["gim"]), "reasons": reasons}
