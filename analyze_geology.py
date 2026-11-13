"""
Analyze geology and lithology around a point using BRO borehole data and GeoTOP model.

Location: 92841, 475148 (RD coordinates EPSG:28992)
Search radius: 2 km
Data sources:
  - BRO - Basisregistratie Ondergrond (Dutch subsurface observations)
  - GeoTOP - Netherlands voxel model of Quaternary and upper Tertiary stratigraphy
"""

import geost
import geopandas as gpd
import pandas as pd
import numpy as np
from shapely.geometry import Point, box

# Define the search location and radius
x_rd, y_rd = 92841, 475148
radius_m = 2_000  # 2 km

# Create a GeoDataFrame with the point
point_gdf = gpd.GeoDataFrame(
    {"name": ["search_location"]},
    geometry=[Point(x_rd, y_rd)],
    crs="EPSG:28992",
)

# Calculate bounding box for model queries
xmin, ymin = x_rd - radius_m, y_rd - radius_m
xmax, ymax = x_rd + radius_m, y_rd + radius_m
bbox = (xmin, ymin, xmax, ymax)

print("=" * 80)
print("GEOLOGICAL BOREHOLE ANALYSIS")
print("=" * 80)
print(f"\nLocation: RD {x_rd}, {y_rd} (EPSG:28992)")
print(f"Search radius: {radius_m / 1000} km")
print(f"Bounding box: x=[{xmin}, {xmax}], y=[{ymin}, {ymax}]")
print(f"Area size: {(2*radius_m/1000):.1f} km × {(2*radius_m/1000):.1f} km")

# Fetch BHR-G (geological boreholes)
print("\n" + "-" * 80)
print("1. GEOLOGICAL BOREHOLES (BHR-G)")
print("-" * 80)

try:
    bhrs_g = geost.bro_api_read(
        registration_object="BHR-G",
        geometry=point_gdf,
        buffer=radius_m,
    )
    print(f"✓ Retrieved {len(bhrs_g)} BHR-G records")
except Exception as e:
    print(f"✗ Error retrieving BHR-G: {e}")
    bhrs_g = None

# Fetch BHR-GT (geotechnical boreholes) for additional coverage
print("\n" + "-" * 80)
print("2. GEOTECHNICAL BOREHOLES (BHR-GT)")
print("-" * 80)

try:
    bhrs_gt = geost.bro_api_read(
        registration_object="BHR-GT",
        geometry=point_gdf,
        buffer=radius_m,
    )
    print(f"✓ Retrieved {len(bhrs_gt)} BHR-GT records")
except Exception as e:
    print(f"✗ Error retrieving BHR-GT: {e}")
    bhrs_gt = None

# Fetch CPT (cone penetration tests)
print("\n" + "-" * 80)
print("3. CONE PENETRATION TESTS (CPT)")
print("-" * 80)

try:
    cpts = geost.bro_api_read(
        registration_object="CPT",
        geometry=point_gdf,
        buffer=radius_m,
    )
    print(f"✓ Retrieved {len(cpts)} CPT records")
except Exception as e:
    print(f"✗ Error retrieving CPT: {e}")
    cpts = None

# Fetch GeoTOP model for regional context
print("\n" + "-" * 80)
print("4. GEOTOP VOXEL MODEL")
print("-" * 80)

try:
    print(f"Retrieving GeoTOP lithology over bbox {bbox}...")
    geotop = geost.read_geotop_from_opendap(
        bbox=bbox,
        data_vars=["lithok", "strat"],
        chunks={"x": 100, "y": 100, "z": -1},
        load=False,
    )
    print(f"✓ Retrieved GeoTOP dataset")
    print(f"  Dimensions: {dict(geotop.dims)}")
    print(f"  Data variables: {list(geotop.data_vars)}")
    print(f"  Coordinates: {list(geotop.coords)}")
except Exception as e:
    print(f"⚠ GeoTOP not available: {e}")
    geotop = None

# Analyze and summarize BHR-G data
if bhrs_g is not None and len(bhrs_g) > 0:
    print("\n" + "=" * 80)
    print("DETAILED BOREHOLE LITHOLOGY (BHR-G)")
    print("=" * 80)

    print(f"\nNumber of geological boreholes: {len(bhrs_g)}")
    print(f"\nBorehole columns available: {list(bhrs_g.columns)}")

    # Display location and basic info
    if "id" in bhrs_g.columns:
        print(f"\nBorehole identifiers:")
        for idx, bhr_id in enumerate(bhrs_g["id"].unique(), 1):
            record = bhrs_g[bhrs_g["id"] == bhr_id].iloc[0]
            print(f"  {idx}. {bhr_id}")
            # Print relevant location/depth info
            for col in ["x_coordinaat", "y_coordinaat", "diepte", "depth", "geometry"]:
                if col in bhrs_g.columns:
                    val = record[col]
                    print(f"     {col}: {val}")

    # Try to show lithological intervals if available
    print("\nFull records:")
    print(bhrs_g.to_string())
else:
    print("\n⚠ No BHR-G boreholes found in search area")

# Analyze BHR-GT data
if bhrs_gt is not None and len(bhrs_gt) > 0:
    print("\n" + "=" * 80)
    print("GEOTECHNICAL BOREHOLE DETAILS (BHR-GT)")
    print("=" * 80)
    print(f"\nNumber of geotechnical boreholes: {len(bhrs_gt)}")
    print(f"Available columns: {list(bhrs_gt.columns)}")

    if "id" in bhrs_gt.columns:
        print(f"\nBorehole IDs: {bhrs_gt['id'].unique().tolist()}")

    print("\nFull records:")
    print(bhrs_gt.to_string())

# Analyze CPT data
if cpts is not None and len(cpts) > 0:
    print("\n" + "=" * 80)
    print("CONE PENETRATION TEST DETAILS (CPT)")
    print("=" * 80)
    print(f"\nNumber of CPTs: {len(cpts)}")
    print(f"Available columns: {list(cpts.columns)}")

    if "id" in cpts.columns:
        print(f"\nCPT IDs: {cpts['id'].unique().tolist()}")

    print("\nFull records:")
    print(cpts.to_string())

# Analyze GeoTOP regional context
if geotop is not None:
    print("\n" + "=" * 80)
    print("REGIONAL GEOLOGICAL CONTEXT (GeoTOP Model)")
    print("=" * 80)
    print("\nGeoTOP is a 3D voxel model covering Quaternary and upper Tertiary deposits")
    print(f"Voxel resolution: typically 100m × 100m horizontally, variable vertical spacing")
    print(f"Model extent in query area: {bbox}")
    
    # Display lithology classes if available
    if "lithok" in geotop.data_vars:
        lith = geotop["lithok"]
        print(f"\nLithology variable 'lithok' shape: {lith.shape}")
        print(f"  Coordinates: x={len(geotop.x)}, y={len(geotop.y)}, z={len(geotop.z)} voxels")
        
        # Sample some lithology values
        try:
            lith_loaded = lith.load()
            unique_lith = np.unique(lith_loaded.values[~np.isnan(lith_loaded.values)])
            print(f"  Unique lithology classes in area: {sorted(unique_lith.astype(int))}")
        except Exception as e:
            print(f"  (Could not sample lithology: {e})")
    
    if "strat" in geotop.data_vars:
        strat = geotop["strat"]
        print(f"\nStratigraphy variable 'strat' shape: {strat.shape}")
        
        try:
            strat_loaded = strat.load()
            unique_strat = np.unique(strat_loaded.values[~np.isnan(strat_loaded.values)])
            print(f"  Unique stratigraphic units in area: {sorted(unique_strat.astype(int))}")
        except Exception as e:
            print(f"  (Could not sample stratigraphy: {e})")
else:
    print("\n⚠ GeoTOP model data not available")


# Summary synthesis
print("\n" + "=" * 80)
print("SYNTHESIS & GEOLOGICAL INTERPRETATION")
print("=" * 80)

total_borehole_records = sum(
    len(df) if df is not None and len(df) > 0 else 0 for df in [bhrs_g, bhrs_gt]
)
total_cpt_records = len(cpts) if cpts is not None and len(cpts) > 0 else 0
total_records = total_borehole_records + total_cpt_records

print(f"\nTotal subsurface observations in 2 km radius: {total_records}")
if total_borehole_records > 0:
    print(f"  - Boreholes (BHR-G + BHR-GT): {total_borehole_records}")
if total_cpt_records > 0:
    print(f"  - Cone penetration tests: {total_cpt_records}")

if total_records == 0:
    print(f"\n⚠ No borehole data available in the {radius_m/1000:.0f} km search radius.")
    print("  \nPossible explanations:")
    print("  1. The area has sparse borehole coverage in the BRO database")
    print("  2. The coordinates may need verification (expected format: RD EPSG:28992)")
    print("  \nAlternative data sources available:")
    print("  - GeoTOP: Voxel model of regional stratigraphy (if retrieved above)")
    print("  - REGIS II: Layer model with hydraulic properties")
    print("  - DINOloket: Additional regional observations")
else:
    print(f"\n✓ Geological characterization possible with {total_records} observations")
    
    if total_borehole_records > 0:
        print("\nObservation types:")
        if bhrs_g is not None and len(bhrs_g) > 0:
            print(f"  - Geological boreholes: {len(bhrs_g)} (detailed lithological descriptions)")
        if bhrs_gt is not None and len(bhrs_gt) > 0:
            print(f"  - Geotechnical boreholes: {len(bhrs_gt)} (geotechnical properties)")
        if cpts is not None and len(cpts) > 0:
            print(f"  - CPT profiles: {len(cpts)} (soil resistance classification)")

print("\nKey interpretation points:")
print("  • All data references RD coordinates (EPSG:28992)")
print("  • Borehole depths are measured from surface (positive downward)")
print("  • Lithological classes follow Dutch geological classification (code values)")
print("  • GeoTOP represents probable dominant lithology per voxel")

print("\n" + "=" * 80)
