"""Regression checks for saved cases and editable drawing properties."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from case_storage import load_case, save_case, saved_case_center


def drawings():
    geometry = {"type": "Polygon", "coordinates": [[
        [-1.2199, 51.7639], [-1.2197, 51.7639], [-1.2197, 51.7640],
        [-1.2199, 51.7640], [-1.2199, 51.7639],
    ]]}
    return [dict(geometry=geometry, geometry_key=json.dumps(geometry, sort_keys=True),
                 kind=kind, extra_height=3., area_override=120. if index == 0 else None)
            for index, kind in enumerate(("Draw solar panels", "Draw higher roof"))]


class CaseTests(unittest.TestCase):
    def test_saved_views_center_on_their_panel_drawings(self):
        expected = {
            2: (53.9205825, -1.3184845),
            4: (53.9184295, -1.3241365),
            5: (50.4153595, -4.109285),
        }
        for index, position in expected.items():
            with self.subTest(case=index):
                features = load_case(
                    Path(__file__).parent / "saved_cases" / f"case_{index}.json"
                )
                center = saved_case_center(features, (0, 0))
                self.assertAlmostEqual(center[0], position[0])
                self.assertAlmostEqual(center[1], position[1])
        self.assertEqual(saved_case_center([], (51.0, -1.0)), [51.0, -1.0])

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

    def test_vertex_edits_move_add_and_remove_points(self):
        from streamlit.testing.v1 import AppTest

        with patch("streamlit_folium.st_folium", return_value={}) as map_component, patch(
            "case_storage.save_case"
        ) as saved_case:
            app = AppTest.from_file(str(Path(__file__).with_name("solar_energy_1.py")), default_timeout=60)
            app.session_state["drawn_features"] = drawings()
            app.session_state["drawing_mode"] = "Edit vertices"
            app.session_state["selected_case"] = ("Cardross Golf Club", "Main Rd, Cardross")
            app.run()
            self.assertFalse(app.exception)
            selected = app.session_state["selected_edit_feature_id"]
            self.assertEqual(selected, app.session_state["drawn_features"][0]["id"])
            leaflet_map = map_component.call_args.args[0]
            controls = [child for child in leaflet_map._children.values() if child.__class__.__name__ == "Draw"]
            self.assertEqual(len(controls), 1)
            self.assertIsInstance(controls[0].edit_options["edit"], dict)
            self.assertTrue(controls[0].edit_options["edit"]["selectedPathOptions"]["maintainColor"])
            self.assertFalse(controls[0].draw_options["polygon"])
            self.assertEqual(len(controls[0].feature_group._children), 1)
            rendered_map = leaflet_map.get_root().render()
            self.assertIn("L.Control.Draw", rendered_map)
            self.assertIn("allowIntersection", rendered_map)

            original_roof = app.session_state["drawn_features"][1]["geometry"]
            moved = {"type": "Polygon", "coordinates": [[
                [-1.2199, 51.7639], [-1.2196, 51.7639], [-1.2197, 51.7640],
                [-1.2199, 51.7640], [-1.2199, 51.7639],
            ]]}
            added = {"type": "Polygon", "coordinates": [[
                [-1.2199, 51.7639], [-1.21975, 51.76389], [-1.2196, 51.7639],
                [-1.2197, 51.7640], [-1.2199, 51.7640], [-1.2199, 51.7639],
            ]]}
            for geometry in (moved, added, moved):
                map_component.return_value = {
                    "all_drawings": [{"geometry": geometry}],
                    "center": {"lat": 51.76395, "lng": -1.21975},
                    "zoom": 21,
                }
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["drawn_features"][0]["id"], selected)
                self.assertEqual(app.session_state["drawn_features"][0]["geometry"], geometry)
                self.assertIsNone(app.session_state["drawn_features"][0]["area_override"])
                self.assertEqual(app.session_state["drawn_features"][1]["geometry"], original_roof)
                self.assertEqual(app.session_state["map_center"], [51.76395, -1.21975])
                self.assertEqual(app.session_state["map_zoom"], 21)
                saved_case.assert_not_called()

            invalid = {"type": "Polygon", "coordinates": [[
                [-1.2199, 51.7639], [-1.2197, 51.7640], [-1.2197, 51.7639],
                [-1.2199, 51.7640], [-1.2199, 51.7639],
            ]]}
            map_component.return_value = {"all_drawings": [{"geometry": invalid}]}
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["drawn_features"][0]["geometry"], moved)

    def test_published_case_is_private_and_resettable(self):
        from streamlit.testing.v1 import AppTest
        import geopandas as gpd

        app_path = str(Path(__file__).with_name("solar_energy_1.py"))
        original_path = Path(__file__).parent / "saved_cases" / "case_1.json"
        original_bytes = original_path.read_bytes()
        original = load_case(original_path)
        empty_buildings = gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
        # Use the normal case buttons and drawing controls without network access.
        with patch("streamlit_folium.st_folium", return_value={}), patch(
            "building_cache.load_buildings", return_value=empty_buildings
        ), patch("case_storage.save_case") as writer:
            first = AppTest.from_file(app_path, default_timeout=60).run()
            next(b for b in first.button if b.label == "Cardross").click().run()
            self.assertFalse(first.exception)
            self.assertEqual(first.session_state["drawn_features"], original)
            roof = next(f for f in original if f["kind"] == "Draw higher roof")
            height_input = next(i for i in first.number_input if "Higher roof 1:" in i.label)
            height_input.set_value(float(roof["extra_height"]) + 1).run()
            self.assertFalse(first.exception)
            next(b for b in first.button if b.label == "Delete").click().run()
            self.assertEqual(len(first.session_state["drawn_features"]), len(original) - 1)
            next(b for b in first.button if b.label == "Clear drawings").click().run()
            self.assertEqual(first.session_state["drawn_features"], [])
            self.assertIsNone(first.session_state["polygon_results"])
            next(b for b in first.button if b.label == "BL South West").click().run()
            next(b for b in first.button if b.label == "Cardross").click().run()
            self.assertEqual(first.session_state["drawn_features"], [])

            second = AppTest.from_file(app_path, default_timeout=60).run()
            next(b for b in second.button if b.label == "Cardross").click().run()
            self.assertFalse(second.exception)
            self.assertEqual(second.session_state["drawn_features"], original)

            next(b for b in first.button if b.label == "Reset case").click().run()
            self.assertFalse(first.exception)
            self.assertEqual(first.session_state["drawn_features"], original)
            self.assertIsNotNone(first.session_state["polygon_results"])
            self.assertEqual(original_path.read_bytes(), original_bytes)
            writer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
