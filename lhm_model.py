"""LHM (Landelijk Hydrologisch Model) fresh-salt groundwater results: 2020 timestep only.

Source: locally provided IDF rasters (head, freshwater-equivalent head,
chloride concentration and face fluxes) for the LHM4.1-ZZ transient
fresh-salt run, plus a NetCDF layer-geometry grid (top/bottom per layer, on
the same 250 m national RD grid). Only the 2020-01-01 timestep is used;
other sea-level scenarios/timesteps from the same archived project are
explicitly out of scope for now.

All IDF reading and along-line sampling uses imod-python
(``imod.idf.open``, ``imod.select.cross_section_linestring``,
``imod.evaluate.streamfunction_linestring``), per explicit instruction,
rather than a custom reader. ``import imod`` is slow (tens of seconds on a
clean environment); it is therefore imported lazily on first use here, not
at module import time, so it does not slow down unrelated requests.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path

import numpy as np
import xarray as xr
from shapely.geometry import LineString

from geology_section import map_trace, sample_line, validate_request
import lhm_cache

LHM_DIR = r"C:\data\NHIzoetzout\LHMzz"
LHM_TOPBOT_PATH = r"C:\data\NHIzoetzout\LHMzz\top_bot.nc"
# head/conc/bdgfrf/bdgfff/bdgflf and head_fresh's first segment use a 12-digit
# (no-seconds) timestamp; head_fresh's second, trailing segment uses 14 digits.
# Verified directly against the supplied files, not assumed from naming convention.
TIMESTAMP = "202001010000"
TIMESTAMP_SECONDS = "20200101000000"
LAYER_COUNT = 39
SEEPAGE_LAYER = 10  # bottom Holocene cover layer, per user instruction
# LHM's top_bot.nc marks an inactive/pinched-out layer at a cell with a
# placeholder near/above this value, never a real Dutch land-surface
# elevation; such cells are treated as missing, not interpreted as geology.
INACTIVE_ELEVATION_M = 90.0


def _imod():
    import imod  # Imported lazily: slow (tens of seconds), must not delay unrelated requests.
    return imod


def lhm_dir() -> Path:
    return Path(os.environ.get("LHM_DIR", LHM_DIR))


def topbot_path() -> Path:
    return Path(os.environ.get("LHM_TOPBOT_PATH", LHM_TOPBOT_PATH))


def _drop_singleton_time(da: xr.DataArray) -> xr.DataArray:
    """``imod.idf.open`` parses each filename timestamp into its own size-1 dim; drop all but layer/y/x."""
    extra = [dim for dim in da.dims if dim not in ("layer", "y", "x")]
    if extra:
        da = da.squeeze(extra, drop=True)
    return da


def open_layers(folder: str, prefix: str) -> xr.DataArray:
    """Open all 39 layers of one standard-named LHM variable for the 2020 timestep."""
    imod = _imod()
    path = lhm_dir() / folder / f"{prefix}_{TIMESTAMP}_l*.idf"
    return _drop_singleton_time(imod.idf.open(str(path)))


def open_head_fresh(layers: np.ndarray) -> xr.DataArray:
    """``head_fresh`` repeats the time/layer suffix twice with different digit counts, which
    confuses imod's automatic multi-file grouping (``CoordinateValidationError``). Each layer's
    exact filename is deterministic, so every layer is opened individually (still via
    ``imod.idf.open``, with filename parsing disabled) and concatenated explicitly instead.
    ``layers`` is the same layer set already resolved from the geometry grid, so this never
    assumes a fixed layer count independent of what the rest of the section actually uses.
    """
    imod = _imod()
    arrays = []
    for layer in layers:
        layer = int(layer)
        path = lhm_dir() / "head_fresh" / f"head_{TIMESTAMP}_l{layer}_{TIMESTAMP_SECONDS}_l{layer}.idf"
        arrays.append(_drop_singleton_time(imod.idf.open(str(path), pattern="{name}")))
    return xr.concat(arrays, dim=xr.DataArray(list(map(int, layers)), dims="layer", name="layer"))


@lru_cache(maxsize=1)
def layer_geometry() -> xr.Dataset:
    """Lazily load the (layer, y, x) top/bottom elevation grid once per process."""
    return xr.open_dataset(topbot_path())


def layer_top_bottom(ds: xr.Dataset, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Nearest-cell top/bottom per layer at each (x, y); inactive placeholders become NaN.

    Returns arrays shaped (sample, layer).
    """
    selected = ds.sel(x=xr.DataArray(xs, dims="sample"), y=xr.DataArray(ys, dims="sample"), method="nearest")
    top = np.asarray(selected.top.transpose("sample", "layer"), dtype=float).copy()
    bot = np.asarray(selected.bot.transpose("sample", "layer"), dtype=float).copy()
    invalid = (~np.isfinite(top)) | (~np.isfinite(bot)) | (top >= INACTIVE_ELEVATION_M) | (bot >= INACTIVE_ELEVATION_M)
    top[invalid] = np.nan
    bot[invalid] = np.nan
    return top, bot


def sample_variable(da: xr.DataArray, xs: np.ndarray, ys: np.ndarray, layers: np.ndarray | None = None) -> np.ndarray:
    """Nearest-cell sample of a (layer, y, x) variable at each (x, y). Returns (sample, layer).

    If ``layers`` is given, the array is first reindexed to exactly that
    layer-label order (raising if a layer is missing), so stacking variables
    sampled independently never silently misaligns differently ordered
    layer axes (e.g. lexicographic vs numeric layer sorting between sources).
    """
    if layers is not None:
        da = da.sel(layer=layers)
    selected = da.sel(x=xr.DataArray(xs, dims="sample"), y=xr.DataArray(ys, dims="sample"), method="nearest")
    return np.asarray(selected.transpose("sample", "layer"), dtype=float)


def cross_section_streamfunction(frf: xr.DataArray, fff: xr.DataArray, line: LineString):
    """Stream function along the drawn line, using imod's cell-traversal cross-section sampling.

    Returns the imod DataArray with dims ("s", "layer"); "s" is the actual
    along-line distance in metres (matching the section's own distance axis),
    stored as a coordinate by imod (cumulative segment length to each cell
    centre), not a regularly spaced resample.
    """
    imod = _imod()
    return imod.evaluate.streamfunction_linestring(frf, fff, line)


def number(value: float) -> float | None:
    return round(float(value), 4) if np.isfinite(value) else None


def streamlines_from_streamfunction(sf, ds, line: LineString, options: dict, n_streamlines: int = 12) -> list[list[list[float]]]:
    """Extract streamline polylines in (distance_m, elevation_m_nap) by contouring the stream function.

    The stream function is only defined on an irregular (distance, layer-index)
    grid; each layer's elevation varies along the line, so fractional
    layer-index contour coordinates are mapped to elevation by linearly
    interpolating between adjacent layer-centre elevations at that position.
    This is a qualitative flow-direction visualisation (Olsthoorn's stream-
    function method, as used by ``imod.visualize.streamfunction``), not a
    particle-tracking travel-time estimate.
    """
    from skimage import measure

    sf = sf.transpose("s", "layer")
    values = np.asarray(sf.values, dtype=float)
    distances = np.asarray(sf["s"].values, dtype=float)
    if values.size == 0 or np.all(~np.isfinite(values)):
        return []
    points = [line.interpolate(float(d)) for d in distances]
    xs = np.array([p.x for p in points])
    ys = np.array([p.y for p in points])
    top, bot = layer_top_bottom(ds, xs, ys)
    centre = (top + bot) / 2.0
    # Layers are only valid (geometrically defined) where both top and bottom resolved.
    layer_valid = np.isfinite(centre)
    masked = np.where(layer_valid, values, np.nan)
    finite = masked[np.isfinite(masked)]
    if finite.size == 0:
        return []
    levels = np.linspace(np.nanmin(finite), np.nanmax(finite), n_streamlines + 2)[1:-1]
    lines = []
    for level in levels:
        for contour in measure.find_contours(np.nan_to_num(masked, nan=-1e30), level):
            path = []
            for row, col in contour:
                i0, i1 = int(np.floor(row)), min(int(np.ceil(row)), len(distances) - 1)
                frac = row - i0
                dist = distances[i0] * (1 - frac) + distances[i1] * frac
                j0, j1 = int(np.floor(col)), min(int(np.ceil(col)), centre.shape[1] - 1)
                cfrac = col - j0
                if not (np.isfinite(centre[i0, j0]) and np.isfinite(centre[min(i0, len(distances) - 1), j1])):
                    path = None
                    break
                elevation = centre[i0, j0] * (1 - cfrac) + centre[i0, j1] * cfrac
                if not (options["bottom"] <= elevation <= options["top"]):
                    path = None
                    break
                path.append([number(dist), number(elevation)])
            if path and len(path) >= 2:
                lines.append(path)
    return lines


def _lhm_section_uncached(payload: dict) -> dict:
    """Sample 2020 LHM heads/chloride on the drawn line and derive flow-direction streamlines."""
    line, options = validate_request(payload)
    distance, xs, ys = sample_line(line)
    common = {
        "coordinates_wgs84": payload["coordinates"], "coordinates_rd": list(map(list, line.coords)),
        "length_m": line.length, "map_trace": map_trace(line),
        "crs": "EPSG:28992", "vertical_datum": "m NAP (positive upward)", **options,
        "distance": [number(v) for v in distance], "source": str(lhm_dir()), "timestamp": TIMESTAMP,
    }
    warnings = []
    try:
        ds = layer_geometry()
        top, bot = layer_top_bottom(ds, xs, ys)
        layer_labels = np.asarray(ds.layer.values)
        head = sample_variable(open_layers("head", "head"), xs, ys, layers=layer_labels)
        head_fresh = sample_variable(open_head_fresh(layer_labels), xs, ys, layers=layer_labels)
        conc = sample_variable(open_layers("conc", "conc"), xs, ys, layers=layer_labels)
    except Exception as error:
        return {**common, "status": "error", "error": f"{type(error).__name__}: {error}"}

    layers = []
    for layer_index in range(top.shape[1]):
        layer_top, layer_bot = top[:, layer_index], bot[:, layer_index]
        valid = np.isfinite(layer_top) & np.isfinite(layer_bot)
        clipped_top = np.minimum(layer_top, options["top"])
        clipped_bot = np.maximum(layer_bot, options["bottom"])
        visible = valid & (clipped_top > clipped_bot)
        if not visible.any():
            continue

        def clean(values):
            return [number(v) if ok else None for v, ok in zip(values, visible)]

        layers.append({
            "layer": int(layer_labels[layer_index]),
            "top": clean(layer_top), "bottom": clean(layer_bot),
            "head": clean(head[:, layer_index]), "head_fresh": clean(head_fresh[:, layer_index]),
            "chloride_g_l": clean(conc[:, layer_index]),
        })
    if not layers:
        return {**common, "status": "error",
                "error": "No LHM layer is active (all top/bottom values missing) along this line/elevation window."}

    try:
        frf, fff = open_layers("bdgfrf", "bdgfrf"), open_layers("bdgfff", "bdgfff")
        sf = cross_section_streamfunction(frf, fff, line)
        streamlines = streamlines_from_streamfunction(sf, ds, line, options)
    except Exception as error:
        streamlines = []
        warnings.append(f"Streamlines unavailable: {type(error).__name__}: {error}")

    return {
        **common, "status": "ok", "layers": layers, "streamlines": streamlines,
        "warnings": warnings + [
            "LHM results are shown for 2020 only; other sea-level scenarios/timesteps are not available here.",
            "Streamlines are a qualitative stream-function contouring of projected horizontal flux "
            "(Olsthoorn's method, as used by imod.visualize.streamfunction); they show flow direction, "
            "not particle travel time, and flow perpendicular to the line is not represented.",
            "Layer top/bottom values at or above "
            f"{INACTIVE_ELEVATION_M:.0f} m NAP are LHM placeholders for an inactive/pinched-out layer "
            "at that position and are treated as missing, not real elevations.",
        ],
    }


def lhm_section(payload: dict) -> dict:
    """Cache-aware entry point: reuse a persisted result for the exact same line/elevation window."""
    try:
        line, options = validate_request(payload)
    except ValueError as error:
        return {"status": "error", "error": str(error)}
    key = json.dumps({
        "coordinates": list(map(list, line.coords)), "top": options["top"], "bottom": options["bottom"],
        "source": str(lhm_dir()), "topbot": str(topbot_path()),
    }, sort_keys=True)
    cached, retrieved, generation = lhm_cache.load("section", key)
    if cached is not None:
        return {**cached, "retrieved_at": retrieved, "from_cache": True}
    result = _lhm_section_uncached(payload)
    retrieved = datetime.now(timezone.utc).isoformat()
    if result.get("status") == "ok":
        lhm_cache.store("section", key, result, retrieved, generation)
    return {**result, "retrieved_at": retrieved, "from_cache": False}

