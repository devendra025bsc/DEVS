"""
Offline self-test of tec_processor: simulate GPS dual-frequency observables from a known
ionosphere + known biases + cycle slips, then check that STEC/VTEC/ROTI are recovered.
Run:  python tests/test_processor_synthetic.py
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np, pandas as pd
import tec_processor as tp

rng = np.random.default_rng(1)
RX_LAT, RX_LON = 5.6, -0.2                      # Accra-like low-latitude site
rx = tp.geodetic_to_ecef(RX_LAT, RX_LON, 100.0)
t0 = np.datetime64("2025-11-12T00:00:00") + np.timedelta64(tp.GPS_UTC_LEAP_S, "s")  # GPST of 00:00 UTC
times = t0 + np.arange(0, 86400, 30) * np.timedelta64(1, "s")

def true_vtec(t_utc_h, lat_ipp, lon_ipp):
    lt = (t_utc_h + lon_ipp / 15) % 24
    return 25 + 20 * np.exp(-((lt - 14) / 4) ** 2) - 8 * np.abs(np.sin(np.radians(lat_ipp))) * 2

# 24 synthetic broadcast ephemerides (55 deg inclination, 6 planes x 4)
eph_rows, tru_sat_bias = [], {}
for p in range(6):
    for s in range(4):
        sv = f"G{p*4+s+1:02d}"
        eph_rows.append(dict(sv=sv, sqrtA=5153.7, Eccentricity=0.005, M0=np.radians(90 * s + 15 * p),
                             DeltaN=0.0, Omega0=np.radians(60 * p), OmegaDot=-8.0e-9, Io=np.radians(55.0),
                             IDOT=0.0, omega=0.3, Cuc=0, Cus=0, Crc=0, Crs=0, Cic=0, Cis=0, Toe=0.0))
        tru_sat_bias[sv] = rng.uniform(-8, 8)   # ns
for r in eph_rows:  # remove mean so convention (zero-mean sat DCB) holds
    pass
mean_b = np.mean(list(tru_sat_bias.values())); tru_sat_bias = {k: v - mean_b for k, v in tru_sat_bias.items()}

# NOTE: Toe is seconds-of-GPS-week; the epoch is a Sunday-based week so use sow of t0 directly
sow0 = ((t0 - tp.GPS_EPOCH) / np.timedelta64(1, "s")) % 604800
rows = []
for e in eph_rows:
    ee = dict(e); ee["Toe"] = float(sow0)
    sv = e["sv"]
    sow = ((times - tp.GPS_EPOCH) / np.timedelta64(1, "s")) % 604800
    pos = tp.kepler_ecef({k: np.full(len(times), v) for k, v in ee.items() if k != "sv"}, sow - ee["Toe"])
    el, az = tp.sat_azel(rx, pos)
    vis = el > np.radians(10)
    if vis.sum() < 40: continue
    lat_i, lon_i = tp.ipp_location(RX_LAT, RX_LON, el, az, 350)
    th = ((times - t0) / np.timedelta64(1, "s")) / 3600
    v_true = true_vtec(th, lat_i, lon_i)
    # inject a storm-like irregularity patch (06-08 UT) on every satellite
    v_true = v_true + 3 * np.sin(2 * np.pi * th / 0.05) * ((th > 6) & (th < 8))
    s_true = v_true / tp.inv_mapping(el, 350)
    rcv_b = 21.0   # TECU unknown receiver bias
    sat_b_tecu = tru_sat_bias[sv] * tp.TECU_PER_NS
    # measured STEC_P = true - DCB_sat(P1-P2 convention)*A + rcv ; STEC_L = true + const
    stec_p = s_true - sat_b_tecu + rcv_b
    amb = rng.uniform(-50, 50)
    stec_l = s_true + amb
    # cycle slip halfway through visibility
    k = np.where(vis)[0]; stec_l[k[len(k) // 2:]] += 7.0
    stec_p = stec_p + rng.normal(0, 1.2, len(times)); stec_l = stec_l + rng.normal(0, 0.02, len(times))
    # convert back to metres/cycles: dP = stec_p/A ; L1m-L2m = stec_l/A
    c1 = 2.2e7 + 0 * stec_p; c2 = c1 + stec_p / tp.A_TECU
    l1 = c1 / tp.L1_WL; l2 = (c1 - stec_l / tp.A_TECU) / tp.L2_WL
    rows.append(pd.DataFrame({"time": times[vis], "sv": sv, "c1": c1[vis], "c2": c2[vis], "l1": l1[vis], "l2": l2[vis],
                              "x": pos[vis, 0], "y": pos[vis, 1], "z": pos[vis, 2], "vtec_true": v_true[vis]}))
df = pd.concat(rows, ignore_index=True)
print(f"synthetic obs: {len(df)} rows, {df.sv.nunique()} sats")

cfg = tp.TecConfig()
obs, info = tp.compute_tec(df.drop(columns="vtec_true"), rx, cfg, sat_dcb_ns=tru_sat_bias)
print("info:", info)
assert info["absolute_vtec_valid"] and info["sat_dcb_applied"]
# A partial monthly satellite-DCB set must never be mixed with uncorrected PRNs.
partial_dcb = dict(tru_sat_bias)
partial_dcb.pop(sorted(partial_dcb)[0])
_, partial_info = tp.compute_tec(df.drop(columns="vtec_true"), rx, cfg, sat_dcb_ns=partial_dcb)
assert not partial_info["sat_dcb_applied"]
assert not partial_info["absolute_vtec_valid"]
assert partial_info["sat_dcb_coverage"] < 1.0
assert partial_info["relative_pin_percentile"] == 2.0
# match truth
key = pd.DataFrame({"time": df.time - np.timedelta64(tp.GPS_UTC_LEAP_S, "s"), "sv": df.sv, "vt": df.vtec_true})
m = obs.merge(key, on=["time", "sv"])
err = (m.vtec - m.vt)[m.el >= 30]
print(f"VTEC error (el>=30): mean {err.mean():+.2f}  std {err.std():.2f}  TECU  (receiver bias injected 21.0, recovered {info['rx_bias_tecu']:.2f})")
assert abs(info["rx_bias_tecu"] - 21.0) < 3.0, "receiver bias not recovered"
assert abs(err.mean()) < 2.0 and err.std() < 3.0

ts = tp.aggregate_station(obs)
quiet = ts.copy(); base = tp.quiet_baseline(quiet)
ts2 = tp.apply_baseline(ts, base)
assert np.nanmax(np.abs(ts2.dvtec)) < 1e-6
r_in = ts.roti[(ts.index.hour >= 6) & (ts.index.hour < 8)].mean()
r_out = ts.roti[(ts.index.hour >= 12) & (ts.index.hour < 14)].mean()
print(f"ROTI in patch {r_in:.3f} vs outside {r_out:.3f} TECU/min")
assert r_in > 3 * r_out

kt, kl, Z = tp.keogram(obs, "2025-11-12", "2025-11-13", lat_step=2, t_step_min=10)
print("keogram", Z.shape, "finite fraction", np.isfinite(Z).mean().round(2))
f = tp.dip_features("2025-11-12")
print("dip equator lat at lon 0 / 100:", np.interp([0, 100], f["equator"][0], f["equator"][1]).round(1))
obs.to_pickle("/tmp/synthetic_obs.pkl")
print("ALL PROCESSOR TESTS PASSED")

# Observable-pair selection must not silently mix unrelated signal codes.
cols = pd.DataFrame(columns=["C1C", "C2W", "L1C", "L2W", "C1W", "C2W", "L1W", "L2W"])
cp, lp, compatible = tp._select_observable_pair(cols)
assert cp == ("C1W", "C2W") and lp == ("L1W", "L2W") and compatible
fallback_cols = pd.DataFrame(columns=["C1C", "C2W", "L1C", "L2W"])
cp, lp, compatible = tp._select_observable_pair(fallback_cols)
assert cp == ("C1C", "C2W") and not compatible
print("OBSERVABLE PAIR TESTS PASSED")
