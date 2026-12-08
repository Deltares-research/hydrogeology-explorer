# Hydrogeology explorer

Draw a line on a map of the Netherlands and see the hydrogeology along it, in one cross-section:

- **GeoTOP** lithology and stratigraphy, with the hydraulic resistance of the Holocene cover layer;
- **REGIS II** hydrogeological layers, with transmissivity and resistance;
- **BRO borehole logs** (lithology) and **groundwater heads** (median 2000-present, per screen) from BRO,
  completed with DINOloket archive series that BRO does not hold;
- **NHI groundwater salinity**: the interpolated 3D chloride (p25/p50/p75) and the measurements;
- **LHM fresh-salt model** (LHM4.1-ZZ): chloride, heads and flow lines, per model year with its sea-level rise,
  also as a movie; on the map, present-day seepage/infiltration, heads per aquifer and isohypses;
- **paleogeographic maps** of the Netherlands (Vos et al.): 13 time slices from 9000 BC to 2000 AD on
  the map, semi-transparent over the present-day map;
- **AHN ground level** (PDOK): an elevation map layer, and the ground-level line in every section;
- a geological summary of the section, with depositional age and environment from the DINOloket
  stratigraphic nomenclator.

It runs locally: a small Python server on your own machine and a page in your browser. Nothing is
uploaded; only public BRO, DINOloket and (when no local copy is configured) GeoTOP/REGIS OPeNDAP
services are queried.

## Install

1. Install [pixi](https://pixi.sh) (once): in PowerShell,
   `powershell -ExecutionPolicy ByPass -c "irm -useb https://pixi.sh/install.ps1 | iex"`.
2. Clone this repository and install the environment:

   ```powershell
   git clone <repository url> hydrogeology-explorer
   cd hydrogeology-explorer
   pixi install
   ```

## Configure

Copy `config.example.toml` to `config.toml` and adjust it. It says where your local data files are
and which data sources to use:

```toml
[paths]
geotop = 'C:\data\GeoTOP\geotop.nc'
chloride_3d = 'C:\data\NHI\3dchloride_for_crosssections.nc'
lhm_zarr = 'C:\data\LHM\lhmzz.zarr'
# ...

[sources]
salinity = true
lhm = false      # switched-off sources are not loaded and disappear from the page

[map]
center_rd = [92841, 475148]   # where the map opens (RD New)

[page]
title = "My project area"     # heading of the page
```

Every setting is optional. Without `config.toml` the explorer still works with public data only:
GeoTOP and REGIS are then read online (slower), BRO and DINOloket as usual; the local-only sources
(NHI salinity, LHM) say they are not configured. `config.toml` is personal and not committed.

| Data source | Needs | Setting |
|---|---|---|
| GeoTOP, REGIS II | nothing (online), or local NetCDF for speed | `geotop`, `regis` (+ optional `*_tiled`) |
| Holocene cover resistance | GeoTOP k-value tables (CSV) | `geotop_k_table`, `geotop_k_table_legacy` |
| BRO boreholes and heads, DINOloket archive heads | internet | - |
| NHI salinity | local NetCDF + GeoPackage | `chloride_3d`, `salinity_measurements` |
| LHM fresh-salt model | local zarr store (see below) | `lhm_zarr` (+ `lhm_topbot`) |
| DINOloket nomenclator | internet, loaded once on request | - |
| AHN ground level (map layer and section line) | internet (PDOK WMS/WCS) | - |
| Paleogeographic maps (Vos et al.) | local GeoPackage, converted once (see below) | `paleo_gpkg` (+ `paleo_dir` to convert) |

### Paleogeographic maps

The time slices come as shapefiles (`Paleo_9000BC.shp` ... `Paleo_2000AD.shp`, plus `waterlopen.shp`).
Convert them once into the tiled GeoPackage the explorer draws its map tiles from (a few minutes):

```powershell
pixi run convert-paleo      # reads [paths] paleo_dir, writes [paths] paleo_gpkg
```

## Run

Double-click `start_viewer.bat`, or:

```powershell
pixi run start
```

and open <http://127.0.0.1:8765>. Click the map to add points and double-click to finish the line;
the section loads by itself. A finished line stays until you press *Clear line*. The first requests
after a start take longer while the scientific libraries load.

Downloads and computed sections are cached on disk (`.cache/`, or `[paths] cache_dir`), so revisiting
a line is fast. Each source has a refresh button under *Manual loading and caches*.

## Optional: faster local data

- **GeoTOP/REGIS**: `pixi run retile-geology` writes re-tiled copies next to the originals (a few
  minutes, once); set `geotop_tiled`/`regis_tiled` to use them.
- **LHM**: the model output (iMOD IDF files, one per layer and year) is converted once into a zarr
  store: set `lhm_dir` to the run folder and `lhm_zarr` to the destination, then
  `pixi run convert-lhm`.

## More

- [User guide](docs/USER_GUIDE.md): everything the page shows, how each source is read and
  interpreted, and its caveats.
- Tests: `pixi run test` (Python, offline) and `pixi run test-viewer` (page).
- Code: `explorer/` - `webapp.py` (server), `geology_viewer.html` (page), one module per data source,
  `config.py` (settings).
