"""Convert the LHM4.1-ZZ V35kpslr transient-run IDF/NetCDF rasters into one spatially- and
time-chunked zarr store, for much faster cross-section line sampling.

Why this helps: every source IDF file covers the *entire* Netherlands at 250 m resolution for
one timestep (head_zh/conc_zh/bdgfrf_zh/bdgfff_zh/bdgflf_zh/bdgdrn_zh/saltload_zh are each
39-layer-per-timestep files, ~5.6 MB each; the layer-geometry NetCDF is ~930 MB).
``imod.idf.open`` treats each file as a single, whole-grid chunk, so even sampling a few points
along a short local transect for one year currently forces the *entire* national grid for every
layer of every needed variable to be read - and since only final results are cached by exact
line/year (not the raw grids), this repeats on every newly drawn line or year change. Re-chunking
into small spatial tiles (``--chunk-cells``, default ~25 km per side) and one chunk per timestep
means a local transect for one year only touches the handful of chunks near it, not the whole
country or every other year.

``lhm_model.py`` prefers this converted store automatically once it exists at
``LHM_ZARR_DIR`` (default ``C:\\data\\NHIzoetzout\\LHMzz_zarr``), falling back to the
original IDFs/NetCDF if it is missing - this script is optional and can be re-run at any time
without changing application behaviour beyond speed.

Converts the 5 variables ``lhm_model.py`` actually uses (head_zh, head_fresh_zh, conc_zh,
bdgfrf_zh, bdgfff_zh) plus every other simple-naming LHM variable folder found under LHM_DIR
(bdgflf_zh, bdgdrn_zh, saltload_zh), even though only the first 5 are currently read by the
app. Layer geometry (top/bottom per cell) is read from its own separate, time/scenario-
independent location (lhm_model.topbot_path()), not from LHM_DIR. Each variable is independent:
one that fails to read (e.g. an unexpected file layout) is reported and skipped rather than
aborting the whole conversion.

Run manually, typically once (then again only if the source files change or you want a
different chunk size):

    pixi run python convert_lhm_to_zarr.py

Override source/destination with ``--lhm-dir``/``--zarr-dir``, or the same ``LHM_DIR``/
``LHM_ZARR_DIR`` environment variables ``lhm_model.py`` itself reads.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import time

import numpy as np
import xarray as xr

import lhm_model

LOGGER = logging.getLogger(__name__)

# ~25 km per spatial chunk (100 cells at the grid's 250 m resolution): small enough that a
# local transect only touches a handful of chunks, large enough to avoid excessive zarr
# chunk-metadata overhead (one chunk file per variable/timestep/layer/chunk).
DEFAULT_CHUNK_CELLS = 100
# Variables following the simple "<name>_<time>_l<layer>.idf" naming, parsed by one
# imod.idf.open glob covering every timestep and layer at once. head_fresh_zh is a known
# exception (see lhm_model._open_head_fresh_idf) and is handled separately below.
SIMPLE_VARIABLES = [
    lhm_model.HEAD_VAR, lhm_model.CONC_VAR, lhm_model.BDGFRF_VAR, lhm_model.BDGFFF_VAR,
    "bdgflf_zh", "bdgdrn_zh", "saltload_zh",
]


def gather_variables(lhm_dir: Path, only: set[str] | None = None) -> dict[str, xr.DataArray]:
    """Read every known LHM variable from its source IDFs, across every available timestep.

    Each variable is attempted independently and reported by name; one failing/unexpectedly
    laid-out variable is skipped (with its error printed) rather than aborting the whole run.
    ``only``, if given, restricts conversion to that subset of variable names (for faster
    iteration while checking a chunk-size choice, for example).
    """
    variables: dict[str, xr.DataArray] = {}
    errors: dict[str, str] = {}

    def add(name, builder):
        if only is not None and name not in only:
            return
        try:
            variables[name] = builder()
            LOGGER.info("Read %s: dims=%s shape=%s", name, variables[name].dims, variables[name].shape)
        except Exception as error:
            errors[name] = f"{type(error).__name__}: {error}"
            LOGGER.exception("Could not read %s", name)

    for name in SIMPLE_VARIABLES:
        add(name, lambda name=name: lhm_model._open_layers_idf(name, name))

    def head_fresh():
        # head_fresh_zh's per-file reader (_open_head_fresh_idf) only knows how to read one
        # year at a time (see its docstring), so every year available in head_zh is read
        # separately here and concatenated into the same (time, layer, y, x) shape as the
        # other variables, instead of relying on one imod.idf.open glob across all years.
        head = variables.get(lhm_model.HEAD_VAR)
        if head is None:
            raise ValueError(f"{lhm_model.HEAD_FRESH_FOLDER} needs head_zh's years, but head_zh failed to read above.")
        times = np.asarray(head["time"].values)
        layers = np.asarray(head["layer"].values)
        years = sorted({lhm_model._year_of(t) for t in times})
        per_year = [
            lhm_model._open_head_fresh_idf(year, layers).expand_dims(
                time=[lhm_model._nearest_time_target(times.ravel()[0], year)],
            )
            for year in years
        ]
        return xr.concat(per_year, dim="time")
    add(lhm_model.HEAD_FRESH_FOLDER, head_fresh)

    if errors:
        print(f"{len(errors)} variable(s) could not be read and are NOT in the zarr store:")
        for name, message in errors.items():
            print(f"  {name}: {message}")
    return variables


def convert(lhm_dir: Path, zarr_path: Path, chunk_cells: int, only: set[str] | None = None) -> None:
    started = time.monotonic()
    variables = gather_variables(lhm_dir, only=only)
    if not variables:
        raise SystemExit("No LHM variables could be read; nothing to convert.")

    include_geometry = only is None or {"top", "bot"} & only
    data_vars = dict(variables)
    if include_geometry:
        topbot = xr.open_dataset(lhm_model.topbot_path(), chunks={})
        data_vars["top"], data_vars["bot"] = topbot["top"], topbot["bot"]

    dataset = xr.Dataset(data_vars)
    for name in dataset.data_vars:
        dataset[name].encoding = {}
    chunks = tile_chunks(dataset, chunk_cells)
    dataset = dataset.chunk(chunks)

    print(f"Writing {len(dataset.data_vars)} variable(s) to {zarr_path} (chunks: {chunks}) ...")
    zarr_path.parent.mkdir(parents=True, exist_ok=True)
    dataset.to_zarr(zarr_path, mode="w", consolidated=True)
    print(f"Done in {time.monotonic() - started:.1f} s. lhm_model.py will prefer this store automatically.")


def tile_chunks(dataset: xr.Dataset, chunk_cells: int) -> dict[str, int]:
    """One chunk per timestep holding *all* layers of a spatial tile.

    A cross-section always needs every layer at the sampled cells, so keeping the layer axis
    whole means a local line touches only a few chunk files per variable/year instead of one per
    layer (and never the whole-country grid).
    """
    chunks = {"time": 1, **{dim: chunk_cells for dim in ("y", "x") if dim in dataset.dims}}
    if "layer" in dataset.dims:
        chunks["layer"] = dataset.sizes["layer"]
    return chunks


def rechunk(source: Path, destination: Path, chunk_cells: int) -> None:
    """Re-tile an existing zarr store without re-reading the source IDFs.

    Data-variable encodings carried over from the source store (its "chunks"/"preferred_chunks")
    are dropped first; otherwise to_zarr silently re-uses the source's whole-grid chunks.
    """
    started = time.monotonic()
    if destination.resolve() == source.resolve():
        raise SystemExit("Destination must differ from the source store.")
    dataset = xr.open_zarr(source, consolidated=True)
    for name in dataset.data_vars:
        dataset[name].encoding = {}
    chunks = tile_chunks(dataset, chunk_cells)
    dataset = dataset.chunk({dim: size for dim, size in chunks.items() if dim in dataset.dims})
    print(f"Re-tiling {source} -> {destination} (chunks: {chunks}) ...")
    dataset.to_zarr(destination, mode="w", consolidated=True)
    print(f"Done in {time.monotonic() - started:.1f} s. Point LHM_ZARR_DIR at {destination}.")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--lhm-dir", default=None,
        help="Source IDF directory (the transient run); defaults to lhm_model.lhm_dir().",
    )
    parser.add_argument("--zarr-dir", default=str(lhm_model.zarr_dir() or ""),
                        help="Destination zarr store path (default: [paths] lhm_zarr in config.toml).")
    parser.add_argument(
        "--chunk-cells", type=int, default=DEFAULT_CHUNK_CELLS,
        help=f"Spatial chunk size in grid cells per side, at the source's 250 m resolution "
             f"(default {DEFAULT_CHUNK_CELLS} = ~{DEFAULT_CHUNK_CELLS * 250 / 1000:.0f} km).",
    )
    parser.add_argument(
        "--only", nargs="+", default=None,
        help="Convert only these variable names (for quickly checking a chunk-size choice); "
             "default converts every known variable.",
    )
    parser.add_argument(
        "--rechunk-from", default=None,
        help="Re-tile this existing zarr store into --zarr-dir instead of reading the source IDFs.",
    )
    args = parser.parse_args()
    if not args.zarr_dir:
        parser.error("No destination: pass --zarr-dir or set [paths] lhm_zarr in config.toml.")
    if args.rechunk_from:
        rechunk(Path(args.rechunk_from), Path(args.zarr_dir), args.chunk_cells)
        return
    convert(
        Path(args.lhm_dir) if args.lhm_dir else lhm_model.lhm_dir(), Path(args.zarr_dir), args.chunk_cells,
        only=set(args.only) if args.only else None,
    )


if __name__ == "__main__":
    main()
