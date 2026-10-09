"""Simple plan-view shadows for panels on roofs or at ground level."""

from pyproj import Transformer
from shapely.affinity import translate
from shapely.geometry import GeometryCollection
from shapely.ops import transform, unary_union


_TO_METRES = Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True).transform
_TO_LONLAT = Transformer.from_crs("EPSG:27700", "EPSG:4326", always_xy=True).transform


def shadow_footprint(footprint, height_difference):
    """Return a northward shadow, using the app's existing 3.34 m/m rule."""
    if height_difference <= 0 or footprint.is_empty:
        return None
    metres = transform(_TO_METRES, footprint)
    tip = translate(metres, yoff=height_difference * 3.34)
    return transform(_TO_LONLAT, GeometryCollection([metres, tip]).convex_hull)


def roof_height(panel, buildings, raised_roofs):
    """Find the roof that contains most of a panel; raised sections take priority."""
    candidates = []
    for item in buildings + raised_roofs:
        overlap = panel.intersection(item["shape"]).area
        if overlap > 0:
            candidates.append((overlap, item["height"]))
    return max(candidates, default=(0, 0))[1]


def panel_shadows(panel, panel_height, buildings, raised_roofs):
    """Only structures above the panel's roof can cast shade onto it."""
    footprints = []
    for item in buildings + raised_roofs:
        shadow = shadow_footprint(item["shape"], item["height"] - panel_height)
        if shadow is not None and shadow.intersects(panel):
            footprints.append(shadow)
    if not footprints:
        return GeometryCollection()
    return panel.intersection(unary_union(footprints))
