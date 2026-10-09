"""Isolated OSM lookup so the UI can enforce a total waiting limit."""

import json
from pathlib import Path
import sys

import osmnx as ox
from shapely.geometry import shape


def main():
    ox.settings.timeout = 20
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(Path(__file__).resolve().parent / "cache")
    ox.settings.log_console = False
    polygon = shape(json.load(sys.stdin))
    buildings = ox.features_from_polygon(polygon, {"building": True})
    # Preserve all available roof metadata as well as height and geometry.
    columns = [
        c for c in buildings.columns
        if c in ("geometry", "height", "building:levels") or c.startswith("roof:")
    ]
    sys.stdout.write(buildings[columns].to_json())


if __name__ == "__main__":
    main()
