import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd
import tec_processor as tp
import plotter as pl

def test_percentage_delta_masks_small_quiet_reference():
    idx = pd.date_range('2025-11-12', periods=3, freq='5min')
    ts = pd.DataFrame({'vtec':[12., 12., 12.]}, index=idx)
    base = pd.DataFrame({'mean':[0.4, 4.9, 5.0], 'std':[0.1]*3, 'n':[5]*3}, index=[0,5,10])
    out = tp.apply_baseline(ts, base, min_quiet_vtec=5.0)
    assert out.dvtec_pct.isna().tolist() == [True, True, False]
    assert np.isfinite(out.dvtec).all()
    assert out.attrs['dvtec_pct_masked_count'] == 2

def test_bad_percentage_threshold_rejected():
    idx = pd.date_range('2025-11-12', periods=1, freq='5min')
    ts = pd.DataFrame({'vtec':[10.]}, index=idx)
    base = pd.DataFrame({'mean':[5.], 'std':[1.], 'n':[5]}, index=[0])
    try:
        tp.apply_baseline(ts, base, min_quiet_vtec=0)
    except ValueError:
        return
    raise AssertionError('non-positive denominator threshold should fail')

def test_phase_annotations_render_and_export():
    idx = pd.date_range('2025-11-12', periods=120, freq='min')
    om = pd.DataFrame({'sym_h':np.r_[np.linspace(0,30,5), np.linspace(30,-200,35), np.linspace(-200,-20,80)],
                       'bz_gsm':np.sin(np.arange(120)/8)*10, 'ae':np.abs(np.sin(np.arange(120)/4))*1000,
                       'dst':np.repeat(np.arange(20),6)[:120]}, index=idx)
    tsidx = pd.date_range('2025-11-12', periods=24, freq='5min')
    ts = pd.DataFrame({'vtec':np.linspace(8,20,24), 'vtec_q':np.full(24,8.), 'dvtec':np.linspace(0,12,24),
                       'dvtec_pct':np.linspace(0,150,24), 'stec':np.linspace(10,30,24)}, index=tsidx)
    fig = pl.plot_synchronized(om, {'A':ts}, {'A':{'lat':5.0}}, idx[0], idx[-1], dmode='pct',
                               phases={'SSC':idx[5], 'Main phase':idx[7], 'Min SYM-H':idx[9], 'Recovery end':idx[90]})
    try:
        assert len(fig.axes) >= 6
        assert len(pl.fig_bytes(fig, 'pdf', 2100)) > 1000
    finally:
        pl.plt.close(fig)
