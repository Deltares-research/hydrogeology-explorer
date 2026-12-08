"""Paleogeographic maps of the Netherlands (Vos et al.): conversion, map tiles and identify.

The source is one shapefile per time slice (Paleo_9000BC.shp ... Paleo_2000AD.shp, RD New)
with the landscape unit in `legenda`, plus `waterlopen.shp` with the watercourses per slice.
Drawing those directly is slow: single polygons have up to ~100k vertices and span tens of
kilometres. `python paleo.py` (pixi run convert-paleo) therefore converts them once into a
GeoPackage that is fast to read per map tile:

- reprojected to Web Mercator (EPSG:3857), the map's tile grid;
- three detail levels (full, and simplified for zoomed-out tiles);
- every polygon and line split along a regular grid (finer for more detail), so a tile reads
  only small pieces, found through the GeoPackage's R-tree spatial index;
- one table per slice and level, plus a `paleo_slices` table with each slice's units.

The server renders 256 px PNG tiles from it on demand (2x supersampled, in the published
legend colours) and caches them on disk. The GeoPackage is a standard format: it opens in QGIS.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import io
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
import threading

import numpy as np

import config

LOGGER = logging.getLogger(__name__)
SOURCE = "Paleogeographic maps of the Netherlands, P.C. Vos et al. (Deltares / RCE / TNO)"
WEB_MERCATOR_HALF = 20037508.342789244
TILE = 256
SUPERSAMPLE = 2
RENDER_VERSION = 1  # bump when tile appearance changes, to bypass cached tiles
RIVER_COLOUR = (31, 79, 140, 255)

# Legend as published (sld/paleogeografischekaarten_landschappen.sld): label, fill, legenda codes.
# "Buitenland" (outside the Netherlands) is not filled.
LEGEND = [
    ("Strandwallen en lage duinen", "#E6E600", ["strandwal", "duin"]),
    ("Hoge duinen", "#FFFF00", ["hoog duin"]),
    ("Strandvlakten en duinvalleien", "#FFFFBE", ["laag duin"]),
    ("Wadden en slikken", "#D3FFBE", ["getijdenzone", "wad"]),
    ("Kwelders en riviervlakten", "#9CD6BA", ["kwelder"]),
    ("Gebieden met kwelderwallen en -ruggen", "#99FFE0", ["kwelderrug"]),
    ("Veengebied", "#A15452", ["veen"]),
    ("Bedijkte kwelders en riviervlakten", "#D2FF73", ["kwelderrug-binnendijks", "ingedijkt"]),
    ("Droogmakerij", "#66CDAB", ["droogmakerij"]),
    ("Stedelijk gebied", "#E60000", ["stad", "stadcontour"]),
    ("Binnenwater", "#8CFFFF", ["binnenwater"]),
    ("Buitenwater", "#CCFFFF", ["buitenwater"]),
    ("Pleistocene zandgebieden, beneden 16 m -NAP", "#C5C0FC", ["laag holoceen"]),
    ("Pleistocene zandgebieden, tussen 16 en 0 m -NAP", "#FFFFDB", ["dekzand_hol"]),
    ("Pleistocene zandgebieden, boven 0 m NAP", "#FFE6B3", ["dekzand_pl"]),
    ("Riviervlakten en beekdalen", "#CCCCCC", ["beekdal"]),
    ("Rivierduinen", "#FFFF00", ["donk"]),
    ("Lössgebied", "#CCD64D", ["loss"]),
    ("Stuwwallen, gestuwde keileem en door landijs gevormde ruggen en dalen", "#FFBF29", ["glaciaal"]),
    ("Gebieden met Tertiaire en oudere afzettingen", "#E37A00", ["ouder"]),
    ("Stuifzand", "#BED2FF", ["stuifzand"]),
    ("Buitenland", None, ["buiten", "buitenland"]),
]
# Class number (1-based; 0 is empty) of every legenda code.
CLASS_OF = {code: index + 1 for index, (_, _, codes) in enumerate(LEGEND) for code in codes}

# Detail levels: (simplification tolerance in m, grid cell size in m, highest zoom it serves).
LEVELS = [(150.0, 100_000.0, 8), (15.0, 25_000.0, 11), (0.0, 5_000.0, 99)]


def level_for_zoom(zoom: int) -> int:
    return next(index for index, (_, _, highest) in enumerate(LEVELS) if zoom <= highest)


def slice_year(name: str) -> int:
    """'Paleo_9000BC' -> -9000, 'Paleo_100AD' -> 100."""
    match = re.fullmatch(r"(?:Paleo_)?(\d+)\s*(BC|AD)", name, re.IGNORECASE)
    if not match:
        raise ValueError(f"Not a paleogeographic time slice name: {name!r}")
    return int(match.group(1)) * (-1 if match.group(2).upper() == "BC" else 1)


def slice_label(year: int) -> str:
    return f"{-year} BC" if year < 0 else f"{year} AD"


def river_year(code: str) -> int:
    """waterlopen `jaar` '3850vc' (voor Christus) -> -3850, '100nc' (na Christus) -> 100."""
    match = re.fullmatch(r"(\d+)\s*(vc|nc)", str(code).strip(), re.IGNORECASE)
    if not match:
        raise ValueError(f"Unrecognised watercourse year: {code!r}")
    return int(match.group(1)) * (-1 if match.group(2).lower() == "vc" else 1)


def table(kind: str, year: int, level: int) -> str:
    return f"{kind}_{'m' if year < 0 else 'p'}{abs(year)}_l{level}"


# --- conversion ----------------------------------------------------------------------------

def _grid_split(geometries, classes, cell: float):
    """Split geometries along a regular grid; returns (pieces, classes) without empties."""
    import shapely
    pieces, values = [], []
    bounds = shapely.bounds(geometries)
    for geometry, value, (minx, miny, maxx, maxy) in zip(geometries, classes, bounds):
        x0, x1 = math.floor(minx / cell), math.floor(maxx / cell)
        y0, y1 = math.floor(miny / cell), math.floor(maxy / cell)
        if x0 == x1 and y0 == y1:
            pieces.append(geometry)
            values.append(value)
            continue
        for i in range(x0, x1 + 1):
            for j in range(y0, y1 + 1):
                part = shapely.clip_by_rect(geometry, i * cell, j * cell, (i + 1) * cell, (j + 1) * cell)
                if not part.is_empty:
                    pieces.append(part)
                    values.append(value)
    return pieces, values


def _levels(geometries, values, polygons: bool):
    import shapely
    for level, (tolerance, cell, _) in enumerate(LEVELS):
        simplified = shapely.simplify(geometries, tolerance, preserve_topology=True) if tolerance else geometries
        keep = ~shapely.is_empty(simplified)
        if polygons:
            keep &= shapely.area(simplified) > (tolerance ** 2 if tolerance else 0)
        pieces, classes = _grid_split(simplified[keep], np.asarray(values)[keep], cell)
        yield level, pieces, classes


def convert(source: Path, destination: Path) -> dict:
    """Convert the shapefiles in `source` into the tiled GeoPackage `destination`."""
    import geopandas as gpd
    import pandas as pd
    import pyogrio
    import shapely

    files = sorted(source.glob("Paleo_*.shp"), key=lambda path: slice_year(path.stem))
    if not files:
        raise FileNotFoundError(f"No Paleo_*.shp time slices found in {source}.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".tmp.gpkg")
    temporary.unlink(missing_ok=True)
    rivers = None
    river_file = source / "waterlopen.shp"
    if river_file.exists():
        rivers = gpd.read_file(river_file).to_crs(3857)
        rivers["year"] = [river_year(code) for code in rivers["jaar"]]
    slices = []
    for path in files:
        year = slice_year(path.stem)
        frame = gpd.read_file(path)
        if frame.crs is None or frame.crs.to_epsg() != 28992:
            raise ValueError(f"{path.name}: expected RD New (EPSG:28992), found {frame.crs}.")
        codes = frame["legenda"].astype("string").str.strip()
        unknown = sorted(set(codes.dropna()) - set(CLASS_OF))
        if unknown:
            raise ValueError(f"{path.name}: legenda codes without a legend entry: {unknown}")
        valid = codes.notna() & frame.geometry.notna()
        skipped = int((~valid).sum())
        frame = frame.loc[valid].to_crs(3857)
        geometries = shapely.make_valid(np.asarray(frame.geometry.values, dtype=object))
        classes = np.array([CLASS_OF[code] for code in codes[valid]], dtype="int16")
        # Flatten multi-parts and the collections make_valid can return (twice: a collection
        # may hold multipolygons), keeping each part's class.
        for _ in range(2):
            geometries, index = shapely.get_parts(geometries, return_index=True)
            classes = classes[index]
        polygonal = np.isin(shapely.get_type_id(geometries), [3, 6])
        geometries, classes = geometries[polygonal], classes[polygonal]
        for level, pieces, values in _levels(geometries, classes, polygons=True):
            pyogrio.write_dataframe(
                gpd.GeoDataFrame({"cls": np.asarray(values, dtype="int16")}, geometry=pieces, crs=3857),
                temporary, layer=table("units", year, level), driver="GPKG", spatial_index=True,
            )
        has_rivers = False
        if rivers is not None and (rivers["year"] == year).any():
            lines = shapely.get_parts(np.asarray(rivers.loc[rivers["year"] == year].geometry.values))
            for level, pieces, values in _levels(lines, np.zeros(len(lines), dtype="int16"), polygons=False):
                pyogrio.write_dataframe(
                    gpd.GeoDataFrame({"cls": np.asarray(values, dtype="int16")}, geometry=pieces, crs=3857),
                    temporary, layer=table("rivers", year, level), driver="GPKG", spatial_index=True,
                )
            has_rivers = True
        present = sorted(set(int(value) for value in classes))
        slices.append({"year": year, "label": slice_label(year), "classes": present, "rivers": has_rivers,
                       "skipped_features": skipped, "source_file": path.name})
        LOGGER.info("%s: %d polygons, %d without legenda skipped%s", path.name, len(geometries), skipped,
                    ", with watercourses" if has_rivers else "")
    pyogrio.write_dataframe(pd.DataFrame({
        "year": [entry["year"] for entry in slices],
        "metadata": [json.dumps(entry) for entry in slices],
    }), temporary, layer="paleo_slices", driver="GPKG")
    try:
        temporary.replace(destination)
    except PermissionError as error:
        raise PermissionError(
            f"Could not replace {destination}: it is in use (is the explorer running?). Stop the "
            f"explorer and run the conversion again; the new data is in {temporary}."
        ) from error
    return {"slices": len(slices), "destination": str(destination)}


# --- reading -------------------------------------------------------------------------------

def gpkg_path() -> Path | None:
    value = config.path_setting("paleo_gpkg")
    return Path(value) if value else None


def _store() -> Path:
    path = gpkg_path()
    if path is None:
        raise FileNotFoundError("No paleo_gpkg configured. Set [paths] paleo_gpkg in config.toml and run pixi run convert-paleo.")
    if not path.exists():
        raise FileNotFoundError(f"Paleogeographic GeoPackage {path} does not exist yet: run pixi run convert-paleo.")
    return path


def version() -> str:
    stat = _store().stat()
    return f"{stat.st_mtime_ns:x}-{stat.st_size:x}-{RENDER_VERSION}"


_SLICES: dict[str, list[dict]] = {}


def _slices() -> list[dict]:
    key = version()
    if key not in _SLICES:
        with closing(sqlite3.connect(f"file:{_store()}?mode=ro", uri=True)) as database:
            rows = database.execute("SELECT metadata FROM paleo_slices ORDER BY year").fetchall()
        _SLICES.clear()
        _SLICES[key] = [json.loads(row[0]) for row in rows]
    return _SLICES[key]


def slices(_payload: dict | None = None) -> dict:
    """Time slices and the legend of each (only the units that occur in it)."""
    try:
        entries = _slices()
    except FileNotFoundError as error:
        return {"status": "unavailable", "error": str(error), "slices": []}
    legend = [{"class": index + 1, "label": label, "colour": colour} for index, (label, colour, _) in enumerate(LEGEND)]
    return {
        "status": "ok", "source": SOURCE, "version": version(),
        "slices": [{**entry, "legend": [item for item in legend if item["class"] in entry["classes"] and item["colour"]]}
                   for entry in entries],
        "river_colour": "#{:02x}{:02x}{:02x}".format(*RIVER_COLOUR[:3]),
    }


def _year(value) -> int:
    year = int(value)
    if year not in {entry["year"] for entry in _slices()}:
        raise ValueError(f"No paleogeographic time slice for year {year}.")
    return year


_LOCAL = threading.local()
_CONNECTIONS: list[sqlite3.Connection] = []
_CONNECTIONS_LOCK = threading.Lock()
# GeoPackage geometry header: 8 bytes, then an envelope whose size the flags byte gives.
_ENVELOPE_BYTES = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}


def _connection() -> sqlite3.Connection:
    """A read-only connection per thread (and per GeoPackage file).

    Plain SQLite through the GeoPackage's own R-tree: opening the file through GDAL costs
    ~90 ms per read (it scans every table), drawing a tile only a few milliseconds.
    """
    path = str(_store())
    if getattr(_LOCAL, "path", None) != path:
        _LOCAL.connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        with _CONNECTIONS_LOCK:
            _CONNECTIONS.append(_LOCAL.connection)
        _LOCAL.path = path
        _LOCAL.tables = {row[0] for row in _LOCAL.connection.execute("SELECT table_name FROM gpkg_contents")}
    return _LOCAL.connection


def close_connections() -> None:
    """Close every open GeoPackage connection (Windows cannot replace or delete an open file)."""
    with _CONNECTIONS_LOCK:
        for connection in _CONNECTIONS:
            connection.close()
        _CONNECTIONS.clear()
    _LOCAL.__dict__.clear()


def _wkb(blob: bytes) -> bytes:
    if blob[:2] != b"GP":
        raise ValueError("Not a GeoPackage geometry.")
    return blob[8 + _ENVELOPE_BYTES[(blob[3] >> 1) & 0b111]:]


def _read(kind: str, year: int, level: int, bbox: tuple):
    import shapely
    name = table(kind, year, level)
    database = _connection()
    if name not in _LOCAL.tables:
        return np.empty(0, dtype=object), np.empty(0, dtype="int16")
    minx, miny, maxx, maxy = bbox
    rows = database.execute(
        f'SELECT t.geom, t.cls FROM "{name}" t JOIN "rtree_{name}_geom" r ON t.fid = r.id '
        "WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ?",
        (minx, maxx, miny, maxy),
    ).fetchall()
    if not rows:
        return np.empty(0, dtype=object), np.empty(0, dtype="int16")
    return (shapely.from_wkb([_wkb(geometry) for geometry, _ in rows]),
            np.array([value for _, value in rows], dtype="int16"))


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    size = 2 * WEB_MERCATOR_HALF / 2 ** z
    return (-WEB_MERCATOR_HALF + x * size, WEB_MERCATOR_HALF - (y + 1) * size,
            -WEB_MERCATOR_HALF + (x + 1) * size, WEB_MERCATOR_HALF - y * size)


def _palette() -> np.ndarray:
    palette = np.zeros((256, 4), dtype=np.uint8)
    for index, (_, colour, _) in enumerate(LEGEND):
        if colour:
            palette[index + 1] = [int(colour[i:i + 2], 16) for i in (1, 3, 5)] + [255]
    return palette


PALETTE = _palette()


def render_tile(year: int, z: int, x: int, y: int) -> bytes:
    from PIL import Image, ImageDraw
    from rasterio.features import rasterize
    from rasterio.transform import from_bounds
    import shapely

    if not (0 <= z <= 22 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise ValueError("Tile coordinates out of range.")
    year = _year(year)
    level = level_for_zoom(z)
    minx, miny, maxx, maxy = tile_bounds(z, x, y)
    size = TILE * SUPERSAMPLE
    pad = (maxx - minx) / TILE  # one pixel, so lines along the edge are not cut off
    bbox = (minx - pad, miny - pad, maxx + pad, maxy + pad)
    geometries, classes = _read("units", year, level, bbox)
    if len(geometries):
        raster = rasterize(zip(geometries, classes.astype("uint8")), out_shape=(size, size),
                           transform=from_bounds(minx, miny, maxx, maxy, size, size), fill=0, dtype="uint8")
        image = Image.fromarray(PALETTE[raster], "RGBA")
    else:
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    lines, _ = _read("rivers", year, level, bbox)
    if len(lines):
        draw = ImageDraw.Draw(image)
        scale = size / (maxx - minx)
        width = max(2, round(SUPERSAMPLE * (1.0 if z < 11 else 1.5)))
        for line in shapely.get_parts(lines):
            coordinates = shapely.get_coordinates(line)
            if len(coordinates) > 1:
                points = [((cx - minx) * scale, (maxy - cy) * scale) for cx, cy in coordinates]
                draw.line(points, fill=RIVER_COLOUR, width=width, joint="curve")
    image = image.resize((TILE, TILE), Image.Resampling.BOX)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


# --- tile cache ------------------------------------------------------------------------------

_CACHE_LOCK = threading.Lock()


def _cache() -> sqlite3.Connection:
    path = config.cache_dir() / "paleo-tiles.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(path, timeout=30)
    database.execute("PRAGMA journal_mode=WAL")
    database.execute("CREATE TABLE IF NOT EXISTS tiles (key TEXT PRIMARY KEY, png BLOB NOT NULL)")
    return database


def tile(year: int, z: int, x: int, y: int) -> bytes:
    """A rendered tile, from the disk cache when this GeoPackage version drew it before."""
    key = f"{version()}/{int(year)}/{z}/{x}/{y}"
    with closing(_cache()) as database:
        row = database.execute("SELECT png FROM tiles WHERE key=?", (key,)).fetchone()
    if row:
        return row[0]
    png = render_tile(year, z, x, y)
    with _CACHE_LOCK, closing(_cache()) as database, database:
        database.execute("INSERT OR REPLACE INTO tiles VALUES (?, ?)", (key, png))
    return png


def identify(year, longitude: float, latitude: float) -> dict:
    """The landscape unit at a point in one time slice."""
    from pyproj import Transformer
    import shapely

    year = _year(year)
    x, y = Transformer.from_crs(4326, 3857, always_xy=True).transform(float(longitude), float(latitude))
    point = shapely.Point(x, y)
    geometries, classes = _read("units", year, len(LEVELS) - 1, (x - 1, y - 1, x + 1, y + 1))
    hits = [int(value) for geometry, value in zip(geometries, classes) if geometry.covers(point)]
    if not hits:
        return {"year": year, "label": slice_label(year), "unit": None}
    label, colour, _ = LEGEND[hits[0] - 1]
    return {"year": year, "label": slice_label(year), "unit": label, "colour": colour}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", default=config.path_setting("paleo_dir"),
                        help="Folder with Paleo_*.shp and waterlopen.shp (default: [paths] paleo_dir).")
    parser.add_argument("--destination", default=config.path_setting("paleo_gpkg"),
                        help="GeoPackage to write (default: [paths] paleo_gpkg).")
    args = parser.parse_args()
    if not args.source or not args.destination:
        parser.error("Set [paths] paleo_dir and paleo_gpkg in config.toml, or pass --source and --destination.")
    print(convert(Path(args.source), Path(args.destination)))


if __name__ == "__main__":
    main()
