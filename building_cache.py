"""Persistent local cache for downloaded OpenStreetMap building features."""

import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import geopandas as gpd
from shapely.geometry import mapping, shape


def _features_in_area(features, area):
    if not features:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    buildings = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    return buildings.loc[buildings.geometry.intersects(area)].copy()


def load_buildings(area, cache_dir):
    """Return saved features only when their recorded area covers this query."""
    for path in sorted(Path(cache_dir).glob("*.geojson")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("type") != "FeatureCollection":
                continue
            if shape(data["coverage"]).covers(area):
                return _features_in_area(data["features"], area)
        except (OSError, ValueError, KeyError, TypeError):
            # A damaged cache file should never prevent a fresh download.
            continue
    return None


def save_buildings(coverage, buildings, cache_dir):
    """Atomically save downloaded geometry and the area it represents."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(coverage.wkb).hexdigest() + ".geojson"
    destination = cache_dir / name
    temporary = cache_dir / f".{name}.{uuid4().hex}.tmp"
    data = json.loads(buildings.to_json())
    data["coverage"] = mapping(coverage)
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def fetch_coverage(area):
    """Fetch a neighborhood around the drawing so nearby redraws reuse it."""
    return area.envelope.buffer(0.0015)
