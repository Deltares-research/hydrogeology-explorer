# Geological Analysis Setup & Execution Guide

## Quick Start

You now have a complete geological analysis workflow for the area around **RD 92841, 475148** (2 km radius).

### Files Created

| File | Purpose |
|------|---------|
| `analyze_geology.py` | Main Python script - retrieves BRO boreholes & GeoTOP model |
| `GEOLOGY_GUIDE.md` | Comprehensive guide (what data means, how to interpret) |
| `DATA_DICTIONARY.md` | Field definitions, codes, units, confidence levels |
| `GEOLOGY_ANALYSIS.md` | Quick reference & running instructions |
| `location_reference.py` | Coordinate transformation utility |
| `run_geology_analysis.bat` | Windows batch runner (optional) |

---

## Execution Steps

### Step 1: Run the Analysis

```bash
# Using pixi (recommended)
cd C:\code\other-project
pixi run python analyze_geology.py
```

**Expected runtime**: 30-60 seconds (includes network requests to BRO API and OPeNDAP)

### Step 2: Review Console Output

The script will print:
1. ✓/✗ status for data retrieval (BHR-G, BHR-GT, CPT, GeoTOP)
2. Borehole locations and lithological intervals (if found)
3. GeoTOP regional context (if available)
4. Synthesis with data availability summary

### Step 3: Interpret Results

Use the guides to understand:
- **GEOLOGY_GUIDE.md**: What the geological data means
- **DATA_DICTIONARY.md**: Field definitions and codes
- **Console output**: Specific records for your location

---

## What the Analysis Covers

### Data Retrieved (Where Available)

1. **Geological Boreholes (BHR-G)**
   - Precise borehole locations (RD coordinates)
   - Lithological intervals with depths
   - Rock descriptions (Dutch classification)
   - Age/stratigraphy interpretations

2. **Geotechnical Boreholes (BHR-GT)**
   - Engineering soil properties
   - Foundation design parameters
   - Permeability, strength data

3. **Cone Penetration Tests (CPT)**
   - Continuous in-situ resistance profiles
   - Lithological classification at depth
   - Comparison with boreholes

4. **GeoTOP 3D Model**
   - Regional lithological distribution (100 m resolution)
   - Stratigraphic framework
   - Quaternary geology overview

---

## Understanding Your Location

### Coordinates: RD 92841, 475148

**What these numbers mean:**
- **92841** = East-West position on Dutch national grid
- **475148** = North-South position on Dutch national grid
- **System**: EPSG:28992 (Rijksdriehoeksmeting)
- **Search area**: 2 km radius = ~12.6 km² circular region

**To find this location:**
- These are Dutch coordinates; not latitude/longitude
- Approximate conversion to WGS84:
  - Latitude: ~52.2°N
  - Longitude: ~4.9°E
  - (Run `location_reference.py` for exact transformation)

---

## Interpreting Lithology

### Common Rock Types You'll See

| Code | Name | What It Means |
|------|------|---------------|
| Klei | Clay | Fine sediment, low permeability, soft when wet |
| Leem | Silt | Intermediate grain size, some permeability |
| Zand | Sand | Coarse grains, good water transmissivity |
| Grind | Gravel | Coarse, high permeability, glacial deposits |
| Veen | Peat | Organic-rich, compressible, from wet environments |

### Example Interpretation

```
Interval: 0.5-3.2 m depth
Lithology: Zand fijn, lichtbruin
Translation: Fine sand, light brown color

Geological meaning:
→ Holocene fluvial or coastal deposit
→ Good water permeability
→ Relatively loose (except where cemented)
→ Likely <10,000 years old
```

---

## Data Quality Notes

### What You Can Trust

✓ **High confidence**:
- Borehole locations (±1-10 m horizontal precision)
- Lithological layer depths (±0.1-0.5 m)
- Rock type classifications (visual/texture-based)
- GeoTOP regional patterns

### Limitations to Remember

⚠ **Moderate confidence**:
- Layer boundaries between boreholes (interpolated)
- Age assignments (many based on lithology only)
- Grain size estimates (often visual)
- Lateral continuity (assume within 100 m)

✗ **Don't assume**:
- Exact layer thickness everywhere (varies laterally)
- Precise age dating (most lacks radiometric dating)
- Physical properties beyond description (need lab tests)
- Drilling quality/completeness (varies by company)

---

## Geological Framework of the Netherlands

### General Stratigraphy (Oldest to Youngest)

```
Surface
   ↓
HOLOCENE (0-11,700 yrs)
   Peat, clay, sand (recent deposits)
   
PLEISTOCENE (11,700-2.6 Ma)
   Glacial/interglacial cycles
   Sand, gravel, clay (ice-age deposits)
   
TERTIARY (2.6-66 Ma)
   Marine clays, sands (older geological periods)
   
CHALK, FLINT (older)
   Pre-Tertiary bedrock
```

**Your location likely has:**
- Recent Holocene deposits near surface (0-3 m)
- Pleistocene sand/clay below (3-30 m)
- Tertiary marine deposits deeper (>30 m)

---

## Next Steps (Optional Extensions)

### If You Need More Detail

1. **Acquire higher-resolution model**
   ```python
   # Load full GeoTOP at 100 m resolution for detailed stratigraphy
   geost.read_geotop_from_opendap(bbox=(...), load=True)
   ```

2. **Add hydraulic properties**
   ```python
   # Retrieve REGIS II layer model with transmissivity/resistance
   geost.read_regis_from_opendap(bbox=(...), data_vars=['kD'])
   ```

3. **Create cross-sections**
   - Plot borehole logs at actual depths
   - Correlate layers across multiple boreholes
   - Visualize stratigraphic framework

4. **Export for GIS**
   - Save borehole points as GeoJSON
   - Create lithology maps from GeoTOP
   - Overlay with hydrogeology/infrastructure

---

## Troubleshooting

### Script Fails: "No data found"
- **Likely cause**: Sparse borehole coverage in this area
- **Solution**: GeoTOP model should still provide regional context
- **Next step**: Try expanding search radius or use REGIS II model

### Script Fails: "Cannot access BRO API"
- **Likely cause**: Network connectivity or BRO service temporarily down
- **Solution**: Check internet connection; try again later
- **Workaround**: Use local cached GeoTOP data if available

### Script Fails: "GeoTOP service unreachable"
- **Likely cause**: OPeNDAP server maintenance or network issue
- **Solution**: Try again in 30 minutes
- **Workaround**: Proceed with borehole data alone; skip regional model

### Coordinates Don't Make Sense
- **Verify**: Are these RD coordinates (Dutch grid) or lat/lon?
- **Check**: Run `location_reference.py` to see WGS84 equivalent
- **Confirm**: Location should be in the Netherlands

---

## File Structure

```
other-project/
├── analyze_geology.py          ← Main analysis script
├── GEOLOGY_ANALYSIS.md         ← Quick reference guide
├── GEOLOGY_GUIDE.md            ← Comprehensive interpretation guide
├── DATA_DICTIONARY.md          ← Field definitions and codes
├── location_reference.py       ← Coordinate utility
├── run_geology_analysis.bat    ← Windows batch runner
└── README.md                   ← Project documentation
```

---

## Contact & References

### Data Providers
- **BRO**: Basisregistratie Ondergrond (https://www.bro-loket.nl/)
- **GeoTOP**: TNO Netherlands (https://www.tno.nl/)
- **Access**: PDOK/OPeNDAP services (public, free access)

### Python Libraries Used
- `geost`: GeoST library for BRO/GeoTOP data (v0.4.1+)
- `geopandas`: Spatial data manipulation
- `xarray`: Multi-dimensional array handling
- `shapely`: Geometric operations

### Recommended Reading
- Dutch geological mapping guides
- BRO data quality documentation
- GeoTOP technical specifications

---

**Ready to analyze!** Run `analyze_geology.py` to begin geological characterization of your study area.
