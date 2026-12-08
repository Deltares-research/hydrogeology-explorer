"""Local settings: where the data files are, and which data sources the explorer uses.

Settings are read from a TOML file, the first that exists of:

1. the file named by the environment variable ``HYDROGEOLOGY_EXPLORER_CONFIG``;
2. ``config.toml`` in the repository root (copy ``config.example.toml`` to start).

Without a config file the explorer still runs: GeoTOP and REGIS are then read online
(OPeNDAP) and the BRO/DINOloket sources work as usual; the local-only sources (NHI salinity,
LHM fresh-salt model) report that they are not configured.

The individual environment variables the code has always honoured (``GEOTOP_PATH``,
``REGIS_PATH``, ``LHM_ZARR_DIR``, ...) still override the file, path by path.
"""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
import tomllib

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_ENV = "HYDROGEOLOGY_EXPLORER_CONFIG"

# [paths] keys -> the environment variable that overrides each one.
PATHS = {
    "geotop": "GEOTOP_PATH",
    "geotop_tiled": "GEOTOP_TILED_PATH",
    "regis": "REGIS_PATH",
    "regis_tiled": "REGIS_TILED_PATH",
    "geotop_k_table": "GEOTOP_TNO_K_TABLE",
    "geotop_k_table_legacy": "GEOTOP_K_TABLE",
    "chloride_3d": "CHLORIDE_PATH",
    "salinity_measurements": "SALINITY_MEASUREMENTS_PATH",
    "lhm_zarr": "LHM_ZARR_DIR",
    "lhm_dir": "LHM_DIR",
    "lhm_topbot": "LHM_TOPBOT_PATH",
    "paleo_gpkg": "PALEO_GPKG_PATH",
    "paleo_dir": "PALEO_DIR",
    "cache_dir": "HYDROGEOLOGY_CACHE_DIR",
}

# [sources] switches. Disabled sources are neither requested nor shown in the page.
SOURCES = {
    "geotop": "GeoTOP voxel model (lithology, stratigraphy, Holocene cover resistance)",
    "regis": "REGIS II hydrogeological layers (transmissivity, resistance)",
    "boreholes": "BRO borehole locations and lithology logs",
    "heads": "BRO groundwater heads (2000-present)",
    "dino_heads": "DINOloket archive groundwater heads not held in BRO (2000-present, with heads)",
    "salinity": "NHI 3D chloride and salinity measurements (local files)",
    "lhm": "LHM fresh-salt model results (local zarr store)",
    "nomenclator": "DINOloket stratigraphic nomenclator (age and depositional environment)",
    "paleo": "Paleogeographic maps of the Netherlands, Vos et al. (local GeoPackage)",
    "ahn": "AHN ground-level elevation map layer (PDOK WMS)",
}


def config_file() -> Path | None:
    configured = os.environ.get(CONFIG_ENV)
    if configured:
        path = Path(configured).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"{CONFIG_ENV} points at {path}, which does not exist.")
        return path
    default = REPO_ROOT / "config.toml"
    return default if default.is_file() else None


@lru_cache(maxsize=1)
def settings() -> dict:
    path = config_file()
    if path is None:
        return {}
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    unknown_tables = set(data) - {"paths", "sources", "server", "map", "page"}
    if unknown_tables:
        raise ValueError(f"Unknown section(s) in {path}: {', '.join(sorted(unknown_tables))}. See config.example.toml.")
    unknown_paths = set(data.get("paths", {})) - set(PATHS)
    unknown_sources = set(data.get("sources", {})) - set(SOURCES)
    if unknown_paths or unknown_sources:
        raise ValueError(
            f"Unknown setting(s) in {path}: "
            + ", ".join(sorted([f"paths.{key}" for key in unknown_paths] + [f"sources.{key}" for key in unknown_sources]))
            + ". See config.example.toml for the supported keys."
        )
    return data


def path_setting(key: str) -> str:
    """The configured path for ``key`` as a string; "" when not configured.

    Relative paths in the config file are relative to that file's folder.
    """
    if key not in PATHS:
        raise KeyError(key)
    value = os.environ.get(PATHS[key])
    if value:
        return value
    value = settings().get("paths", {}).get(key, "")
    if not value:
        return ""
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        source = config_file()
        path = (source.parent if source else REPO_ROOT) / path
    return str(path)


def require(value: str | os.PathLike, key: str) -> Path:
    """``value`` as a Path, or a clear error naming the setting when it is not configured."""
    if not str(value):
        raise FileNotFoundError(
            f"No path configured for '{key}'. Set [paths] {key} in config.toml "
            f"(see config.example.toml) or the {PATHS[key]} environment variable."
        )
    return Path(value)


def enabled(source: str) -> bool:
    if source not in SOURCES:
        raise KeyError(source)
    value = settings().get("sources", {}).get(source, True)
    if not isinstance(value, bool):
        raise ValueError(f"[sources] {source} must be true or false.")
    return value


def map_start() -> tuple[list[float], int]:
    """Where the map opens: [map] center_rd = [x, y] (RD New, m) and zoom; default the Bollenstreek."""
    settings_map = settings().get("map", {})
    center = settings_map.get("center_rd", [92841, 475148])
    zoom = settings_map.get("zoom", 13)
    if (not isinstance(center, list) or len(center) != 2
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in center)):
        raise ValueError("[map] center_rd must be [x, y] in RD New metres.")
    if isinstance(zoom, bool) or not isinstance(zoom, int) or not 5 <= zoom <= 19:
        raise ValueError("[map] zoom must be a whole number from 5 to 19.")
    return [float(center[0]), float(center[1])], zoom


BASEMAPS = ("osm", "aerial", "satellite")


def map_basemaps() -> list[str]:
    """[map] basemaps: which basemaps the map offers, in order (the first is shown at start)."""
    chosen = settings().get("map", {}).get("basemaps", list(BASEMAPS))
    if (not isinstance(chosen, list) or not chosen or any(key not in BASEMAPS for key in chosen)
            or len(set(chosen)) != len(chosen)):
        raise ValueError(f"[map] basemaps must be a non-empty list from {', '.join(BASEMAPS)}, without repeats.")
    return chosen


DEFAULT_TITLE = "Hydrogeological system analysis"


def page_title() -> str:
    """The page heading: [page] title, e.g. the project or region; default a generic heading."""
    title = settings().get("page", {}).get("title", DEFAULT_TITLE)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("[page] title must be a non-empty text.")
    return title.strip()


def cache_dir() -> Path:
    return Path(path_setting("cache_dir") or REPO_ROOT / ".cache")


def summary() -> dict:
    """What the page needs to know: which sources are on, and which local files exist."""
    return {
        "config_file": str(config_file()) if config_file() else None,
        "title": page_title(),
        "sources": {name: enabled(name) for name in SOURCES},
        "source_labels": SOURCES,
        "paths": {
            key: {"path": path_setting(key) or None, "exists": bool(path_setting(key)) and Path(path_setting(key)).exists()}
            for key in PATHS if key != "cache_dir"
        },
    }
