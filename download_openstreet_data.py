import osmnx as ox
from pathlib import Path

# Increase the timeout significantly because a 10km radius is a massive dataset
ox.settings.timeout = 3000

# Your map center
center_point = (51.7639, -1.2198)
radius_meters = 10000  # 10 km

print(f"Downloading buildings within {radius_meters/1000}km of {center_point}...")
print("This may take several minutes. Please wait...")

try:
    # Fetch all buildings within the radius
    buildings = ox.features_from_point(center_point, tags={"building": True}, dist=radius_meters)
    
    # Save the data to a local file
    filename = Path(__file__).resolve().parent / "local_buildings_10km.geojson"
    
    # Keep roof shape, slope, orientation and any other available roof tags.
    columns_to_keep = [
        c for c in buildings.columns
        if c in ("geometry", "height", "building:levels") or c.startswith("roof:")
    ]
        
    buildings = buildings[columns_to_keep]
    buildings.to_file(filename, driver="GeoJSON")
    
    print(f"✅ Success! Saved {len(buildings)} buildings to {filename}")

except Exception as e:
    print(f"❌ An error occurred: {e}")
