"""Synthetic GPS dual-frequency observations with a KNOWN ionosphere/bias -> processed through the real tec_processor chain."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np, pandas as pd
import tec_processor as tp

def _ephemerides(rng):
    rows, bias = [], {}
    for p in range(6):
        for s in range(4):
            sv = f"G{p*4+s+1:02d}"
            rows.append(dict(sv=sv, sqrtA=5153.7, Eccentricity=0.005, M0=np.radians(90*s+15*p), DeltaN=0.0, Omega0=np.radians(60*p),
                             OmegaDot=-8.0e-9, Io=np.radians(55.0), IDOT=0.0, omega=0.3, Cuc=0, Cus=0, Crc=0, Crs=0, Cic=0, Cis=0, Toe=0.0))
            bias[sv] = rng.uniform(-8, 8)
    mb = np.mean(list(bias.values()))
    return rows, {k: v - mb for k, v in bias.items()}

def make_day_obs(lat, lon, *, seed=1, rcv_bias=21.0, storm_gain=1.0, irregular=False, day="2025-11-12", cfg=None):
    """One UTC day of processed observations (columns of tec_processor.compute_tec)."""
    rng = np.random.default_rng(seed)
    rx = tp.geodetic_to_ecef(lat, lon, 100.0)
    t0 = np.datetime64(f"{day}T00:00:00") + np.timedelta64(tp.GPS_UTC_LEAP_S, "s")
    times = t0 + np.arange(0, 86400, 30) * np.timedelta64(1, "s")
    eph, bias = _ephemerides(rng)
    sow0 = ((t0 - tp.GPS_EPOCH) / np.timedelta64(1, "s")) % 604800
    rows = []
    for e in eph:
        ee = dict(e); ee["Toe"] = float(sow0); sv = e["sv"]
        sow = ((times - tp.GPS_EPOCH) / np.timedelta64(1, "s")) % 604800
        pos = tp.kepler_ecef({k: np.full(len(times), v) for k, v in ee.items() if k != "sv"}, sow - ee["Toe"])
        el, az = tp.sat_azel(rx, pos); vis = el > np.radians(10)
        if vis.sum() < 40: continue
        la, lo = tp.ipp_location(lat, lon, el, az, 350)
        th = ((times - t0) / np.timedelta64(1, "s")) / 3600
        ltn = (th + lo / 15) % 24
        v_true = storm_gain * (25 + 20*np.exp(-((ltn-14)/4)**2) - 8*np.abs(np.sin(np.radians(la)))*2)
        if irregular:
            v_true = v_true + 3*np.sin(2*np.pi*th/0.05)*((th > 6) & (th < 8))
        s_true = v_true / tp.inv_mapping(el, 350)
        sp = s_true - bias[sv]*tp.TECU_PER_NS + rcv_bias + rng.normal(0, 1.0, len(times))
        sl = s_true + rng.uniform(-50, 50) + rng.normal(0, 0.02, len(times))
        k = np.where(vis)[0]; sl[k[len(k)//2:]] += 7.0
        c1 = 2.2e7 + 0*sp; c2 = c1 + sp/tp.A_TECU; l1 = c1/tp.L1_WL; l2 = (c1 - sl/tp.A_TECU)/tp.L2_WL
        rows.append(pd.DataFrame({"time": times[vis], "sv": sv, "c1": c1[vis], "c2": c2[vis], "l1": l1[vis], "l2": l2[vis],
                                  "x": pos[vis, 0], "y": pos[vis, 1], "z": pos[vis, 2]}))
    df = pd.concat(rows, ignore_index=True)
    obs, info = tp.compute_tec(df, rx, cfg or tp.TecConfig(), sat_dcb_ns=bias)
    return obs, info, bias

def stations_dataset(codes_lat_lon, storm_days, quiet_days, *, gaps=None):
    """-> (obs_by, quiet_by, meta, sat_dcb). obs for each day are produced once and time-shifted for extra days."""
    obs_by, quiet_by, meta, sat_dcb = {}, {}, {}, None
    for i, (c, la, lo) in enumerate(codes_lat_lon):
        base, info, bias = make_day_obs(la, lo, seed=10+i, irregular=(abs(la) < 25))
        sat_dcb = bias
        storm = []
        for d, day in enumerate(storm_days):
            o = base.copy(); o["time"] += pd.Timestamp(day) - pd.Timestamp("2025-11-12")
            o["vtec"] *= (1.0 + 0.25*(d == 1))                # day 2 = enhanced 'storm' day
            storm.append(o)
        obs_by[c] = pd.concat(storm, ignore_index=True)
        quiet_by[c] = pd.concat([base.assign(time=base.time + (pd.Timestamp(day) - pd.Timestamp("2025-11-12"))) for day in quiet_days], ignore_index=True)
        meta[c] = {"lat": la, "lon": lo}
    if gaps:
        for c, (g0, g1) in gaps.items():
            o = obs_by[c]; obs_by[c] = o[~((o.time >= pd.Timestamp(g0)) & (o.time < pd.Timestamp(g1)))].reset_index(drop=True)
    return obs_by, quiet_by, meta, sat_dcb


def write_ionex(path, day, truth, hours=(0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24)):
    """IONEX 1.0 writer (2.5° x 5° grid, EXPONENT -1, 9999 = no value) used to test the parser/plots."""
    lats = np.arange(87.5, -87.6, -2.5); lons = np.arange(-180, 180.1, 5.0); L = []
    L += ["     1.0            IONOSPHERE MAPS     GPS                 IONEX VERSION / TYPE", "    -1                                                      EXPONENT",
          "   450.0 450.0   0.0                                        HGT1 / HGT2 / DHGT", "    87.5 -87.5  -2.5                                        LAT1 / LAT2 / DLAT",
          "  -180.0 180.0   5.0                                        LON1 / LON2 / DLON", "                                                            END OF HEADER"]
    d = pd.Timestamp(day)
    for k, h in enumerate(hours):
        t = d + pd.Timedelta(hours=h)
        L += [f"{k+1:6d}                                                      START OF TEC MAP",
              f"{t.year:6d}{t.month:6d}{t.day:6d}{t.hour:6d}{t.minute:6d}{0:6d}                        EPOCH OF CURRENT MAP"]
        for la in lats:
            L.append(f"  {la:6.1f}{-180.0:6.1f}{180.0:6.1f}{5.0:6.1f}{450.0:6.1f}                            LAT/LON1/LON2/DLON/H")
            vals = [int(round(truth(la, lo, h) * 10)) for lo in lons]
            for i in range(0, len(vals), 16):
                L.append("".join(f"{v:5d}" for v in vals[i:i + 16]))
        L.append(f"{k+1:6d}                                                      END OF TEC MAP")
    pathlib.Path(path).write_text("\n".join(L) + "\n")
