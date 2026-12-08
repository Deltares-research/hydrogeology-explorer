"""Bounded BRO borehole retrieval; observed intervals remain separate from models."""

from __future__ import annotations

import logging
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timezone

import geost
import geology_cache
from geost.io.xml import schemas
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point, box
from lxml import etree
from pyproj import Transformer

from geology_section import MAX_LINE_VERTICES, TO_RD, TO_WGS, number, validate_request

LOGGER = logging.getLogger(__name__)
SOURCE = "https://publiek.broservices.nl"
MAP_TILE_SIZE_M = 5_000
MAX_MAP_TILES = 64
# Bounded concurrency for per-tile/per-object-type BRO lookups of a newly visited (uncached)
# area, so visiting a new region does not wait on each tile one at a time; kept modest to
# avoid triggering BRO rate limiting, matching the existing per-well metadata concurrency.
MAX_PARALLEL_LOCATION_REQUESTS = 4
# Cache namespace for normalised borelogs. "-2": logs cached before the geost 0.5 datum fix were
# all stored without NAP elevations, so they are fetched again.
BOREHOLE_CACHE = "borehole-log-2"
SOIL_FIELDS = {"BHR-G": "soilNameNEN5104", "BHR-GT": "geotechnicalSoilName", "BHR-P": "standardSoilName"}


def review_status(value: object) -> bool | None:
    if value is None or pd.isna(value):
        return None
    status = str(value).strip().lower()
    if status not in {"ja", "nee"}:
        raise ValueError(f"Unrecognised BRO underReview value: {value!r}")
    return status == "ja"


BHR_SCHEMAS = {"BHR-G": schemas.bhrg, "BHR-GT": schemas.bhrgt, "BHR-P": schemas.bhrp}


def read_collection(object_type: str, identifier: str):
    schema = deepcopy(BHR_SCHEMAS[object_type])
    schema["BRO"]["under_review"] = {"xpath": ".//brocom:underReview", "el-attr": "text"}
    return geost.bro_api_read(object_type, bro_ids=[identifier], crs=28992, schema=schema["BRO"])


def parse_characteristics(
    content: bytes, object_type: str, line: LineString | None = None, buffer: float | None = None,
    include_outside_corridor: bool = False,
) -> tuple[list[dict], int]:
    root = etree.fromstring(content, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if root.xpath("//*[local-name()='responseType']/text()") != ["dispatch"]:
        raise ValueError("BRO characteristics request was rejected: " + "".join(root.itertext())[:500])
    records = []
    documents = root.xpath("//*[local-name()='dispatchDocument']")
    for document in documents:
        identifiers = document.xpath(".//*[local-name()='broId']/text()")
        locations = document.xpath(".//*[local-name()='standardizedLocation']")
        if not identifiers or not locations:
            raise ValueError("BRO characteristics document lacks an ID or standardized location.")
        location = locations[0]
        positions = location.xpath(".//*[local-name()='pos']/text()")
        crs = location.get("srsName", "")
        if not positions:
            raise ValueError(f"{identifiers[0]} lacks standardized coordinates.")
        values = [float(value) for value in positions[0].split()]
        if len(values) != 2 or not np.isfinite(values).all():
            raise ValueError(f"{identifiers[0]} has invalid standardized coordinates.")
        # BRO geographic standardized coordinates follow EPSG latitude/longitude axis order.
        if crs.endswith(("4258", "4326")):
            y_geo, x_geo = values
            x, y = Transformer.from_crs(crs, 28992, always_xy=True).transform(x_geo, y_geo)
        elif crs.endswith("28992"):
            x, y = values
        else:
            raise ValueError(f"Unsupported BRO standardized-location CRS: {crs}")
        point = Point(x, y)
        offset = line.distance(point) if line is not None else None
        if not include_outside_corridor and offset is not None and buffer is not None and offset > buffer:
            continue
        longitude, latitude = TO_WGS.transform(x, y)
        review = document.xpath(".//*[local-name()='underReview']/text()")
        records.append({
            "id": identifiers[0].strip(), "object_type": object_type, "x_rd": x, "y_rd": y,
            "under_review": review_status(review[0] if review else None),
            "longitude": longitude, "latitude": latitude,
            "distance_m": number(line.project(point)) if line is not None else None,
            "offset_m": number(offset) if offset is not None else None,
        })
    count_text = root.xpath("//*[local-name()='numberOfDocuments']/text()")
    if count_text and int(count_text[0]) != len(documents):
        raise ValueError("BRO returned an incomplete characteristics response; reduce the search area.")
    return records, len(documents)


def search_locations(
    api, bbox: tuple, object_type: str, line: LineString | None = None, buffer: float | None = None,
    include_outside_corridor: bool = False,
) -> tuple[list[dict], int]:
    key = json.dumps([object_type, list(bbox)])
    cached, retrieved, generation = geology_cache.load("borehole-locations", key)
    from_cache = cached is not None
    if cached is None:
        transformer = Transformer.from_crs(28992, 4326, always_xy=True)
        west, south, east, north = transformer.transform_bounds(*bbox, densify_pts=21)
        # Omit underReview so records both in and not in onderzoek are included.
        response = api.session.post(
            SOURCE + api.apis[object_type] + "/characteristics/searches",
            json={"area": {"boundingBox": {"lowerCorner": {"lat": south, "lon": west},
                                         "upperCorner": {"lat": north, "lon": east}}}},
            timeout=(10, 60),
        )
        response.raise_for_status()
        records, matched = parse_characteristics(response.content, object_type)
        retrieved = datetime.now(timezone.utc).isoformat()
        cached = {"locations": records, "matched": matched}
        geology_cache.store("borehole-locations", key, cached, retrieved, generation)
    if not isinstance(cached, dict) or not isinstance(cached.get("locations"), list):
        raise ValueError("Invalid cached borehole locations. Refresh the borehole/geology cache.")
    records = []
    for location in cached["locations"]:
        point = Point(location["x_rd"], location["y_rd"])
        offset = line.distance(point) if line is not None else None
        if not include_outside_corridor and offset is not None and buffer is not None and offset > buffer:
            continue
        records.append({
            **location, "distance_m": number(line.project(point)) if line is not None else None,
            "offset_m": number(offset) if offset is not None else None,
            "retrieved_at": retrieved, "from_cache": from_cache,
        })
    return records, cached["matched"]


def map_tiles(
    bbox: tuple[float, float, float, float], priority_line: LineString | None = None,
    priority_buffer: float | None = None,
) -> tuple[list[tuple[float, float, float, float]], bool]:
    """Tiles of MAP_TILE_SIZE_M covering bbox.

    If more than MAX_MAP_TILES are needed, tiles are only searchable up to that limit. When a
    priority_line and priority_buffer are given (the selected line and its observation buffer),
    tiles actually within that buffer distance of the line take precedence - not merely tiles
    overlapping the line's bounding box, which would badly overestimate the corridor for a
    diagonal line (its bounding box can cover most of the visible extent even though the real,
    buffered corridor along the line is a thin strip) - and the remaining, lower-priority tiles
    covering the rest of the too-large visible extent are dropped instead of failing outright, so
    a selected line keeps working even when the visible map is too large to search in full; the
    second return value reports whether tiles were dropped this way. Without a priority_line (no
    line selected), an oversized extent still raises so the caller can ask to zoom in.
    """
    xmin, ymin, xmax, ymax = bbox
    columns = int(np.ceil((xmax - xmin) / MAP_TILE_SIZE_M))
    rows = int(np.ceil((ymax - ymin) / MAP_TILE_SIZE_M))
    if columns < 1 or rows < 1:
        raise ValueError("Visible map extent is too large for BRO search; zoom in and try again.")
    all_tiles = [
        (x, y, min(x + MAP_TILE_SIZE_M, xmax), min(y + MAP_TILE_SIZE_M, ymax))
        for x in (xmin + column * MAP_TILE_SIZE_M for column in range(columns))
        for y in (ymin + row * MAP_TILE_SIZE_M for row in range(rows))
    ]
    if len(all_tiles) <= MAX_MAP_TILES:
        return all_tiles, False
    if priority_line is None:
        raise ValueError("Visible map extent is too large for BRO search; zoom in and try again.")
    prioritized = [tile for tile in all_tiles if box(*tile).distance(priority_line) <= priority_buffer]
    if len(prioritized) > MAX_MAP_TILES:
        raise ValueError(
            "The selected line's search corridor alone needs more area tiles than the BRO "
            "search limit allows; draw a shorter line or reduce the observation buffer."
        )
    remaining = [tile for tile in all_tiles if tile not in prioritized]
    return prioritized + remaining[:MAX_MAP_TILES - len(prioritized)], True


def map_line(coordinates: object) -> tuple[LineString | None, bool]:
    if coordinates is None:
        return None, False
    if not isinstance(coordinates, list) or not 2 <= len(coordinates) <= MAX_LINE_VERTICES:
        raise ValueError(f"A selected line must contain 2 to {MAX_LINE_VERTICES} vertices.")
    points = []
    for pair in coordinates:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Each vertex must be [longitude, latitude].")
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) for value in pair):
            raise ValueError("Coordinates must be finite numbers.")
        longitude, latitude = pair
        if not (3.0 <= longitude <= 7.5 and 50.5 <= latitude <= 54.0):
            raise ValueError("Select a line within the Netherlands.")
        points.append(TO_RD.transform(longitude, latitude))
    line = LineString(points)
    if line.length == 0:
        raise ValueError("Selected line must have non-zero length.")
    valid = line.length >= 100
    return line, valid


def map_extent(payload: dict) -> tuple[tuple, tuple]:
    bounds = payload.get("bounds")
    if not isinstance(bounds, dict):
        raise ValueError("Map bounds must include west, south, east and north.")
    values = [bounds.get(key) for key in ("west", "south", "east", "north")]
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) for value in values):
        raise ValueError("Map bounds must be finite numbers.")
    west, south, east, north = values
    if not -180 <= west < east <= 180 or not -90 <= south < north <= 90:
        raise ValueError("Map bounds are invalid.")
    bbox = TO_RD.transform_bounds(west, south, east, north, densify_pts=21)
    if not np.isfinite(bbox).all():
        raise ValueError("Map bounds cannot be transformed to RD; select an extent near the Netherlands.")
    return (west, south, east, north), bbox


def retrieve_locations(payload: dict) -> dict:
    """Fetch BRO location metadata for the visible map, without reading any borehole logs."""
    bounds, bbox = map_extent(payload)
    # Stable tiles make small pan/zoom changes reuse the same location inventory.
    xmin, ymin, xmax, ymax = bbox
    aligned = tuple(float(value) for value in (
        np.floor(xmin / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M, np.floor(ymin / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M,
        np.ceil(xmax / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M, np.ceil(ymax / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M,
    ))

    line, line_valid = map_line(payload.get("coordinates"))
    buffer = payload.get("buffer_m", 250)
    if isinstance(buffer, bool) or not isinstance(buffer, (int, float)) or not np.isfinite(buffer) or not 25 <= buffer <= 500:
        raise ValueError("Borehole search buffer must be between 25 and 500 metres.")
    # If the visible extent needs more tiles than the BRO search limit allows, prioritise tiles
    # actually within the observation buffer of the selected line (its true corridor, not its
    # bounding box) so it still gets searched; the rest of the map may then be left unsearched
    # rather than failing the whole request.
    tiles, tiles_truncated = map_tiles(aligned, line, buffer if line is not None else None)

    sources = {object_type: {
        "object_type": object_type, "status": "ok", "matched_ids": None,
        "requested_ids": [], "failures": [], "warnings": [], "corridor_count": None,
    } for object_type in SOIL_FIELDS}
    found_by_type = {object_type: {} for object_type in SOIL_FIELDS}
    errors = {}

    def fetch(object_type, tile):
        api = geost.bro.BroApi()
        try:
            return search_locations(api, tile, object_type, line, buffer, include_outside_corridor=True)
        finally:
            api.session.close()

    # Both object types and all tiles are searched concurrently (bounded), so visiting a
    # newly uncached area does not wait on each tile/object type in turn.
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_LOCATION_REQUESTS) as executor:
        futures = {
            executor.submit(fetch, object_type, tile): (object_type, tile)
            for object_type in SOIL_FIELDS for tile in tiles
        }
        for future in as_completed(futures):
            object_type, tile = futures[future]
            if object_type in errors:
                continue  # This object type already failed on an earlier tile.
            try:
                found, _ = future.result()
                found_by_type[object_type].update(
                    (location["id"], location) for location in found
                    if xmin <= location["x_rd"] <= xmax and ymin <= location["y_rd"] <= ymax
                )
            except Exception as error:
                LOGGER.exception("BRO %s map-location search failed for tile %s", object_type, tile)
                errors[object_type] = error

    locations = []
    for object_type, source in sources.items():
        if object_type in errors:
            source["status"] = "error"
            source["error"] = f"{type(errors[object_type]).__name__}: {errors[object_type]}"
            continue
        found_by_id = found_by_type[object_type]
        source["matched_ids"] = len(found_by_id)
        source["corridor_count"] = sum(
            location["offset_m"] is not None and location["offset_m"] <= buffer
            for location in found_by_id.values()
        ) if line is not None else None
        locations.extend(found_by_id.values())
        source["warnings"].append(
            f"Visible map extent searched in {len(tiles)} area tile(s)"
            + (
                ", prioritising the selected line's search corridor; the rest of the visible "
                "extent was too large to search in full."
                if tiles_truncated else "."
            )
        )

    sources = list(sources.values())
    states = [source["status"] for source in sources]
    status = "ok" if all(state == "ok" for state in states) else ("error" if all(state == "error" for state in states) else "partial")
    locations.sort(key=lambda location: (location["object_type"], location["id"]))
    return {
        "status": status, "source": SOURCE, "created": datetime.now(timezone.utc).isoformat(),
        "bounds_wgs84": list(bounds), "bbox": bbox, "crs": "EPSG:28992",
        "buffer_m": buffer, "coordinates_wgs84": payload.get("coordinates", []),
        "coordinates_rd": list(map(list, line.coords)) if line is not None else [],
        "line_valid": line_valid, "sources": sources, "locations": locations, "boreholes": [],
        "tiles_truncated": tiles_truncated,
        "warnings": [
            "Only BRO BHR-G, BHR-GT and BHR-P location metadata is queried; no lithological intervals are loaded.",
            "Records marked in onderzoek (underReview) are included.",
            "Location metadata is cached on disk until manually refreshed. Per-location retrieved_at "
            "is the original lookup time; new/changed boreholes require refreshing the borehole/geology cache.",
        ],
    }


def finite_number(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    try:
        numeric = float(value)
    except (ValueError, TypeError):
        return None
    return numeric if np.isfinite(numeric) else None


def collection_datum_name(datum: object) -> str | None:
    """'NAP' for an NAP height CRS (EPSG:5709), else the datum's name; None when absent."""
    if datum is None:
        return None
    try:
        if datum.to_epsg() == 5709:
            return "NAP"
    except AttributeError:
        pass
    name = str(getattr(datum, "name", datum))
    return "NAP" if name.strip().upper() in {"NAP", "NAP HEIGHT"} else name


def normalize_collection(collection, object_type: str, line: LineString, buffer: float) -> tuple[list[dict], list[str]]:
    """Convert the verified GeoST header/data schema to explicit depth and NAP intervals."""
    header, data = collection.header, collection.data
    warnings = []
    records = []
    if header is None or header.empty:
        raise ValueError("BRO returned no borehole header for a requested ID.")
    if header.crs is None or header.crs.to_epsg() != 28992:
        raise ValueError("BRO borehole coordinates must be explicitly in EPSG:28992.")
    if not {"nr", "x", "y"}.issubset(header.columns):
        raise ValueError(f"Unrecognised BRO header columns: {list(header.columns)}")
    soil_field = SOIL_FIELDS[object_type]
    has_data = data is not None and not data.empty
    # geost >= 0.5 moves the BRO verticalDatum off the header onto the collection, as a pyproj
    # CRS ("NAP height", EPSG:5709; "Unknown height system" when BRO gives none).
    collection_datum = collection_datum_name(getattr(collection, "vertical_datum", None))
    if has_data and not {"nr", "top", "bottom", soil_field}.issubset(data.columns):
        raise ValueError(f"Unrecognised {object_type} interval columns: {list(data.columns)}")
    for _, row in header.iterrows():
        identifier = str(row["nr"]).strip()
        x, y = finite_number(row["x"]), finite_number(row["y"])
        if x is None or y is None:
            warnings.append(f"{identifier}: missing coordinates; borehole cannot be located.")
            continue
        point = Point(x, y)
        offset = line.distance(point)
        if offset > buffer:
            continue
        raw_datum = row.get("vertical_datum")
        datum = str(raw_datum) if raw_datum is not None and pd.notna(raw_datum) else collection_datum
        surface = finite_number(row.get("surface"))
        nap = datum is not None and datum.upper() == "NAP" and surface is not None
        record_warnings = []
        if not nap:
            record_warnings.append("NAP reference elevation unavailable or non-NAP datum; shown as depth only.")
        if collection.has_inclined:
            nap = False
            record_warnings.append("Inclined borehole: interval depths are not projected onto the NAP section.")
        intervals = []
        invalid = 0
        if has_data:
            for _, interval in data.loc[data.nr.astype(str).str.strip() == identifier].iterrows():
                top, bottom = finite_number(interval["top"]), finite_number(interval["bottom"])
                if top is None or bottom is None or not 0 <= top < bottom:
                    invalid += 1
                    continue
                soil = interval[soil_field]
                soil = str(soil) if pd.notna(soil) else None
                intervals.append({
                    "top_depth_m": top, "bottom_depth_m": bottom,
                    "top_nap_m": surface - top if nap else None,
                    "bottom_nap_m": surface - bottom if nap else None,
                    "lithology": soil, "classification_field": soil_field,
                })
        intervals.sort(key=lambda interval: (interval["top_depth_m"], interval["bottom_depth_m"]))
        if invalid:
            record_warnings.append(f"{invalid} invalid/missing depth intervals excluded.")
        if not intervals:
            record_warnings.append("No valid lithological intervals were returned.")
        if any(interval["lithology"] is None for interval in intervals):
            record_warnings.append("Some intervals have no soil description; they remain unclassified.")
        for previous, current in zip(intervals, intervals[1:]):
            if current["top_depth_m"] < previous["bottom_depth_m"]:
                record_warnings.append("Overlapping reported intervals are retained; they are not merged.")
                break
        lon, lat = TO_WGS.transform(x, y)
        records.append({
            "id": identifier, "object_type": object_type,
            "under_review": review_status(row.get("under_review")),
            "x_rd": x, "y_rd": y, "longitude": lon, "latitude": lat,
            "distance_m": number(line.project(point)), "offset_m": number(offset),
            "reference_elevation_m": surface, "vertical_datum": datum,
            "nap_projectable": nap, "intervals": intervals, "warnings": record_warnings,
        })
    return records, warnings


def retrieve_borehole(payload: dict) -> dict:
    line, _ = validate_request(payload)
    identifier, object_type = payload.get("id"), payload.get("object_type")
    if not isinstance(identifier, str) or re.fullmatch(r"BHR\d{12}", identifier) is None:
        raise ValueError("Expected a BRO borehole ID (BHR followed by 12 digits).")
    if object_type not in SOIL_FIELDS:
        raise ValueError("Select BHR-G, BHR-GT or BHR-P.")
    buffer = payload.get("buffer_m", 250)
    if isinstance(buffer, bool) or not isinstance(buffer, (int, float)) or not np.isfinite(buffer) or not 25 <= buffer <= 500:
        raise ValueError("Borehole search buffer must be between 25 and 500 metres.")
    key = json.dumps([object_type, identifier])
    cached, retrieved, generation = geology_cache.load(BOREHOLE_CACHE, key)
    from_cache = cached is not None
    if cached is None:
        collection = read_collection(object_type, identifier)
        records, warnings = normalize_collection(collection, object_type, line, buffer)
        if len(records) != 1 or records[0]["id"] != identifier:
            raise ValueError("The requested borehole is not in this transect corridor.")
        cached = {"borehole": records[0], "warnings": warnings}
        retrieved = datetime.now(timezone.utc).isoformat()
        geology_cache.store(BOREHOLE_CACHE, key, cached, retrieved, generation)
    if not isinstance(cached, dict) or not isinstance(cached.get("borehole"), dict):
        raise ValueError("Invalid cached borehole log. Refresh the borehole/geology cache.")
    record = cached["borehole"]
    point = Point(record["x_rd"], record["y_rd"])
    if record["id"] != identifier or record["object_type"] != object_type or not np.isfinite([point.x, point.y]).all():
        raise ValueError("Cached borehole identity/coordinates are invalid. Refresh the borehole/geology cache.")
    if line.distance(point) > buffer:
        raise ValueError("The requested borehole is not in this transect corridor.")
    return {
        "borehole": {**record, "distance_m": number(line.project(point)), "offset_m": number(line.distance(point)),
                     "retrieved_at": retrieved, "from_cache": from_cache},
        "warnings": [
            *cached["warnings"],
            "Borehole logs are cached on disk until manually refreshed; retrieved_at is the original download time.",
        ],
    }
