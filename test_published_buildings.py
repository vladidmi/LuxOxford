"""Published cases must calculate independently of the live building service."""

from pathlib import Path
import unittest
from unittest.mock import patch

from shapely.geometry import shape
from shapely.ops import unary_union

from building_cache import load_buildings
from case_storage import load_case


ROOT = Path(__file__).parent


class PublishedBuildingsTests(unittest.TestCase):
    def test_all_five_cases_have_covering_building_data(self):
        for case in range(1, 6):
            with self.subTest(case=case):
                features = load_case(ROOT / "saved_cases" / f"case_{case}.json")
                query = unary_union([shape(f["geometry"]) for f in features]).buffer(0.0004)
                buildings = load_buildings(query, ROOT / "case_buildings")
                self.assertIsNotNone(buildings)
                self.assertFalse(buildings.empty)

    def test_all_five_cases_calculate_without_live_lookup(self):
        from streamlit.testing.v1 import AppTest

        with patch("streamlit_folium.st_folium", return_value={}), patch(
            "subprocess.run", side_effect=AssertionError("Live building lookup must not run")
        ) as live_lookup:
            app = AppTest.from_file(str(ROOT / "solar_energy_1.py"), default_timeout=60).run()
            for name in ("Cardross", "BL South West", "Tongland", "BL B31", "Plymouth Dental"):
                with self.subTest(case=name):
                    next(button for button in app.button if button.label == name).click().run()
                    self.assertFalse(app.exception)
                    self.assertFalse(app.error)
                    self.assertTrue(app.session_state["polygon_results"])
                    self.assertEqual(app.session_state["building_data_source"], "bundled research case dataset")
            live_lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
