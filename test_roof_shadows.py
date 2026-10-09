"""Checks for raised-roof shade on a supporting building."""

import unittest

from pyproj import Transformer
from shapely.geometry import LineString, Polygon, box
from shapely.ops import transform

from roof_shadows import (
    ground_shadow_behind, panel_shadows, raised_ground_shadow, shadow_footprint,
)


class RaisedRoofShadowTests(unittest.TestCase):
    def setUp(self):
        self.building = box(-1.0003, 51.0, -1.0, 51.0003)

    def test_roof_shadow_stays_on_roof_without_extra_ground_shadow(self):
        raised = box(-1.0002, 51.00005, -1.0001, 51.0001)
        panel = box(-1.0002, 51.00012, -1.0001, 51.00019)

        self.assertIsNone(raised_ground_shadow(raised, 3, self.building, 6))
        self.assertGreater(panel_shadows(
            panel, 6,
            [{"shape": self.building, "height": 6}],
            [{"shape": raised, "height": 9}],
        ).area, 0)

    def test_extra_ground_shadow_requires_crossing_roof_edge(self):
        raised = box(-1.0002, 51.00025, -1.0001, 51.00029)
        extra = raised_ground_shadow(raised, 3, self.building, 6)

        self.assertIsNotNone(extra)
        self.assertGreater(extra.area, 0)
        self.assertLess(extra.intersection(
            shadow_footprint(self.building, 6)
        ).area, 1e-12)

    def test_ground_shadow_stays_behind_an_indented_building(self):
        indented = Polygon([
            (-1.0003, 51.0), (-1.0, 51.0), (-1.0, 51.0003),
            (-1.0001, 51.0003), (-1.0001, 51.0002),
            (-1.0002, 51.0002), (-1.0002, 51.0003),
            (-1.0003, 51.0003),
        ])
        project = Transformer.from_crs(
            "EPSG:4326", "EPSG:27700", always_xy=True
        ).transform
        shadow = ground_shadow_behind(indented, 6)

        self.assertIsNotNone(shadow)
        self.assertGreater(shadow.area, 0)
        projected_shadow = transform(project, shadow)
        projected_building = transform(project, indented)
        self.assertLess(projected_shadow.distance(projected_building), 0.01)
        self.assertLess(
            projected_shadow.bounds[1], projected_building.bounds[3] - 5
        )
        self.assertGreaterEqual(
            projected_shadow.bounds[1], projected_building.bounds[1] - 0.01
        )

    def test_rectangular_shadow_begins_at_rear_roof_edge(self):
        project = Transformer.from_crs(
            "EPSG:4326", "EPSG:27700", always_xy=True
        ).transform
        shadow = ground_shadow_behind(self.building, 6)
        projected_shadow = transform(project, shadow)
        rear_edge = transform(project, LineString([
            (-1.0003, 51.0003), (-1.0, 51.0003)
        ]))

        self.assertAlmostEqual(
            projected_shadow.bounds[1], rear_edge.bounds[1], delta=0.02
        )


if __name__ == "__main__":
    unittest.main()
