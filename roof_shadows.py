"""Simple plan-view shadows for panels on roofs or at ground level."""

from pyproj import Transformer
from shapely.affinity import translate
from shapely.geometry import GeometryCollection, Polygon
from shapely.geometry.polygon import orient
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


def ground_shadow_behind(footprint, height, building_footprint=None):
    """Project north-facing roof edges, preserving the building's outline."""
    if height <= 0 or footprint.is_empty:
        return None
    metres = transform(_TO_METRES, footprint)
    distance = height * 3.34
    strips = []
    polygons = [metres] if metres.geom_type == "Polygon" else metres.geoms
    for polygon in polygons:
        polygon = orient(polygon)
        for ring in [polygon.exterior, *polygon.interiors]:
            coords = list(ring.coords)
            for start, end in zip(coords, coords[1:]):
                edge_length = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
                # Ignore nearly vertical side edges and small grid-projection skew.
                if end[0] - start[0] >= -0.15 * edge_length:
                    continue
                strip = Polygon([
                    start, end,
                    (end[0], end[1] + distance),
                    (start[0], start[1] + distance),
                ])
                strips.append(strip)
    if not strips:
        return None
    swept = unary_union(strips)
    support = transform(
        _TO_METRES, building_footprint if building_footprint is not None else footprint
    )
    behind = swept.difference(support)
    return None if behind.is_empty else transform(_TO_LONLAT, behind)


def raised_ground_shadow(footprint, extra_height, support_footprint, base_height):
    """Show only extra ground shade after a raised roof's ray clears its main roof.

    A raised section first shades the roof below it. If that relative-height
    shadow ends on the supporting roof, it cannot create a separate ground
    shadow. Once it crosses an edge, only shade beyond the main building's
    existing ground shadow is an additional visible contribution.
    """
    if support_footprint is None:
        return ground_shadow_behind(footprint, base_height + extra_height)

    roof_cast = shadow_footprint(footprint, extra_height)
    if roof_cast is None:
        return None
    over_edge = roof_cast.difference(unary_union([support_footprint, footprint]))
    if over_edge.is_empty or transform(_TO_METRES, over_edge).area < 0.25:
        return None

    full_cast = ground_shadow_behind(
        footprint, base_height + extra_height, support_footprint
    )
    if full_cast is None:
        return None
    base_cast = ground_shadow_behind(support_footprint, base_height)
    if base_cast is None:
        return full_cast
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
