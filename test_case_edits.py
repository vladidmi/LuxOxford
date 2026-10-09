"""Regression checks for saved cases and editable drawing properties."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from case_storage import load_case, save_case


def drawings():
    geometry = {"type": "Polygon", "coordinates": [[
        [-1.2199, 51.7639], [-1.2197, 51.7639], [-1.2197, 51.7640],
        [-1.2199, 51.7640], [-1.2199, 51.7639],
    ]]}
    return [dict(geometry=geometry, geometry_key=json.dumps(geometry, sort_keys=True),
                 kind=kind, extra_height=3., area_override=120. if index == 0 else None)
            for index, kind in enumerate(("Draw solar panels", "Draw higher roof"))]


class CaseTests(unittest.TestCase):
    def test_independent_cases_and_invalid_save(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            for index in range(5):
                features = drawings()
                features[0]["area_override"] = 100. + index
                save_case(Path(folder) / f"case_{index}.json", features)
            for index in range(5):
                saved = load_case(Path(folder) / f"case_{index}.json")
                self.assertEqual(saved[0]["area_override"], 100. + index)
                self.assertTrue(saved[0]["id"])
                self.assertNotEqual(saved[0]["id"], saved[1]["id"])
            bad = drawings()
            bad[0]["area_override"] = -1
            with self.assertRaises(ValueError):
                save_case(Path(folder) / "case_0.json", bad)
            self.assertEqual(load_case(Path(folder) / "case_0.json")[0]["area_override"], 100.)
            remaining = load_case(Path(folder) / "case_0.json")[1:]
            save_case(Path(folder) / "case_0.json", remaining)
            self.assertEqual(len(load_case(Path(folder) / "case_0.json")), 1)

    def test_ui_edits_reach_calculation(self):
        from streamlit.testing.v1 import AppTest
        with patch("streamlit_folium.st_folium", return_value={}):
            app = AppTest.from_file(str(Path(__file__).with_name("solar_energy_1.py")), default_timeout=60)
            app.session_state["drawn_features"] = drawings()
            app.run()
            self.assertFalse(app.exception)
            next(i for i in app.checkbox if i.label == "Use a custom area").check()
            next(i for i in app.number_input if "Area (m" in i.label).set_value(200.)
            next(i for i in app.button if i.label == "Apply area").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["drawn_features"][0]["area_override"], 200.)
            next(i for i in app.button if i.label == "Calculate solar energy").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["polygon_results"][0]["Total Area (m²)"], 200.)
            next(i for i in app.number_input if "Higher roof 1" in i.label).set_value(8.).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["drawn_features"][1]["extra_height"], 8.)
            self.assertIsNotNone(app.session_state["polygon_results"])
            self.assertIsNotNone(app.session_state["map_layers"])

    def test_replace_and_delete_individual_polygons(self):
        from streamlit.testing.v1 import AppTest
        with patch("streamlit_folium.st_folium", return_value={}) as map_component:
            app = AppTest.from_file(str(Path(__file__).with_name("solar_energy_1.py")), default_timeout=60)
            app.session_state["drawn_features"] = drawings()
            app.run()
            old_id = app.session_state["drawn_features"][0]["id"]
            next(i for i in app.button if i.label == "Replace shape").click().run()
            self.assertEqual(app.session_state["replacing_feature_id"], old_id)
            new_geometry = {"type": "Polygon", "coordinates": [[
                [-1.2198, 51.7639], [-1.2196, 51.7639], [-1.2196, 51.7640],
                [-1.2198, 51.7640], [-1.2198, 51.7639],
            ]]}
            map_component.return_value = {"all_drawings": [{"geometry": new_geometry}]}
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["drawn_features"][0]["id"], old_id)
            self.assertEqual(app.session_state["drawn_features"][0]["geometry"], new_geometry)
            self.assertIsNone(app.session_state["replacing_feature_id"])
            map_component.return_value = {}
            next(i for i in app.button if i.label == "Delete").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.session_state["drawn_features"]), 1)
            self.assertEqual(app.session_state["drawn_features"][0]["kind"], "Draw higher roof")


if __name__ == "__main__":
    unittest.main()
