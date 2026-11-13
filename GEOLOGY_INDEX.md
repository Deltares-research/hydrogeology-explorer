# 🌍 Geological Analysis Package — Quick Navigation

**Location**: RD 92841, 475148 (2 km radius, Netherlands)  
**Data**: BRO boreholes + GeoTOP 3D model  
**Purpose**: Describe local geology, lithology, and stratigraphy

---

## 📍 START HERE

### For First-Time Users
1. Read: **GEOLOGY_README.md** ← Overview & concepts
2. Then: **EXECUTION_GUIDE.md** ← How to run the analysis
3. Run: `pixi run python analyze_geology.py`
4. Refer: **GEOLOGY_GUIDE.md** ← Interpret the results

### For Quick Reference
- **Data fields?** → **DATA_DICTIONARY.md**
- **Rock type meanings?** → **GEOLOGY_GUIDE.md** (section: "Reading Borehole Lithology")
- **How to run?** → **EXECUTION_GUIDE.md** (section: "Quick Start")
- **Geological context?** → **GEOLOGY_GUIDE.md** (section: "Geological Framework")

---

## 📂 File Guide

### Main Documents

| File | Length | Content | Best For |
|------|--------|---------|----------|
| **GEOLOGY_README.md** | 8 min | Overview, features, use cases | First read, overall understanding |
| **EXECUTION_GUIDE.md** | 10 min | Setup, running, troubleshooting | Running the analysis, tech help |
| **GEOLOGY_GUIDE.md** | 12 min | Interpretation, geological context, references | Understanding geological data |
| **DATA_DICTIONARY.md** | 8 min | Field definitions, codes, units | Looking up specific terms |
| **GEOLOGY_ANALYSIS.md** | 3 min | Quick reference card | One-page cheat sheet |

### Python Scripts

| File | Purpose | Run With |
|------|---------|----------|
| **analyze_geology.py** | Main analysis script (executable) | `pixi run python analyze_geology.py` |
| **location_reference.py** | Coordinate transformation tool | `pixi run python location_reference.py` |

### Batch Files

| File | Purpose | For |
|------|---------|-----|
| **run_geology_analysis.bat** | Windows runner script | Double-click convenience (Windows) |

---

## 🎯 By Task

### "I want to run the analysis"
→ Go to **EXECUTION_GUIDE.md** → "Quick Start" section

### "I need to understand the results"
→ Go to **GEOLOGY_GUIDE.md** → "Reading Borehole Lithology" section

### "What do these field names mean?"
→ Go to **DATA_DICTIONARY.md** → search for field name

### "What do lithological codes mean?"
→ Go to **DATA_DICTIONARY.md** → "Lithological Classifications" section

### "I'm getting an error"
→ Go to **EXECUTION_GUIDE.md** → "Troubleshooting" section

### "I need geological context"
→ Go to **GEOLOGY_GUIDE.md** → "Geological Framework of the Netherlands"

### "What's my search location in lat/lon?"
→ Run: `pixi run python location_reference.py`

---

## ⚡ Quick Command Reference

```bash
# Run the main analysis
pixi run python analyze_geology.py

# Check coordinate equivalents
pixi run python location_reference.py

# View geology guide (in your editor)
code GEOLOGY_GUIDE.md

# View data dictionary
code DATA_DICTIONARY.md

# View execution instructions
code EXECUTION_GUIDE.md
```

---

## 📊 What You'll Get

**From the analysis script:**
- ✓ Borehole locations (x, y coordinates)
- ✓ Lithological intervals (depth ranges + rock types)
- ✓ Layer descriptions (grain size, color, age)
- ✓ Regional geological context (GeoTOP model)
- ✓ Stratigraphic framework (Holocene, Pleistocene, etc.)

**From the guides:**
- ✓ Interpretation of geological data
- ✓ Meaning of rock type codes
- ✓ Age and depositional environment
- ✓ Quality and confidence assessment
- ✓ References for further study

---

## 🔍 Data Sources

All data is **public** and **freely available**:

1. **Basisregistratie Ondergrond (BRO)**
   - Dutch national subsurface registry
   - Geological, geotechnical, and CPT observations
   - Access: PDOK API (no authentication needed)

2. **GeoTOP Model**
   - 3D voxel model by TNO
   - Quaternary/upper Tertiary stratigraphy
   - Access: OPeNDAP service (no authentication needed)

---

## 📈 Analysis Workflow

```
User specifies location
        ↓
   RD 92841, 475148
        ↓
   Search 2 km radius
        ↓
   Query BRO API
   ├─ BHR-G (geological)
   ├─ BHR-GT (geotechnical)
   └─ CPT (cone penetration)
        ↓
   Retrieve GeoTOP model
   ├─ Lithology variable
   └─ Stratigraphy variable
        ↓
   Parse & display results
        ↓
   Console report:
   ├─ Borehole locations
   ├─ Lithological intervals
   ├─ Regional context
   └─ Geological synthesis
```

---

## 🧪 Data Quality

### Confidence Levels

| Data Type | Precision | Confidence |
|-----------|-----------|------------|
| Borehole location | ±1-10 m | High |
| Depth measurements | ±0.1-0.5 m | High |
| Lithology classification | Visual | Medium-High |
| Layer thickness | ±0.5-2 m | Medium |
| Age assignment | Unknown in many cases | Low-Medium |
| Lateral continuity | Interpolated | Low-Medium |
| GeoTOP prediction | Probabilistic | Medium |

### Limitations

⚠ Boreholes are point observations (not continuous coverage)  
⚠ GeoTOP is 100 m resolution (not for site-scale precision)  
⚠ Many depths lack radiometric dating  
⚠ Coverage varies by region (denser in urban areas)

---

## 🛠️ Technical Stack

**Language**: Python 3.x  
**Package Manager**: Pixi  
**Key Libraries**:
- `geost` - BRO/GeoTOP data access
- `geopandas` - Spatial operations
- `xarray` - Multi-dimensional arrays
- `shapely` - Geometry operations

**Data Access**:
- BRO REST API (PDOK)
- GeoTOP OPeNDAP service (TNO)

---

## 🚀 Getting Started (3 Steps)

### Step 1: Understand
Read **GEOLOGY_README.md** (5 min)

### Step 2: Prepare
Navigate to: `C:\code\other-project`

### Step 3: Run
```bash
pixi run python analyze_geology.py
```

**Then**: Read **GEOLOGY_GUIDE.md** to understand the output.

---

## 📞 Need Help?

| Problem | Solution |
|---------|----------|
| Don't know where to start | Read GEOLOGY_README.md |
| Need to run the script | See EXECUTION_GUIDE.md → Quick Start |
| Don't understand the results | See GEOLOGY_GUIDE.md |
| Looking for a term/field | See DATA_DICTIONARY.md |
| Script is failing | See EXECUTION_GUIDE.md → Troubleshooting |
| Need geological context | See GEOLOGY_GUIDE.md → Geological Framework |

---

## 📚 Document Index

```
GEOLOGY_INDEX.md (this file)
├── GEOLOGY_README.md ..................... Main overview
├── EXECUTION_GUIDE.md ................... Setup & running
├── GEOLOGY_GUIDE.md ..................... Interpretation
├── DATA_DICTIONARY.md ................... Field definitions
├── GEOLOGY_ANALYSIS.md .................. Quick reference
├── analyze_geology.py ................... Analysis script
├── location_reference.py ................ Coordinate tool
└── run_geology_analysis.bat ............. Windows runner
```

---

**Ready?** Pick a document above and start reading. For most users: **EXECUTION_GUIDE.md** → run script → **GEOLOGY_GUIDE.md**

---

*Geological analysis package for other-project project*  
*Data: BRO + GeoTOP (public, Netherlands)*  
*Generated: 2026-11-10*
