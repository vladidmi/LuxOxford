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


def raised_ground_shadow(footprint, extra_height, support_footprint, base_height):
    """Show only extra ground shade after a raised roof's ray clears its main roof.

    A raised section first shades the roof below it. If that relative-height
    shadow ends on the supporting roof, it cannot create a separate ground
    shadow. Once it crosses an edge, only shade beyond the main building's
    existing ground shadow is an additional visible contribution.
    """
    if support_footprint is None:
        return shadow_footprint(footprint, base_height + extra_height)

    roof_cast = shadow_footprint(footprint, extra_height)
    if roof_cast is None:
        return None
    over_edge = roof_cast.difference(unary_union([support_footprint, footprint]))
    if over_edge.is_empty or transform(_TO_METRES, over_edge).area < 0.25:
        return None

    full_cast = shadow_footprint(footprint, base_height + extra_height)
    base_cast = shadow_footprint(support_footprint, base_height)
    extra_cast = full_cast.difference(base_cast)
    return None if extra_cast.is_empty else extra_cast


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
