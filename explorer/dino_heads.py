"""DINOloket archive groundwater heads: series that never made it into BRO.

TNO still serves the legacy DINO groundwater archive next to BRO. Many wells are only there,
and many wells that BRO does hold (as GMW, linked by their NITG code) have no BRO level dossier
for their DINO-era measurements. The archive is frozen (most series end in 2011, the latest in
2020), so its downloads are cached on disk until a manual refresh.

Three services are used:
- the DINOloket map layer "Put met onderzoekgegevens" for well locations;
- the DINOloket "details" service (what its viewer uses): per well and in batches, each tube's
  number, screen and measurement period, without measurements. Tube numbers can skip
  (e.g. 1, 3, 6), so they must come from here;
- the per-tube CSV export for the measurements, parsed once and cached with only its
  2000-present values. It has no server-side date filter.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import head_cache

SOURCE = "https://www.dinoloket.nl"
LAYER = "https://www.broloket.nl/standalone/rest/services/uitgifteloket_gdn/lks_gwo_rd_tiled_v1/MapServer/0"
SERIES = SOURCE + "/uitgifteloket/api/wo/gwo/full"
DETAILS = SOURCE + "/uitgifteloket/api/wo/gwo/details"
DETAILS_BATCH = 200
START = pd.Timestamp("2000-01-01")
# Recorded on every DINO measurement: DINO has no BRO-style quality qualifier.
QUALIFIER = "dino-archive"


def _session() -> requests.Session:
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=Retry(
        total=4, backoff_factor=1, status_forcelist=[429, 502, 503, 504],
    )))
    return session


def dino_tile(tile: tuple) -> list[dict]:
    """DINO wells with groundwater levels in one RD tile (cached on disk until refreshed)."""
    key = json.dumps(tile)
    cached, _, generation = head_cache.load("dino-tile", key)
    if cached is not None:
        if not isinstance(cached, list):
            raise ValueError("Invalid cached DINO well locations. Refresh the head cache.")
        return cached
    xmin, ymin, xmax, ymax = tile
    with _session() as session:
        response = session.get(LAYER + "/query", params={
            "geometry": f"{xmin},{ymin},{xmax},{ymax}", "geometryType": "esriGeometryEnvelope",
            "inSR": 28992, "spatialRel": "esriSpatialRelIntersects",
            "outFields": "DINO_NR,X_RD_CRD,Y_RD_CRD,ST_CNT,SURFACE_ELEVATION",
            "returnGeometry": "false", "f": "json",
        }, timeout=(10, 60))
        response.raise_for_status()
    data = response.json()
    if "error" in data or not isinstance(data.get("features"), list):
        raise ValueError(f"DINO well search was rejected: {str(data.get('error', data))[:300]}")
    if data.get("exceededTransferLimit"):
        raise ValueError("DINO returned an incomplete well search; reduce the search area.")
    wells = []
    for feature in data["features"]:
        attributes = feature.get("attributes") or {}
        number, count = attributes.get("DINO_NR"), attributes.get("ST_CNT")
        x, y = attributes.get("X_RD_CRD"), attributes.get("Y_RD_CRD")
        if not isinstance(count, int) or count < 1:
            continue
        if not isinstance(number, str) or not number.strip() or not all(isinstance(v, (int, float)) for v in (x, y)):
            raise ValueError(f"DINO well search returned an invalid record: {attributes}")
        wells.append({"dino_nr": number.strip(), "x_rd": float(x), "y_rd": float(y), "tube_count": count})
    head_cache.store("dino-tile", key, wells, datetime.now(timezone.utc).isoformat(), generation)
    return wells


def well_details(numbers: list[str]) -> dict[str, list[dict]]:
    """DINO number -> its tubes with levels: tube_nr, first/last date, count, screen (m NAP).

    Metadata only, cached per well until refreshed. Wells missing from a response are not
    cached (and not returned), so they are asked again next time.
    """
    numbers = list(dict.fromkeys(numbers))
    result, generation = head_cache.load_many("dino-well", numbers)
    if any(not isinstance(tubes, list) for tubes in result.values()):
        raise ValueError("Invalid cached DINO well metadata. Refresh the head cache.")
    missing = [number for number in numbers if number not in result]
    for start in range(0, len(missing), DETAILS_BATCH):
        batch = missing[start:start + DETAILS_BATCH]
        with _session() as session:
            response = session.post(DETAILS, json=batch, timeout=(10, 60))
            response.raise_for_status()
        data = response.json()
        if not isinstance(data, list):
            raise ValueError("DINO well details service returned an unexpected response.")
        retrieved = datetime.now(timezone.utc).isoformat()
        answered = {}
        for well in data:
            number = well.get("dinoId") if isinstance(well, dict) else None
            if number not in batch or not isinstance(well.get("levels"), list):
                raise ValueError(f"DINO well details service returned an unexpected record: {str(well)[:200]}")
            tubes = []
            for level in well["levels"]:
                tube = str(level.get("piezometerNr", ""))
                if not tube.isdigit() or int(tube) < 1:
                    raise ValueError(f"{number}: invalid DINO filter number {tube!r}.")
                tubes.append({
                    "tube_nr": int(tube), "first_date": level.get("startDate"), "last_date": level.get("endDate"),
                    "count": level.get("headCount"),
                    "screen_top_m_nap": level.get("topHeightNap"), "screen_bottom_m_nap": level.get("bottomHeightNap"),
                })
            answered[number] = tubes
        head_cache.store_many("dino-well", answered, retrieved, generation)
        result.update(answered)
    return result


def _date(text: str) -> pd.Timestamp | None:
    return pd.to_datetime(text, format="%d-%m-%Y") if text else None


def _metres(text: str) -> float | None:
    # DINO reports elevations and levels in cm relative to NAP.
    return float(text) / 100 if text not in ("", None) else None


def parse_series(text: str, dino_nr: str, tube_nr: int) -> dict:
    """Parse a DINOloket groundwater-level CSV; keep 2000-present measurements only."""
    rows = list(csv.reader(io.StringIO(text)))
    result = {
        "dino_nr": dino_nr, "tube_nr": tube_nr, "first_date": None, "last_date": None,
        "x_rd": None, "y_rd": None, "external_id": None, "screen_top_m_nap": None,
        "screen_bottom_m_nap": None, "ground_level_m_nap": None, "tube_top_m_nap": None,
        "measurements": [],
    }
    if not text.strip():
        return result  # DINO answers an unknown tube with an empty body
    if not rows or rows[0][:1] != ["Periode aangevraagd:"]:
        raise ValueError(f"{dino_nr}/{tube_nr}: unrecognised DINO groundwater-level export.")
    header = meta = None
    metadata, levels = [], []
    for row in rows:
        if row[:1] == ["Gegevens beschikbaar:"] and len(row) >= 4:
            result["first_date"] = _date(row[1]).date().isoformat()
            result["last_date"] = _date(row[3]).date().isoformat()
        elif row[:1] == ["Locatie"]:
            header = row
            meta = "Peildatum" not in row
        elif header is not None and row and row[0]:
            record = dict(zip(header, row))
            if record.get("Locatie") != dino_nr or int(record.get("Filternummer", "0") or 0) != tube_nr:
                raise ValueError(f"{dino_nr}/{tube_nr}: DINO returned another well or filter.")
            (metadata if meta else levels).append(record)
        elif not any(row):
            header = None
    if result["first_date"] is None and not levels:
        return result
    if metadata:
        # The latest period describes the tube as it is now (as BRO metadata does).
        latest = max(metadata, key=lambda r: _date(r.get("Startdatum", "")) or pd.Timestamp.min)
        screened = [r for r in metadata if r.get("Bovenkant filter (cm t.o.v. NAP)") and r.get("Onderkant filter (cm t.o.v. NAP)")]
        screen = max(screened, key=lambda r: _date(r.get("Startdatum", "")) or pd.Timestamp.min) if screened else {}
        result.update({
            "x_rd": float(latest["X-coordinaat"]) if latest.get("X-coordinaat") else None,
            "y_rd": float(latest["Y-coordinaat"]) if latest.get("Y-coordinaat") else None,
            "external_id": latest.get("Externe aanduiding") or None,
            "ground_level_m_nap": _metres(latest.get("Maaiveld (cm t.o.v. NAP)", "")),
            "tube_top_m_nap": _metres(latest.get("Meetpunt (cm t.o.v. NAP)", "")),
            "screen_top_m_nap": _metres(screen.get("Bovenkant filter (cm t.o.v. NAP)", "")),
            "screen_bottom_m_nap": _metres(screen.get("Onderkant filter (cm t.o.v. NAP)", "")),
        })
    for record in levels:
        stamp = _date(record["Peildatum"])
        if stamp < START:
            continue
        remark = " ".join(part for part in (record.get("Bijzonderheid"), record.get("Opmerking")) if part) or None
        result["measurements"].append([stamp.date().isoformat(), _metres(record.get("Stand (cm t.o.v NAP)", "")), remark])
    return result


def tube_series(dino_nr: str, tube_nr: int) -> tuple[dict, str]:
    """One DINO tube's metadata and 2000-present levels (frozen archive: cached until refreshed)."""
    key = f"{dino_nr}/{tube_nr}"
    cached, retrieved, generation = head_cache.load("dino-tube", key)
    if cached is not None:
        if not isinstance(cached, dict) or cached.get("dino_nr") != dino_nr or cached.get("tube_nr") != tube_nr:
            raise ValueError("Invalid cached DINO series. Refresh the head cache.")
        return cached, retrieved
    with _session() as session:
        response = session.get(f"{SERIES}/{dino_nr}/{tube_nr:03d}", timeout=(10, 60))
        response.raise_for_status()
    series = parse_series(response.text, dino_nr, tube_nr)
    retrieved = datetime.now(timezone.utc).isoformat()
    head_cache.store("dino-tube", key, series, retrieved, generation)
    return series, retrieved


def recent(period: dict) -> bool:
    """A tube (details) or series whose measurement period reaches 2000 or later."""
    return bool(period.get("last_date")) and pd.Timestamp(period["last_date"]) >= START


def frame(series: dict, before: pd.Timestamp | None = None) -> pd.DataFrame:
    """Measurements as a UTC-indexed frame (values m NAP, qualifier, remark, source)."""
    rows = series["measurements"]
    index = pd.to_datetime([row[0] for row in rows], utc=True)
    data = pd.DataFrame({
        "values": [float("nan") if row[1] is None else row[1] for row in rows],
        "qualifier": QUALIFIER, "remark": [row[2] for row in rows], "source": "DINO",
    }, index=index)
    if before is not None:
        data = data.loc[data.index < before]
    return data
