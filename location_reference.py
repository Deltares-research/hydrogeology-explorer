"""
Quick reference: Location context for geological analysis

RD coordinates: 92841, 475148
Search area: 2 km radius around this point
"""

# Transform to other coordinate systems for reference
try:
    import geopandas as gpd
    from shapely.geometry import Point
    
    # Create point in RD
    point_rd = gpd.GeoDataFrame(
        geometry=[Point(92841, 475148)],
        crs="EPSG:28992"
    )
    
    # Transform to WGS84 (lat/lon)
    point_wgs84 = point_rd.to_crs("EPSG:4326")
    lon, lat = point_wgs84.geometry[0].x, point_wgs84.geometry[0].y
    
    print("Location Reference:")
    print(f"  RD (Dutch national grid):  92841, 475148 (EPSG:28992)")
    print(f"  WGS84 (lat/lon):           {lat:.6f}°N, {lon:.6f}°E")
    print(f"  Search area:               2 km radius (≈ 12.6 km²)")
    print(f"  Data source:               Basisregistratie Ondergrond (BRO)")
    print(f"                             + GeoTOP 3D voxel model")
    
except Exception as e:
    print(f"Could not transform coordinates: {e}")
    print("RD coordinates: 92841, 475148")
