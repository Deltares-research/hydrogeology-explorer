"""Metadata-first BRO groundwater heads and cautious, screen-aware flow comparisons."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import logging

import config
import dino_heads
import head_cache
from job_control import JobCancelled, check_cancelled, current_event
import hydropandas as hpd
from lxml import etree
import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from shapely.geometry import LineString, Point
from urllib3.util.retry import Retry

from borelogs import (
    MAP_TILE_SIZE_M, MAX_PARALLEL_LOCATION_REQUESTS, SOURCE, finite_number, map_extent, map_line, map_tiles,
    parse_characteristics, review_status,
)
from geology_section import TO_WGS, map_trace, validate_request

LOGGER = logging.getLogger(__name__)
START = pd.Timestamp("2000-01-01", tz="UTC")
GM = SOURCE + "/gm"
# Head series are independent BRO downloads; a few in parallel cut a corridor's wait several-fold
# without hammering the service.
MAX_PARALLEL_SERIES_REQUESTS = 4


def metadata_get(url: str, params: dict | None = None) -> requests.Response:
    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=Retry(
            total=4, backoff_factor=1, status_forcelist=[429, 502, 503, 504],
        )))
        response = session.get(url, params=params, timeout=(10, 60))
        response.raise_for_status()
        return response


def xml_response(content: bytes) -> etree._Element:
    root = etree.fromstring(content, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if root.xpath("//*[local-name()='responseType']/text()") != ["dispatch"]:
        raise ValueError("BRO groundwater request was rejected: " + "".join(root.itertext())[:500])
    return root


@lru_cache(maxsize=4096)
def dossier_period(identifier: str, retrieval_day: str, generation: int = 0) -> dict:
    # A future observation window returns dossier metadata, not the measurement series.
    response = metadata_get(
        GM + f"/gld/v1/objects/{identifier}",
        params={"observationPeriodBeginDate": "9999-12-30", "observationPeriodEndDate": "9999-12-31"},
    )
    root = xml_response(response.content)
    if root.xpath("//*[local-name()='MeasurementTVP']"):
        raise ValueError(f"{identifier}: BRO did not honour the metadata-only observation window.")
    first = root.xpath("//*[local-name()='researchFirstDate']/text()")
    last = root.xpath("//*[local-name()='researchLastDate']/text()")
    review = root.xpath("//*[local-name()='underReview']/text()")
    status = root.xpath("//*[local-name()='registrationStatus']/text()")
    if not first and not last and status == ["geregistreerd"]:
        return {
            "id": identifier, "first_date": None, "last_date": None,
            "under_review": review_status(review[0] if review else None), "recent": False,
        }
    if len(first) != 1 or len(last) != 1:
        raise ValueError(f"{identifier}: observation-period metadata is missing.")
    begin, end = pd.to_datetime(first[0], utc=True), pd.to_datetime(last[0], utc=True)
    if pd.isna(begin) or pd.isna(end) or begin > end:
        raise ValueError(f"{identifier}: observation-period metadata is invalid.")
    return {
        "id": identifier, "first_date": first[0], "last_date": last[0],
        "under_review": review_status(review[0] if review else None),
        "recent": end >= START and begin <= pd.Timestamp(retrieval_day, tz="UTC") + pd.Timedelta(days=1),
    }


@lru_cache(maxsize=4096)
def well_relations(identifier: str, retrieval_day: str, generation: int = 0) -> tuple[tuple[int, tuple[str, ...]], ...]:
    response = metadata_get(GM + f"/v1/gmw-relations/{identifier}")
    data = response.json()
    if data.get("gmwBroId") != identifier or not isinstance(data.get("monitoringTubeReferences"), list):
        raise ValueError(f"{identifier}: unrecognised BRO well-relations response.")
    relations = []
    for tube in data["monitoringTubeReferences"]:
        if not isinstance(tube, dict) or not isinstance(tube.get("gldReferences"), list):
            raise ValueError(f"{identifier}: invalid monitoring tube relations.")
        number = tube.get("tubeNumber")
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise ValueError(f"{identifier}: invalid monitoring tube number.")
        references = tube["gldReferences"]
        if any(not isinstance(reference, dict) or not isinstance(reference.get("broId"), str)
               or not reference["broId"].strip() for reference in references):
            raise ValueError(f"{identifier}: invalid groundwater dossier reference.")
        relations.append((number, tuple(reference["broId"] for reference in references)))
    return tuple(relations)


def well_tubes(identifier: str, retrieval_day: str) -> tuple[list[dict], list[dict]]:
    cached, _, generation = head_cache.load("well-tubes", identifier)
    if cached is not None:
        if not isinstance(cached, dict) or not isinstance(cached.get("tubes"), list):
            raise ValueError("Invalid cached well metadata. Refresh the BRO head cache.")
        return cached["tubes"], []
    tubes, failures = [], []
    for number, references in well_relations(identifier, retrieval_day, generation):
        periods = []
        for reference in references:
            try:
                period = dossier_period(reference, retrieval_day, generation)
                if period["recent"]:
                    periods.append(period)
            except Exception as error:
                LOGGER.exception("BRO dossier metadata failed for %s", reference)
                failures.append({"id": reference, "error": f"{type(error).__name__}: {error}"})
        if periods:
            tubes.append({"tube_nr": number, "dossiers": periods})
    if not failures:
        retrieved = datetime.now(timezone.utc).isoformat()
        for tube in tubes:
            tube["metadata_retrieved_at"] = retrieved
        head_cache.store("well-tubes", identifier, {"tubes": tubes}, retrieved, generation)
    return tubes, failures


def well_tile(session: requests.Session, tile: tuple) -> list[dict]:
    key = json.dumps(tile)
    # "well-tile-2": entries carry the NITG (DINO) code that links a BRO well to the DINO archive.
    cached, _, generation = head_cache.load("well-tile-2", key)
    if cached is not None:
        if not isinstance(cached, list):
            raise ValueError("Invalid cached well locations. Refresh the BRO head cache.")
        return cached
    west, south, east, north = TO_WGS.transform_bounds(*tile, densify_pts=21)
    response = session.post(
        GM + "/gmw/v1/characteristics/searches",
        json={"area": {"boundingBox": {
            "lowerCorner": {"lat": south, "lon": west}, "upperCorner": {"lat": north, "lon": east},
        }}}, timeout=(10, 60),
    )
    response.raise_for_status()
    found, _ = parse_characteristics(response.content, "GMW")
    codes = nitg_codes(response.content)
    retrieved = datetime.now(timezone.utc).isoformat()
    for well in found:
        well["location_retrieved_at"] = retrieved
        well["nitg_code"] = codes.get(well["id"])
    head_cache.store("well-tile-2", key, found, retrieved, generation)
    return found


def nitg_codes(content: bytes) -> dict[str, str]:
    """BRO well ID -> NITG code (the DINO number of wells that existed before BRO)."""
    root = etree.fromstring(content, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    codes = {}
    for document in root.xpath("//*[local-name()='dispatchDocument']"):
        identifier = document.xpath(".//*[local-name()='broId']/text()")
        code = document.xpath(".//*[local-name()='nitgCode']/text()")
        if identifier and code and code[0].strip():
            codes[identifier[0].strip()] = code[0].strip()
    return codes


def search_recent_locations(
    bbox: tuple, line: LineString | None = None, buffer: float | None = None,
    priority_line: LineString | None = None, priority_buffer: float | None = None,
) -> dict:
    """Search wells, then GLD period metadata; never download observations here."""
    wells, failures = {}, []
    # Every BRO well found in the searched tiles, also outside the extent/corridor, keyed by
    # NITG code: a DINO well is the same well as a BRO well with its DINO number as NITG code.
    by_nitg = {}
    xmin, ymin, xmax, ymax = bbox
    aligned = tuple(float(value) for value in (
        np.floor(xmin / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M, np.floor(ymin / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M,
        np.ceil(xmax / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M, np.ceil(ymax / MAP_TILE_SIZE_M) * MAP_TILE_SIZE_M,
    ))
    # If the visible extent needs more tiles than the BRO search limit allows, prioritise tiles
    # actually within the observation buffer of the selected line's true corridor (explicit
    # priority_line/priority_buffer, or derived from line/buffer when both are given, not the
    # line's bounding box) so it still gets searched, leaving the rest of the map unsearched
    # rather than failing the whole request.
    if priority_line is None and line is not None and buffer is not None:
        priority_line, priority_buffer = line, buffer
    tiles, tiles_truncated = map_tiles(aligned, priority_line, priority_buffer)

    cancel = current_event()

    def fetch(tile):
        check_cancelled(cancel)
        # A separate session per task: requests.Session is not safe to share across threads.
        with requests.Session() as session:
            return well_tile(session, tile)

    # Tiles are searched concurrently (bounded), so visiting a newly uncached area does not
    # wait on each tile in turn.
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_LOCATION_REQUESTS) as executor:
        futures = {executor.submit(fetch, tile): tile for tile in tiles}
        for future in as_completed(futures):
            tile = futures[future]
            try:
                for well in future.result():
                    if well.get("nitg_code"):
                        by_nitg[well["nitg_code"]] = well
                    x, y = well["x_rd"], well["y_rd"]
                    if not (xmin <= x <= xmax and ymin <= y <= ymax):
                        continue
                    point = Point(x, y)
                    if line is not None and buffer is not None and line.distance(point) > buffer:
                        continue
                    wells[well["id"]] = {
                        **well, "distance_m": float(line.project(point)) if line is not None else None,
                        "offset_m": float(line.distance(point)) if line is not None else None,
                    }
            except JobCancelled:
                raise
            except Exception as error:
                LOGGER.exception("BRO groundwater location search failed for %s", tile)
                failures.append({"id": str(tile), "error": f"{type(error).__name__}: {error}"})
    locations = []
    today = datetime.now(timezone.utc).date().isoformat()
    with ThreadPoolExecutor(max_workers=3) as executor:
        def tubes_of(identifier):
            check_cancelled(cancel)
            return well_tubes(identifier, today)

        futures = {executor.submit(tubes_of, identifier): well for identifier, well in wells.items()}
        for future in as_completed(futures):
            well = futures[future]
            try:
                tubes, errors = future.result()
                failures.extend(errors)
                for tube in tubes:
                    locations.append({
                        **well, **tube, "well_id": well["id"], "id": f'{well["id"]}_{tube["tube_nr"]}', "source": "bro",
                        "under_review": well["under_review"] is True or any(
                            dossier["under_review"] is True for dossier in tube["dossiers"]
                        ),
                        "first_date": min(dossier["first_date"] for dossier in tube["dossiers"]),
                        "last_date": max(dossier["last_date"] for dossier in tube["dossiers"]),
                    })
            except JobCancelled:
                raise
            except Exception as error:
                LOGGER.exception("BRO groundwater metadata failed for %s", well["id"])
                failures.append({"id": well["id"], "error": f"{type(error).__name__}: {error}"})
    dino_searched = 0
    if config.enabled("dino_heads"):
        dino_searched = add_dino_locations(tiles, bbox, line, buffer, by_nitg, locations, failures)
    locations.sort(key=lambda location: (location["well_id"], location["tube_nr"]))
    warnings = [
        "Map availability is based on BRO dossier observation-period metadata overlapping 2000-present, "
        "not the well registration date. Gaps or missing values can still produce an empty recent series.",
        "Metadata only: no groundwater head observations have been downloaded for these map locations.",
        "Registered dossiers without research dates have no declared measurements and are excluded.",
        "Well locations and complete availability metadata are cached on disk until manually refreshed, "
        "including across server restarts. They may be outdated; per-location retrieval times are exported. "
        "Failed metadata lookups are retried, not cached.",
    ]
    if config.enabled("dino_heads"):
        warnings.append(
            "DINOloket archive series (source dino) are added for filters without a BRO level dossier "
            "overlapping 2000-present, matched to BRO wells by NITG code. Their availability comes from "
            "DINO's per-tube measurement-period metadata (no measurements are downloaded for the map). "
            "Where a BRO dossier exists, its DINO archive (dino_nr) fills only the years before BRO's first measurement."
        )
    if tiles_truncated:
        warnings.append(
            "The visible map extent needed more area tiles than the BRO search limit allows; "
            "prioritising the selected line's search corridor, the rest of the visible extent "
            "was not searched. Zoom in to search the full visible extent."
        )
    return {
        "status": "partial" if locations and failures else "error" if failures else "ok",
        "source": GM, "created": datetime.now(timezone.utc).isoformat(),
        "period_start": START.isoformat(), "period_end": datetime.now(timezone.utc).isoformat(),
        "crs": "EPSG:28992", "locations": locations, "failures": failures,
        "searched_wells": len(wells), "searched_dino_wells": dino_searched, "tiles_truncated": tiles_truncated,
        "warnings": warnings,
    }


def add_dino_locations(
    tiles: list, bbox: tuple, line: LineString | None, buffer: float | None,
    by_nitg: dict, locations: list, failures: list,
) -> int:
    """Add DINO archive filters that BRO lacks; link the DINO archive to BRO filters it extends.

    Metadata only, as for BRO: DINO's details service gives each tube's measurement period.
    A DINO well matched to a BRO well (by NITG code) takes the BRO well ID and coordinates, so its
    filters group, compare and display with the BRO ones. A BRO filter with a recent dossier only
    records its DINO number; its archive is downloaded with its series (Load heads).
    """
    xmin, ymin, xmax, ymax = bbox
    cancel = current_event()
    found = {}

    def fetch(tile):
        check_cancelled(cancel)
        return dino_heads.dino_tile(tile)

    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_LOCATION_REQUESTS) as executor:
        futures = {executor.submit(fetch, tile): tile for tile in tiles}
        for future in as_completed(futures):
            try:
                for well in future.result():
                    found[well["dino_nr"]] = well
            except JobCancelled:
                raise
            except Exception as error:
                LOGGER.exception("DINO groundwater location search failed for %s", futures[future])
                failures.append({"id": f"DINO {futures[future]}", "error": f"{type(error).__name__}: {error}"})
    candidates = {}
    for number, well in found.items():
        bro = by_nitg.get(number)
        x, y = (bro["x_rd"], bro["y_rd"]) if bro else (well["x_rd"], well["y_rd"])
        point = Point(x, y)
        if not (xmin <= x <= xmax and ymin <= y <= ymax) or (
            line is not None and buffer is not None and line.distance(point) > buffer
        ):
            continue
        longitude, latitude = TO_WGS.transform(x, y)
        candidates[number] = {
            "id": bro["id"] if bro else number, "object_type": "GMW" if bro else "DINO",
            "x_rd": x, "y_rd": y, "longitude": longitude, "latitude": latitude,
            "under_review": bro["under_review"] is True if bro else False,
            "location_retrieved_at": bro.get("location_retrieved_at") if bro else None,
            "distance_m": float(line.project(point)) if line is not None else None,
            "offset_m": float(line.distance(point)) if line is not None else None,
        }
    if not candidates:
        return len(found)
    check_cancelled(cancel)
    try:
        details = dino_heads.well_details(list(candidates))
    except Exception as error:
        LOGGER.exception("DINO well details failed")
        failures.append({"id": "DINO well details", "error": f"{type(error).__name__}: {error}"})
        return len(found)
    recent_bro = {(location["well_id"], location["tube_nr"]): location for location in locations}
    retrieved = datetime.now(timezone.utc).isoformat()
    for number, base in candidates.items():
        for tube in details.get(number, []):
            if not dino_heads.recent(tube):
                continue
            linked = recent_bro.get((base["id"], tube["tube_nr"]))
            if linked is not None:
                linked["dino_nr"] = number
                continue
            locations.append({
                **base, "well_id": base["id"], "id": f'{base["id"]}_{tube["tube_nr"]}', "tube_nr": tube["tube_nr"],
                "source": "dino", "dino_nr": number, "dossiers": [],
                "first_date": tube["first_date"], "last_date": tube["last_date"],
                "metadata_retrieved_at": retrieved,
            })
    return len(found)


def retrieve_head_locations(payload: dict) -> dict:
    _, bbox = map_extent(payload)
    # Only used to prioritise the BRO search's area tiles when the visible map extent is too
    # large to search in full; it never filters which locations are returned on the map.
    priority_line = priority_buffer = None
    try:
        priority_line, _ = map_line(payload.get("coordinates"))
        buffer = payload.get("buffer_m")
        if priority_line is not None and isinstance(buffer, (int, float)) and not isinstance(buffer, bool) and np.isfinite(buffer):
            priority_buffer = buffer
        else:
            priority_line = None
    except ValueError:
        priority_line = priority_buffer = None
    return search_recent_locations(bbox, priority_line=priority_line, priority_buffer=priority_buffer)


def refresh_head_cache(payload: dict) -> dict:
    removed = head_cache.clear()
    well_relations.cache_clear()
    dossier_period.cache_clear()
    return {"status": "ok", "removed_entries": removed}


def normalize_head(
    obs: hpd.GroundwaterObs, location: dict, line: LineString, buffer: float, now: pd.Timestamp,
    dino: dict | None = None,
) -> dict:
    """Summarise a BRO series; with `dino`, its DINO archive fills the years before BRO's first value."""
    if obs.location != location["well_id"] or obs.tube_nr != location["tube_nr"]:
        raise ValueError(f"{location['id']}: returned monitoring well/filter does not match the request.")
    if obs.unit != "m NAP":
        raise ValueError(f"{location['id']}: head unit must be m NAP, received {obs.unit!r}.")
    if obs.crs is None or obs.crs.to_epsg() != 28992:
        raise ValueError(f"{location['id']}: monitoring coordinates must be EPSG:28992.")
    warnings = []
    if obs.empty:
        data = pd.DataFrame(columns=["values", "qualifier"], index=pd.DatetimeIndex([], tz="UTC"))
    else:
        if "values" not in obs or not isinstance(obs.index, pd.DatetimeIndex):
            raise ValueError(f"{location['id']}: expected time-indexed BRO head values.")
        data = pd.DataFrame(obs).copy()
        data.index = pd.to_datetime(data.index, utc=True)
        if data.index.hasnans:
            raise ValueError(f"{location['id']}: invalid measurement timestamps.")
        if not data.index.is_monotonic_increasing:
            warnings.append("Source timestamps were non-monotonic; measurements are exported in chronological order.")
        if "qualifier" not in data:
            data["qualifier"] = None
    data = data[["values", "qualifier"]].assign(source="BRO", remark=None)
    if dino is not None:
        archive = dino_heads.frame(dino, before=data.index.min() if not data.empty else None)
        if not archive.empty:
            data = pd.concat([archive, data])
            warnings.append(
                f"{len(archive)} DINO archive values (DINO {dino['dino_nr']}, filter {dino['tube_nr']}) fill the period "
                f"before the first BRO value{' (' + data.index[len(archive)].date().isoformat() + ')' if len(data) > len(archive) else ''}; "
                "their reference levels were not cross-checked against BRO."
            )
    return summarize_head(data, {
        "x": obs.x, "y": obs.y, "screen_top": obs.screen_top, "screen_bottom": obs.screen_bottom,
        "ground_level": obs.ground_level, "tube_top": obs.tube_top,
    }, location, line, buffer, now, warnings)


def normalize_dino_head(series: dict, location: dict, line: LineString, buffer: float, now: pd.Timestamp) -> dict:
    """Summarise a DINO archive series (no BRO level dossier covers it)."""
    if series["dino_nr"] != location["dino_nr"] or series["tube_nr"] != location["tube_nr"]:
        raise ValueError(f"{location['id']}: DINO series does not match the requested filter.")
    warnings = [f"Series from the DINOloket archive (DINO {series['dino_nr']}, filter {series['tube_nr']}); "
                "not held in a BRO level dossier. DINO values carry no quality qualifier."]
    x, y = (location["x_rd"], location["y_rd"]) if location["well_id"] != location["dino_nr"] else (series["x_rd"], series["y_rd"])
    return summarize_head(dino_heads.frame(series), {
        "x": x, "y": y, "screen_top": series["screen_top_m_nap"], "screen_bottom": series["screen_bottom_m_nap"],
        "ground_level": series["ground_level_m_nap"], "tube_top": series["tube_top_m_nap"],
    }, location, line, buffer, now, warnings)


def summarize_head(
    data: pd.DataFrame, meta: dict, location: dict, line: LineString, buffer: float, now: pd.Timestamp,
    warnings: list[str],
) -> dict:
    """Per-filter median and metadata from UTC-indexed values (m NAP) with qualifier/source/remark."""
    x, y = finite_number(meta["x"]), finite_number(meta["y"])
    if x is None or y is None:
        raise ValueError(f"{location['id']}: monitoring coordinates are missing.")
    point = Point(x, y)
    if line.distance(point) > buffer:
        raise ValueError(f"{location['id']}: filter coordinates lie outside the selected-line buffer.")
    screen_top, screen_bottom = finite_number(meta["screen_top"]), finite_number(meta["screen_bottom"])
    if screen_top is None or screen_bottom is None or screen_bottom >= screen_top:
        screen_top = screen_bottom = None
        warnings.append("Valid screen elevations unavailable; median cannot be plotted at the filter or used in flow comparisons.")
    data = data.loc[(data.index >= START) & (data.index <= now)].sort_index(kind="stable")
    numeric = pd.to_numeric(data["values"], errors="raise")
    finite = np.isfinite(numeric.to_numpy(dtype=float))
    rejected = data["qualifier"].fillna("").astype(str).str.strip().str.lower().eq("afgekeurd").to_numpy()
    used = finite & ~rejected
    valid = pd.Series(numeric.to_numpy(dtype=float)[used], index=data.index[used])
    duplicate_count = int(data.index.duplicated().sum())
    if duplicate_count:
        warnings.append(f"{duplicate_count} duplicate timestamps retained; the median is observation-weighted.")
    if int(rejected.sum()):
        warnings.append(f"{int(rejected.sum())} BRO-rejected values retained in the export but excluded from the median.")
    if not valid.empty and not data.loc[used, "qualifier"].eq("goedgekeurd").all():
        warnings.append("The median includes finite values without an approved qualifier; inspect the quality counts.")
    if valid.empty:
        warnings.append("No finite, non-rejected head measurements remain in 2000-present.")
    if location["under_review"]:
        warnings.append("BRO has marked this well or dossier under review.")
    monthly = valid.groupby(valid.index.strftime("%Y-%m")).median()
    longitude, latitude = TO_WGS.transform(x, y)
    return {
        **location, "x_rd": x, "y_rd": y, "longitude": longitude, "latitude": latitude,
        "distance_m": float(line.project(point)), "offset_m": float(line.distance(point)),
        "unit": "m NAP", "vertical_datum": "NAP", "screen_top_m_nap": screen_top,
        "screen_bottom_m_nap": screen_bottom,
        "screen_mid_m_nap": (screen_top + screen_bottom) / 2 if screen_top is not None else None,
        "ground_level_m_nap": finite_number(meta["ground_level"]), "tube_top_m_nap": finite_number(meta["tube_top"]),
        "median_m_nap": float(valid.median()) if not valid.empty else None,
        "count": int(used.sum()), "downloaded_count": len(data), "missing_count": int((~finite).sum()),
        "rejected_count": int(rejected.sum()), "duplicate_timestamps": duplicate_count,
        "qualifier_counts": {str(key): int(value) for key, value in data["qualifier"].fillna("unknown").value_counts().items()},
        "first_measurement": valid.index.min().isoformat() if not valid.empty else None,
        "last_measurement": valid.index.max().isoformat() if not valid.empty else None,
        "monthly_medians": {str(key): float(value) for key, value in monthly.items()},
        "source_counts": {str(key): int(value) for key, value in data["source"].value_counts().items()},
        "measurements": [
            {"timestamp": stamp.isoformat(), "value_m_nap": finite_number(value),
             "qualifier": str(qualifier) if pd.notna(qualifier) else None, "used_for_median": bool(include),
             "source": source, **({"remark": remark} if isinstance(remark, str) else {})}
            for stamp, value, qualifier, include, source, remark in zip(
                data.index, numeric, data["qualifier"], used, data["source"], data["remark"])
        ],
        "warnings": warnings,
    }


def flow_patterns(filters: list[dict]) -> dict:
    usable = [record for record in filters if record["median_m_nap"] is not None and record["screen_mid_m_nap"] is not None]
    lateral, vertical = [], []

    def compare(a: dict, b: dict, separation: float, kind: str) -> dict | None:
        common = sorted(set(a["monthly_medians"]) & set(b["monthly_medians"]))
        if len(common) < 3:
            return None
        delta = float(np.median([a["monthly_medians"][month] - b["monthly_medians"][month] for month in common]))
        if abs(delta) < .05:
            direction = "unresolved"
        elif kind == "lateral":
            direction = "towards B" if delta > 0 else "towards A"
        else:
            direction = "downward" if delta > 0 else "upward"
        return {
            "from_filter": a["id"], "to_filter": b["id"], "direction": direction,
            "head_difference_m": delta, "gradient": delta / separation, "separation_m": separation,
            "common_months": len(common), "first_common_month": common[0], "last_common_month": common[-1],
        }

    ordered = sorted(usable, key=lambda record: record["distance_m"])
    for index, a in enumerate(ordered):
        for b in ordered[index + 1:]:
            separation = b["distance_m"] - a["distance_m"]
            if a["well_id"] == b["well_id"] or separation < 100:
                continue
            if min(a["screen_top_m_nap"], b["screen_top_m_nap"]) <= max(a["screen_bottom_m_nap"], b["screen_bottom_m_nap"]):
                continue
            comparison = compare(a, b, separation, "lateral")
            if comparison is not None:
                lateral.append(comparison)
                break
    for well in sorted({record["well_id"] for record in usable}):
        screens = sorted([record for record in usable if record["well_id"] == well], key=lambda record: -record["screen_mid_m_nap"])
        for shallow, deep in zip(screens, screens[1:]):
            if shallow["screen_bottom_m_nap"] < deep["screen_top_m_nap"]:
                continue
            comparison = compare(shallow, deep, shallow["screen_mid_m_nap"] - deep["screen_mid_m_nap"], "vertical")
            if comparison is not None:
                vertical.append(comparison)
    paragraphs = [
        f"{len(filters)} filters retrieved; {sum(record['median_m_nap'] is not None for record in filters)} have usable "
        "2000-present heads. Medians are calculated independently per filter, not interpolated between wells."
    ]
    for label, comparisons in [("Lateral", lateral), ("Vertical", vertical)]:
        if not comparisons:
            paragraphs.append(f"{label} flow tendency cannot be resolved: insufficient comparable screens or fewer than three common measurement months.")
        else:
            counts = {direction: sum(pair["direction"] == direction for pair in comparisons) for direction in sorted({pair["direction"] for pair in comparisons})}
            paragraphs.append(f"{label} hydraulic-head tendencies: " + ", ".join(f"{count} comparison(s) {direction}" for direction, count in counts.items()) + ".")
    return {
        "summary": paragraphs, "lateral": lateral, "vertical": vertical,
        "warnings": [
            "These are potential flow tendencies from head differences, not measured fluxes or a regional flow-vector estimate.",
            "Comparisons use the median difference of monthly medians over at least three common months. "
            "Differences below 0.05 m are labelled unresolved (a display threshold, not an instrument accuracy).",
            "Lateral comparisons use the nearest eligible subsequent filter with overlapping screen elevations "
            "and at least 100 m projected separation. Vertical comparisons use adjacent non-overlapping screens in the same well.",
            "Overlapping screen elevations do not prove hydraulic connection. Aquitards, pumping, seasonal sampling, "
            "unequal coverage and salinity/density differences can alter the interpretation; heads are not density-corrected.",
        ],
    }


def retrieve_heads(payload: dict) -> dict:
    line, options = validate_request(payload)
    buffer = payload.get("buffer_m", 250)
    if isinstance(buffer, bool) or not isinstance(buffer, (int, float)) or not np.isfinite(buffer) or not 25 <= buffer <= 500:
        raise ValueError("Head search buffer must be between 25 and 500 metres.")
    include = payload.get("include_measurements", False)
    if not isinstance(include, bool):
        raise ValueError("include_measurements must be true or false.")
    xmin, ymin, xmax, ymax = line.bounds
    bbox = (xmin - buffer, ymin - buffer, xmax + buffer, ymax + buffer)
    inventory = search_recent_locations(bbox, line, buffer)
    now = pd.Timestamp.now(tz="UTC")
    records, failures = [], list(inventory["failures"])
    for location in inventory["locations"]:
        # Check the true corridor again before any observation download.
        if line.distance(Point(location["x_rd"], location["y_rd"])) > buffer:
            raise ValueError("Groundwater inventory returned a location outside the selected-line buffer.")
    cancel = current_event()
    dino_enabled = config.enabled("dino_heads")

    def series(location: dict) -> dict:
        # Checked before every download, so a cancelled job (the user drew a new line) stops
        # within one in-flight download per worker. Finished downloads stay cached on disk.
        check_cancelled(cancel)
        # The section needs only per-filter metadata and the median; full series (up to ~150k
        # logger values per filter since 2000) are tens of MB per line. A small summary entry is
        # therefore cached next to each series and used unless the measurements are requested
        # (Download heads), so the big series is not even decompressed.
        # A BRO series extended with its DINO archive is cached under its own key, so series
        # cached before the DINO link existed are not mistaken for the combined one.
        source = location.get("source", "bro")
        dino_nr = location.get("dino_nr") if dino_enabled else None
        key = location["id"] + ("+dino" if source == "bro" and dino_nr else "")
        record = None
        if not include:
            record, retrieved, generation = head_cache.load("head-summary", key)
        cached = record is not None
        if record is None:
            record, retrieved, generation = head_cache.load("head-series", key)
            cached = record is not None
            if record is None:
                if source == "dino":
                    series, _ = dino_heads.tube_series(location["dino_nr"], location["tube_nr"])
                    record = normalize_dino_head(series, location, line, buffer, now)
                else:
                    obs = hpd.GroundwaterObs.from_bro(
                        location["well_id"], tube_nr=location["tube_nr"], tmin=START,
                        tmax=now + timedelta(days=1), crs=28992,
                        to_wintertime=False, drop_duplicate_times=False, engine="hydropandas",
                    )
                    archive = dino_heads.tube_series(dino_nr, location["tube_nr"])[0] if dino_nr else None
                    record = normalize_head(obs, location, line, buffer, now, dino=archive)
                retrieved = now.isoformat()
                record["retrieved_at"] = retrieved
                head_cache.store("head-series", key, record, retrieved, generation)
            if isinstance(record, dict):
                summary = {name: value for name, value in record.items() if name != "measurements"}
                head_cache.store("head-summary", key, summary, retrieved, generation)
                if not include:
                    record = summary
        if not isinstance(record, dict):
            raise ValueError("Invalid cached head series. Refresh the BRO head cache.")
        point = Point(record["x_rd"], record["y_rd"])
        if record["id"] != location["id"] or record["well_id"] != location["well_id"] or record["tube_nr"] != location["tube_nr"] or record["unit"] != "m NAP":
            raise ValueError("Cached head series identity/units do not match the requested filter. Refresh the BRO head cache.")
        if not np.isfinite([point.x, point.y]).all() or line.distance(point) > buffer:
            raise ValueError("Cached filter coordinates lie outside the selected-line buffer.")
        return {
            **record, "distance_m": float(line.project(point)), "offset_m": float(line.distance(point)),
            "retrieved_at": retrieved, "from_cache": cached,
        }

    executor = ThreadPoolExecutor(max_workers=MAX_PARALLEL_SERIES_REQUESTS, thread_name_prefix="heads-series")
    try:
        futures = {executor.submit(series, location): location for location in inventory["locations"]}
        for future in as_completed(futures):
            location = futures[future]
            try:
                records.append(future.result())
            except JobCancelled:
                raise
            except Exception as error:
                LOGGER.error("Head retrieval failed for %s", location["id"], exc_info=error)
                failures.append({"id": location["id"], "error": f"{type(error).__name__}: {error}"})
    finally:
        # On cancellation, drop queued downloads instead of waiting for them.
        executor.shutdown(wait=True, cancel_futures=True)
    failures.sort(key=lambda failure: failure["id"])
    records.sort(key=lambda record: (record["distance_m"], record["tube_nr"]))
    return {
        "status": "partial" if records and failures else "error" if failures else "ok",
        "source": GM + (" + " + dino_heads.SOURCE if any(r.get("dino_nr") for r in records) else ""),
        "created": now.isoformat(), "period_start": START.isoformat(), "period_end": now.isoformat(),
        "crs": "EPSG:28992", "unit": "m NAP", "timezone": "UTC",
        "coordinates_wgs84": payload["coordinates"], "coordinates_rd": list(map(list, line.coords)),
        "map_trace": map_trace(line), "length_m": line.length, "buffer_m": buffer, **options,
        "measurements_included": include, "filters": records, "failures": failures, "flow": flow_patterns(records),
        "warnings": [
            "Only recent BRO measurements for filters within the true selected-line buffer are requested.",
            *([
                "Filters with source dino are DINOloket archive series without a BRO level dossier; "
                "BRO filters with a dino_nr are extended with DINO archive values before their first BRO value. "
                "Each measurement records its source (BRO or DINO). DINO values have no quality qualifier "
                "(qualifier dino-archive) and were converted from cm to m NAP.",
            ] if any(r.get("dino_nr") for r in records) else []),
            "The section response carries per-filter medians and metadata only; the individual measurements "
            "are included on request (include_measurements, used by Download heads).",
            "Per-filter medians use all finite 2000-present observations except qualifier afgekeurd; "
            "other qualifiers and duplicate timestamps are retained and counted. No outlier removal, gap filling or resampling is applied.",
            "Screen positions and elevations use BRO metadata as retrieved for the cached download; "
            "historical or subsequent changes to a screen or reference level are not reconstructed.",
            "Downloaded heads are cached on disk indefinitely until manually refreshed. Per-filter retrieved_at "
            "is the original download cutoff; period_end is the requested period, not proof cached data are current.",
        ],
    }
