"""Checks for raised-roof shade on a supporting building."""

import unittest

from shapely.geometry import box

from roof_shadows import panel_shadows, raised_ground_shadow, shadow_footprint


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
        ).area, 1e-14)


if __name__ == "__main__":
    unittest.main()
