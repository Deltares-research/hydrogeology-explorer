"""LHM (Landelijk Hydrologisch Model) fresh-salt groundwater results: LHM4.1-ZZ transient run.

Source: locally provided IDF rasters (head, freshwater-equivalent head,
chloride concentration and face fluxes) for the LHM4.1-ZZ "V35kpslr" transient
fresh-salt run (multiple timesteps/years, e.g. 2000, 2020, 2078, 2129, 2205,
2277), plus a NetCDF layer-geometry grid (top/bottom per layer, on the same
250 m national RD grid, read from a separate, time/scenario-independent
location since grid geometry does not vary across timesteps). A specific
year is selected per request (default 2020); the nearest available year is
used if the exact one is unavailable, and the resolved year plus every
available year is reported back.

All IDF reading and along-line sampling uses imod-python
(``imod.idf.open``, ``imod.select.cross_section_linestring``,
``imod.evaluate.streamfunction_linestring``), per explicit instruction,
rather than a custom reader. ``import imod`` is slow (tens of seconds on a
clean environment); it is therefore imported lazily on first use here, not
at module import time, so it does not slow down unrelated requests.
``imod.idf.open``'s default ``{name}_{time}_l{layer}`` filename pattern
parses both the timestep and the layer from one glob covering every
available file, so one call per variable yields a full (time, layer, y, x)
array; ``use_cftime=True`` is passed explicitly because this run's years
(up to 2277) exceed the valid range of ``numpy.datetime64[ns]`` (roughly
1678-2262), so dates are encoded as ``cftime.DatetimeProlepticGregorian``
instead - consistently for every year, not just the out-of-range ones.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
import os
from pathlib import Path

import numpy as np
import xarray as xr
import zarr
from shapely.geometry import LineString

from geology_section import map_trace, sample_line, validate_request
import config
import lhm_cache

LOGGER = logging.getLogger(__name__)

# Original IDF run directory (optional once the zarr store exists), from config.toml [paths] lhm_dir.
LHM_DIR = config.path_setting("lhm_dir") or None
# Layer geometry (top/bottom per cell) is time/scenario-independent and is kept at its original,
# separate location rather than under LHM_DIR, which now points at the multi-year transient run.
LHM_TOPBOT_PATH = config.path_setting("lhm_topbot")
# A converted, spatially- and time-chunked zarr store (see convert_lhm_to_zarr.py) is tried
# first and is dramatically faster for line sampling: the original IDFs are each a single
# whole-Netherlands chunk, so even sampling a short local line currently reads the full
# national grid for every layer/timestep/variable. Falls back to the original IDF/NetCDF reads
# when no zarr store is present.
# Re-tiled copy (convert_lhm_to_zarr.py --rechunk-from): all 39 layers per 100x100-cell tile, one
# chunk per timestep. The original lhmzz_kpslr.zarr stored each layer as one whole-country chunk.
LHM_ZARR_DIR = config.path_setting("lhm_zarr")
# The variables lhm_model.py actually reads; all live directly under LHM_DIR with the
# "{name}_{time}_l{layer}.idf" naming imod.idf.open parses automatically. head_fresh_zh is a
# known exception (see _open_head_fresh_idf).
HEAD_VAR, CONC_VAR, BDGFRF_VAR, BDGFFF_VAR = "head", "conc", "bdgfrf", "bdgfff"
HEAD_FRESH_FOLDER = "head_fresh"
DEFAULT_YEAR = 2020
# Only the present-day and future timesteps are offered (earlier spin-up years are ignored).
MIN_YEAR = 2020
# Sea-level rise relative to 2020 represented by each timestep of the V35kpslr run (as supplied
# by the modeller; hardcoded, not read from the model files).
SEA_LEVEL_RISE_M = {2020: 0.0, 2078: 0.5, 2129: 1.0, 2205: 2.0, 2277: 3.0}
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
    configured = os.environ.get("LHM_DIR") or LHM_DIR
    if not configured:
        raise FileNotFoundError(
            "No LHM zarr store or source IDF directory is configured, or the zarr store does not provide "
            "this variable: set [paths] lhm_zarr (or lhm_dir) in config.toml, or (re)create the zarr store "
            "with convert_lhm_to_zarr.py."
        )
    return Path(configured)


def topbot_path() -> Path:
    return config.require(os.environ.get("LHM_TOPBOT_PATH", LHM_TOPBOT_PATH), "lhm_topbot")


def zarr_dir() -> Path | None:
    """The converted zarr store, or None when none is configured."""
    value = os.environ.get("LHM_ZARR_DIR", LHM_ZARR_DIR)
    return Path(value) if value else None


@lru_cache(maxsize=1)
def _zarr_dataset() -> xr.Dataset | None:
    """The converted zarr store, lazily opened once per process; None if not present/unreadable.

    A missing store (the common case before conversion, or on a machine that never ran
    convert_lhm_to_zarr.py) is not an error: every caller falls back to the original IDF/NetCDF
    reads. A present but unreadable/corrupt store is reported as a warning, not raised, for the
    same reason - this is strictly an optional speed-up, never a hard requirement.
    """
    path = zarr_dir()
    if path is None or not path.exists():
        return None
    try:
        return xr.open_zarr(path, consolidated=True)
    except Exception:
        LOGGER.exception("LHM zarr store at %s exists but could not be opened; falling back to IDF/NetCDF.", path)
        return None


def _year_of(value) -> int:
    """A plain int year from either a cftime.datetime (has .year) or a numpy.datetime64."""
    if hasattr(value, "year"):
        return int(value.year)
    return int(str(np.datetime_as_string(np.asarray(value), unit="Y")))


def _nearest_time_target(sample_time, year: int):
    """A Jan-1-of-``year`` value of the same type (cftime or numpy.datetime64) as
    ``sample_time``, so ``.sel(time=..., method="nearest")`` works regardless of calendar.
    """
    if hasattr(sample_time, "calendar"):
        return type(sample_time)(year, 1, 1)
    return np.datetime64(f"{year:04d}-01-01")


def select_year(da: xr.DataArray, requested_year: int) -> tuple[xr.DataArray, int, list[int]]:
    """Select the (layer, y, x) slice nearest to ``requested_year`` from a (time, layer, y, x)
    LHM variable. Returns the selected slice, the actually resolved year (which may differ from
    the request if that exact year is unavailable), and every distinct year this variable has.
    """
    times = np.asarray(da["time"].values)
    if times.size == 0:
        raise ValueError("This LHM variable has no time steps.")
    # Timesteps before MIN_YEAR are excluded entirely: never selected, never offered.
    keep = np.array([_year_of(t) >= MIN_YEAR for t in times.ravel()])
    if not keep.any():
        raise ValueError(f"This LHM variable has no time steps from {MIN_YEAR} onwards.")
    da = da.isel(time=np.flatnonzero(keep))
    times = np.asarray(da["time"].values)
    years = sorted({_year_of(t) for t in times})
    target = _nearest_time_target(times.ravel()[0], requested_year)
    selected = da.sel(time=target, method="nearest")
    resolved_year = _year_of(selected["time"].values.item())
    return selected, resolved_year, years


def _drop_singleton_time(da: xr.DataArray) -> xr.DataArray:
    """``imod.idf.open`` with filename parsing disabled (``pattern="{name}"``) can still add a
    size-1 placeholder dim in some imod versions; drop anything but layer/y/x defensively.
    """
    extra = [dim for dim in da.dims if dim not in ("layer", "y", "x")]
    if extra:
        da = da.squeeze(extra, drop=True)
    return da


def open_layers(folder: str, prefix: str, year: int) -> tuple[xr.DataArray, int, list[int]]:
    """Open one standard-named LHM variable and select the (layer, y, x) slice nearest to
    ``year``. Returns the selected slice, the actually resolved year, and every year available.

    Prefers the matching variable in a converted zarr store (see convert_lhm_to_zarr.py),
    whose spatial and time chunking makes line sampling far cheaper than the original
    per-layer-per-timestep IDFs (each IDF file is one whole-Netherlands chunk); falls back to
    the IDFs otherwise.
    """
    zarr_ds = _zarr_dataset()
    if zarr_ds is not None and prefix in zarr_ds.data_vars:
        return select_year(zarr_ds[prefix], year)
    return select_year(_open_layers_idf(folder, prefix), year)


def _open_layers_idf(folder: str, prefix: str) -> xr.DataArray:
    """The original, zarr-independent IDF read, covering every available timestep and layer
    in one glob - imod.idf.open's default "{name}_{time}_l{layer}" pattern parses both from
    the filename automatically. Also used directly by convert_lhm_to_zarr.py so conversion
    always reads the source IDFs, regardless of any zarr store already present.
    """
    imod = _imod()
    path = lhm_dir() / folder / f"{prefix}_*_l*.idf"
    return imod.idf.open(str(path), use_cftime=True)


def open_head_fresh(year: int, layers: np.ndarray) -> xr.DataArray:
    """``head_fresh_zh`` is assumed to repeat the time/layer suffix twice with different digit
    counts, the same quirk the equivalent local "head_fresh" folder had, which confuses imod's
    automatic multi-file grouping (``CoordinateValidationError``). Unlike the other variables,
    only the already-resolved ``year`` (from ``open_layers(HEAD_VAR, ...)``) is read here, since
    a live request only ever needs one year; the available-years list comes from head_zh instead.

    Prefers the converted zarr store (see convert_lhm_to_zarr.py) when available, same as
    ``open_layers``.
    """
    zarr_ds = _zarr_dataset()
    if zarr_ds is not None and "head_fresh" in zarr_ds.data_vars:
        selected, _, _ = select_year(zarr_ds["head_fresh"], year)
        return selected.sel(layer=layers)
    return _open_head_fresh_idf(year, layers)


def _open_head_fresh_idf(year: int, layers: np.ndarray) -> xr.DataArray:
    """The original, zarr-independent IDF read; also used directly by convert_lhm_to_zarr.py.

    File-naming assumption (best-effort, not directly verified against the live share): the
    equivalent local "head_fresh" folder's files were embedded as "head_<T12>_l<N>_<T14>_l<N>",
    i.e. the file-embedded variable name dropped the folder's "_fresh" suffix; by direct
    analogy, "head_fresh_zh" files are assumed to be embedded as "head_zh_<T12>_l<N>_<T14>_l<N>".
    If this is wrong, this raises/propagates an informative FileNotFoundError naming the exact
    path attempted, rather than silently returning wrong data.
    """
    imod = _imod()
    t12 = f"{year:04d}01010000"
    t14 = f"{year:04d}0101000000"
    arrays = []
    for layer in layers:
        layer = int(layer)
        path = lhm_dir() / HEAD_FRESH_FOLDER / f"{HEAD_VAR}_{t12}_l{layer}_{t14}_l{layer}.idf"
        arrays.append(_drop_singleton_time(imod.idf.open(str(path), pattern="{name}")))
    return xr.concat(arrays, dim=xr.DataArray(list(map(int, layers)), dims="layer", name="layer"))


@lru_cache(maxsize=1)
def layer_geometry() -> xr.Dataset:
    """Lazily load the (layer, y, x) top/bottom elevation grid once per process.

    Prefers "top"/"bot" from a converted zarr store (see convert_lhm_to_zarr.py) when
    available; the original NetCDF (~1 GB, uncompressed) is otherwise read in full on first use.
    """
    zarr_ds = _zarr_dataset()
    if zarr_ds is not None and {"top", "bot"}.issubset(zarr_ds.data_vars):
        return zarr_ds[["top", "bot"]]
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


def clip_to_line(da: xr.DataArray, line: LineString, margin_m: float = 1000.0) -> xr.DataArray:
    """Restrict a (.., y, x) grid to the line's bounding box plus a margin, so imod's cell
    traversal only touches nearby cells instead of the whole country. Handles both ascending
    and descending (the usual IDF/raster ordering) coordinate axes.
    """
    xmin, ymin, xmax, ymax = line.bounds
    indexers = {}
    for axis, lower, upper in [("x", xmin - margin_m, xmax + margin_m), ("y", ymin - margin_m, ymax + margin_m)]:
        values = da[axis].values
        indexers[axis] = slice(lower, upper) if values[0] <= values[-1] else slice(upper, lower)
    return da.sel(**indexers)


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


def parse_year(payload: dict) -> int:
    """The requested year (default DEFAULT_YEAR); only basic type/range sanity is enforced here -
    an unavailable year is not an error, it resolves to the nearest actually available one.
    """
    year = payload.get("year", DEFAULT_YEAR)
    if isinstance(year, bool) or not isinstance(year, (int, float)) or not np.isfinite(year) or not 1 <= year <= 9999:
        raise ValueError("LHM year must be a plausible calendar year.")
    return int(year)


def _lhm_section_uncached(payload: dict) -> dict:
    """Sample LHM heads/chloride for the requested year on the drawn line and derive
    flow-direction streamlines.
    """
    line, options = validate_request(payload)
    requested_year = parse_year(payload)
    distance, xs, ys = sample_line(line)
    from_zarr = _zarr_dataset() is not None
    common = {
        "coordinates_wgs84": payload["coordinates"], "coordinates_rd": list(map(list, line.coords)),
        "length_m": line.length, "map_trace": map_trace(line),
        "crs": "EPSG:28992", "vertical_datum": "m NAP (positive upward)", **options,
        "distance": [number(v) for v in distance],
        "source": str(zarr_dir()) if from_zarr else str(lhm_dir()),
        "requested_year": requested_year, "from_zarr": from_zarr,
    }
    warnings = []
    try:
        ds = layer_geometry()
        top, bot = layer_top_bottom(ds, xs, ys)
        layer_labels = np.asarray(ds.layer.values)
        head_da, resolved_year, available_years = open_layers(HEAD_VAR, HEAD_VAR, requested_year)
        head = sample_variable(head_da, xs, ys, layers=layer_labels)
        head_fresh = sample_variable(
            open_head_fresh(resolved_year, layer_labels), xs, ys, layers=layer_labels,
        )
        conc_da, _, _ = open_layers(CONC_VAR, CONC_VAR, resolved_year)
        conc = sample_variable(conc_da, xs, ys, layers=layer_labels)
    except Exception as error:
        return {**common, "status": "error", "error": f"{type(error).__name__}: {error}"}
    common = {
        **common, "year": resolved_year, "available_years": available_years,
        # None for a year without a supplied sea-level value (shown as "unknown", never guessed).
        "sea_level_rise_m": SEA_LEVEL_RISE_M.get(resolved_year),
        "sea_level_rise_by_year": {str(year): SEA_LEVEL_RISE_M.get(year) for year in available_years},
    }
    if resolved_year != requested_year:
        warnings.append(
            f"LHM data for {requested_year} is unavailable; the nearest available year "
            f"({resolved_year}) is shown instead."
        )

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
        frf_da, _, _ = open_layers(BDGFRF_VAR, BDGFRF_VAR, resolved_year)
        fff_da, _, _ = open_layers(BDGFFF_VAR, BDGFFF_VAR, resolved_year)
        sf = cross_section_streamfunction(clip_to_line(frf_da, line), clip_to_line(fff_da, line), line)
        streamlines = streamlines_from_streamfunction(sf, ds, line, options)
    except Exception as error:
        streamlines = []
        warnings.append(f"Streamlines unavailable: {type(error).__name__}: {error}")

    return {
        **common, "status": "ok", "layers": layers, "streamlines": streamlines,
        "warnings": warnings + [
            f"LHM results are shown for {resolved_year} (LHM4.1-ZZ V35kpslr transient run); "
            "select a different year to compare other timesteps/sea-level scenarios.",
            f"Only timesteps from {MIN_YEAR} onwards are offered. Sea-level rise per year (relative to "
            "2020: 2020 0 m, 2078 +0.5 m, 2129 +1 m, 2205 +2 m, 2277 +3 m) is a supplied, hardcoded "
            "correspondence, not read from the model files.",
            "Streamlines are a qualitative stream-function contouring of projected horizontal flux "
            "(Olsthoorn's method, as used by imod.visualize.streamfunction); they show flow direction, "
            "not particle travel time, and flow perpendicular to the line is not represented.",
            "Layer top/bottom values at or above "
            f"{INACTIVE_ELEVATION_M:.0f} m NAP are LHM placeholders for an inactive/pinched-out layer "
            "at that position and are treated as missing, not real elevations.",
        ],
    }


def lhm_section(payload: dict) -> dict:
    """Cache-aware entry point: reuse a persisted result for the exact same line/elevation
    window/year.
    """
    try:
        line, options = validate_request(payload)
        requested_year = parse_year(payload)
    except ValueError as error:
        return {"status": "error", "error": str(error)}
    # Keyed on the store actually read (zarr or IDF directory), so switching sources never
    # reuses a result computed from the other one.
    source = str(zarr_dir()) if _zarr_dataset() is not None else str(os.environ.get("LHM_DIR") or LHM_DIR)
    key = json.dumps({
        "coordinates": list(map(list, line.coords)), "top": options["top"], "bottom": options["bottom"],
        "year": requested_year, "source": source, "topbot": str(topbot_path()),
        # Bumped when the result format/year policy changes, so older cached results are not reused.
        "schema": 2, "min_year": MIN_YEAR,
    }, sort_keys=True)
    cached, retrieved, generation = lhm_cache.load("section", key)
    if isinstance(cached, dict):
        return {**cached, "retrieved_at": retrieved, "from_cache": True}
    result = _lhm_section_uncached(payload)
    retrieved = datetime.now(timezone.utc).isoformat()
    if result.get("status") == "ok":
        lhm_cache.store("section", key, result, retrieved, generation)
    return {**result, "retrieved_at": retrieved, "from_cache": False}

