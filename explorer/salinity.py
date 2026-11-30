"""Local NHI chloride sections and projected analyses/geophysical estimates."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import logging

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString
import xarray as xr

import config
from borelogs import finite_number, map_extent
from geology_section import TO_WGS, map_trace, sample_grid, sample_line, validate_request

LOGGER = logging.getLogger(__name__)
# Local NHI files, from config.toml [paths] chloride_3d / salinity_measurements.
CHLORIDE_PATH = config.path_setting("chloride_3d")
MEASUREMENTS_PATH = config.path_setting("salinity_measurements")
MEASUREMENTS_LAYER = "xyzv_metingentotaal"
GEOPHYSICAL_TYPES = {"AEM", "BL", "ECPT", "SF", "TEC", "VES"}


def record_location(row: pd.Series) -> tuple[float, float, str]:
    point = row.geometry
    if point is None or point.is_empty or point.geom_type != "Point" or not np.isfinite([point.x, point.y]).all():
        raise ValueError("invalid point geometry")
    x, y = finite_number(row["x"]), finite_number(row["y"])
    if x is None or y is None or abs(x - point.x) > 1 or abs(y - point.y) > 1:
        raise ValueError("coordinates disagree with geometry")
    kind = str(row["typecode"])
    if kind != "ANA" and kind not in GEOPHYSICAL_TYPES:
        raise ValueError(f"unsupported typecode {kind}")
    if row["parameter"] != "Cl" or row["unit"] != "g/L":
        raise ValueError("parameter/unit is not Cl in g/L")
    return x, y, kind


def retrieve_salinity_locations(payload: dict) -> dict:
    """Viewport site metadata only; no chloride array, screen values or time series."""
    bounds, bbox = map_extent(payload)
    data = gpd.read_file(
        config.require(MEASUREMENTS_PATH, "salinity_measurements"), layer=MEASUREMENTS_LAYER, bbox=bbox, engine="pyogrio",
        columns=["locationco", "x", "y", "z", "typecode", "parameter", "unit"],
    )
    required = {"locationco", "x", "y", "z", "typecode", "parameter", "unit"}
    if data.crs is None or data.crs.to_epsg() != 28992 or not required.issubset(data.columns):
        raise ValueError("Expected the NHI location schema with EPSG:28992 point geometry.")
    sites, excluded = {}, Counter()
    west, south, east, north = bounds
    for _, row in data.iterrows():
        try:
            x, y, kind = record_location(row)
        except ValueError as error:
            excluded[str(error)] += 1
            continue
        longitude, latitude = TO_WGS.transform(x, y)
        if not (west <= longitude <= east and south <= latitude <= north):
            continue
        location = str(row["locationco"]) if pd.notna(row["locationco"]) else "Unnamed site"
        key = (location, x, y)
        if key not in sites:
            sites[key] = {
                "location": location, "x_rd": x, "y_rd": y, "longitude": longitude, "latitude": latitude,
                "typecodes": set(), "record_count": 0, "elevation_min_m_nap": None, "elevation_max_m_nap": None,
            }
        site = sites[key]
        site["typecodes"].add(kind)
        site["record_count"] += 1
        z = finite_number(row["z"])
        if z is not None:
            site["elevation_min_m_nap"] = min(site["elevation_min_m_nap"], z) if site["elevation_min_m_nap"] is not None else z
            site["elevation_max_m_nap"] = max(site["elevation_max_m_nap"], z) if site["elevation_max_m_nap"] is not None else z
    locations = []
    for key in sorted(sites):
        site = sites[key]
        site["typecodes"] = sorted(site["typecodes"])
        locations.append(site)
    return {
        "status": "ok", "source": MEASUREMENTS_PATH, "created": datetime.now(timezone.utc).isoformat(),
        "crs": "EPSG:28992", "bounds_wgs84": list(bounds), "locations": locations,
        "excluded": dict(excluded),
        "warnings": [
            "Location metadata only: no 3D chloride distribution or concentration records were loaded.",
            "All source dates and depths are represented; sites are not restricted to the selected line or recent years.",
            "Depth/method records sharing a site name and RD coordinates are grouped into one marker.",
            "These are source measurement/estimate locations, not proof of valid concentrations at every depth.",
            *[f"Excluded {count} location record(s): {reason}." for reason, count in sorted(excluded.items())],
        ],
    }


def chloride_section(xs: np.ndarray, ys: np.ndarray, options: dict) -> dict:
    with xr.open_dataset(config.require(CHLORIDE_PATH, "chloride_3d")) as ds:
        if "3d-chloride" not in ds or ds["3d-chloride"].dims != ("percentile", "layer", "y", "x"):
            raise ValueError("Expected 3d-chloride with dimensions percentile, layer, y, x.")
        if not {"z", "top", "bottom"}.issubset(ds.coords):
            raise ValueError("Chloride layer elevations are missing.")
        if not {"p25", "p50", "p75"}.issubset(set(ds.percentile.values)):
            raise ValueError("Expected p25, p50 and p75 chloride distributions.")
        spacing = []
        for axis in ["x", "y"]:
            coords = np.asarray(ds[axis], dtype=float)
            delta = np.diff(coords)
            if len(coords) < 2 or not np.isfinite(coords).all() or not (
                np.all(delta > 0) or np.all(delta < 0)
            ) or not np.allclose(np.abs(delta), abs(delta[0])):
                raise ValueError(f"Chloride {axis} coordinates must be finite, regular and monotonic.")
            spacing.append(float(abs(delta[0])))
        top, bottom, z = (np.asarray(ds[key], dtype=float) for key in ["top", "bottom", "z"])
        if any(ds[key].dims != ("layer",) for key in ["top", "bottom", "z"]) or not (
            np.isfinite(top).all() and np.isfinite(bottom).all() and np.isfinite(z).all()
            and np.all(top > bottom) and np.all((z >= bottom) & (z <= top))
        ):
            raise ValueError("Chloride layer elevations must be finite, ordered intervals in m NAP.")
        selected = np.flatnonzero((top > options["bottom"]) & (bottom < options["top"]))
        # Bound the disk read before vector selection; otherwise xarray may load the national array.
        indexers = {"layer": selected}
        for axis, values in [("x", xs), ("y", ys)]:
            indices = ds.indexes[axis].get_indexer(values, method="nearest")
            lo, hi = max(0, int(indices.min()) - 1), min(ds.sizes[axis], int(indices.max()) + 2)
            indexers[axis] = slice(lo, hi)
        subset = ds[["3d-chloride"]].isel(indexers).load()
        section, inside = sample_grid(subset, xs, ys)
        values = np.asarray(section["3d-chloride"].transpose("percentile", "sample", "layer"), dtype=float)
        values[:, ~inside, :] = np.nan
        negative = int(np.sum(np.isfinite(values) & (values < 0)))
        values[values < 0] = np.nan
        values /= 1000.0
        arrays = {
            str(percentile): [[finite_number(value) for value in column] for column in values[i]]
            for i, percentile in enumerate(ds.percentile.values)
        }
    return {
        "status": "ok", "source": CHLORIDE_PATH, "variable": "3d-chloride",
        "source_unit": "mg/L", "unit": "g/L", "conversion_factor": 0.001,
        "percentile": "p50", "resolution_xy_m": spacing,
        "z": z[selected].tolist(), "layer_top": top[selected].tolist(),
        "layer_bottom": bottom[selected].tolist(), **arrays,
        "warnings": [
            "The supplied NetCDF has no CRS/unit attributes. RD New, m NAP and mg/L chloride were confirmed by the data owner.",
            "Nearest horizontal cells of an already interpolated NHI distribution are sampled at approximately 100 m; "
            f"this does not increase the native {spacing[0]:g} x {spacing[1]:g} m horizontal resolution. "
            "Original nonuniform vertical intervals are retained.",
            "p25/p50/p75 are source percentile distributions, not measurement error bars or a dated present-day observation.",
            f"{negative} negative sampled percentile values were excluded as invalid." if negative else
            "Missing/out-of-grid cells remain missing; no spatial extrapolation or vertical gap filling is applied.",
        ],
    }


def measurement_section(line: LineString, buffer: float, options: dict) -> dict:
    xmin, ymin, xmax, ymax = line.bounds
    data = gpd.read_file(
        config.require(MEASUREMENTS_PATH, "salinity_measurements"), layer=MEASUREMENTS_LAYER,
        bbox=(xmin - buffer, ymin - buffer, xmax + buffer, ymax + buffer),
        engine="pyogrio", fid_as_index=True,
    )
    required = {
        "locationco", "x", "y", "z", "filter_top", "filter_bot", "median_val",
        "value", "typecode", "parameter", "unit", "count", "start_time", "end_time", "datetime",
    }
    if data.crs is None or data.crs.to_epsg() != 28992 or not required.issubset(data.columns):
        raise ValueError("Expected the NHI measurement schema with EPSG:28992 point geometry.")
    records, excluded = [], Counter()
    for identifier, row in data.iterrows():
        try:
            x, y, kind = record_location(row)
        except ValueError as error:
            excluded[str(error)] += 1
            continue
        point = row.geometry
        if line.distance(point) > buffer:
            continue
        field = "median_val" if kind == "ANA" else "value"
        value, z = finite_number(row[field]), finite_number(row["z"])
        if value is None or value < 0 or z is None:
            excluded["missing/negative chloride or missing elevation"] += 1
            continue
        upper, lower = finite_number(row["filter_top"]), finite_number(row["filter_bot"])
        warnings = []
        if upper is None or lower is None or upper < lower or not lower <= z <= upper:
            upper = lower = None
            warnings.append("Screen interval is missing/inconsistent; only source z is plotted.")
        if upper is None:
            if not options["bottom"] <= z <= options["top"]:
                continue
        elif upper < options["bottom"] or lower > options["top"]:
            continue
        def date_text(key: str) -> str | None:
            return None if pd.isna(row[key]) else str(row[key])
        records.append({
            "id": str(identifier), "location": str(row["locationco"]), "typecode": kind,
            "kind": "analysis" if kind == "ANA" else "geophysics", "value_field": field,
            "chloride_g_l": value, "z_m_nap": z, "screen_top_m_nap": upper, "screen_bottom_m_nap": lower,
            "distance_m": float(line.project(point)), "offset_m": float(line.distance(point)),
            "x_rd": x, "y_rd": y, "count": finite_number(row["count"]),
            "start_time": date_text("start_time"), "end_time": date_text("end_time"), "datetime": date_text("datetime"),
            "warnings": warnings,
        })
    records.sort(key=lambda item: (item["distance_m"], item["z_m_nap"], item["typecode"], item["id"]))
    return {
        "status": "ok", "source": MEASUREMENTS_PATH, "layer": MEASUREMENTS_LAYER,
        "records": records, "excluded": dict(excluded),
        "warnings": [
            "ANA symbols use the source median_val; geophysical symbols use the derived chloride value, not raw resistivity/conductivity.",
            "All available historical dates are included (no 2000-present restriction). Source dates and counts are retained.",
            "Points are projected from the true line buffer, including endpoints. Off-line observations may sample different groundwater.",
            "Geophysical estimates and analyses may have informed the NHI interpolation; agreement is not independent validation.",
            *[f"Excluded {count} record(s): {reason}." for reason, count in sorted(excluded.items())],
        ],
    }


def boundary_depth_uncertainty(model: dict, distance: np.ndarray, options: dict) -> list[dict]:
    """Compare single bracketed downward crossings, without equating them to depth quantiles."""
    top, bottom = np.asarray(model["layer_top"]), np.asarray(model["layer_bottom"])
    z = np.asarray(model.get("z", (top + bottom) / 2), dtype=float)
    order = np.argsort(-z)
    order = order[(z[order] <= options["top"]) & (z[order] >= options["bottom"])]
    arrays = {key: np.asarray(model[key], dtype=float)[:, order] for key in ["p25", "p50", "p75"]}
    edges = np.r_[0, (distance[:-1] + distance[1:]) / 2, distance[-1]]
    widths = np.diff(edges)
    results = []
    for threshold in [1.0, 5.0]:
        columns = []
        for i, chainage in enumerate(distance):
            low, median, high = (arrays[key][i] for key in ["p25", "p50", "p75"])
            valid = np.isfinite(low) & np.isfinite(median) & np.isfinite(high) & (low <= median) & (median <= high)
            indices = np.flatnonzero(valid)
            crossings = {}
            for key, values in arrays.items():
                crossing = {"status": "missing", "elevation_m_nap": None, "bracket_bottom_m_nap": None,
                            "bracket_top_m_nap": None, "transition_count": 0}
                if indices.size:
                    first, last = int(indices[0]), int(indices[-1])
                    connected = all(
                        valid[j] and valid[j+1] and np.isclose(bottom[order[j]], top[order[j+1]])
                        for j in range(first, last)
                    )
                    transitions = [
                        j for j in range(first, last)
                        if valid[j] and valid[j+1] and np.isclose(bottom[order[j]], top[order[j+1]])
                        and (values[i, j] >= threshold) != (values[i, j+1] >= threshold)
                    ]
                    crossing["transition_count"] = len(transitions)
                    if not connected:
                        crossing["status"] = "gap_or_invalid_percentiles"
                    elif values[i, first] >= threshold:
                        crossing["status"] = "already_at_or_above_at_top"
                    elif len(transitions) > 1:
                        crossing["status"] = "multiple_crossings"
                    elif transitions:
                        j = transitions[0]
                        crossing.update({
                            "status": "resolved", "elevation_m_nap": float(bottom[order[j]]),
                            "bracket_bottom_m_nap": float(z[order[j+1]]),
                            "bracket_top_m_nap": float(z[order[j]]),
                        })
                    else:
                        crossing["status"] = "not_reached_within_valid_depths"
                crossings[key] = crossing
            resolved = all(item["status"] == "resolved" for item in crossings.values())
            positions = [item["elevation_m_nap"] for item in crossings.values()] if resolved else []
            columns.append({
                "distance_m": float(chainage), "percentiles": crossings, "comparable": resolved,
                "vertical_spread_m": max(positions) - min(positions) if resolved else None,
                "grid_bracket_span_m": max(item["bracket_top_m_nap"] for item in crossings.values())
                    - min(item["bracket_bottom_m_nap"] for item in crossings.values()) if resolved else None,
            })
        comparable = [i for i, column in enumerate(columns) if column["comparable"]]
        comparable_length = float(widths[comparable].sum())
        stats = None
        summary = f"{threshold:g} g/L boundary: no columns have a single bracketed downward crossing for all three percentiles."
        if comparable_length:
            spread = np.array([columns[i]["vertical_spread_m"] for i in comparable])
            bracket = np.array([columns[i]["grid_bracket_span_m"] for i in comparable])
            weights = widths[comparable]
            def weighted_median(values: np.ndarray) -> float:
                indices = np.argsort(values)
                return float(values[indices[np.searchsorted(np.cumsum(weights[indices]), weights.sum() / 2)]])
            elevations = [columns[i]["percentiles"]["p50"]["elevation_m_nap"] for i in comparable]
            stats = {
                "spread_length_weighted_median_m": weighted_median(spread),
                "spread_min_m": float(spread.min()), "spread_max_m": float(spread.max()),
                "grid_bracket_span_length_weighted_median_m": weighted_median(bracket),
                "p50_elevation_min_m_nap": min(elevations), "p50_elevation_max_m_nap": max(elevations),
            }
            summary = (
                f"{threshold:g} g/L boundary: p50 lies between {min(elevations):.1f} and {max(elevations):.1f} m NAP "
                f"where all three crossings are resolved ({comparable_length / distance[-1] * 100:.0f}% of transect length). "
                f"The vertical separation of the p25/p50/p75 boundaries has a length-weighted median of "
                f"{stats['spread_length_weighted_median_m']:.1f} m (range {spread.min():.1f}-{spread.max():.1f} m). "
                f"Including the adjacent source-layer centre brackets gives a median envelope width of "
                f"{stats['grid_bracket_span_length_weighted_median_m']:.1f} m; this exposes vertical grid resolution, "
                "not a confidence interval in boundary depth."
            )
        reasons = Counter(
            item["status"] for column in columns for item in column["percentiles"].values() if item["status"] != "resolved"
        )
        results.append({
            "chloride_g_l": threshold, "comparable_length_m": comparable_length,
            "comparable_length_pct": comparable_length / distance[-1] * 100 if distance[-1] else 0,
            "statistics": stats, "columns": columns, "unresolved_percentile_column_counts": dict(reasons),
            "summary": summary,
        })
    return results


def salinity_uncertainty(model: dict, distance: np.ndarray, options: dict) -> dict:
    warnings = [
        "If calibrated as marginal percentiles, p25-p75 describes the source's central 50% concentration range at each cell, "
        "not a 95% confidence interval, a temporal trend or a simultaneous spatial probability envelope.",
        "Boundary-depth comparisons use a single bracketed downward threshold crossing per percentile. "
        "Missing/crossed cells, internal gaps, multiple transitions and thresholds already exceeded at the top "
        "or not reached at depth are unresolved, not extrapolated. Comparison is limited to the requested elevation window.",
        "Boundary positions are elevations in m NAP, not depths below ground (no surface elevation is supplied). "
        "Vertical separation of percentile concentration boundaries is a sensitivity envelope, not p25/p75 quantiles of interface depth. "
        "Grid brackets are adjacent source-layer centres; coincident cell-edge boundaries do not mean zero depth uncertainty.",
        "Source percentile calibration and spatial dependence are not supplied. Sparse/historical sampling, "
        "geophysical conversion, interpolation and 250 m grid support introduce uncertainty beyond the displayed spread.",
        "Observations may have informed the interpolation and are not independent validation or percentile error bars.",
    ]
    if model["status"] != "ok":
        return {"status": "unavailable", "summary": ["Percentile uncertainty is unavailable because the NHI model could not load."], "warnings": warnings}
    arrays = [np.asarray(model[key], dtype=float) for key in ["p25", "p50", "p75"]]
    low, median, high = arrays
    complete = np.isfinite(low) & np.isfinite(median) & np.isfinite(high)
    ordered = complete & (low <= median) & (median <= high)
    crossed = complete & ~ordered
    edges = np.r_[0, (distance[:-1] + distance[1:]) / 2, distance[-1]]
    thickness = np.maximum(0, np.minimum(model["layer_top"], options["top"]) - np.maximum(model["layer_bottom"], options["bottom"]))
    area = np.diff(edges)[:, None] * thickness[None, :]
    valid_area = float(area[ordered].sum())
    median_area = float(area[np.isfinite(median)].sum())
    ranges = {}
    for key, values in zip(["p25", "p50", "p75"], arrays):
        finite = values[np.isfinite(values)]
        ranges[key] = {"min_g_l": float(finite.min()), "max_g_l": float(finite.max())} if finite.size else None
    result = {
        "status": "ok" if valid_area else "unavailable", "unit": "g/L", "percentile_ranges": ranges,
        "ordered_area_m2": valid_area,
        "coverage_of_p50_area_pct": float(valid_area / median_area * 100) if median_area else None,
        "crossed_cell_count": int(crossed.sum()),
        "incomplete_cell_count": int((~complete & np.logical_or.reduce([np.isfinite(values) for values in arrays])).sum()),
        "thresholds": [], "boundary_depths": boundary_depth_uncertainty(model, distance, options),
        "iqr": None, "summary": [], "warnings": warnings,
    }
    if crossed.any():
        warnings.append(
            f"{int(crossed.sum())} sampled cells have crossed percentiles (p25 > p50 or p50 > p75). "
            "Source values are retained, not sorted/relabelled; these cells are marked and excluded from uncertainty statistics/boundaries."
        )
    if result["incomplete_cell_count"]:
        warnings.append(
            f"{result['incomplete_cell_count']} sampled cells have incomplete percentiles; "
            "they are marked and excluded from uncertainty statistics/boundaries."
        )
    if valid_area:
        spread = (high - low)[ordered]
        result["iqr"] = {
            "area_weighted_mean_g_l": float(np.average(spread, weights=area[ordered])),
            "min_g_l": float(spread.min()), "max_g_l": float(spread.max()),
        }
        result["summary"].append(
            f"Ordered p25/p50/p75 values cover {result['coverage_of_p50_area_pct']:.0f}% of the valid p50 cross-sectional area. "
            f"The area-weighted mean interquartile spread (p75-p25) is {result['iqr']['area_weighted_mean_g_l']:.3g} g/L "
            f"(cell range {spread.min():.3g}-{spread.max():.3g} g/L). Larger spread means greater source concentration uncertainty."
        )
        for threshold in [0.15, 1.0, 5.0]:
            below = float(area[ordered & (high < threshold)].sum() / valid_area * 100)
            above = float(area[ordered & (low >= threshold)].sum() / valid_area * 100)
            straddles = float(area[ordered & (low < threshold) & (high >= threshold)].sum() / valid_area * 100)
            result["thresholds"].append({
                "chloride_g_l": threshold, "all_below_pct": below,
                "straddles_pct": straddles, "all_at_or_above_pct": above,
            })
            result["summary"].append(
                f"At {threshold:g} g/L chloride, p25-p75 straddles the threshold over {straddles:.0f}% of comparable area; "
                f"{below:.0f}% has all three percentiles below it and {above:.0f}% all three at/above it. "
                "These are area fractions, not probabilities of intrusion."
            )
    else:
        result["summary"].append("No complete, ordered p25/p50/p75 cells are available for uncertainty comparisons.")
    return result


def summarize_salinity(model: dict, measurements: dict, distance: np.ndarray, options: dict) -> list[str]:
    paragraphs = []
    if model["status"] == "ok":
        values = np.asarray(model["p50"], dtype=float)
        valid = np.isfinite(values)
        if valid.any():
            edges = np.r_[0, (distance[:-1] + distance[1:]) / 2, distance[-1]]
            thickness = np.maximum(0, np.minimum(model["layer_top"], options["top"]) - np.maximum(model["layer_bottom"], options["bottom"]))
            weights = np.diff(edges)[:, None] * thickness[None, :]
            total = weights[valid].sum()
            fractions = [
                (label, weights[valid & mask].sum() / total * 100)
                for label, mask in [
                    ("fresh (<0.15 g/L)", values < 0.15),
                    ("brackish (0.15-1 g/L)", (values >= 0.15) & (values < 1)),
                    ("saline (>=1 g/L)", values >= 1),
                ]
            ]
            paragraphs.append(
                f"NHI p50 chloride ranges from {values[valid].min():.3g} to {values[valid].max():.3g} g/L. "
                "Of the sampled cross-sectional area with valid model data, "
                + ", ".join(f"{fraction:.0f}% is {label}" for label, fraction in fractions) + "."
            )
        else:
            paragraphs.append("No valid NHI p50 chloride cells occur in this transect/elevation window.")
    else:
        paragraphs.append("The NHI chloride distribution is unavailable; see source error.")
    if measurements["status"] == "ok":
        counts = Counter(record["typecode"] for record in measurements["records"])
        paragraphs.append(
            f"{counts.get('ANA', 0)} groundwater analysis record(s) and "
            f"{sum(count for kind, count in counts.items() if kind != 'ANA')} geophysical estimate(s) "
            "fall within the observation buffer and elevation window. These are source records, not unique wells."
        )
    else:
        paragraphs.append("Groundwater analyses/geophysical estimates are unavailable; see source error.")
    paragraphs.append(
        "Fresh/brackish/saline are chloride display classes, not drinking-water suitability or total dissolved salinity. "
        "The interpolation and historical observations do not establish current intrusion, temporal trends, "
        "a unique fresh-salt interface or density-corrected flow."
    )
    return paragraphs


def retrieve_salinity(payload: dict) -> dict:
    line, options = validate_request(payload)
    buffer = payload.get("buffer_m", 250)
    if isinstance(buffer, bool) or not isinstance(buffer, (int, float)) or not np.isfinite(buffer) or not 25 <= buffer <= 500:
        raise ValueError("Salinity observation buffer must be between 25 and 500 metres.")
    distance, xs, ys = sample_line(line)
    result = {
        "created": datetime.now(timezone.utc).isoformat(),
        "coordinates_wgs84": payload["coordinates"], "coordinates_rd": list(map(list, line.coords)),
        "length_m": line.length, "distance": distance.tolist(), "map_trace": map_trace(line),
        "crs": "EPSG:28992", "vertical_datum": "m NAP (positive upward)", "unit": "g/L",
        "buffer_m": buffer, **options,
    }
    for key, reader, args in [
        ("model", chloride_section, (xs, ys, options)),
        ("measurements", measurement_section, (line, buffer, options)),
    ]:
        try:
            result[key] = reader(*args)
        except Exception as error:
            LOGGER.exception("Salinity %s retrieval failed", key)
            result[key] = {"status": "error", "error": f"{type(error).__name__}: {error}"}
    states = [result[key]["status"] for key in ["model", "measurements"]]
    result["status"] = "ok" if all(state == "ok" for state in states) else "error" if all(state == "error" for state in states) else "partial"
    result["uncertainty"] = salinity_uncertainty(result["model"], distance, options)
    result["summary"] = summarize_salinity(result["model"], result["measurements"], distance, options)
    return result
