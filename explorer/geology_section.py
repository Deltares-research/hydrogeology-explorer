"""Sample Dutch geological models along an RD New transect."""

from __future__ import annotations

import logging
import json
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import config
import geost
import geology_cache
import dino_nomenclator
import numpy as np
import xarray as xr
from pyproj import Transformer
from shapely.geometry import LineString
from hydraulics import cover_resistance, layer_estimates

LOGGER = logging.getLogger(__name__)
# Local model files, from config.toml [paths]; "" = not configured (read online via OPeNDAP).
GEOTOP_PATH = config.path_setting("geotop")
REGIS_PATH = config.path_setting("regis")
# Spatially tiled copies written by retile_geology_netcdf.py: same data, chunked so a section
# reads only the tiles along the line. Preferred when present and covering the request.
GEOTOP_TILED_PATH = config.path_setting("geotop_tiled")
REGIS_TILED_PATH = config.path_setting("regis_tiled")
GEOTOP_URL = "https://dinodata.nl/opendap/GeoTOP/geotop.nc"
REGIS_URL = "https://dinodata.nl/opendap/REGIS/REGIS.nc"
# No cap on line length (see validate_request), but a long, meaningfully bent transect still
# needs enough vertices to represent its path; kept generous but bounded to avoid pathological
# per-vertex cost in line.distance()/line.project() for the borehole/head corridor search.
MAX_LINE_VERTICES = 500
TO_RD = Transformer.from_crs(4326, 28992, always_xy=True)
TO_WGS = Transformer.from_crs(28992, 4326, always_xy=True)
FORMATION_NAMES = {
    "NA": "Naaldwijk Formation", "NI": "Nieuwkoop Formation",
    "EC": "Echteld Formation", "BX": "Boxtel Formation",
    "KR": "Kreftenheye Formation", "BE": "Beegden Formation",
    "KW": "Kreftenheye and Waalre formations", "WB": "Woudenberg Formation",
    "EE": "Eem Formation", "DR": "Drente Formation", "UR": "Urk Formation",
    "PE": "Peelo Formation", "ST": "Sterksel Formation", "AP": "Appelscha Formation",
    "PZ": "Peize Formation", "WA": "Waalre Formation",
    "PZWA": "Peize-Waalre formations", "PZ-WA": "Peize-Waalre formations",
    "KRBXDE": "Kreftenheye / Boxtel combined unit",
    "EEWB": "Eem / Woudenberg combined unit", "MS": "Maassluis Formation",
    "OO": "Oosterhout Formation", "BR": "Breda Formation",
}
# Composite/combined codes do not correspond to a single DINOloket formation page;
# each is resolved as the combination of its constituent formations instead.
COMPOSITE_FORMATION_KEYS = {
    "KW": ["KR", "WA"], "PZWA": ["PZ", "WA"], "PZ-WA": ["PZ", "WA"],
    "KRBXDE": ["KR", "BX"], "EEWB": ["EE", "WB"],
}
# Well-established, round chronostratigraphic stage boundaries (NW European/Dutch
# Quaternary correlation and the international Neogene epoch boundaries), used only
# to append an approximate ka/Ma range to DINOloket's own stage-name age statement.
# Deliberately excludes contested older Early Pleistocene stage boundaries.
STAGE_AGES_KA = {
    "holoceen": (0, 11.7), "weichselien": (11.7, 115), "eemien": (115, 130),
    "saalien": (130, 370), "holsteinien": (370, 424), "elsterien": (424, 478),
    "cromerien": (478, 866), "plioceen": (2588, 5333), "mioceen": (5333, 23030),
}


def translate_age(age_text: str | None) -> str | None:
    """Append an approximate ka/Ma range for recognised stage names, as supplementary context."""
    if not age_text:
        return None
    matched = [
        STAGE_AGES_KA[stage] for stage in STAGE_AGES_KA
        if re.search(rf"\b{stage}\b", age_text, re.IGNORECASE)
    ]
    if not matched:
        return None
    low, high = min(m[0] for m in matched), max(m[1] for m in matched)

    def label(ka: float) -> str:
        return f"{ka / 1000:.1f} Ma BP" if ka >= 1000 else f"{ka:.0f} ka BP"

    return f"approximately {label(high)} to {label(low)}"


def formation_name(code: str) -> str:
    original = code
    code = code.upper()
    if code.startswith("NU"):
        code = code[2:]
    if len(code) > 2 and code[0] in "ABCDE" and code[1:].startswith(("NA", "EC")):
        code = code[1:]
    if code.startswith("ONAWA"):
        code = code[1:]
    if code in ["OEC", "BHEC"]:
        code = "EC"
    for prefix in sorted(FORMATION_NAMES, key=len, reverse=True):
        if code.startswith(prefix):
            return FORMATION_NAMES[prefix]
    return original


def formation_keys(code: str) -> list[str]:
    """Return the FORMATION_NAMES key(s) matched by formation_name()'s normalization, split for composites."""
    code = code.upper()
    if code.startswith("NU"):
        code = code[2:]
    if len(code) > 2 and code[0] in "ABCDE" and code[1:].startswith(("NA", "EC")):
        code = code[1:]
    if code.startswith("ONAWA"):
        code = code[1:]
    if code in ["OEC", "BHEC"]:
        code = "EC"
    for prefix in sorted(FORMATION_NAMES, key=len, reverse=True):
        if code.startswith(prefix):
            return COMPOSITE_FORMATION_KEYS.get(prefix, [prefix])
    return []


def depositional_context(report: dict) -> dict:
    """Attach DINOloket-sourced depositional age/environment, read from the persisted reference only.

    Never performs network access; populate the reference first with the
    "Load stratigraphic reference" control, which calls dino_nomenclator.refresh_nomenclator.
    """
    reference, retrieved_at = dino_nomenclator.load_reference()
    if not reference:
        return {
            "status": "unavailable", "units": [], "retrieved_at": None,
            "source": dino_nomenclator.SOURCE_CITATION,
            "message": (
                "The DINOloket stratigraphic reference has not been loaded yet. Use "
                "'Load stratigraphic reference' to fetch formation ages and depositional "
                "environments once from the live nomenclator (internet access required); "
                "section analysis itself never fetches it automatically."
            ),
        }
    by_code = {record["code"]: record for record in reference}
    units = {}
    for source, field in [("geotop", "rows"), ("regis", "layers")]:
        data = report[source]
        if data.get("status") != "ok":
            continue
        for row in data.get(field, []):
            if source == "geotop":
                match = re.search(r"\[([A-Za-z-]+)\]$", row["name"])
                raw_code = match.group(1).upper() if match else ""
            else:
                raw_code = row["code"].upper()
            model_unit_label = f"{'GeoTOP' if source == 'geotop' else 'REGIS'} {row['code']}"
            keys = formation_keys(raw_code) if raw_code else []
            if not keys:
                entry = units.setdefault(row["name"], {
                    "name": row["name"], "model_units": [],
                    "age": "Not resolved: no matching DINOloket formation code.",
                    "environment": "Not resolved: no matching DINOloket formation code.",
                    "url": None, "previous_names": None,
                })
                entry["model_units"].append(model_unit_label)
                continue
            # Member-level distinction the DINOloket formation page does not separate;
            # these members still share the parent formation's own age/url/previous names.
            naaldwijk = by_code.get("NUNA")
            if keys == ["NA"] and "NASC" in raw_code:
                name, parts = "Naaldwijk Formation, Schoorl Member", [{
                    "key": "NA", "environment": "Aeolian coastal-dune deposits.",
                    "age": naaldwijk.get("age") if naaldwijk else None,
                    "url": naaldwijk.get("url") if naaldwijk else None,
                    "previous_names": naaldwijk.get("previous_names") if naaldwijk else None,
                }]
            elif keys == ["NA"] and "NAZA" in raw_code:
                name, parts = "Naaldwijk Formation, Zandvoort Member", [{
                    "key": "NA", "environment": "Beach deposits.",
                    "age": naaldwijk.get("age") if naaldwijk else None,
                    "url": naaldwijk.get("url") if naaldwijk else None,
                    "previous_names": naaldwijk.get("previous_names") if naaldwijk else None,
                }]
            else:
                parts = []
                for key in keys:
                    record = by_code.get(f"NU{key}")
                    if record is None:
                        parts.append({
                            "key": key, "environment": f"Not resolved: reference does not include NU{key}.",
                            "age": None, "url": None, "previous_names": None,
                        })
                    else:
                        parts.append({
                            "key": key, "environment": record.get("environment", "Not stated by DINOloket."),
                            "age": record.get("age"), "url": record.get("url"),
                            "previous_names": record.get("previous_names"),
                        })
                name = " + ".join(
                    by_code[f"NU{part['key']}"]["name"] if f"NU{part['key']}" in by_code else f"Unresolved ({part['key']})"
                    for part in parts
                )
            combined = len(parts) > 1
            environment_text = "; ".join(
                f"{part['key']}: {part['environment']}" if combined else part["environment"] for part in parts
            )
            age_values = [part["age"] for part in parts if part["age"]]
            if age_values:
                age_text = "; ".join(
                    f"{part['key']}: {part['age']}" if combined else part["age"] for part in parts if part["age"]
                )
                translated = translate_age(" ".join(age_values))
                if translated:
                    age_text = f"{age_text} ({translated})"
            else:
                age_text = "Not stated by DINOloket."
            entry = units.setdefault(name, {
                "name": name, "model_units": [], "age": age_text, "environment": environment_text,
                "url": next((part["url"] for part in parts if part["url"]), None),
                "previous_names": next((part["previous_names"] for part in parts if part["previous_names"]), None),
            })
            entry["model_units"].append(model_unit_label)
    return {
        "status": "ok", "retrieved_at": retrieved_at, "source": dino_nomenclator.SOURCE_CITATION,
        "units": list(units.values()),
        "limitations": (
            "Formation-wide regional context sourced from the current, officially maintained "
            "DINOloket stratigraphic nomenclator, not dating or facies verification of individual "
            "voxels, layers or boreholes. The ka BP/Ma BP range in parentheses is a supplementary, "
            "rounded translation of recognised stage names into the standard Quaternary/Neogene "
            "timescale; it is not a numerical bound stated by DINOloket itself, and is omitted for "
            "stage names not confidently translated. Composite REGIS codes combine multiple "
            "DINOloket formations, shown separately per constituent. Environments may vary within a "
            "formation, and marine origin does not establish present groundwater salinity."
        ),
    }


def regis_unit_type(code: str) -> str:
    """Translate explicit REGIS sand/clay unit suffixes, not complex units."""
    if re.search(r"z\d+$", code):
        return "aquifer"
    if re.search(r"k\d+$", code):
        return "aquitard"
    return "unclassified"


def validate_request(payload: dict) -> tuple[LineString, dict]:
    """Validate WGS84 GeoJSON-style coordinates and elevation limits."""
    coordinates = payload.get("coordinates")
    if not isinstance(coordinates, list) or not 2 <= len(coordinates) <= MAX_LINE_VERTICES:
        raise ValueError(f"Draw a line with 2 to {MAX_LINE_VERTICES} vertices.")
    points = []
    for pair in coordinates:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Each vertex must be [longitude, latitude].")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in pair):
            raise ValueError("Coordinates must be finite numbers.")
        lon, lat = pair
        if not (3.0 <= lon <= 7.5 and 50.5 <= lat <= 54.0):
            raise ValueError("Select a line within the Netherlands.")
        points.append(TO_RD.transform(lon, lat))
    line = LineString(points)
    if line.length < 100:
        raise ValueError("Line length must be at least 100 m.")
    options = {}
    for key, default in [("bottom", -150), ("top", 20)]:
        value = payload.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
            raise ValueError(f"{key} must be a finite elevation in m NAP.")
        options[key] = float(value)
    if not -500 <= options["bottom"] < options["top"] <= 150:
        raise ValueError("Use -500 <= bottom < top <= 150 m NAP.")
    return line, options


def sample_line(line: LineString) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    distances = np.linspace(0, line.length, int(np.ceil(line.length / 100)) + 1)
    points = [line.interpolate(distance) for distance in distances]
    return distances, np.array([p.x for p in points]), np.array([p.y for p in points])


def map_trace(line: LineString) -> list[dict]:
    distances = set(np.linspace(0, line.length, int(np.ceil(line.length / 25)) + 1))
    vertices = list(line.coords)
    chainage = 0.0
    for start, end in zip(vertices, vertices[1:]):
        chainage += float(np.hypot(end[0] - start[0], end[1] - start[1]))
        distances.add(min(chainage, line.length))
    trace = []
    for distance in sorted(distances):
        point = line.interpolate(distance)
        longitude, latitude = TO_WGS.transform(point.x, point.y)
        trace.append({"distance_m": distance, "latitude": latitude, "longitude": longitude})
    return trace


def sample_grid(ds: xr.Dataset, xs: np.ndarray, ys: np.ndarray) -> tuple[xr.Dataset, np.ndarray]:
    """Nearest cell selection, masking points outside the grid's cell edges."""
    inside = np.ones(len(xs), dtype=bool)
    for axis, values in [("x", xs), ("y", ys)]:
        coords = np.asarray(ds[axis], dtype=float)
        if coords.size < 2:
            raise ValueError(f"Model {axis} grid needs at least two cells.")
        spacing = float(np.median(np.abs(np.diff(coords))))
        inside &= (values >= coords.min() - spacing / 2) & (values <= coords.max() + spacing / 2)
    section = ds.sel(
        x=xr.DataArray(xs, dims="sample"),
        y=xr.DataArray(ys, dims="sample"),
        method="nearest",
    ).load()
    return section, inside


def number(value: float) -> float | None:
    return round(float(value), 3) if np.isfinite(value) else None


def thickness_text(values: np.ndarray) -> str:
    return f"{np.median(values):.1f} m (range {np.min(values):.1f}-{np.max(values):.1f} m)"


def summarize_geotop(
    lith: np.ndarray, strat: np.ndarray, dz: float | np.ndarray, names: dict, holocene: set,
) -> tuple[list[str], list[dict]]:
    """Describe only classified, sampled voxel thicknesses; missing is not zero."""
    rows = []
    for code in sorted(set(int(v) for v in strat[np.isfinite(strat)])):
        if code <= 0:
            continue
        mask = strat == code
        thickness = (mask * dz).sum(axis=1)
        present = thickness > 0
        lith_values = lith[mask & np.isfinite(lith)]
        counts = [(int(c), int(np.sum(lith_values == c))) for c in np.unique(lith_values)]
        counts.sort(key=lambda item: item[1], reverse=True)
        lith_names = {item.value: item.name.replace("_", " ") for item in geost.bro.Lithology}
        composition = ", ".join(
            f"{lith_names.get(c, f'code {c}')} {count / len(lith_values):.0%}"
            for c, count in counts[:3]
        ) or "lithology unavailable"
        rows.append({
            "code": code, "name": names.get(code, f"Untranslated stratigraphic code {code}"),
            "thickness": thickness_text(thickness[present]),
            "coverage": round(float(present.mean()) * 100),
            "composition": composition,
        })
    paragraphs = []
    valid = np.isfinite(strat) & (strat > 0)
    holo = np.isin(strat, list(holocene)) & valid
    covered = holo.any(axis=1)
    if covered.any():
        thickness = (holo * dz).sum(axis=1)
        classes = lith[holo & np.isfinite(lith)]
        sand = np.isin(classes, [5, 6, 7]).sum()
        clay = (classes == 2).sum()
        peat = (classes == 1).sum()
        composition = (
            f" Its classified voxels contain {sand / len(classes):.0%} sand, "
            f"{clay / len(classes):.0%} clay and {peat / len(classes):.0%} organic material."
            if len(classes) else " Lithological composition is unavailable."
        )
        paragraphs.append(
            f"Holocene deposits occur at {covered.mean():.0%} of sampled positions, with "
            f"a sampled thickness of {thickness_text(thickness[covered])}.{composition} "
            "This is a stratigraphic cover, not proof of a continuous confining layer."
        )
    else:
        paragraphs.append("No classified Holocene deposits were sampled in this elevation window.")
    older = valid & ~holo & ~np.isin(strat, [1000, 1005])
    older_classes = lith[older & np.isfinite(lith)]
    if len(older_classes):
        sand_fraction = np.isin(older_classes, [5, 6, 7]).mean()
        paragraphs.append(
            f"The other natural stratigraphic units contain {sand_fraction:.0%} sand "
            "among classified voxels. Sandy deposits can be potential aquifer material; "
            "hydraulic continuity and confinement are not established by GeoTOP."
        )
    for row in rows:
        if row["code"] not in holocene:
            paragraphs.append(
                f"{row['name']} (GeoTOP {row['code']}) has a sampled thickness of "
                f"{row['thickness']} where present ({row['coverage']}% of positions); "
                f"dominant lithologies: {row['composition']}."
            )
    if not rows:
        paragraphs = ["No classified GeoTOP voxels intersect this line and elevation window."]
    return paragraphs, rows


@lru_cache(maxsize=4)
def local_dataset_extent(path: str) -> tuple[float, float, float, float] | None:
    """Actual x/y coordinate extent (RD, metres) of a local NetCDF file.

    Local GeoTOP/REGIS copies may be regionally clipped (e.g. to the project area)
    rather than covering all of the Netherlands. This lets callers detect requests
    that fall outside that region and fall back to the nationally complete public
    OPeNDAP source instead of silently returning no/truncated data. Not re-checked
    if the file changes during a server run, consistent with the other local-file
    caches in this application.
    """
    try:
        with xr.open_dataset(path, decode_times=False) as ds:
            x, y = np.asarray(ds["x"], dtype=float), np.asarray(ds["y"], dtype=float)
            if x.size == 0 or y.size == 0:
                return None
            return float(np.nanmin(x)), float(np.nanmin(y)), float(np.nanmax(x)), float(np.nanmax(y))
    except Exception:
        LOGGER.exception("Could not determine the local dataset extent for %s", path)
        return None


def bbox_within_extent(bbox: tuple, extent: tuple, tolerance_m: float = 150.0) -> bool:
    xmin, ymin, xmax, ymax = bbox
    ext_xmin, ext_ymin, ext_xmax, ext_ymax = extent
    return (
        xmin >= ext_xmin - tolerance_m and xmax <= ext_xmax + tolerance_m
        and ymin >= ext_ymin - tolerance_m and ymax <= ext_ymax + tolerance_m
    )


def model_paths(model: str) -> tuple[Path, Path]:
    """(original, tiled copy) local paths for "geotop" or "regis", honouring env overrides."""
    if model == "geotop":
        return (Path(os.environ.get("GEOTOP_PATH", GEOTOP_PATH)),
                Path(os.environ.get("GEOTOP_TILED_PATH", GEOTOP_TILED_PATH)))
    if model == "regis":
        return (Path(os.environ.get("REGIS_PATH", REGIS_PATH)),
                Path(os.environ.get("REGIS_TILED_PATH", REGIS_TILED_PATH)))
    raise ValueError(f"Unknown model {model!r}.")


def preferred_local_path(model: str, bbox: tuple) -> Path:
    """The tiled copy if it exists and covers ``bbox``; otherwise the original local file
    (whose own availability/extent checks and OPeNDAP fallback are handled by the caller).
    """
    original, tiled = model_paths(model)
    if tiled.is_file():
        extent = local_dataset_extent(str(tiled))
        if extent is not None and bbox_within_extent(bbox, extent):
            return tiled
    return original


def load_geotop(bbox: tuple) -> tuple[xr.Dataset, str, list[str]]:
    path = preferred_local_path("geotop", bbox)
    warnings = []
    if not path.is_file():
        warnings.append(f"Local GeoTOP file unavailable ({path}); using public OPeNDAP.")
    else:
        extent = local_dataset_extent(str(path))
        if extent is None:
            warnings.append(f"Could not determine the local GeoTOP file's regional extent ({path}); using public OPeNDAP.")
        elif not bbox_within_extent(bbox, extent):
            warnings.append(
                "Requested area falls outside the local GeoTOP file's regional extent "
                f"(RD x {extent[0]:.0f}-{extent[2]:.0f} m, y {extent[1]:.0f}-{extent[3]:.0f} m); "
                "using public OPeNDAP for this request."
            )
        else:
            model = geost.bro.GeoTop.from_netcdf(path, bbox=bbox, data_vars=["lithok", "strat"], lazy=True)
            return model.ds, str(path), warnings
    model = geost.bro.GeoTop.from_opendap(
        url=GEOTOP_URL, bbox=bbox, data_vars=["lithok", "strat"], lazy=True,
    )
    return model.ds, GEOTOP_URL, warnings


def geotop_section(bbox: tuple, xs: np.ndarray, ys: np.ndarray, options: dict) -> dict:
    ds, source, warnings = load_geotop(bbox)
    try:
        z_all = np.asarray(ds.z, dtype=float)
        dz = float(np.median(np.abs(np.diff(z_all))))
        selected = ds.where(
            (ds.z + dz / 2 > options["bottom"]) & (ds.z - dz / 2 < options["top"]),
            drop=True,
        )
        section, inside = sample_grid(selected, xs, ys)
        z = np.asarray(section.z, dtype=float)
        # Clip edge voxels so reported thickness matches the requested elevation window.
        heights = np.minimum(z + dz / 2, options["top"]) - np.maximum(z - dz / 2, options["bottom"])
        lith = np.asarray(section.lithok.transpose("sample", "z"), dtype=float).copy()
        strat = np.asarray(section.strat.transpose("sample", "z"), dtype=float).copy()
        lith[~np.isin(lith, [item.value for item in geost.bro.Lithology])] = np.nan
        strat[strat <= 0] = np.nan
        lith[~inside] = np.nan
        strat[~inside] = np.nan
        metadata = geost.bro.StratGeotop()
        names = {
            int(k): f"{formation_name(str(v))} [{v}]" for k, v in metadata.to_dict().items()
        }
        holocene = {unit.value for group in [metadata.holocene, metadata.channel] for unit in group}
        try:
            resistance = cover_resistance(strat, lith, heights, holocene, metadata.to_dict(), z, dz)
        except (OSError, ValueError, KeyError) as error:
            LOGGER.exception("GeoTOP cover conductivity lookup failed")
            resistance = {"status": "error", "error": f"{type(error).__name__}: {error}"}
        # Thickness per voxel may vary at the requested window boundaries.
        paragraphs, rows = summarize_geotop(lith, strat, heights, names, holocene)
        holo = np.isin(strat, list(holocene))
        covered = holo.any(axis=1)
        if covered.any():
            cover_base = np.min(np.where(holo, z - dz / 2, np.inf), axis=1)
            older_below = (
                np.isfinite(strat) & ~holo & ~np.isin(strat, [1000, 1005])
                & (z[None, :] < cover_base[:, None])
            ).any(axis=1)
            overlap = older_below[covered].mean()
            if overlap:
                paragraphs.insert(
                    1,
                    f"At {overlap:.0%} of positions with Holocene deposits, this cover "
                    "overlies older classified deposits within the sampled elevation window.",
                )
        warnings += [
            "GeoTOP is a model of most likely classes, not borehole observations. Probabilities are not queried.",
            "Thicknesses are clipped to the selected elevation window; deposits may continue beyond it.",
            "Summaries use equally spaced line samples, including repeated nearest cells; missing cells are excluded.",
        ]
        if not inside.all() or not np.isfinite(strat).all():
            warnings.append("Some samples are outside coverage, above ground or nodata; blank cells are not interpreted.")
        return {
            "status": "ok", "source": source, "model": ds.attrs.get("title", "GeoTOP"),
            "variables": ["lithok", "strat"], "available_variables": list(ds.data_vars),
            "resolution": [float(np.median(np.abs(np.diff(ds.x)))), float(np.median(np.abs(np.diff(ds.y)))), dz],
            "z": z.tolist(), "lithology": [[number(v) for v in row] for row in lith],
            "stratigraphy": [[number(v) for v in row] for row in strat],
            "stratigraphy_labels": {str(k): v for k, v in names.items()},
            "lithology_labels": {str(v.value): v.name.replace("_", " ") for v in geost.bro.Lithology},
            "rows": rows, "summary": paragraphs, "warnings": warnings, "cover_resistance": resistance,
            "valid_voxels": int(np.isfinite(strat).sum()),
            "selected_cells": int(len(set(zip(section.x.values, section.y.values)))),
        }
    finally:
        ds.close()


def regis_section(bbox: tuple, xs: np.ndarray, ys: np.ndarray, options: dict) -> dict:
    """Use xarray for REGIS: installed GeoST 0.4 has no REGIS reader."""
    path = preferred_local_path("regis", bbox)
    warnings = []
    source = REGIS_URL
    if not path.is_file():
        warnings.append(f"Local REGIS file unavailable ({path}); using public OPeNDAP.")
    else:
        extent = local_dataset_extent(str(path))
        if extent is None:
            warnings.append(f"Could not determine the local REGIS file's regional extent ({path}); using public OPeNDAP.")
        elif not bbox_within_extent(bbox, extent):
            warnings.append(
                "Requested area falls outside the local REGIS file's regional extent "
                f"(RD x {extent[0]:.0f}-{extent[2]:.0f} m, y {extent[1]:.0f}-{extent[3]:.0f} m); "
                "using public OPeNDAP for this request."
            )
        else:
            source = str(path)
    with xr.open_dataset(
        source, engine=None if source != REGIS_URL else "pydap", decode_timedelta=False,
    ) as full:
        bottom_name = "bottom" if "bottom" in full else "bot"
        for variable in ["top", bottom_name]:
            if variable not in full:
                raise ValueError(f"REGIS is missing required variable {variable!r}. Available: {list(full.data_vars)}")
        layer_dimensions = [dim for dim in full.top.dims if dim not in ["x", "y"]]
        if len(layer_dimensions) != 1 or set(full.top.dims) != set(full[bottom_name].dims):
            raise ValueError(
                f"Expected REGIS top and bottom on one layer axis plus x/y; got "
                f"{full.top.dims} and {full[bottom_name].dims}."
            )
        layer_dimension = layer_dimensions[0]
        if layer_dimension not in full.coords:
            raise ValueError(f"REGIS layer axis {layer_dimension!r} has no coordinate containing layer IDs.")
        indexers = {}
        for axis, lower, upper in [("x", bbox[0], bbox[2]), ("y", bbox[1], bbox[3])]:
            indexers[axis] = slice(lower, upper) if full[axis][0] < full[axis][-1] else slice(upper, lower)
        variables = [name for name in ["top", bottom_name, "kh", "kv", "kD", "c"] if name in full]
        ds = full[variables].sel(**indexers)
        section, inside = sample_grid(ds, xs, ys)
        hydraulic_units = {}
        for name in ["kh", "kv"]:
            if name not in section:
                continue
            source_units = section[name].attrs.get("units")
            if source_units is None or not str(source_units).strip():
                hydraulic_units[name] = "m/d"
                warnings.append(
                    f"REGIS {name} has no unit metadata; using user-confirmed m/d "
                    "for raw values and hydraulic calculations."
                )
            else:
                hydraulic_units[name] = source_units
        layers = []
        conductive = {}
        hydraulic_coverage = {
            name: {"present": name in section, "units": hydraulic_units.get(name, "not supplied"),
                   "valid_count": 0, "sample_count": 0}
            for name in ["kh", "kv"]
        }
        for name in hydraulic_units:
            if not str(section[name].attrs.get("units") or "").strip():
                hydraulic_coverage[name]["source_units"] = section[name].attrs.get("units")
                hydraulic_coverage[name]["units_source"] = "user-confirmed fallback"
        for index, code in enumerate(section[layer_dimension].values):
            code = code.decode() if isinstance(code, bytes) else str(code)
            layer = section.isel({layer_dimension: index})
            top = np.asarray(layer.top, dtype=float).copy()
            bottom = np.asarray(layer[bottom_name], dtype=float).copy()
            valid = inside & np.isfinite(top) & np.isfinite(bottom) & (top > bottom)
            clipped = np.minimum(top, options["top"]) - np.maximum(bottom, options["bottom"])
            visible = valid & (clipped > 0)
            if not visible.any():
                continue
            for name, coverage in hydraulic_coverage.items():
                coverage["sample_count"] += int(visible.sum())
                if coverage["present"]:
                    values = np.asarray(layer[name], dtype=float)
                    usable = values >= 0 if name == "kh" else values > 0
                    coverage["valid_count"] += int((visible & np.isfinite(values) & usable).sum())
            properties = {}
            for variable in variables:
                if variable in ["top", bottom_name]:
                    continue
                values = np.asarray(layer[variable], dtype=float)
                values = values[visible & np.isfinite(values) & (values >= 0)]
                if values.size:
                    properties[variable] = {
                        "median": float(np.median(values)),
                        "units": hydraulic_units.get(variable, section[variable].attrs.get("units", "not supplied")),
                    }
            estimated = layer_estimates(top, bottom, visible, options["bottom"], options["top"], {
                name: (np.asarray(layer[name], dtype=float), hydraulic_units[name])
                for name in ["kh", "kv"] if name in layer
            })
            layers.append({
                "code": code, "name": formation_name(code),
                "hydrogeological_type": regis_unit_type(code),
                "top": [number(v) if ok else None for v, ok in zip(top, valid)],
                "bottom": [number(v) if ok else None for v, ok in zip(bottom, valid)],
                "thickness": thickness_text(clipped[visible]), "coverage": round(visible.mean() * 100),
                "properties": properties, "estimates": estimated,
            })
            if "kh" in layer:
                hydraulic = (
                    visible & np.isfinite(layer.kh.values) & (layer.kh.values > 0)
                )
                if not hydraulic.any():
                    continue
                group = conductive.setdefault(formation_name(code), {
                    "thickness": np.zeros(len(xs)), "codes": [],
                })
                group["thickness"] += np.where(hydraulic, clipped, 0)
                group["codes"].append(code)
        summary = []
        if conductive:
            parts = []
            for name, group in conductive.items():
                thickness = group["thickness"]
                parts.append(
                    f"{name}: {thickness_text(thickness[thickness > 0])} "
                    f"[{', '.join(group['codes'])}]"
                )
            summary.append(
                "The deeper hydrogeological succession includes modelled conductive units "
                "with positive horizontal conductivity (kh): "
                + "; ".join(parts) + "."
            )
            summary.append(
                "Thicknesses above sum the conductive sublayers per formation, where present. "
                "They do not imply one continuous aquifer: intervening aquitards, gaps and "
                "pinch-outs must be checked in the REGIS section and layer table."
            )
        return {
            "status": "ok", "source": source, "model": full.attrs.get("title", "REGIS II"),
            "variables": variables, "available_variables": list(full.data_vars), "layers": layers,
            "hydraulic_coverage": hydraulic_coverage,
            "layer_dimension": layer_dimension,
            "summary": summary or [
                f"{len(layers)} REGIS layers intersect this elevation window, but no positive finite "
                "kh values are available at these sampled positions. This is a hydraulic-data limitation, "
                "not evidence that aquifers or geological units are absent."
                if layers else
                "No valid REGIS layer geometry intersects this line and elevation window. "
                "Check the selected elevations and model coverage."
            ],
            "resolution": [float(np.median(np.abs(np.diff(ds.x)))), float(np.median(np.abs(np.diff(ds.y))))],
            "warnings": warnings + [
                "REGIS and GeoTOP are sampled independently at their nearest RD grid cells; neither is resampled to the other.",
                "Layer geometry is in m NAP. Hydraulic property units use source metadata; "
                "kh/kv without unit metadata use user-confirmed m/d, with an explicit warning.",
                "Calculated transmissivity T=kh*thickness and resistance c=thickness/kv are evaluated "
                "per sample before medians/ranges. Full-layer and selected-window estimates are reported separately "
                "in the layer table; source kD/c remain separate.",
                "Lithology display simplifies REGIS z-number units to aquifer/sand and k-number units "
                "to aquitard/clay. Complex and other units remain unclassified; these colours are not observed lithology.",
            ],
        }


def analyze(payload: dict) -> dict:
    line, options = validate_request(payload)
    distance, xs, ys = sample_line(line)
    xmin, ymin, xmax, ymax = line.bounds
    bbox = (xmin - 300, ymin - 300, xmax + 300, ymax + 300)
    result = {
        "created": datetime.now(timezone.utc).isoformat(),
        "coordinates_wgs84": payload["coordinates"], "coordinates_rd": list(map(list, line.coords)),
        "crs": "EPSG:28992", "vertical_datum": "m NAP (positive upward)",
        "bbox": bbox, "length_m": line.length, "distance": distance.tolist(),
        "sample_x": xs.tolist(), "sample_y": ys.tolist(), **options,
        "map_trace": map_trace(line),
        "observations": "This interpretation uses model data only. Independently loaded BRO borelogs are not used to validate it.",
    }
    for key, reader in [("geotop", geotop_section), ("regis", regis_section)]:
        if not config.enabled(key):
            result[key] = {"status": "disabled", "error": f"Disabled in config.toml ([sources] {key} = false)."}
            continue
        try:
            cache_key = json.dumps({
                "coordinates": payload["coordinates"], **options,
                "source": os.environ.get("GEOTOP_PATH", GEOTOP_PATH) if key == "geotop" else os.environ.get("REGIS_PATH", REGIS_PATH),
                "hydraulic_tables": [os.environ.get(name) for name in ["GEOTOP_TNO_K_TABLE", "GEOTOP_K_TABLE"]] if key == "geotop" else [],
            }, sort_keys=True)
            cached, retrieved, generation = geology_cache.load(key, cache_key)
            from_cache = cached is not None
            if cached is None:
                cached = reader(bbox, xs, ys, options)
                retrieved = datetime.now(timezone.utc).isoformat()
                if cached.get("status") == "ok":
                    geology_cache.store(key, cache_key, cached, retrieved, generation)
            if not isinstance(cached, dict):
                raise ValueError("Invalid cached geology section. Refresh the borehole/geology cache.")
            result[key] = {**cached, "retrieved_at": retrieved, "from_cache": from_cache}
        except Exception as error:
            # Isolate independent external sources, but expose and log every failure.
            LOGGER.exception("%s retrieval failed", key)
            result[key] = {"status": "error", "error": f"{type(error).__name__}: {error}"}
    result["deposition"] = depositional_context(result)
    return result
