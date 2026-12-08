"""AHN ground level (DTM) along a section line, from the PDOK AHN coverage service (WCS).

PDOK serves only the 0.5 m AHN. A WCS request can ask for a coarser grid of the same area,
which the server averages (interpolation=average), so the profile is sampled every ~5 m from
small per-chunk grids instead of downloading 0.5 m data. Chunks are fetched in parallel and kept
in memory, so redrawing or slightly changing a line reuses what was already downloaded.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import math

import numpy as np
import rasterio
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from geology_section import validate_request

WCS = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
COVERAGE = "dtm_05m"
SOURCE = "AHN (Actueel Hoogtebestand Nederland), DTM 0.5 m via PDOK WCS, averaged to the sample spacing"
SPACING_M = 5.0
MAX_SAMPLES = 4000      # longer lines are sampled more coarsely (and averaged over larger cells)
CHUNK_SAMPLES = 200     # one WCS request per 200 samples (~1 km at 5 m)
MAX_ELEVATION = 1000.0  # AHN marks no-data (buildings, water) with float32 max


def _session() -> requests.Session:
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=Retry(
        total=3, backoff_factor=1, status_forcelist=[429, 502, 503, 504],
    )))
    return session


@lru_cache(maxsize=512)
def fetch_grid(bbox: tuple[float, float, float, float], resolution: float) -> tuple[np.ndarray, tuple]:
    """The averaged DTM over an RD bbox at the given cell size: (values, affine transform)."""
    xmin, ymin, xmax, ymax = bbox
    width = max(1, math.ceil((xmax - xmin) / resolution))
    height = max(1, math.ceil((ymax - ymin) / resolution))
    response = _session().get(WCS, params=[
        ("service", "WCS"), ("version", "2.0.1"), ("request", "GetCoverage"),
        ("coverageId", COVERAGE), ("format", "image/tiff"),
        ("subset", f"x({xmin},{xmax})"), ("subset", f"y({ymin},{ymax})"),
        ("scaleSize", f"x({width}),y({height})"), ("interpolation", "average"),
    ], timeout=(10, 60))
    response.raise_for_status()
    if not response.headers.get("Content-Type", "").startswith("image/tiff"):
        raise RuntimeError(f"PDOK AHN returned {response.headers.get('Content-Type')} instead of a GeoTIFF.")
    with rasterio.MemoryFile(response.content) as memory, memory.open() as dataset:
        values = dataset.read(1).astype(float)
        transform = tuple(dataset.transform)[:6]
    values[~np.isfinite(values) | (np.abs(values) > MAX_ELEVATION)] = np.nan
    values.flags.writeable = False
    return values, transform


def sample_chunk(xs: np.ndarray, ys: np.ndarray, resolution: float) -> np.ndarray:
    # Snap the bbox to the cell grid, so nearby lines share cached chunks less by luck.
    pad = resolution
    bbox = tuple(float(v) for v in (
        math.floor((xs.min() - pad) / resolution) * resolution,
        math.floor((ys.min() - pad) / resolution) * resolution,
        math.ceil((xs.max() + pad) / resolution) * resolution,
        math.ceil((ys.max() + pad) / resolution) * resolution,
    ))
    values, (a, b, c, d, e, f) = fetch_grid(bbox, resolution)
    columns = np.floor((xs - c) / a).astype(int)
    rows = np.floor((ys - f) / e).astype(int)
    inside = (rows >= 0) & (rows < values.shape[0]) & (columns >= 0) & (columns < values.shape[1])
    result = np.full(xs.shape, np.nan)
    result[inside] = values[rows[inside], columns[inside]]
    return result


def ahn_profile(payload: dict) -> dict:
    """Ground level (m NAP) every ~5 m along the line; null where AHN has no data."""
    line, _ = validate_request(payload)
    count = min(MAX_SAMPLES, int(math.ceil(line.length / SPACING_M))) + 1
    distances = np.linspace(0, line.length, count)
    spacing = float(line.length / (count - 1))
    resolution = round(max(SPACING_M, spacing), 1)
    points = [line.interpolate(distance) for distance in distances]
    xs, ys = np.array([p.x for p in points]), np.array([p.y for p in points])
    chunks = [slice(start, start + CHUNK_SAMPLES) for start in range(0, count, CHUNK_SAMPLES)]
    try:
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="ahn") as pool:
            parts = list(pool.map(lambda part: sample_chunk(xs[part], ys[part], resolution), chunks))
    except (requests.RequestException, RuntimeError, rasterio.errors.RasterioError) as error:
        return {"status": "unavailable", "source": SOURCE,
                "error": f"AHN ground level could not be loaded from PDOK: {error}"}
    elevation = np.concatenate(parts)
    finite = elevation[np.isfinite(elevation)]
    return {
        "status": "ok" if finite.size else "no data",
        "source": SOURCE,
        "spacing_m": round(spacing, 2),
        "resolution_m": resolution,
        "distance": [round(float(d), 2) for d in distances],
        "elevation": [round(float(v), 2) if np.isfinite(v) else None for v in elevation],
        "minimum": round(float(finite.min()), 2) if finite.size else None,
        "maximum": round(float(finite.max()), 2) if finite.size else None,
        "missing_fraction": round(1 - finite.size / count, 3),
    }
