"""Explicit conductivity lookup and thickness-based hydraulic estimates."""

from __future__ import annotations

import os
from pathlib import Path
import re

import numpy as np
import pandas as pd

import config

# GeoTOP conductivity tables, from config.toml [paths] geotop_k_table / geotop_k_table_legacy.
TNO_TABLE = config.path_setting("geotop_k_table")
LEGACY_TABLE = config.path_setting("geotop_k_table_legacy")
# Matches TNO 2025 R10421's depth-conditional "opmerking" notes, e.g.
# "indien diepte <10m NUNIHO" or "indien diepte >10 m NIBA" (NU prefix optional in the note).
DEPTH_RULE = re.compile(r"diepte\s*([<>])\s*(\d+(?:[.,]\d+)?)\s*m\s*(?:nu)?([a-z0-9]+)", re.IGNORECASE)


def statistics(values: np.ndarray, units: str) -> dict:
    finite = values[np.isfinite(values)]
    return {
        "units": units, "count": int(finite.size),
        "median": float(np.median(finite)) if finite.size else None,
        "min": float(finite.min()) if finite.size else None,
        "max": float(finite.max()) if finite.size else None,
        "samples": [float(value) if np.isfinite(value) else None for value in values],
    }


def conductivity_factor(units: str) -> float:
    normalized = units.lower().replace(" ", "").replace("metres", "m")
    if normalized in {"m/d", "m/day", "m/dag", "m/days", "md-1", "m/dagen"}:
        return 1.0
    if normalized in {"m/s", "ms-1"}:
        return 86400.0
    raise ValueError(f"Unsupported hydraulic conductivity units: {units!r}; expected m/day or m/s.")


def layer_estimates(top: np.ndarray, bottom: np.ndarray, visible: np.ndarray,
                    lower: float, upper: float, conductivities: dict) -> dict:
    thickness = top - bottom
    clipped = np.minimum(top, upper) - np.maximum(bottom, lower)
    result = {"thickness_full_m": statistics(np.where(visible, thickness, np.nan), "m"),
              "thickness_window_m": statistics(np.where(visible, clipped, np.nan), "m"), "warnings": []}
    for variable, output, units in [("kh", "transmissivity", "m2/day"), ("kv", "resistance", "days")]:
        if variable not in conductivities:
            result["warnings"].append(f"{output} unavailable: {variable} is absent.")
            continue
        values, source_units = conductivities[variable]
        try:
            k = values * conductivity_factor(source_units)
        except ValueError as error:
            result["warnings"].append(str(error))
            continue
        valid = visible & np.isfinite(k) & (k >= 0 if variable == "kh" else k > 0)
        full = np.full(top.shape, np.nan)
        window = np.full(top.shape, np.nan)
        if variable == "kh":
            full[valid], window[valid] = k[valid] * thickness[valid], k[valid] * clipped[valid]
        else:
            full[valid], window[valid] = thickness[valid] / k[valid], clipped[valid] / k[valid]
        result[output] = {
            "formula": "kh * thickness" if variable == "kh" else "thickness / kv",
            "full_layer": statistics(full, units), "selected_window": statistics(window, units),
        }
        if np.any(visible & ~valid):
            result["warnings"].append(f"{output}: missing/invalid {variable} excluded; zero kv is not a finite resistance.")
    return result


def parse_depth_rule(note: str) -> tuple[str, float, str] | None:
    """Parse a TNO 2025 R10421 depth-conditional substitution note.

    Returns ``(operator, threshold_m, substitute_unit)`` with the substitute
    unit always ``NU``-prefixed, or ``None`` if the note does not match the
    documented pattern (left unresolved, never guessed).
    """
    match = DEPTH_RULE.search(note)
    if not match:
        return None
    operator, threshold, suffix = match.groups()
    unit = suffix.upper()
    if not unit.startswith("NU"):
        unit = "NU" + unit
    return operator, float(threshold.replace(",", ".")), unit


def cover_resistance(strat: np.ndarray, lith: np.ndarray, heights: np.ndarray,
                     holocene: set[int], unit_codes: dict[int, str],
                     z: np.ndarray, dz: float) -> dict:
    """Total vertical resistance of the Holocene cover, following TNO 2025 R10421's
    upscaled Kv table (``c = sum(voxel thickness / kv)``), including that report's
    depth-conditional peat substitution (e.g. Hollandveen/Basisveen by burial depth).

    Scope is limited to units already classified as Holocene (plus GeoTOP's
    Holocene channel generations) by the loaded GeoTOP metadata; Pleistocene-age
    units the report groups with the cover for regional mapping purposes
    (e.g. Beegden/Kreftenheye's Laag van Wijchen, Boxtel's Singraven member)
    are deliberately excluded here.
    """
    primary = config.require(os.environ.get("GEOTOP_TNO_K_TABLE", TNO_TABLE), "geotop_k_table")
    legacy = config.require(os.environ.get("GEOTOP_K_TABLE", LEGACY_TABLE), "geotop_k_table_legacy")
    tno = pd.read_csv(primary, sep=";", encoding="utf-8-sig")
    old = pd.read_csv(legacy, sep=";", usecols=range(6))
    required = {"eenheid", "lithoklasse", "kh_m_per_d", "kv_m_per_d", "opmerking"}
    if not required.issubset(tno.columns) or not {"unit_nl", "lithoclass", "k_vertical"}.issubset(old.columns):
        raise ValueError("Unrecognised GeoTOP conductivity table columns.")
    if tno.duplicated(["eenheid", "lithoklasse"]).any() or old.duplicated(["unit_nl", "lithoclass"]).any():
        raise ValueError("Duplicate GeoTOP conductivity lookup keys.")
    primary_lookup = {(str(row.eenheid).strip(), str(row.lithoklasse).strip()): row for row in tno.itertuples()}
    old_lookup = {(int(row.unit_nl), int(row.lithoclass)): row for row in old.itertuples()}
    classes = {1: "veen", 2: "klei", 3: "kleiig zand"}
    mask = np.isin(strat, list(holocene))
    kv = np.full(strat.shape, np.nan)
    # Depth below an approximate ground surface (m -mv), proxied as the top of
    # the shallowest classified GeoTOP voxel at that position; no separate
    # maaiveld/AHN dataset is read. Used only for the report's depth-conditional rows.
    finite_strat = np.isfinite(strat)
    z_grid = np.broadcast_to(z[None, :], strat.shape)
    surface = np.where(
        finite_strat.any(axis=1), np.nanmax(np.where(finite_strat, z_grid, -np.inf), axis=1) + dz / 2, np.nan,
    )
    depth_below_surface = surface[:, None] - z_grid

    def record(code, unit, soil, value, source, warning, voxels, condition=None):
        combinations.append({
            "strat_code": code, "unit": unit, "lithology_code": soil,
            "kv_m_per_day": value, "source": source, "warning": warning,
            "voxel_count": int(voxels.sum()), "depth_condition": condition,
        })

    combinations = []
    for code in sorted(holocene):
        for lithology in np.unique(lith[(strat == code) & np.isfinite(lith)]):
            soil = int(lithology)
            unit = unit_codes.get(code, "")
            lith_name = classes.get(soil, "")
            matching = (strat == code) & (lith == soil)
            row = primary_lookup.get(("NU" + unit, lith_name))
            if row is None:
                if (code, soil) in old_lookup:
                    value, source, reason = float(old_lookup[(code, soil)].k_vertical), str(legacy), None
                    if not np.isfinite(value) or value <= 0:
                        value, source, reason = None, None, "Invalid/nonpositive vertical conductivity."
                else:
                    value, source, reason = None, None, "No exact unit/lithology lookup; no generic substitution."
                if value is not None:
                    kv[matching] = value
                record(code, unit, soil, value, source, reason, matching)
                continue
            note = "" if pd.isna(row.opmerking) else str(row.opmerking).strip()
            rule = parse_depth_rule(note) if note else None
            if note and rule is None:
                record(code, unit, soil, None, None, f"Unparsed conditional TNO note: {note}", matching)
                continue
            if rule is None:
                value = float(row.kv_m_per_d)
                if not np.isfinite(value) or value <= 0:
                    record(code, unit, soil, None, None, "Invalid/nonpositive vertical conductivity.", matching)
                    continue
                kv[matching] = value
                record(code, unit, soil, value, str(primary), None, matching)
                continue
            operator, threshold, substitute_unit = rule
            substitute_row = primary_lookup.get((substitute_unit, lith_name))
            own_value = float(row.kv_m_per_d)
            own_valid = np.isfinite(own_value) and own_value > 0
            substituted_mask = matching & (depth_below_surface < threshold if operator == "<" else depth_below_surface > threshold)
            own_mask = matching & ~substituted_mask
            if own_valid:
                kv[own_mask] = own_value
            record(code, unit, soil, own_value if own_valid else None,
                   str(primary) if own_valid else None,
                   None if own_valid else "Invalid/nonpositive vertical conductivity.",
                   own_mask, f"depth {'>=' if operator == '<' else '<='} {threshold:g} m -mv (own value)")
            if substitute_row is None:
                record(code, substitute_unit, soil, None, None,
                       f"Substitute unit {substitute_unit} not found in the TNO table.",
                       substituted_mask, f"depth {operator} {threshold:g} m -mv (substituted from {unit})")
                continue
            sub_value = float(substitute_row.kv_m_per_d)
            sub_valid = np.isfinite(sub_value) and sub_value > 0
            if sub_valid:
                kv[substituted_mask] = sub_value
            record(code, substitute_unit, soil, sub_value if sub_valid else None,
                   str(primary) if sub_valid else None,
                   None if sub_valid else "Invalid/nonpositive vertical conductivity.",
                   substituted_mask, f"depth {operator} {threshold:g} m -mv (substituted from {unit})")
    thickness = (mask * heights).sum(axis=1)
    matched = mask & np.isfinite(kv)
    matched_thickness = (matched * heights).sum(axis=1)
    contributions = np.zeros_like(kv)
    np.divide(np.broadcast_to(heights, kv.shape), kv, out=contributions, where=matched)
    partial = contributions.sum(axis=1)
    complete = (thickness > 0) & np.isclose(thickness, matched_thickness)
    totals = np.where(complete, partial, np.nan)
    return {
        "status": "ok" if complete.any() else "unavailable",
        "definition": "Holocene classified voxels within the selected elevation window",
        "formula": "c = sum(voxel thickness / kv)", "units": "days",
        "resistance": statistics(totals, "days"),
        "matched_contribution": statistics(np.where(matched_thickness > 0, partial, np.nan), "days"),
        "thickness_m": thickness.tolist(), "matched_thickness_m": matched_thickness.tolist(),
        "complete_k_coverage": complete.tolist(), "lookup": combinations,
        "sources": [str(primary), str(legacy)],
        "warnings": [
            "Depth-conditional TNO rows (e.g. peat Kv depending on burial depth) are applied using "
            "each voxel's depth below an approximate ground surface, the top of the shallowest "
            "classified GeoTOP voxel at that position, not a separate maaiveld/AHN dataset.",
            "Scope follows TNO 2025 R10421's unit list restricted to GeoTOP's own Holocene "
            "classification (plus Holocene channel generations); the report's additional "
            "Pleistocene-age units grouped with the cover for regional mapping (e.g. Beegden/"
            "Kreftenheye's Laag van Wijchen, Boxtel's Singraven member) are excluded here.",
            "Missing TNO combinations use the older GeoTOP table in m/day, as confirmed by the user.",
            "Total resistance is reported only when all classified Holocene voxels have valid kv. "
            "Matched contributions alone are partial, not a total resistance.",
            "The selected elevation window may truncate the cover; nodata and unclassified deposits "
            "are not interpreted as absent or impermeable. This is not a calibrated leakage estimate.",
        ],
    }
