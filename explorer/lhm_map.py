"""LHM fresh-salt model results as map layers (present day only): seepage/infiltration through
the base of the Holocene cover, heads per aquifer, and isohypses.

The national grids are derived once from the converted zarr store (``[paths] lhm_zarr``) and
kept in the disk cache, so later server starts open them instantly. Tiles are coloured from
those grids on request (web mercator, 256 px); isohypses are contoured for the area in view.

Aquifers were chosen from the model's own conductivities (kh, kv per layer, national medians
and the share of cells that behave as an aquitard): layer 10 is the resistant base of the
Holocene cover (kh ~0, c ~40 d); 11-20 form the first aquifer; 21 separates it from the second
(22-30); 31-32 are the main clay aquitard above the third aquifer (33-35); 36 and 38 are the
deep aquitards around the fourth (37) and fifth (39) aquifers. A head per aquifer is the
transmissivity-weighted (kh x thickness) mean head of its layers, so thin or pinched-out
layers count for little.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import io
import logging
import math
import threading

import numpy as np

import config
import lhm_model

LOGGER = logging.getLogger(__name__)

YEAR = lhm_model.DEFAULT_YEAR  # present day only
SEEPAGE_LAYER = lhm_model.SEEPAGE_LAYER  # flow through the bottom of this layer
SCHEMA = 1  # bump when the derived grids change
TILE = 256
WEB_MERCATOR_HALF = 20037508.342789244

AQUIFERS = [
    {"key": "1", "name": "1st aquifer", "layers": [11, 20]},
    {"key": "2", "name": "2nd aquifer", "layers": [22, 30]},
    {"key": "3", "name": "3rd aquifer", "layers": [33, 35]},
    {"key": "4", "name": "4th aquifer", "layers": [37, 37]},
    {"key": "5", "name": "5th aquifer", "layers": [39, 39]},
]
AQUITARDS = "Aquitards: layer 10 (base of the Holocene cover), 21, 31-32, 36 and 38."

# Positive = upward (seepage), negative = downward (infiltration), mm/day.
SEEPAGE_BREAKS = [-2, -1, -0.5, -0.25, -0.05, 0.05, 0.25, 0.5, 1, 2]
SEEPAGE_COLOURS = ["#7f2704", "#b84a0c", "#e6772a", "#f9a65a", "#fdd7a8", "#eeeeee",
                   "#c6dbef", "#8fc1de", "#4f9bcb", "#2171b5", "#08306b"]
HEAD_BREAKS = [-6, -4, -3, -2, -1, -0.5, 0, 0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 50]
_HEAD_ANCHORS = ["#313695", "#4575b4", "#74add1", "#abd9e9", "#e0f3f8", "#ffffbf",
                 "#fee090", "#fdae61", "#f46d43", "#d73027", "#a50026"]
CONTOUR_STEPS = [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50]
MAX_CONTOUR_LEVELS = 25  # automatic interval: at most this many levels in view
MAX_REQUESTED_LEVELS = 200


def _ramp(anchors: list[str], count: int) -> list[str]:
    rgb = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in anchors], dtype=float)
    positions = np.linspace(0, len(anchors) - 1, count)
    out = []
    for position in positions:
        low = int(math.floor(position)); high = min(low + 1, len(anchors) - 1)
        colour = rgb[low] + (rgb[high] - rgb[low]) * (position - low)
        out.append("#" + "".join(f"{round(v):02x}" for v in colour))
    return out


HEAD_COLOURS = _ramp(_HEAD_ANCHORS, len(HEAD_BREAKS) + 1)


def _number(value: float) -> str:
    return f"{value:g}"


def _legend(breaks: list[float], colours: list[str], unit: str, low: str = "", high: str = "") -> list[dict]:
    """Legend entries, highest class first."""
    entries = [{"label": f"< {_number(breaks[0])} {unit}{low}", "colour": colours[0]}]
    entries += [{"label": f"{_number(a)} to {_number(b)} {unit}", "colour": colours[i + 1]}
                for i, (a, b) in enumerate(zip(breaks, breaks[1:]))]
    entries.append({"label": f"> {_number(breaks[-1])} {unit}{high}", "colour": colours[-1]})
    return entries[::-1]


def products() -> list[dict]:
    seepage = {
        "key": "seepage", "label": f"Seepage / infiltration (base of layer {SEEPAGE_LAYER})", "unit": "mm/d",
        "legend": _legend(SEEPAGE_BREAKS, SEEPAGE_COLOURS, "mm/d", " (infiltration)", " (seepage)"),
        "breaks": SEEPAGE_BREAKS, "colours": SEEPAGE_COLOURS,
    }
    heads = [{
        "key": f"head-{aquifer['key']}",
        "label": f"Head, {aquifer['name']} (layers {_layers(aquifer)})", "unit": "m NAP",
        "legend": _legend(HEAD_BREAKS, HEAD_COLOURS, "m"),
        "breaks": HEAD_BREAKS, "colours": HEAD_COLOURS,
    } for aquifer in AQUIFERS]
    return [seepage, *heads]


def _layers(aquifer: dict) -> str:
    first, last = aquifer["layers"]
    return str(first) if first == last else f"{first}-{last}"


# --- national grids ------------------------------------------------------------------------------

@dataclass
class Grids:
    x0: float  # west edge of the grid
    y0: float  # north edge
    cell: float
    values: dict[str, np.ndarray]  # product key -> (rows, cols) float32, NaN outside the model

    def centres(self) -> tuple[np.ndarray, np.ndarray]:
        rows, cols = next(iter(self.values.values())).shape
        return (self.x0 + (np.arange(cols) + .5) * self.cell, self.y0 - (np.arange(rows) + .5) * self.cell)


_GRID_LOCK = threading.Lock()
_GRIDS: Grids | None = None


def _dataset():
    dataset = lhm_model._zarr_dataset()
    if dataset is None:
        raise FileNotFoundError(
            "LHM map layers need the converted zarr store: set [paths] lhm_zarr in config.toml "
            "(see convert_lhm_to_zarr.py).")
    return dataset


def version() -> str:
    """Changes whenever the grids would: the store, the year or this module's derivation."""
    path = lhm_model.zarr_dir()
    stamp = ""
    if path is not None and path.exists():
        metadata = path / ".zmetadata"
        stamp = str((metadata if metadata.exists() else path).stat().st_mtime_ns)
    text = f"{path}|{stamp}|{YEAR}|{SEEPAGE_LAYER}|{AQUIFERS}|{SCHEMA}"
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def ready() -> bool:
    return _GRIDS is not None


def _cache_path():
    return config.cache_dir() / f"lhm-map-{version()}.npz"


def _derive() -> Grids:
    import dask
    import xarray as xr

    dataset = _dataset()
    head, year, _ = lhm_model.select_year(dataset["head"], YEAR)
    if year != YEAR:
        raise ValueError(f"The LHM store has no {YEAR} timestep (nearest is {year}).")
    flux, _, _ = lhm_model.select_year(dataset["bdgflf"], YEAR)
    x, y = dataset.x.values, dataset.y.values
    cell = float(abs(x[1] - x[0]))
    lazy = {"seepage": flux.sel(layer=SEEPAGE_LAYER) / (cell * cell) * 1000.0}  # m3/d per cell -> mm/d
    transmissivity = (dataset["kh"] * (dataset["top"] - dataset["bot"])).clip(min=0)
    for aquifer in AQUIFERS:
        layers = slice(*aquifer["layers"])
        heads = head.sel(layer=layers)
        weights = transmissivity.sel(layer=layers).where(heads.notnull()).fillna(0)
        total = weights.sum("layer")
        weighted = (heads.fillna(0) * weights).sum("layer") / total.where(total > 0)
        lazy[f"head-{aquifer['key']}"] = xr.where(total > 0, weighted, heads.mean("layer", skipna=True))
    computed = dask.compute(*lazy.values())
    values = {key: np.asarray(array, dtype="float32") for key, array in zip(lazy, computed)}
    if y[0] < y[-1]:
        values = {key: array[::-1] for key, array in values.items()}
    return Grids(float(x.min()) - cell / 2, float(y.max()) + cell / 2, cell, values)


def grids() -> Grids:
    """The national grids: in memory, else from the disk cache, else derived (about a minute)."""
    global _GRIDS
    if _GRIDS is not None:
        return _GRIDS
    with _GRID_LOCK:
        if _GRIDS is not None:
            return _GRIDS
        path = _cache_path()
        if path.exists():
            with np.load(path) as stored:
                header = stored["header"]
                values = {key: stored[key] for key in stored.files if key != "header"}
            _GRIDS = Grids(float(header[0]), float(header[1]), float(header[2]), values)
        else:
            LOGGER.info("Deriving LHM map grids for %s (first time only).", YEAR)
            derived = _derive()
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp.npz")
            np.savez_compressed(temporary, header=np.array([derived.x0, derived.y0, derived.cell]), **derived.values)
            temporary.replace(path)
            _GRIDS = derived
        return _GRIDS


def info(_payload: dict | None = None) -> dict:
    """What the page needs: products with legends, aquifers and the model description."""
    try:
        _dataset()
    except FileNotFoundError as error:
        return {"status": "error", "error": str(error)}
    return {
        "status": "ok", "year": YEAR, "version": version(), "products": products(),
        "aquifers": [{**aquifer, "label": f"{aquifer['name']} (layers {_layers(aquifer)})"} for aquifer in AQUIFERS],
        "source": f"LHM4.1-ZZ V35kpslr, {YEAR} (present day).", "aquitards": AQUITARDS,
        "ready": ready(),
    }


# --- coordinates ---------------------------------------------------------------------------------

_LOCAL = threading.local()


def _transformer(source: int, target: int):
    """pyproj transformers are not thread-safe: one per thread and direction."""
    from pyproj import Transformer

    cache = _LOCAL.__dict__.setdefault("transformers", {})
    if (source, target) not in cache:
        cache[source, target] = Transformer.from_crs(source, target, always_xy=True)
    return cache[source, target]


def _sample(values: np.ndarray, grid: Grids, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Nearest-cell values at RD coordinates; NaN outside the grid."""
    rows, cols = values.shape
    col = np.floor((x - grid.x0) / grid.cell)
    row = np.floor((grid.y0 - y) / grid.cell)
    inside = (col >= 0) & (col < cols) & (row >= 0) & (row < rows) & np.isfinite(col) & np.isfinite(row)
    out = np.full(np.shape(x), np.nan, dtype="float32")
    out[inside] = values[row[inside].astype(int), col[inside].astype(int)]
    return out


# --- tiles ---------------------------------------------------------------------------------------

def _palette(colours: list[str]) -> np.ndarray:
    palette = np.zeros((len(colours) + 1, 4), dtype=np.uint8)  # index 0: no data, transparent
    for index, colour in enumerate(colours, start=1):
        palette[index] = [int(colour[i:i + 2], 16) for i in (1, 3, 5)] + [255]
    return palette


def _style(product: str) -> tuple[list[float], np.ndarray]:
    if product == "seepage":
        return SEEPAGE_BREAKS, _palette(SEEPAGE_COLOURS)
    if product in {f"head-{aquifer['key']}" for aquifer in AQUIFERS}:
        return HEAD_BREAKS, _palette(HEAD_COLOURS)
    raise ValueError(f"Unknown LHM map product: {product!r}")


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    size = 2 * WEB_MERCATOR_HALF / 2 ** z
    return (-WEB_MERCATOR_HALF + x * size, WEB_MERCATOR_HALF - (y + 1) * size,
            -WEB_MERCATOR_HALF + (x + 1) * size, WEB_MERCATOR_HALF - y * size)


def render_tile(product: str, z: int, x: int, y: int, grid: Grids | None = None) -> bytes:
    from PIL import Image

    if not (0 <= z <= 22 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise ValueError("Tile coordinates out of range.")
    breaks, palette = _style(product)
    grid = grid or grids()
    minx, miny, maxx, maxy = tile_bounds(z, x, y)
    step = (maxx - minx) / TILE
    xs = minx + (np.arange(TILE) + .5) * step
    ys = maxy - (np.arange(TILE) + .5) * step
    mx, my = np.meshgrid(xs, ys)
    rx, ry = _transformer(3857, 28992).transform(mx, my)
    values = _sample(grid.values[product], grid, np.asarray(rx), np.asarray(ry))
    classes = np.where(np.isfinite(values), np.digitize(values, breaks) + 1, 0)
    image = Image.fromarray(palette[classes], "RGBA")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


@lru_cache(maxsize=4096)
def _cached_tile(stamp: str, product: str, z: int, x: int, y: int) -> bytes:
    return render_tile(product, z, x, y)


def tile(product: str, z: int, x: int, y: int) -> bytes:
    _style(product)  # unknown products are refused before anything is read
    return _cached_tile(version(), product, z, x, y)


# --- cursor lookup and isohypses -----------------------------------------------------------------

def _value(value: float, digits: int) -> float | None:
    return round(float(value), digits) if np.isfinite(value) else None


def identify(longitude: float, latitude: float) -> dict:
    """All map values at one point."""
    grid = grids()
    rx, ry = _transformer(4326, 28992).transform(float(longitude), float(latitude))
    x, y = np.array([rx]), np.array([ry])
    return {
        "year": YEAR,
        "seepage_mm_d": _value(_sample(grid.values["seepage"], grid, x, y)[0], 2),
        "heads": {aquifer["key"]: _value(_sample(grid.values[f"head-{aquifer['key']}"], grid, x, y)[0], 2)
                  for aquifer in AQUIFERS},
    }


def contour_interval(low: float, high: float, requested: float | None = None) -> float:
    if requested is not None:
        if not (requested > 0 and math.isfinite(requested)):
            raise ValueError("The isohypse interval must be a positive number of metres.")
        if (high - low) / requested <= MAX_REQUESTED_LEVELS:
            return requested
    for step in CONTOUR_STEPS:
        if (high - low) / step <= MAX_CONTOUR_LEVELS:
            return step
    return CONTOUR_STEPS[-1]


def contours(aquifer: str, bbox: tuple[float, float, float, float], interval: float | None = None,
             grid: Grids | None = None) -> dict:
    """Isohypses of one aquifer's head for a WGS84 bounding box (west, south, east, north)."""
    import contourpy

    key = f"head-{aquifer}"
    grid = grid or grids()
    if key not in grid.values:
        raise ValueError(f"Unknown aquifer: {aquifer!r}")
    west, south, east, north = bbox
    if not (west < east and south < north):
        raise ValueError("The bounding box must be west,south,east,north.")
    edge_lon = np.r_[np.linspace(west, east, 9), np.full(9, east), np.linspace(east, west, 9), np.full(9, west)]
    edge_lat = np.r_[np.full(9, south), np.linspace(south, north, 9), np.full(9, north), np.linspace(north, south, 9)]
    rx, ry = _transformer(4326, 28992).transform(edge_lon, edge_lat)
    values = grid.values[key]
    rows, cols = values.shape
    pad = 2 * grid.cell
    c0 = max(0, int((np.min(rx) - pad - grid.x0) // grid.cell)); c1 = min(cols, int((np.max(rx) + pad - grid.x0) // grid.cell) + 1)
    r0 = max(0, int((grid.y0 - np.max(ry) - pad) // grid.cell)); r1 = min(rows, int((grid.y0 - np.min(ry) + pad) // grid.cell) + 1)
    empty = {"aquifer": aquifer, "year": YEAR, "interval": None, "lines": []}
    if c1 - c0 < 2 or r1 - r0 < 2:
        return empty
    window = values[r0:r1, c0:c1]
    finite = window[np.isfinite(window)]
    if finite.size < 4:
        return empty
    low, high = float(np.percentile(finite, 1)), float(np.percentile(finite, 99))
    step = contour_interval(low, high, interval)
    levels = np.arange(math.ceil(float(finite.min()) / step) * step, float(finite.max()) + step / 2, step)
    xs, ys = grid.centres()
    generator = contourpy.contour_generator(xs[c0:c1], ys[r0:r1], np.ma.masked_invalid(window),
                                            line_type=contourpy.LineType.Separate)
    to_wgs = _transformer(28992, 4326)
    lines = []
    for level in levels:
        paths = []
        for path in generator.lines(float(level)):
            if len(path) < 2:
                continue
            lon, lat = to_wgs.transform(path[:, 0], path[:, 1])
            paths.append(np.round(np.column_stack([lat, lon]), 6).tolist())
        if paths:
            lines.append({"level": round(float(level), 3), "paths": paths})
    return {"aquifer": aquifer, "year": YEAR, "interval": step, "lines": lines}
