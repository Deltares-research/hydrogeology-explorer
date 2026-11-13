# Subsurface Geological Analysis: Coordinates 92841, 475148

## Overview

This analysis describes the geology and lithology in the area around **RD 92841, 475148** (Dutch national coordinates EPSG:28992) using publicly available borehole data from the Dutch Basisregistratie Ondergrond (BRO) and the regional GeoTOP 3D geological model.

**Search Area**: 2 km radius = approximately 12.6 km²

---

## Data Sources & Methods

### 1. BRO Borehole Observations

The **Basisregistratie Ondergrond (BRO)** is the official Dutch subsurface registry. Three observation types are queried:

| Type | Code | Purpose | Data Content |
|------|------|---------|--------------|
| Geological Borehole | BHR-G | Scientific geological study | Detailed lithological descriptions, layer boundaries, rock types |
| Geotechnical Borehole | BHR-GT | Engineering/foundation studies | Soil properties, strength, compressibility, permeability |
| Cone Penetration Test | CPT | In-situ testing | Continuous soil resistance profile, lithological classification |

**Key properties**:
- ✓ Coordinates: RD (EPSG:28992)
- ✓ Depths: Measured from surface (positive downward)
- ✓ Lithology: Dutch standard classification codes
- ✓ Precision: Point locations ±1-10 meters

### 2. GeoTOP 3D Voxel Model

**GeoTOP** is a detailed 3D geological model of the Netherlands Quaternary and upper Tertiary strata, maintained by TNO.

- **Horizontal resolution**: 100 m × 100 m grid cells
- **Vertical discretization**: Variable (finer near surface)
- **Depth coverage**: Surface to ~130 m below surface (Tertiary)
- **Variables**: Lithological class, stratigraphic unit, probability/confidence

**Use case**: Provides regional stratigraphic context when local borehole coverage is sparse.

---

## Running the Analysis

### Quick Start

```bash
# Option 1: Direct pixi command
pixi run python analyze_geology.py

# Option 2: Batch file (Windows)
run_geology_analysis.bat
```

### Output Files Generated

- **Console output**: Detailed borehole records, lithological intervals, GeoTOP summary
- **Interpretation**: Geological synthesis with data type breakdown

---

## Expected Geological Results

The output will describe:

### From Boreholes (if available)
- Borehole locations (x, y coordinates)
- Registered depths and drilling dates
- Lithological intervals with:
  - Top and bottom depth
  - Rock type (sand, clay, peat, etc.)
  - Grain size (if measured)
  - Color, structure, other features

### From GeoTOP (always available)
- Dominant lithological classes in the voxel model
- Stratigraphic unit assignments (e.g., Holocene, Pleistocene)
- Spatial distribution of lithology classes

### Synthesis
- Stratigraphic framework (age and formation names)
- Depositional environment interpretation
- Lateral lithological variation patterns
- Key geological boundaries and transitions

---

## Scientific Data Contracts

All data manipulation follows these principles:

| Aspect | Preserved |
|--------|-----------|
| Coordinate system | RD (EPSG:28992) - no reprojection without documentation |
| Depth convention | Positive downward from surface datum |
| Lithological classification | Original Dutch BRO codes and names |
| Dimensional structure | No silent interpolation, transpose, or squeeze operations |
| Nodata handling | Explicit NaN/nodata flags preserved |
| Units | Original units retained (meters, depth ranges) |
| BRO IDs | Full registration object IDs for traceability |

---

## Interpreting Results

### Reading Borehole Lithology

```
Example borehole interval:
ID: BHR0000000001
Top: 0.5 m
Bottom: 3.2 m
Lithology: Zand (sand) - fijn tot matig grof (fine to medium coarse)
Color: lichtbruin (light brown)
```

### Lithological Code Reference (Common)

| Code | Dutch | English | Typical Grain Size |
|------|-------|---------|-------------------|
| 1 | Klei | Clay | <0.002 mm |
| 2 | Leem | Silt/Loam | 0.002-0.05 mm |
| 3 | Zand | Sand | 0.05-2 mm |
| 4 | Grind | Gravel | >2 mm |
| 5 | Veen | Peat | Organic |

### Stratigraphic Unit Codes (GeoTOP)

Common units in the Netherlands:
- **Holocene** (0-11,700 years): Recent deposits
- **Pleistocene** (11,700-2.6 million years): Glacial/interglacial sediments
- **Pliocene/Miocene**: Tertiary marine clays

---

## Limitations & Caveats

⚠ **Data Limitations**:
- BRO coverage is uneven (denser in urban/developed areas)
- GeoTOP is probabilistic; single lithology class may have low confidence
- Depths are approximate (±0.1-1.0 m uncertainty)
- Age dating is sparse; most lithology is classified by sediment properties

⚠ **Model Limitations**:
- GeoTOP resolution is 100 m horizontal (not suitable for site-scale decisions)
- Borehole sample spacing may bias local interpretations
- Vertical exaggeration common in cross-sections

✓ **Best Practices**:
1. Use borehole data for precise local information
2. Use GeoTOP for regional geological context
3. Compare multiple sources where available
4. Check original BRO data quality metadata
5. Consider local hydrogeology and geomorphology

---

## Next Steps

### For Detailed Analysis
1. Query GeoTOP at higher resolution if needed
2. Retrieve REGIS II layer model for regional hydraulic architecture
3. Analyze stratigraphic framework with age constraints
4. Generate 3D cross-sections through borehole network

### For Specific Applications
- **Hydrogeology**: Compare with groundwater tables, aquifer classification
- **Contamination**: Map aquitards for plume containment
- **Foundation design**: Check layer thickness, bearing capacity (from BHR-GT)
- **Drilling/mining**: Identify stable formations, fluid production zones

### Data Export
Results can be exported as:
- CSV tables (borehole intervals)
- GeoJSON (point locations with properties)
- NetCDF (GeoTOP 3D grid)
- Cross-section data (for visualization)

---

## References & Resources

| Resource | Link/Source |
|----------|-------------|
| **BRO Explorer** | https://www.bro-loket.nl/ |
| **GeoTOP Model** | https://www.tno.nl/en/subsurface/geotop/ |
| **DINOloket** | https://www.dinoloket.nl/ (legacy data) |
| **REGIS II** | https://www.tno.nl/en/subsurface/regis/ |
| **GeoST Python** | https://github.com/deltares/geost |

---

**Generated by**: GeoST-BRO skill for Copilot in VS Code  
**Data source**: TNO/PDOK - Basisregistratie Ondergrond  
**Coordinate system**: RD (EPSG:28992)  
**Analysis date**: 2026-11-10
