# Data Dictionary for Geological Analysis

## Coordinate System
- **CRS**: EPSG:28992 (RD - Rijksdriehoeksmeting)
- **System**: Dutch national coordinate system
- **Origin**: Located in the North Sea, west of the Netherlands
- **Unit**: Meters
- **Typical precision**: ±1-10 m for borehole locations

## Common Output Fields

### Borehole Metadata
| Field | Description | Unit | Type |
|-------|-------------|------|------|
| `id` | BRO registration object ID | - | String |
| `x_coordinaat` / `x` | East-West coordinate (RD) | m | Float |
| `y_coordinaat` / `y` | North-South coordinate (RD) | m | Float |
| `diepte` / `depth` | Total borehole depth | m | Float |
| `datum` / `date` | Drilling date | YYYY-MM-DD | Date |
| `boorbedrijf` | Drilling company | - | String |

### Lithological Intervals
| Field | Description | Unit | Type |
|-------|-------------|------|------|
| `laag_nr` | Layer/interval number | - | Integer |
| `interval_top` / `van_diepte` | Top of interval | m | Float |
| `interval_bottom` / `tot_diepte` | Bottom of interval | m | Float |
| `lithologie_code` | Rock type code | - | Integer |
| `lithologie_omschrijving` | Rock type description (Dutch) | - | String |
| `korrelgrootte` | Grain size class | - | String |
| `kleur` | Color description | - | String |

## Lithological Classifications

### Primary Rock Type Codes
```
1   Klei         Clay
2   Leem         Silt / Loam
3   Zand         Sand
4   Grind        Gravel
5   Veen         Peat
6   Silexiet     Flint
7   Krijt        Chalk
8   Mergel       Marl
9   Gesteente    Rock (other)
```

### Grain Size Classes (Wentworth Scale)
```
Zeer grof   Very coarse   >1.0 mm
Grof        Coarse        0.5-1.0 mm
Matig grof  Medium        0.25-0.5 mm
Matig fijn  Medium-fine   0.125-0.25 mm
Fijn        Fine          0.0625-0.125 mm
Zeer fijn   Very fine     0.0312-0.0625 mm
```

### Dutch Stratigraphic Units (Age)
| Unit | Age (years before present) | Geological Period |
|------|---------------------------|-------------------|
| Holocene | 0-11,700 | Recent |
| Pleistocene (late) | 11,700-126,000 | Last glacial |
| Pleistocene (middle) | 126,000-773,000 | Recent interglacial + glacial |
| Pleistocene (early) | 773,000-2.6 Ma | Older glaciations |
| Pliocene | 2.6-5.3 Ma | Tertiary marine |
| Miocene | 5.3-23 Ma | Tertiary marine/brackish |

## GeoTOP Variable Reference

### Lithology Variable: `lithok`
Integer codes for dominant lithological class per voxel

```
Common values:
1  Klei (Clay)
2  Leem (Silt)
3  Zand (Sand)
4  Grind (Gravel)
5  Veen (Peat)
```

**Confidence**: GeoTOP also includes probability maps per class (0-1.0)

### Stratigraphy Variable: `strat`
Integer codes for stratigraphic unit per voxel

```
Representative codes (varies by version):
1  Holocene
2  Late Pleistocene
3  Middle Pleistocene
4  Early Pleistocene
5  Tertiary (Pliocene/Miocene)
```

## CPT Output Fields (Typical)

| Field | Description | Unit |
|-------|-------------|------|
| `id` | CPT registration ID | - |
| `x`, `y` | Location (RD) | m |
| `depth` | Depth at measurement | m |
| `qc` | Cone tip resistance | MPa |
| `fs` | Sleeve friction | kPa |
| `rf` | Friction ratio (fs/qc) | % |
| `lithology_class` | Inferred soil type | code |

## Quality & Uncertainty Codes

### Data Quality Levels
```
1 = High confidence (verified, detailed description)
2 = Medium confidence (standard description)
3 = Low confidence (limited data, estimated)
```

### Nodata/Missing Values
- `NaN` or `-9999`: Missing or not measured
- `NULL`: Field not applicable for this record
- Empty string: No description provided

---

## Example Data Row (BHR-G)

```python
{
    'id': 'BHR001234567890',
    'x_coordinaat': 92841.5,
    'y_coordinaat': 475148.3,
    'diepte': 25.8,
    'datum': '2015-06-20',
    'laag_nr': 1,
    'interval_top': 0.0,
    'interval_bottom': 2.5,
    'lithologie_code': 3,
    'lithologie_omschrijving': 'Zand, zeer fijn, lichtbruin',
    'korrelgrootte': 'zeer fijn',
    'kleur': 'lichtbruin',
    'organische_stof': 'geen',
    'interpretatie': 'Holocene fluvial sand'
}
```

---

## Calculation References

### Depth Conventions
- **Positive downward**: Standard practice; 0 m = surface
- **Elevation**: height_msl = NAP - depth_below_surface
  - NAP = Dutch mean sea level reference
  - Typical NAP elevation at surface: -1.0 to +5.0 m (highly variable)

### Search Radius to Area
- Radius: 2 km
- Area: π × (2)² = **12.6 km²**
- Bounding box: 4 km × 4 km (if rectangular query)

---

**For field definitions specific to your data retrieval**, examine the `columns` output of each result DataFrame. The BRO fields can vary based on:
- Registration object type (BHR-G vs. BHR-GT vs. CPT)
- Data availability and quality
- BRO version/schema update
