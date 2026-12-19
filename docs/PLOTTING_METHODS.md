# DEVS 2.0 – scientific basis of each plot

Every plot below is a separate PNG. "Verified" = the definition was checked against the cited source during development;
"standard" = textbook/standard-reference method implemented from its published definition.

| Plot | Method as implemented | Source |
|---|---|---|
| ROTI (series, per PRN) | ROT = ΔSTEC/Δt (TECU/min); ROTI = √(⟨ROT²⟩−⟨ROT⟩²) over **5 min** (configurable), per arc, centred window, population moments (ddof = 0). Station value = mean/median/max over PRNs (user choice, stated on the figure). Interpretation threshold 0.5 TECU/min is adjustable. | Pi et al. (1997), GRL 24(18), 2283–2286, doi:10.1029/97GL02273 — *verified* |
| ROTI map | IPP samples binned on a lat×lon grid (default 2.5°×5°), **median per bin**, ≥3 samples; empty bins blank (never zero). | JPL/IGS ROTI maps (CDAWeb `roti15min_jpl` README: 5-min ROTI, 2.5°×5° grid, median) — *verified* |
| ROTI local-time × DOY | Occurrence = fraction of ROTI ≥ threshold per (day, LT bin), LT at the IPP; bins with <5 samples blank. | occurrence statistics, standard practice |
| dTEC / dSTEC | dTEC = vertical TEC − centred **60-min running mean** along each arc; arc edges/short arcs masked (never extrapolated). | Tsugawa et al. (2007), GRL 34, L22101, doi:10.1029/2007GL031663 — *verified* (they use a 300 km shell; DEVS default is 350 km, configurable) |
| dTEC map, keogram (dTEC), hodochron | dTEC at IPPs; keogram cells = median; ΔVTEC keogram subtracts the quiet-day median on the same (coordinate, UT-time-of-day) grid. Gaps are NOT interpolated unless the user opts in (then only ≤ max_gap°). | Tsugawa et al. (2007); standard |
| Hodochron speed | Per distance bin the time of the largest |dTEC| after the event; Theil–Sen line; reported only if ≥6 bins exceed 3σ of pre-event noise, else "not estimated". | standard robust regression |
| Wavelet scalogram | Morlet ω0 = 6, FFT implementation, zero padding, cone of influence e-folding √2·s, 95 % significance against lag-1 red noise (χ², 2 dof). Input must be a gap-free segment ≥ 64 samples (no gap filling). | Torrence & Compo (1998), BAMS 79, 61–78 — *standard* |
| 3-D FFT / slowness spectrum | dTEC → (t,y,x) cube → Hann window → FFT(x,y), inverse FFT(t) so cos(k·x−ωt) peaks at (+k,+f); direction = bearing of k; v = λ/P. **Refuses** networks with <10 receivers, <25 % cell coverage or <16 frames. Validated on a synthetic plane wave (λ 300 km, 20 min, 135° → recovered 311 km, 20.0 min, 136°, 259 m/s vs 250). | Fourier-domain TID analysis in the spirit of Tsugawa et al. (2007) maps; the M-transform of Perwitasari et al. is *not* implemented |
| GIM / differential map | IONEX 1.x parser: EXPONENT scaling, 16I5 rows, 9999 → NaN. Differential map = storm map − mean of quiet-day maps at the same UT epoch (grids must match; no silent resampling). | Schaer, Gurtner & Feltens (1998), IONEX v1.0 — *standard* |
| Validation vs GIM | Matched at the **IPP** (linear in time, bilinear in space). Bias, RMSE, MAE, r, N. Refused if satellite DCBs were not applied (VTEC then relative) unless explicitly allowed (figure then labelled RELATIVE). IRI-2020/NeQuick: supply their VTEC at the same points (no engine bundled). | — |
| VTEC anomaly box plot | Box = Q1–Q3, whiskers 1.5×IQR, outliers as points; bins with <3 samples omitted. | Tukey (1977) *Exploratory Data Analysis* — *standard* |
| Polar TEC | Centred-dipole magnetic latitude/MLT (pole 80.7°N, 72.7°W), noon at top; labelled "approximate; not AACGM/apex". Needs ≥200 IPPs poleward of the cut-off. | dipole geometry |
| Skyplot, IPP trajectory | Azimuth/elevation from broadcast ephemeris; IPP on a thin shell (350 km default): ψ = π/2 − E − asin(Re/(Re+h)·cos E). | thin-shell model |
| DCB | Satellite DCB from the CODE monthly P1–P2 file (ns); receiver bias per day (min-scalloping). Error bars **only** if an RMS is supplied. | CODE products |
| Space-weather panel | Rows VTEC, ΔVTEC, ROTI, Bz, Vsw, Dst (hourly step), Kp (3-hourly bars), AE; one UTC axis; OMNI gaps shaded and % missing printed. | OMNIWeb |
| Tomography | **Not implemented** (needs dense crossing rays, regularised inversion, background model and validation). The plot is disabled with the reasons listed. | — |

## Known limitations
* Absolute VTEC needs a complete compatible satellite DCB set **and** a successful receiver-bias estimate. Partial DCB sets are not applied. If either condition fails, DEVS solves the STEC offset so the 2nd percentile of high-elevation VTEC is exactly 1 TECU; this is only a relative reference, never an absolute calibration.
* GPS L1/L2 only. Station VTEC aggregates PRNs by the median above the elevation mask (stated on figures); stations are never averaged together.
* Local time is mean solar time (UT + lon/15); the equation of time is ignored.
* Polar plots use a centred dipole, not AACGM/apex coordinates.
