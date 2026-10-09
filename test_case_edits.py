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
                self.assertEqual(load_case(Path(folder) / f"case_{index}.json")[0]["area_override"], 100. + index)
            bad = drawings()
            bad[0]["area_override"] = -1
            with self.assertRaises(ValueError):
                save_case(Path(folder) / "case_0.json", bad)
            self.assertEqual(load_case(Path(folder) / "case_0.json")[0]["area_override"], 100.)

    def test_ui_edits_reach_calculation(self):
        from streamlit.testing.v1 import AppTest
        with patch("streamlit_folium.st_folium", return_value={}):
            app = AppTest.from_file(str(Path(__file__).with_name("solar_energy_1.py")), default_timeout=60)
            app.session_state["drawn_features"] = drawings()
            app.run()
            self.assertFalse(app.exception)
            next(i for i in app.number_input if "Polygon 1 area" in i.label).set_value(200.)
            next(i for i in app.number_input if "Raised roof 1" in i.label).set_value(8.)
            next(i for i in app.button if i.label == "Apply changes").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["drawn_features"][0]["area_override"], 200.)
            self.assertEqual(app.session_state["drawn_features"][1]["extra_height"], 8.)
            next(i for i in app.button if i.label == "Calculate solar energy").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["polygon_results"][0]["Total Area (m²)"], 200.)


if __name__ == "__main__":
    unittest.main()
