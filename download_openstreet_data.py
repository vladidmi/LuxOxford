import osmnx as ox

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
    filename = "local_buildings_10km.geojson"
    
    # We only need the geometry and height/levels tags to save space
    columns_to_keep = ['geometry']
    if 'height' in buildings.columns:
        columns_to_keep.append('height')
    if 'building:levels' in buildings.columns:
        columns_to_keep.append('building:levels')
        
    buildings = buildings[columns_to_keep]
    buildings.to_file(filename, driver="GeoJSON")
    
    print(f"✅ Success! Saved {len(buildings)} buildings to {filename}")

except Exception as e:
    print(f"❌ An error occurred: {e}")