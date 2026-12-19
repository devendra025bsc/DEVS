# DEVS v2.2.0 — Scientific formula and implementation audit

**Scope.** This document records the equations implemented in the RINEX/TEC processing chain, the checks added in v2.2.0, and the limits that must remain visible when interpreting plots. Passing numerical tests establishes code-level consistency; it does not replace validation against independently processed real observations or a peer-reviewed scientific review.

## 1. Dual-frequency GPS L1/L2 TEC

For GPS L1 = 1575.42 MHz and L2 = 1227.60 MHz, with the geometry-free code combination in metres,

\[
S_{P}=A_{TEC}(P_2-P_1),\qquad
A_{TEC}=\frac{f_1^2f_2^2}{40.3(f_1^2-f_2^2)\,10^{16}}.
\]

The implemented constant is **9.5196432883 TECU m\(^{-1}\)** for the exact frequencies and 40.3 constant in the source. The frequently quoted 9.52 or 9.5238 is a rounded/conventional coefficient; figures and metadata use the internally consistent implementation constant.

The carrier-phase geometry-free combination is

\[
S_{L}=A_{TEC}(\lambda_1 L_1-\lambda_2 L_2),
\]

where each \(L_i\) is in cycles and \(\lambda_i=c/f_i\). Code and phase combinations have the same positive ionospheric TEC sign, while the phase combination contains an unknown ambiguity per uninterrupted arc.

### Carrier-to-code leveling

For each satellite arc, the phase offset is estimated from the code-minus-phase difference with elevation weights

\[
w_i=\sin^2(E_i),\qquad
B_a=\frac{\sum_{i\in a}w_i(S_{P,i}-S_{L,i})}{\sum_{i\in a}w_i},\qquad
STEC_i=S_{L,i}+B_a.
\]

DEVS performs up to two robust clipping passes using a 3-sigma residual threshold with a 1 TECU minimum tolerance. **The final arc offset is recomputed from the final retained mask**; this was corrected in v2.2.0 so rejected code outliers do not remain in the final offset estimate. Arcs are split at satellite changes, time gaps, and large geometry-free phase jumps. ROT differences never bridge an arc boundary or a configured gap.

## 2. Satellite and receiver differential code biases

CODE monthly products use the GPS P1–P2 satellite DCB convention. For the supported P1/P2-compatible observation pairs, DEVS applies the satellite term with the sign used in the standard GPS L1/L2 TEC relationship:

\[
STEC\;\propto\;(P_2-P_1)-0.647T_{GD}+DCB_{r,P1-P2}.
\]

The conversion from a DCB in nanoseconds uses

\[
TECU_{ns}=A_{TEC}\,c\,10^{-9}\approx2.85391726\;TECU/ns.
\]

A P1–P2 product is **not** applied to a different observable definition. The code also refuses to apply a partial satellite set: every satellite retained for that station-day must have a finite compatible CODE DCB before any satellite correction is applied. The station-day report stores coverage and missing PRNs.

After a complete compatible satellite correction, the receiver bias is estimated by minimum scalloping. With

\[
m_i=\sqrt{1-\left(\frac{R_E}{R_E+h}\cos E_i\right)^2},\qquad a_i=STEC_i m_i,
\]

the least-squares offset that minimizes the sum of within-time-bin inter-satellite VTEC scatter is

\[
b_r=\frac{\sum_k n_k\,\operatorname{Cov}_k(a,m)}
          {\sum_k n_k\,\operatorname{Var}_k(m)}.
\]

Only bins with at least three samples contribute. The code uses UTC-aligned five-minute bins and returns an invalid/NaN bias when geometry is degenerate.

**Absolute VTEC is declared valid only when both conditions hold:** a complete compatible satellite DCB set was applied, and the receiver-bias estimate is finite. Otherwise, DEVS applies no partial satellite correction and uses a reproducible relative reference: it solves for the STEC offset for which the 2nd percentile of finite high-elevation VTEC is exactly 1 TECU. If there are no observations at or above the requested reference elevation, all finite elevations are used and this fallback is recorded. This 1-TECU pin is **not an absolute calibration** and must not be compared with calibrated absolute VTEC as though it were.

## 3. Thin-shell mapping and ionospheric pierce point

For shell height \(h\), Earth radius \(R_E=6371\) km and satellite elevation \(E\), the implemented VTEC mapping cosine is

\[
\cos\chi'=m(E)=\sqrt{1-\left(\frac{R_E}{R_E+h}\cos E\right)^2},
\qquad VTEC=STEC\,m(E).
\]

The central angle between receiver and IPP is

\[
\psi=\frac{\pi}{2}-E-\sin^{-1}\!\left(\frac{R_E}{R_E+h}\cos E\right).
\]

The IPP latitude/longitude are then obtained by spherical forward-geodesic geometry using azimuth. The default shell is 350 km and is configurable. This is a single-layer approximation, not a vertically resolved ionosphere.

## 4. Broadcast orbit frame and time conversion

Broadcast Kepler elements are propagated to estimated signal-transmission time. DEVS then rotates the satellite ECEF vector into the receive-epoch ECEF frame:

\[
\theta=\omega_E\tau,\qquad
\begin{bmatrix}x_r\\y_r\\z_r\end{bmatrix}=
\begin{bmatrix}\cos\theta&\sin\theta&0\\-\sin\theta&\cos\theta&0\\0&0&1\end{bmatrix}
\begin{bmatrix}x_s\\y_s\\z_s\end{bmatrix}.
\]

A valid mean of the dual-frequency code pseudoranges supplies the per-observation flight-time estimate \(\tau\approx\bar P/c\); if unavailable, the code uses the documented 75 ms approximation. The v2.2.0 regression test checks the rotation sign, preserved vector norm and unchanged z coordinate. This is the ECEF frame-rotation correction (Sagnac correction) required when transmit-time satellite coordinates are used with receive-time receiver coordinates.

RINEX time tags are GPST. UTC conversion now uses the historical GPS–UTC leap-second schedule instead of subtracting 18 s for every date. **18 s is the applicable offset from 2017-01-01 onward**; older data use the offset valid at that epoch. GPS week rollover is handled in the broadcast-orbit time difference.

**Precision limitation:** the signal flight time is estimated from code pseudorange rather than solved iteratively with satellite clock bias and a full receiver-clock solution. The orbit model is broadcast Keplerian, not a precise-orbit/precise-clock solution. The resulting geometry is more complete than the previous unrotated calculation but should not be described as a survey-grade precise point positioning solution.

## 5. ROT and ROTI

Within each uninterrupted satellite-receiver arc,

\[
ROT_i=\frac{STEC_i-STEC_{i-1}}{(t_i-t_{i-1})/60}\quad [TECU/min].
\]

Differences with non-positive elapsed time, a new arc, or a gap longer than the configured limit are masked. The default ROTI interval is five minutes and is centred on each output epoch:

\[
ROTI(t)=\sqrt{\frac{1}{N}\sum_{i=1}^{N}ROT_i^2-
                  \left(\frac{1}{N}\sum_{i=1}^{N}ROT_i\right)^2}.
\]

This is the **population** standard deviation (ddof = 0), evaluated separately for each arc. Minimum sample count scales with the observed median cadence (at least 60% of the nominal interval, with a floor of three samples), so 1 Hz and 30 s observations do not use the same arbitrary fixed sample count. Station summaries aggregate individual PRN values only after per-arc ROTI has been calculated.

## 6. dTEC, quiet-day departures and keograms

For each satellite-receiver arc, dTEC is

\[
dTEC(t)=VTEC(t)-\overline{VTEC}_{W}(t),
\]

where \(\overline{VTEC}_{W}\) is a centred running mean (default 60 min; configurable). Samples are retained only when at least 80% of the nominal window samples are available; gaps and arc edges are not extrapolated.

Station-level quiet-day departures use

\[
\Delta VTEC(t)=VTEC_{storm}(t)-\overline{VTEC}_{quiet}(UT\ time\ of\ day),
\]

with the quiet mean and sample standard deviation calculated from the selected quiet days. Percentage departures are masked when the quiet reference is below the configured positive floor (default 5 TECU); they are not clipped or divided by a near-zero number.

Keogram cells use the **median** of IPP observations in the corresponding coordinate/time bin. Empty cells remain NaN. Interpolation is disabled by default and, when explicitly enabled, is limited to gaps no wider than the selected maximum. The legacy `tec_processor.keogram` routine was updated in v2.2.0 to match the median-cell method already used by the advanced plotting module.

## 7. IONEX, wavelet and TID analyses

- IONEX TEC integers are scaled by \(10^{EXPONENT}\); the missing-value marker 9999 becomes NaN. GIM validation matches station IPPs by linear time and bilinear spatial interpolation; it does not silently extrapolate outside map coverage.
- The wavelet panel uses the Morlet continuous wavelet transform (\(\omega_0=6\)), the stated cone of influence and a 95% chi-square significance threshold against an AR(1) red-noise background. The lag-1 coefficient is allowed to be positive or negative; missing/undefined coefficients fall back to zero. Input is a contiguous gap-free segment; DEVS does not fill missing time samples.
- The 3-D TID spectrum uses the selected dTEC space-time cube, a Hann window, spatial FFT and temporal spectrum. It is gated by receiver count, cell coverage and number of frames. The current regression uses a synthetic plane wave with a known wavelength, period and bearing; this does not establish accuracy for all real sampling geometries.

## 8. S4 and external models

GPS_TEC `.CMN` S4 values are imported as provided and plotted with 0.2, 0.3 and 0.5 reference lines. DEVS does **not** recompute S4 from raw signal intensity in the current implementation. IRI/NeQuick comparisons require user-supplied model VTEC at matched IPPs; no IRI/NeQuick engine is bundled. Tomographic inversion remains unavailable because a validated regularized inversion, background model, geometry screening and independent validation are not implemented.

## 9. Publication export policy

All publication PNGs are rasterized at **2100 DPI**. PDF and SVG retain vector text/lines and use 2100 DPI for rasterized components. Interactive/thumbnail previews are deliberately low-resolution and are never written as publication output. If a figure would exceed the configured pixel/memory safety limit at 2100 DPI, DEVS reports the failure rather than silently reducing resolution. Users should reduce the number of traces/panels or export station subsets separately; the application does not silently change the DPI.

## 10. Verification and remaining limitations

The v2.2.0 offline regression suite checks the TEC conversion coefficient, thin-shell mapping limits, zenith IPP, exact relative-reference percentile, historical GPST–UTC offsets, Sagnac rotation, final carrier-level offset after clipping, median keogram cells, population ROTI, provider credential isolation, and exact 2100-DPI PNG dimensions/metadata. A synthetic full-day processor run checks recovery of an injected receiver bias and ensures that partial satellite DCB coverage falls back to explicitly relative VTEC.

Still requiring external validation: live provider authentication/downloads, independent comparison against a trusted GNSS processing package on real RINEX, real GPS_TEC samples across formats, model validation against an external IRI/NeQuick run, and Windows compiled-installer testing. The methods above must be reported with their limitations in any manuscript or figure caption.

## References

1. Pi, X., Mannucci, A. J., Lindqwister, U. J., and Ho, C. M. (1997). Monitoring of global ionospheric irregularities using the worldwide GPS network. *Geophysical Research Letters*, 24(18), 2283–2286. https://doi.org/10.1029/97GL02273
2. Tsugawa, T., Saito, A., Otsuka, Y., and colleagues (2007). Ionospheric disturbances detected by GPS total electron content observations during a geomagnetic storm. *Geophysical Research Letters*, 34, L22101. https://doi.org/10.1029/2007GL031663
3. Hu, W., and Farrell, J. A. (2024). Derivation of the Sagnac (Earth-rotation) correction and analysis of its accuracy for GNSS applications. *Journal of Geodesy*, 98, 102. https://doi.org/10.1007/s00190-024-01914-6
4. Estimation and Analysis of GNSS Differential Code Biases Using a Multi-Spacing Software Receiver (2021). *Sensors*, 21(2), 443. https://doi.org/10.3390/s21020443
5. Torrence, C., and Compo, G. P. (1998). A practical guide to wavelet analysis. *Bulletin of the American Meteorological Society*, 79(1), 61–78. https://doi.org/10.1175/1520-0477(1998)079<0061:APGTWA>2.0.CO;2
6. Schaer, S., Gurtner, W., and Feltens, J. (1998). IONEX: The IONosphere Map EXchange Format Version 1. IGS. https://ftp.aiub.unibe.ch/ionex/ionex1.pdf
