"""3-D FFT TID analysis recovers a known plane wave; gating refuses a sparse network.  python tests/test_fft_synthetic.py"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np, pandas as pd
from plotting import fft_analysis as F

def synth(n_rx, seed=1, lam=300., P=1200., bear=135., T=7200, noise=0.2):
    rng = np.random.default_rng(seed); k = 1 / lam
    kx, ky, om = k * np.sin(np.radians(bear)), k * np.cos(np.radians(bear)), 1 / P
    lat0, lon0, R = 40., -100., 6371.
    n_t = T // 30
    xs, ys = rng.uniform(-600, 600, (2, n_rx, 1, 1)); off = rng.uniform(-150, 150, (2, n_rx, n_t, 2))
    x, y = xs + off[0], ys + off[1]; tt = (np.arange(n_t) * 30.)[None, :, None]
    v = np.cos(2 * np.pi * (kx * x + ky * y - om * tt)) + rng.normal(0, noise, x.shape)
    t = pd.Timestamp('2025-11-12') + pd.to_timedelta(np.broadcast_to(tt, x.shape).ravel(), unit='s')
    stn = np.repeat([f"S{i:03d}" for i in range(n_rx)], n_t * 2)
    return pd.DataFrame({'time': t, 'lat_ipp': (lat0 + np.degrees(y / R)).ravel(), 'lon_ipp': (lon0 + np.degrees(x / (R * np.cos(np.radians(lat0))))).ravel(),
                         'dtec': v.ravel(), 'stn': stn})

if __name__ == "__main__":
    d = synth(150)
    sp = F.tid_spectrum(d, '2025-11-12', '2025-11-12 02:00', cell_km=40, dt_s=60)
    print(f"lambda={sp.wavelength_km:.0f} km (300)  P={sp.period_min:.1f} min (20)  bearing={sp.bearing_deg:.0f} deg (135)  v={sp.phase_speed_m_s:.0f} m/s (250)  SNR={sp.snr:.0f}  coverage={sp.coverage:.0%}")
    assert abs(sp.wavelength_km - 300) < 45 and abs(sp.period_min - 20) < 3
    assert abs((sp.bearing_deg - 135 + 180) % 360 - 180) < 12 and abs(sp.phase_speed_m_s - 250) < 45
    for few in (5,):
        try: F.tid_spectrum(synth(few), '2025-11-12', '2025-11-12 02:00'); raise SystemExit("gate failed")
        except F.InsufficientCoverage as e: print("sparse network refused:", str(e)[:70], "...")
    print("FFT TESTS PASSED")
