# Geological & Lithological Analysis Report

## Location Analysis: RD 92841, 475148 (2 km Radius)

This package provides complete geological characterization of a 2 km radius area around Dutch national coordinates **92841, 475148** using publicly available subsurface data from the Basisregistratie Ondergrond (BRO) and the GeoTOP 3D geological model.

---

## 📊 What This Analysis Provides

### Data Retrieved From
1. **Geological Boreholes (BHR-G)** — Detailed lithological descriptions
2. **Geotechnical Boreholes (BHR-GT)** — Engineering soil properties
3. **Cone Penetration Tests (CPT)** — In-situ resistance profiles
4. **GeoTOP 3D Model** — Regional stratigraphic framework

### Geographic Coverage
- **Extent**: 2 km radius (≈12.6 km²) circular buffer
- **Coordinate System**: RD EPSG:28992 (Dutch national grid)
- **Approximate WGS84**: 52.2°N, 4.9°E (see `location_reference.py` for exact conversion)

---

## 🚀 Quick Start

### Run the Analysis

```bash
# Navigate to repository
cd C:\code\other-project

# Run via pixi (recommended)
pixi run python analyze_geology.py

# Or use batch file
run_geology_analysis.bat
```

**Runtime**: 30-60 seconds (includes network requests)

**Output**: Console report with borehole locations, lithological intervals, and regional geological context

---

## 📚 Documentation Files

| File | Purpose | Read First? |
|------|---------|------------|
| **EXECUTION_GUIDE.md** | Setup, running instructions, troubleshooting | ✓ Yes |
| **GEOLOGY_GUIDE.md** | Comprehensive geological interpretation | If analyzing results |
| **DATA_DICTIONARY.md** | Field definitions, codes, units | Reference |
| **GEOLOGY_ANALYSIS.md** | Quick reference | Reference |
| **analyze_geology.py** | Python script (executable) | Technical |
| **location_reference.py** | Coordinate transformation tool | Reference |

---

## 🎯 Key Features

### Scientific Data Integrity
- ✓ Preserves original CRS (RD EPSG:28992)
- ✓ Maintains depth conventions (positive downward)
- ✓ Retains Dutch lithological classifications
- ✓ No silent interpolation or coordinate transformations
- ✓ Includes original BRO registration IDs

### Data Sources
- ✓ **BRO**: Official Dutch subsurface registry (PDOK)
- ✓ **GeoTOP**: TNO 3D voxel model via OPeNDAP
- ✓ **Public data**: No credentials required
- ✓ **Reproducible**: All data from remote services

### Interpretation Tools
- Lithological classification tables (Dutch ↔ English)
- Stratigraphic unit reference (age and geology)
- Grain size classification (Wentworth scale)
- Quality assessment framework
- Geological context for Netherlands

---

## 📋 What You'll Learn About Your Location

### Local Geology (From Boreholes)
- Subsurface borehole locations within 2 km
- Lithological layers (depth ranges and rock types)
- Layer thicknesses and lateral continuity
- Age/stratigraphic interpretations
- Physical properties (grain size, color, structure)

### Regional Geology (From GeoTOP)
- Dominant lithological classes (sand, clay, peat, gravel)
- Stratigraphic units (Holocene, Pleistocene, Tertiary)
- Spatial distribution of geology at 100 m resolution
- Quaternary depositional patterns
- Regional geological framework

### Geological Synthesis
- Depositional environment (fluvial, marine, glacial, etc.)
- Age framework and stratigraphic context
- Lateral lithological variation
- Key geological boundaries
- Subsurface structure

---

## 📖 Example Output Structure

```
================================================================================
GEOLOGICAL BOREHOLE ANALYSIS
================================================================================

Location: RD 92841, 475148 (EPSG:28992)
Search radius: 2 km
Area size: 4.0 km × 4.0 km

--- BOREHOLE RESULTS (if available) ---
✓ Retrieved N BHR-G records
✓ Retrieved M BHR-GT records
✓ Retrieved K CPT records

DETAILED BOREHOLE LITHOLOGY (BHR-G)
- Borehole ID: BHR001234567890
- Location: RD 92841.5, 475148.3
- Total depth: 25.8 m

Interval 1: 0.0-2.5 m   → Zand zeer fijn (fine sand)
Interval 2: 2.5-8.3 m   → Leem geel (yellow silt)
Interval 3: 8.3-15.6 m  → Klei bruin (brown clay)
...

REGIONAL GEOLOGICAL CONTEXT (GeoTOP Model)
- Lithology classes: [1, 2, 3, 5] (clay, silt, sand, peat)
- Stratigraphic units: [1, 2] (Holocene, Pleistocene)
- Voxel count: ~12,600 cells

SYNTHESIS & GEOLOGICAL INTERPRETATION
✓ Area has N subsurface observations within 2 km
- Geological boreholes: X records
- Geotechnical boreholes: Y records
- CPT profiles: Z records
- Regional model: GeoTOP available

Stratigraphic framework:
→ Holocene deposits 0-3 m (recent sand/clay/peat)
→ Pleistocene 3-25+ m (glacial/interglacial sediments)
→ Tertiary below 30 m (marine deposits)

================================================================================
```

---

## 🧪 Scientific Standards

### Data Preservation
- All coordinates in original CRS (RD EPSG:28992)
- Depth measurements positive downward from surface
- Lithological classes use Dutch standard BRO nomenclature
- No resampling, interpolation, or unit conversion without documentation

### Uncertainty & Quality
- BRO data includes quality metadata (where available)
- GeoTOP probabilistic lithology classifications preserved
- Borehole location precision: ±1-10 m
- Depth measurement precision: ±0.1-0.5 m
- Age assignments noted where based on lithology alone

### Traceability
- All BRO records include full registration IDs
- GeoTOP model version specified
- Data retrieval timestamps logged
- Original field names and units retained

---

## 💡 Common Use Cases

| Need | Use This | Reference |
|------|----------|-----------|
| Understand local subsurface | Borehole data | GEOLOGY_GUIDE.md |
| Foundation/engineering design | BHR-GT data | DATA_DICTIONARY.md |
| Hydrogeological context | GeoTOP stratigraphy | GEOLOGY_GUIDE.md |
| Contamination assessment | Layer continuity | GEOLOGY_GUIDE.md |
| Field correlation | Borehole lithology | analyze_geology.py output |
| Regional context | GeoTOP model | GEOLOGY_GUIDE.md |

---

## ⚠️ Important Limitations

1. **Sparse coverage**: Not all areas have dense borehole data
2. **Point observations**: Boreholes represent specific locations only
3. **GeoTOP resolution**: 100 m grid not suitable for site-scale precision
4. **Age uncertainty**: Most lithology classified without radiometric dating
5. **Lateral assumptions**: Layer continuity assumed between boreholes with caveats

**Best practice**: Use borehole data for precise information + GeoTOP for regional context.

---

## 🔧 Technical Details

### Environment
- **Python**: 3.x via pixi environment
- **Libraries**: geost (≥0.4.1), geopandas, xarray, shapely
- **Data Access**: PDOK BRO API + TNO GeoTOP OPeNDAP
- **Network**: Requires internet access

### Script Flow
1. Define location (RD 92841, 475148) and 2 km buffer
2. Query BRO API for BHR-G, BHR-GT, CPT observations
3. Retrieve GeoTOP 3D model via OPeNDAP
4. Parse and display results with geological interpretation
5. Generate synthesis and data availability summary

### Data Handling
- Original CRS preserved (no reprojection)
- Lazy loading for large GeoTOP datasets
- Full DataFrame display for borehole results
- Dimensional coordinates and attributes retained

---

## 📞 Troubleshooting

**No boreholes found?**
→ Check coordinates are in RD system (EPSG:28992)
→ Area may have sparse coverage; GeoTOP should still work
→ Try expanding search radius to 5 km

**Script fails with network error?**
→ Check internet connection
→ BRO API or GeoTOP OPeNDAP may be temporarily unavailable
→ Try again later

**GeoTOP not available?**
→ Proceed with borehole data if found
→ Check network connectivity
→ TNO OPeNDAP service may be under maintenance

See **EXECUTION_GUIDE.md** for detailed troubleshooting.

---

## 📚 References & Links

- **BRO Explorer**: https://www.bro-loket.nl/
- **GeoTOP Information**: https://www.tno.nl/en/subsurface/geotop/
- **DINOloket (legacy data)**: https://www.dinoloket.nl/
- **REGIS II (layer model)**: https://www.tno.nl/en/subsurface/regis/
- **GeoST Library**: https://github.com/deltares/geost
- **PDOK OPeNDAP**: https://www.pdok.nl/

---

## 📝 Citation

If using this analysis in reports or publications:

```
Geological analysis of area RD 92841, 475148 (2 km radius) conducted using:
- Basisregistratie Ondergrond (BRO), TNO/PDOK
- GeoTOP 3D voxel model, TNO
- GeoST Python library v0.4.1+
- Analysis date: 2026-11-10
```

---

**Next Step**: Read **EXECUTION_GUIDE.md** to run the analysis, then consult **GEOLOGY_GUIDE.md** to interpret results.

Generated for other-project project using Copilot + GeoST-BRO skill.
