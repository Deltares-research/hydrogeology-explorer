"""Write spatially tiled copies of the national REGIS and GeoTOP NetCDF files.

Why this helps: the original files are chunked for map-style access - REGIS in full-width row
strips (1 layer x 23 rows x 2800 columns), GeoTOP in full-height column slices (1 x-column x
837 rows x all z). A cross-section needs *all* layers/depths at ~100 scattered points, so every
sample decompresses whole strips; for an 8.5 km line REGIS took ~6 s. The tiled copies store
each 50 x 50 cell (5 km) tile with every layer/depth in one chunk, so a section only touches the
handful of tiles along the line.

Only the variables the viewer reads are copied (REGIS top/bottom/kh/kv/kD/c, GeoTOP
lithok/strat). Coordinates and attributes are kept, so geology_section.py reads the copies
exactly like the originals; it prefers a tiled copy when present and when it covers the request,
otherwise falls back to the original file, then to public OPeNDAP. The originals are untouched.

Run once (again only if the source files change):

    pixi run python retile_geology_netcdf.py            # both
    pixi run python retile_geology_netcdf.py regis      # one
"""

from __future__ import annotations

import argparse
from pathlib import Path
import time

import xarray as xr

import geology_section

TILE_CELLS = 50
# model -> (variables copied, dimension to stream along: the one the source is chunked thinly in)
MODELS = {
    "regis": (["top", "bottom", "bot", "kh", "kv", "kD", "c", "crs"], "y"),
    "geotop": (["lithok", "strat"], "x"),
}


def retile(source: Path, destination: Path, variables: list[str], band_dim: str, tile: int = TILE_CELLS) -> None:
    """Copy ``variables`` (those present) from ``source`` into ``destination`` with chunks of
    ``tile`` cells along x and y and the full extent of every other dimension.

    Streams in bands of ``tile`` cells along ``band_dim`` (aligned with the output chunks, so
    every write fills complete chunks) to keep memory bounded.
    """
    if destination.resolve() == source.resolve():
        raise SystemExit("Destination must differ from the source file.")
    started = time.monotonic()
    with xr.open_dataset(source, decode_times=False, decode_timedelta=False) as ds:
        present = [name for name in variables if name in ds.data_vars]
        subset = ds[present]
        encoding = {}
        for name in present:
            variable = subset[name]
            # Carried-over encodings (source chunk sizes etc.) must not leak into the copy.
            kept = {key: variable.encoding[key] for key in ("_FillValue", "dtype", "scale_factor", "add_offset")
                    if key in variable.encoding}
            variable.encoding = {}
            if variable.ndim == 0:
                encoding[name] = kept
                continue
            chunks = tuple(min(tile, variable.sizes[dim]) if dim in ("x", "y") else variable.sizes[dim]
                           for dim in variable.dims)
            encoding[name] = {**kept, "zlib": True, "complevel": 4, "shuffle": True, "chunksizes": chunks}
        for name in subset.coords:
            subset[name].encoding = {}
        subset = subset.chunk({band_dim: tile})
        print(f"Tiling {source} -> {destination}: {present}, {tile}x{tile} cells, streaming along {band_dim} ...",
              flush=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_suffix(".partial.nc")
        subset.to_netcdf(partial, encoding=encoding)
    partial.replace(destination)
    print(f"Done in {time.monotonic() - started:.0f} s.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("models", nargs="*", choices=sorted(MODELS), default=sorted(MODELS))
    parser.add_argument("--tile-cells", type=int, default=TILE_CELLS)
    args = parser.parse_args()
    for model in args.models:
        source, destination = geology_section.model_paths(model)
        if not str(geology_section.config.path_setting(model)):
            parser.error(f"No local {model} file: set [paths] {model} in config.toml.")
        if not str(geology_section.config.path_setting(f"{model}_tiled")):
            # Default destination: next to the original, as <name>_tiled.nc.
            destination = source.with_name(f"{source.stem}_tiled.nc")
            print(f"Writing {destination}; set [paths] {model}_tiled to this path to use it.", flush=True)
        variables, band_dim = MODELS[model]
        retile(source, destination, variables, band_dim, args.tile_cells)


if __name__ == "__main__":
    main()
