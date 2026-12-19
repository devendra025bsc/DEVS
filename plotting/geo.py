"""geo.py -- map axes with Cartopy when its Natural Earth data are available, plain lon/lat otherwise."""
from __future__ import annotations

import numpy as np

_COAST_OK = None


def coastlines_available() -> bool:
    global _COAST_OK
    if _COAST_OK is None:
        try:
            import cartopy.feature as cf
            list(cf.COASTLINE.geometries())        # forces the one-off data download now, so failure is catchable
            _COAST_OK = True
        except Exception:
            _COAST_OK = False
    return _COAST_OK


def geo_axes(fig, extent=None, spec=111, projection="PlateCarree"):
    """Returns (ax, transform_kwargs). extent = (lon0, lon1, lat0, lat1)."""
    try:
        import cartopy.crs as ccrs
        import cartopy.feature as cf
        ax = fig.add_subplot(spec, projection=getattr(ccrs, projection)())
        if extent:
            ax.set_extent(extent, crs=ccrs.PlateCarree())
        else:
            ax.set_global()
        if coastlines_available():
            ax.add_feature(cf.LAND, facecolor="0.95", zorder=0); ax.add_feature(cf.COASTLINE, lw=0.5)
            ax.add_feature(cf.BORDERS, lw=0.3, ec="0.5")
        gl = ax.gridlines(draw_labels=projection == "PlateCarree", lw=0.3, color="0.5", alpha=0.5, ls=":")
        if projection == "PlateCarree":
            gl.top_labels = gl.right_labels = False
        return ax, {"transform": ccrs.PlateCarree()}
    except ImportError:
        ax = fig.add_subplot(spec)
        if extent:
            ax.set_xlim(extent[0], extent[1]); ax.set_ylim(extent[2], extent[3])
        else:
            ax.set_xlim(-180, 180); ax.set_ylim(-90, 90)
        ax.set_xlabel("Geographic longitude (°)"); ax.set_ylabel("Geographic latitude (°)")
        ax.set_aspect("equal", adjustable="box")
        return ax, {}


def auto_extent(lats, lons, pad=5.0):
    lats, lons = np.asarray(lats, float), np.asarray(lons, float)
    lats, lons = lats[np.isfinite(lats)], lons[np.isfinite(lons)]
    if not lats.size:
        return None
    return (max(-180, lons.min() - pad), min(180, lons.max() + pad), max(-90, lats.min() - pad), min(90, lats.max() + pad))
