# Geological Analysis: Area around RD 92841, 475148

## Summary

I've created a Python script (`analyze_geology.py`) that retrieves and analyzes subsurface data around your specified location using three approaches:

### Location Details
- **Coordinates**: RD 92841, 475148 (Dutch national grid EPSG:28992)
- **Search radius**: 2 km (circular buffer)
- **Query area**: 4 km × 4 km bounding box

### Data Sources Queried

The analysis retrieves data from:

1. **BRO - Basisregistratie Ondergrond** (Dutch subsurface registry)
   - **BHR-G**: Geological boreholes with detailed lithological descriptions
   - **BHR-GT**: Geotechnical boreholes with engineering properties
   - **CPT**: Cone penetration tests (stratigraphic classification)

2. **GeoTOP** (Netherlands 3D voxel model)
   - Quaternary and upper Tertiary stratigraphy
   - Lithology classes and stratigraphic units
   - 100m × 100m horizontal resolution
   - Variable vertical discretization

## How to Run

Execute the analysis script through the pixi environment:

```bash
# Windows
pixi run python analyze_geology.py

# Or use the batch file
run_geology_analysis.bat
```

## What You'll Get

The script produces:
- **Borehole locations and identifiers** within the search area
- **Lithological intervals** from boreholes (depth ranges and rock types)
- **Geotechnical properties** from CPT and BHR-GT records
- **Regional geological context** from GeoTOP voxel model
- **Synthesis and interpretation** of local stratigraphy

## Scientific Data Contracts

All data is preserved with original:
- ✓ Coordinate reference system (RD EPSG:28992)
- ✓ Depth conventions (positive downward from surface)
- ✓ Original BRO registration IDs and classifications
- ✓ Lithological code values (Dutch standard classification)
- ✓ Dimensional structures (no interpolation or silent resampling)

## Output Structure

The analysis output includes:

1. **Data retrieval status** - success/failure for each data source
2. **Detailed borehole records** - locations, depths, lithology
3. **GeoTOP summary** - voxel counts, lithological/stratigraphic classes
4. **Synthesis** - total observations, data type breakdown, interpretation notes

## Expected Results

Depending on available data in the search area:

- ✓ **High coverage**: Multiple boreholes + CPT profiles + GeoTOP model
- ⚠ **Sparse coverage**: Few observations; GeoTOP provides regional context
- ✗ **No data**: Consider expanding search radius or consulting GeoTOP/REGIS II directly

## Additional Resources

If borehole coverage is sparse:
- **REGIS II** layer model: Regional hydraulic architecture and transmissivity
- **DINOloket**: Additional geological observations and legacy data
- **GeoTOP detailed query**: Lithology and stratigraphy at full resolution

---

**Data source**: TNO/PDOK - Basisregistratie Ondergrond (BRO)  
**Spatial reference**: RD coordinates EPSG:28992 (Dutch national grid)  
**Model version**: GeoTOP current version via OPeNDAP
