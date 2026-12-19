import streamlit as st
import folium
from branca.element import MacroElement, Template
from folium.plugins import Draw
from streamlit_folium import st_folium
import osmnx as ox
import pandas as pd
from shapely.geometry import shape, mapping
from shapely.ops import unary_union
import warnings
from pyproj import Geod
from pathlib import Path
import json
import subprocess
import sys
from uuid import uuid4
from html import escape
import geopandas as gpd
from building_cache import fetch_coverage, load_buildings, save_buildings
from roof_shadows import (
    ground_shadow_behind,
    panel_shadows,
    raised_ground_shadow,
    roof_height,
)
from case_storage import load_case, save_case, saved_case_center, validate_features
from financial_model import (
    CASE_INPUTS, SCENARIOS, SHADE_PENALTY, SYSTEM_LOSS,
    screening_cash_flows, screening_irr,
)

warnings.filterwarnings("ignore")

# Configure OSMnx to timeout quickly
ox.settings.timeout = 25
DATA_PATH = Path(__file__).resolve().parent / "local_buildings_10km.geojson"
BUILDING_CACHE_PATH = Path(__file__).resolve().parent / "cache" / "buildings"
CASE_PATH = Path(__file__).resolve().parent / "saved_cases"
SHADOW_MODEL_VERSION = "ground-behind-building-v2"
CASE_LOCATIONS = [
    ("Cardross Golf Club", "Main Rd, Cardross, Dumbarton G82 5LB", 55.9615, -4.6486),
    (
        "British Library South West Face",
        "British Library, Boston Spa, Wetherby LS23 7BQ",
        53.9205825,
        -1.3184845,
    ),
    (
        "Tongland Power Station",
        "Tongland Power Station, Dumfries & Galloway DG6 4LT",
        54.859668,
        -4.034442,
    ),
    (
        "British Library B31",
        "British Library, Boston Spa, Wetherby LS23 7BQ",
        53.9184295,
        -1.3241365,
    ),
    (
        "Plymouth Peninsular Dental School",
        "20 Research Way, Plymouth PL6 8BT",
        50.4153595,
        -4.109285,
    ),
]
CASE_BUTTON_LABELS = [
    "Cardross",
    "BL South West",
    "Tongland",
    "BL B31",
    "Plymouth Dental",
]
# Match the extent requested by download_openstreet_data.py.
LOCAL_COVERAGE = ox.utils_geo.bbox_to_poly(
    bbox=ox.utils_geo.bbox_from_point((51.7639, -1.2198), dist=10000)
)


# --- Helper Function for Area Math ---
def calculate_true_area(geom, geod):
    """Safely calculates area for Polygons and MultiPolygons in square meters"""
    if geom.is_empty:
        return 0.0
    if geom.geom_type == "Polygon":
        return abs(geod.geometry_area_perimeter(geom)[0])
    elif geom.geom_type == "MultiPolygon":
        return sum(abs(geod.geometry_area_perimeter(p)[0]) for p in geom.geoms)
    return 0.0


@st.cache_data
def load_local_buildings(data_mtime):
    """Loads the pre-downloaded 10km building dataset into memory"""
    if DATA_PATH.exists():
        return gpd.read_file(DATA_PATH)
    else:
        st.error(
            "Local building data not found! Please run the downloader script first."
        )
        return None


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_api_buildings(polygon_json):
    """Cache buildings including roof tags; bound lookup queueing and retries."""
    try:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("fetch_buildings.py"))],
            input=polygon_json,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=35,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            "Building lookup exceeded 35 seconds. The map server may be busy. "
            "Try again later or calculate a smaller area."
        ) from exc
    if result.returncode:
        print(result.stderr)
        raise RuntimeError("Building lookup failed. Please try again later.")
    features = json.loads(result.stdout)["features"]
    if not features:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    return gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")


# Load the data into memory
local_buildings_gdf = load_local_buildings(
    DATA_PATH.stat().st_mtime_ns if DATA_PATH.exists() else None
)

# --- UI Setup ---
st.set_page_config(layout="wide", page_title="Solar Area & Shadow Calculator")
st.title("☀️ LuxOxford")
st.caption(
    "Place rooftop solar panels, add raised roof sections, and estimate shading, energy and costs."
)

# --- Initialize Session State ---
if "map_center" not in st.session_state:
    st.session_state.map_center = [51.7639, -1.2198]
if "map_zoom" not in st.session_state:  # <--- NEW
    st.session_state.map_zoom = 16
if "polygon_results" not in st.session_state:
    st.session_state.polygon_results = None
if "map_layers" not in st.session_state:
    st.session_state.map_layers = None
if "drawn_features" not in st.session_state:
    st.session_state.drawn_features = []
validate_features(st.session_state.drawn_features)
if "drawing_mode" not in st.session_state:
    st.session_state.drawing_mode = "Draw solar panels"
if "map_epoch" not in st.session_state:
    st.session_state.map_epoch = 0
if "map_view_token" not in st.session_state:
    st.session_state.map_view_token = uuid4().hex
if "selected_case" not in st.session_state:
    st.session_state.selected_case = None
if "building_data_source" not in st.session_state:
    st.session_state.building_data_source = None
if "replacing_feature_id" not in st.session_state:
    st.session_state.replacing_feature_id = None
if "selected_edit_feature_id" not in st.session_state:
    st.session_state.selected_edit_feature_id = None
if "map_edit_selection" not in st.session_state:
    st.session_state.map_edit_selection = None
if "recalculate_on_change" not in st.session_state:
    st.session_state.recalculate_on_change = False
if st.session_state.get("shadow_model_version") != SHADOW_MODEL_VERSION:
    if st.session_state.polygon_results is not None:
        st.session_state.map_layers = None
        st.session_state.polygon_results = None
        st.session_state.recalculate_on_change = any(
            entry["kind"] == "Draw solar panels"
            for entry in st.session_state.drawn_features
        )
        st.session_state.map_epoch += 1
    st.session_state.shadow_model_version = SHADOW_MODEL_VERSION


def remember_drawings(drawings):
    known = {entry["geometry_key"] for entry in st.session_state.drawn_features}
    added = False
    for drawing in drawings or []:
        geometry = drawing.get("geometry", {})
        if geometry.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        geometry_key = json.dumps(geometry, sort_keys=True)
        if geometry_key in known:
            continue
        replacing_id = st.session_state.replacing_feature_id
        replacement = next(
            (
                entry
                for entry in st.session_state.drawn_features
                if entry["id"] == replacing_id
            ),
            None,
        )
        if replacement is not None:
            replacement["geometry"] = geometry
            replacement["geometry_key"] = geometry_key
            if replacement["kind"] == "Draw solar panels":
                replacement["area_override"] = None
            st.session_state.replacing_feature_id = None
            st.session_state.map_epoch += 1
        else:
            st.session_state.drawn_features.append(
                {
                    "id": uuid4().hex,
                    "geometry": geometry,
                    "geometry_key": geometry_key,
                    "kind": st.session_state.drawing_mode,
                    "extra_height": st.session_state.higher_roof_height,
                }
            )
        known.add(geometry_key)
        added = True
    if added:
        invalidate_calculation()
    return added


def remember_vertex_edit(drawings, feature_id):
    """Apply an edited Leaflet polygon to the saved feature with the same ID."""
    if not drawings or len(drawings) != 1 or not feature_id:
        return False
    entry = next(
        (item for item in st.session_state.drawn_features if item["id"] == feature_id),
        None,
    )
    if entry is None:
        return False
    geometry = drawings[0].get("geometry", {})
    if geometry.get("type") != "Polygon":
        return False
    polygon = shape(geometry)
    if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
        st.warning("That edit would make the polygon invalid. Adjust its vertices and save again.")
        return False
    geometry_key = json.dumps(geometry, sort_keys=True)
    if geometry_key == entry["geometry_key"]:
        return False
    entry["geometry"] = geometry
    entry["geometry_key"] = geometry_key
    if entry["kind"] == "Draw solar panels":
        entry["area_override"] = None
    invalidate_calculation()
    st.session_state.map_epoch += 1
    return True


def case_file(case_name):
    index = next(i for i, case in enumerate(CASE_LOCATIONS) if case[0] == case_name)
    return CASE_PATH / f"case_{index + 1}.json"


def save_current_case():
    if st.session_state.selected_case:
        save_case(
            case_file(st.session_state.selected_case[0]),
            st.session_state.drawn_features,
        )


def invalidate_calculation():
    had_results = st.session_state.polygon_results is not None
    st.session_state.map_layers = None
    st.session_state.polygon_results = None
    st.session_state.building_data_source = None
    if had_results and any(
        entry["kind"] == "Draw solar panels"
        for entry in st.session_state.drawn_features
    ):
        st.session_state.recalculate_on_change = True


panel_count = sum(
    entry["kind"] == "Draw solar panels" for entry in st.session_state.drawn_features
)
roof_count = len(st.session_state.drawn_features) - panel_count

map_column, controls_column = st.columns([2.2, 1.4], gap="medium")
with controls_column:
    st.markdown("#### 1. Choose a location")
    case_columns = st.columns(2, gap="small")
    for index, ((case_name, address, latitude, longitude), button_label) in enumerate(
        zip(CASE_LOCATIONS, CASE_BUTTON_LABELS)
    ):
        with case_columns[index % 2]:
            if st.button(
                button_label,
                key=f"case_{case_name}",
                use_container_width=True,
                help=f"{case_name} · {address}",
            ):
                try:
                    save_current_case()
                    saved_features = load_case(case_file(case_name))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    st.error(f"Could not switch saved cases: {exc}")
                    st.stop()
                st.session_state.map_center = saved_case_center(
                    saved_features, (latitude, longitude)
                )
                st.session_state.map_zoom = 19
                st.session_state.map_view_token = uuid4().hex
                st.session_state.selected_case = (case_name, address)
                st.session_state.replacing_feature_id = None
                st.session_state.selected_edit_feature_id = None
                st.session_state.map_layers = None
                st.session_state.polygon_results = None
                st.session_state.building_data_source = None
                st.session_state.drawn_features = saved_features
                st.session_state.recalculate_on_change = any(
                    item["kind"] == "Draw solar panels" for item in saved_features
                )
                st.session_state.map_epoch += 1
                st.rerun()
    if st.session_state.selected_case:
        st.caption(st.session_state.selected_case[1])
    else:
        st.caption("Choose a case or move the map to your own building.")

    base_map = st.selectbox(
        "Map view",
        ["OpenStreetMap", "Satellite View", "Standard Clean View"],
        key="base_map_view",
    )

    st.markdown("#### 2. Draw or edit on the map")
    mode = st.radio(
        "Map mode",
        ["Draw solar panels", "Draw higher roof", "Edit vertices"],
        key="drawing_mode",
    )
    if mode == "Edit vertices":
        st.session_state.replacing_feature_id = None
    if mode == "Draw higher roof":
        st.number_input(
            "Height above the main roof (m)",
            min_value=0.1,
            max_value=100.0,
            value=3.0,
            step=0.5,
            key="higher_roof_height",
        )
    elif "higher_roof_height" not in st.session_state:
        st.session_state.higher_roof_height = 3.0
    if mode == "Edit vertices":
        editable = []
        panel_number = roof_number = 0
        for entry in st.session_state.drawn_features:
            if entry["kind"] == "Draw solar panels":
                panel_number += 1
                label = f"Panel area {panel_number}"
            else:
                roof_number += 1
                label = f"Higher roof {roof_number}"
            if entry["geometry"]["type"] == "Polygon":
                editable.append((entry["id"], label))
        names = dict(editable)
        if editable:
            if st.session_state.selected_edit_feature_id not in names:
                st.session_state.selected_edit_feature_id = editable[0][0]
            st.selectbox(
                "Polygon to edit",
                [feature_id for feature_id, _ in editable],
                format_func=lambda feature_id: names[feature_id],
                key="selected_edit_feature_id",
            )
            st.caption(
                "Click the pencil on the map, drag corners to move them, drag a midpoint "
                "to add a corner, or click a corner to remove it. Click Save in the map toolbar. "
                "Editing a panel resets its custom area."
            )
        else:
            st.info("Draw a polygon first, then return here to edit its vertices.")
    active_edit_id = (
        st.session_state.selected_edit_feature_id if mode == "Edit vertices" else None
    )
    edit_selection = (mode, active_edit_id)
    if st.session_state.map_edit_selection != edit_selection:
        st.session_state.map_edit_selection = edit_selection
        st.session_state.map_epoch += 1
    calculate_clicked = st.button(
        "Calculate solar energy", type="primary", use_container_width=True
    )
    st.caption(
        f"Drawn: {panel_count} panel area(s) · {roof_count} higher roof section(s)"
    )
    if st.session_state.drawn_features:
        with st.expander("Manage saved polygons"):
            st.caption(
                "Edit vertices in the map mode above, or switch to a draw mode to replace a shape. "
                "Roof height changes update shading immediately."
            )
            panel_number = roof_number = 0
            for entry in list(st.session_state.drawn_features):
                feature_id = entry["id"]
                if entry["kind"] == "Draw solar panels":
                    panel_number += 1
                    label = f"Panel area {panel_number}"
                else:
                    roof_number += 1
                    label = f"Higher roof {roof_number}"
                with st.container(border=True):
                    st.markdown(f"**{label}**")
                    if entry["kind"] == "Draw higher roof":
                        height = st.number_input(
                            f"{label}: height above main roof (m)",
                            min_value=0.1,
                            max_value=100.0,
                            value=float(entry["extra_height"]),
                            step=0.5,
                            key=f"roof_height_{feature_id}",
                        )
                        if height != entry["extra_height"]:
                            entry["extra_height"] = height
                            invalidate_calculation()
                            try:
                                save_current_case()
                            except (OSError, ValueError) as exc:
                                st.error(f"Could not save the new height: {exc}")
                                st.stop()
                            st.rerun()
                    else:
                        measured = calculate_true_area(
                            shape(entry["geometry"]), Geod(ellps="WGS84")
                        )
                        with st.form(f"panel_area_{feature_id}"):
                            override = st.checkbox(
                                "Use a custom area",
                                value=entry.get("area_override") is not None,
                            )
                            area = st.number_input(
                                f"Area (m²) — drawn: {measured:.1f}",
                                min_value=0.01,
                                value=max(
                                    0.01, float(entry.get("area_override") or measured)
                                ),
                            )
                            if st.form_submit_button("Apply area"):
                                entry["area_override"] = area if override else None
                                invalidate_calculation()
                                try:
                                    save_current_case()
                                except (OSError, ValueError) as exc:
                                    st.error(f"Could not save the area: {exc}")
                                    st.stop()
                                st.rerun()
                    edit_column, delete_column = st.columns(2)
                    with edit_column:
                        if st.button(
                            "Replace shape",
                            key=f"replace_{feature_id}",
                            use_container_width=True,
                            disabled=mode == "Edit vertices",
                        ):
                            st.session_state.replacing_feature_id = feature_id
                            st.session_state.map_epoch += 1
                            st.rerun()
                    with delete_column:
                        if st.button(
                            "Delete",
                            key=f"delete_{feature_id}",
                            use_container_width=True,
                        ):
                            st.session_state.drawn_features = [
                                item
                                for item in st.session_state.drawn_features
                                if item["id"] != feature_id
                            ]
                            st.session_state.replacing_feature_id = None
                            if feature_id == st.session_state.selected_edit_feature_id:
                                st.session_state.selected_edit_feature_id = None
                            invalidate_calculation()
                            st.session_state.map_epoch += 1
                            try:
                                save_current_case()
                            except (OSError, ValueError) as exc:
                                st.error(
                                    f"Polygon deleted in this session but could not be saved: {exc}"
                                )
                                st.stop()
                            st.rerun()
            if st.session_state.replacing_feature_id:
                if st.button("Cancel replacement", use_container_width=True):
                    st.session_state.replacing_feature_id = None
                    st.session_state.map_epoch += 1
                    st.rerun()
    if st.button(
        "Save case drawings",
        disabled=not st.session_state.selected_case,
        use_container_width=True,
    ):
        try:
            save_current_case()
            st.success("Case drawings saved on this computer.")
        except (OSError, ValueError) as exc:
            st.error(f"Could not save case: {exc}")
    st.caption(
        "New drawings and edits save automatically for the selected case. Case buttons restore them next time."
    )
    if st.button(
        "Clear drawings",
        use_container_width=True,
        disabled=not st.session_state.drawn_features,
    ):
        st.session_state.drawn_features = []
        st.session_state.replacing_feature_id = None
        st.session_state.selected_edit_feature_id = None
        st.session_state.recalculate_on_change = False
        st.session_state.map_layers = None
        st.session_state.polygon_results = None
        st.session_state.building_data_source = None
        st.session_state.map_epoch += 1
        try:
            save_current_case()
        except (OSError, ValueError) as exc:
            st.error(f"Drawings cleared in this session but could not be saved: {exc}")
            st.stop()
        st.rerun()

# --- Map Layout Preserver ---
# Keep the selected base map visible across Streamlit reruns.
m = folium.Map(
    location=st.session_state.map_center,
    zoom_start=st.session_state.map_zoom,
    tiles=None,
    max_zoom=22,
)
folium.TileLayer(
    "OpenStreetMap",
    name="OpenStreetMap",
    show=base_map == "OpenStreetMap",
    max_zoom=22,
    max_native_zoom=19,
).add_to(m)

# Add the Satellite layer, but hide it by default
folium.TileLayer(
    tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attr="Tiles &copy; Esri",
    name="Satellite View",
    show=base_map == "Satellite View",
    control=True,
    max_zoom=22,
    max_native_zoom=19,
).add_to(m)

# Add the Standard Clean view, but hide it by default
folium.TileLayer(
    "cartodbpositron",
    name="Standard Clean View",
    show=base_map == "Standard Clean View",
    control=True,
    max_zoom=22,
    max_native_zoom=20,
).add_to(m)


# Ground shadow silhouettes sit below buildings and panels. Panel shading is
# calculated separately at roof height and drawn above the orange panel areas.
if st.session_state.map_layers:
    fg_paths = folium.FeatureGroup(name="Building shadows", show=True)
    for path in st.session_state.map_layers.get("shadow_paths", []):
        folium.GeoJson(
            path["geom"],
            style_function=lambda x: {
                "color": "#334155",
                "weight": 0.8,
                "fillColor": "#334155",
                "fillOpacity": 0.3,
            },
            tooltip=path["label"],
        ).add_to(fg_paths)
    fg_paths.add_to(m)

    fg_buildings = folium.FeatureGroup(name="Mapped buildings", show=True)
    for b_dict in st.session_state.map_layers["buildings"]:
        height_label = f"Building height (used for shadows): {b_dict['height']:.1f} m"
        roof_tags = b_dict.get("roof", {})
        roof_shape = escape(str(roof_tags.get("roof:shape", "Not mapped")))
        building_tooltip = f"{height_label}<br>Roof shape: {roof_shape}"
        roof_details = "".join(
            f"<br>{escape(key)}: {escape(str(value))}"
            for key, value in sorted(roof_tags.items())
        )
        building_popup = height_label + (
            roof_details or "<br>Roof information: Not mapped"
        )
        folium.GeoJson(
            b_dict["geom"],
            style_function=lambda x: {
                "color": "#0877bd",
                "weight": 3,
                "fillColor": "#38bdf8",
                "fillOpacity": 0.12,
            },
            tooltip=folium.Tooltip(building_tooltip),
            popup=folium.Popup(building_popup, max_width=300),
        ).add_to(fg_buildings)
    fg_buildings.add_to(m)

fg_panels = folium.FeatureGroup(name="Solar panel areas", show=True)
panel_geometries = (
    st.session_state.map_layers["targets"]
    if st.session_state.map_layers
    else [
        entry["geometry"]
        for entry in st.session_state.drawn_features
        if entry["kind"] == "Draw solar panels"
    ]
)
panel_entries = [
    entry
    for entry in st.session_state.drawn_features
    if entry["kind"] == "Draw solar panels"
]
for panel_index, t_geom in enumerate(panel_geometries, start=1):
    is_replacing = (
        panel_index <= len(panel_entries)
        and panel_entries[panel_index - 1]["id"]
        == st.session_state.replacing_feature_id
    )
    if panel_index <= len(panel_entries) and panel_entries[panel_index - 1]["id"] == active_edit_id:
        continue
    folium.GeoJson(
        t_geom,
        style_function=lambda x, selected=is_replacing: {
            "color": "#dc2626" if selected else "#b45309",
            "weight": 4 if selected else 3,
            "fillColor": "#f59e0b",
            "fillOpacity": 0.72,
        },
        tooltip=f"Solar panel area {panel_index}",
    ).add_to(fg_panels)
fg_panels.add_to(m)

fg_raised = folium.FeatureGroup(name="Higher roof sections", show=True)
roof_number = 0
for entry in st.session_state.drawn_features:
    if entry["kind"] != "Draw higher roof":
        continue
    roof_number += 1
    if entry["id"] == active_edit_id:
        continue
    is_replacing = entry["id"] == st.session_state.replacing_feature_id
    folium.GeoJson(
        entry["geometry"],
        style_function=lambda x, selected=is_replacing: {
            "color": "#dc2626" if selected else "#6b21a8",
            "weight": 4 if selected else 3,
            "fillColor": "#a855f7",
            "fillOpacity": 0.62,
        },
        tooltip=f"Raised roof {roof_number}: +{entry['extra_height']:.1f} m above main roof",
    ).add_to(fg_raised)
fg_raised.add_to(m)

if st.session_state.map_layers:
    fg_shaded = folium.FeatureGroup(name="Shade on panels", show=True)
    for s_geom in st.session_state.map_layers["shadows"]:
        folium.GeoJson(
            s_geom,
            style_function=lambda x: {
                "color": "#111827",
                "weight": 1,
                "fillColor": "#111827",
                "fillOpacity": 0.76,
            },
            tooltip="Panel area in shade",
        ).add_to(fg_shaded)
    fg_shaded.add_to(m)

    fg_labels = folium.FeatureGroup(name="Panel numbers", show=True)
    for idx, t_geom in enumerate(panel_geometries):
        centroid = shape(t_geom).centroid
        folium.Marker(
            location=[centroid.y, centroid.x],
            icon=folium.DivIcon(
                html=f"""<div style="font-family: Arial; font-size: 18pt; font-weight: bold; color: white;
                            text-shadow: 2px 2px 4px #000000, -1px -1px 2px #000000; text-align: center;">
                            {idx + 1}</div>""",
                icon_size=(30, 30),
                icon_anchor=(15, 15),
            ),
        ).add_to(fg_labels)
    fg_labels.add_to(m)

edit_entry = next(
    (entry for entry in st.session_state.drawn_features if entry["id"] == active_edit_id),
    None,
)
editable_group = None
if edit_entry is not None:
    editable_group = folium.FeatureGroup(name="Selected polygon to edit", show=True)
    rings = [
        [(latitude, longitude) for longitude, latitude in ring[:-1]]
        for ring in edit_entry["geometry"]["coordinates"]
    ]
    folium.Polygon(
        locations=rings[0] if len(rings) == 1 else rings,
        color="#dc2626",
        weight=4,
        fill_color="#f59e0b" if edit_entry["kind"] == "Draw solar panels" else "#a855f7",
        fill_opacity=0.72,
        tooltip="Selected polygon: click the pencil to edit vertices",
    ).add_to(editable_group)
    editable_group.add_to(m)

draw = Draw(
    feature_group=editable_group,
    draw_options={
        "polyline": False,
        "rectangle": False,
        "circle": False,
        "marker": False,
        "circlemarker": False,
        "polygon": mode != "Edit vertices",
    },
    edit_options={
        "edit": {"selectedPathOptions": {"maintainColor": True}} if edit_entry else False,
        "remove": False,
        "poly": {"allowIntersection": False},
    },
    show_geometry_on_click=False,
)
draw.add_to(m)
folium.LayerControl(position="topright").add_to(m)

# Keep the live Leaflet view in this browser tab. Returning center/zoom from
# st_folium reruns Streamlit on every pan or zoom and interrupts vertex editing.
view_script = MacroElement()
view_script.view_token_json = json.dumps(st.session_state.map_view_token)
view_script._template = Template(
    """
    {% macro script(this, kwargs) %}
        (function () {
            var map = {{ this._parent.get_name() }};
            var storageKey = "luxoxford-map-view";
            var viewToken = {{ this.view_token_json }};
            try {
                var previous = JSON.parse(sessionStorage.getItem(storageKey));
                if (previous && previous.token === viewToken &&
                    Number.isFinite(previous.lat) && Number.isFinite(previous.lng) &&
                    Number.isFinite(previous.zoom)) {
                    map.setView([previous.lat, previous.lng], previous.zoom, {animate: false});
                }
            } catch (error) {
                // Storage can be unavailable in restricted browser contexts.
            }
            function saveView() {
                try {
                    var center = map.getCenter();
                    sessionStorage.setItem(storageKey, JSON.stringify({
                        token: viewToken, lat: center.lat, lng: center.lng,
                        zoom: map.getZoom()
                    }));
                } catch (error) {
                    // The map remains usable even without browser storage.
                }
            }
            map.on("moveend", saveView);
            saveView();

            // A wheel-button press starts browser auto-scroll on Windows.
            // Cancel that default action over the map without affecting wheel zoom.
            function preventMiddleClick(event) {
                if (event.button === 1) {
                    event.preventDefault();
                }
            }
            var mapContainer = map.getContainer();
            mapContainer.addEventListener("pointerdown", preventMiddleClick, true);
            mapContainer.addEventListener("mousedown", preventMiddleClick, true);
            mapContainer.addEventListener("auxclick", preventMiddleClick, true);
        })();
    {% endmacro %}
    """
)
view_script.add_to(m)

with map_column:
    if st.session_state.replacing_feature_id:
        st.warning(
            "Replacing the red-outlined polygon: use the map's polygon tool to draw its new shape, or cancel replacement."
        )
    elif mode == "Edit vertices" and edit_entry is not None:
        st.info("Edit the red-outlined polygon with the pencil icon, then click Save in the map toolbar.")
    elif st.session_state.polygon_results:
        st.success(
            "Calculation complete. Review the shading results below the map, then adjust the energy and cost assumptions."
        )
    elif panel_count:
        st.info(
            "Next: add any higher roof sections, then click **Calculate solar energy**. Each raised section needs its height above the main roof."
        )
    elif mode == "Draw higher roof":
        st.info(
            "Draw the raised roof section with the polygon icon at the top left of the map. Then switch to **Draw solar panels** and mark the panel area."
        )
    elif mode == "Edit vertices":
        st.info("Draw a polygon first, then select it in **Edit vertices** mode.")
    else:
        st.info(
            "Next: draw a solar panel area. Click the polygon icon at the top left of the map, mark the roof corners, then click the first corner to finish."
        )
    output = st_folium(
        m,
        height=500,
        use_container_width=True,
        key=f"main_map_{st.session_state.map_epoch}",
        returned_objects=["all_drawings"],
    )
changed = (
    remember_vertex_edit(output.get("all_drawings"), active_edit_id)
    if mode == "Edit vertices"
    else remember_drawings(output.get("all_drawings"))
)
if changed:
    try:
        save_current_case()
    except (OSError, ValueError) as exc:
        st.error(f"Drawings kept in this session but could not be saved: {exc}")
        st.stop()
    st.rerun()
st.caption(
    "Map key: orange = panels · purple = higher roof · blue outline = mapped building · grey = building shadow on the ground · dark area on orange = panel shade."
)
if st.session_state.map_layers:
    st.caption(
        "Hover over or click a blue building to see its height. Heights use mapped "
        "values where available, otherwise 3 m per storey or a 6 m default."
    )
    if st.session_state.building_data_source:
        st.caption(f"Building data: {st.session_state.building_data_source}.")

# --- Calculation Trigger ---
recalculate_on_change = st.session_state.recalculate_on_change
st.session_state.recalculate_on_change = False
if (
    calculate_clicked or recalculate_on_change
) and not st.session_state.replacing_feature_id:
    all_drawings = st.session_state.drawn_features

    if not any(d["kind"] == "Draw solar panels" for d in all_drawings):
        st.warning("Please draw at least one solar panel polygon on the map first!")
    else:
        status_text = st.empty()

        try:
            # 1. Clean and validate drawn shapes
            status_text.info("⚡ Step 1/4: Optimizing geometries...")
            geod = Geod(ellps="WGS84")
            target_polygons = []
            target_overrides = []

            higher_roofs = []
            for d in all_drawings:
                if d["geometry"]["type"] in ["Polygon", "MultiPolygon"]:
                    geom = shape(d["geometry"])
                    if not geom.is_valid:
                        geom = geom.buffer(0)
                    if geom.is_empty:
                        continue
                    if d["kind"] == "Draw higher roof":
                        higher_roofs.append(
                            {"shape": geom, "extra_height": d["extra_height"]}
                        )
                    else:
                        target_polygons.append(geom)
                        target_overrides.append(d.get("area_override"))

            if not target_polygons:
                st.error(
                    "No valid polygons found. Please ensure you drew a closed shape."
                )
                st.stop()

            # Buffer logic to pull nearby buildings
            unified_targets = unary_union(target_polygons)
            buffered_area = unary_union(
                target_polygons + [roof["shape"] for roof in higher_roofs]
            ).buffer(0.0004)

            # 2. Fetch Buildings (Local First, API Fallback)
            status_text.info("📡 Step 2/4: Fetching building data...")
            buildings = None

            # Attempt 1: Try local data
            if local_buildings_gdf is not None:
                try:
                    indices = local_buildings_gdf.sindex.query(
                        buffered_area, predicate="intersects"
                    )
                    local_match = local_buildings_gdf.iloc[indices].copy()
                    if LOCAL_COVERAGE.covers(buffered_area):
                        buildings = local_match
                        st.session_state.building_data_source = "local Oxford dataset"
                except Exception as e:
                    print(
                        f"Error processing local building data: {e}. Falling back to API."
                    )
                    pass  # If this fails, we just let it fall through to Attempt 2

            # Reuse a saved download when its coverage includes the new drawing.
            if buildings is None:
                buildings = load_buildings(buffered_area, BUILDING_CACHE_PATH)
                if buildings is not None:
                    st.session_state.building_data_source = "saved local download"

            # Download a larger neighborhood once so later panel drawings at
            # the same building can use the saved file without another request.
            if buildings is None:
                status_text.info("📡 Step 2/4: Downloading nearby buildings...")
                try:
                    coverage = fetch_coverage(buffered_area)
                    downloaded = fetch_api_buildings(
                        json.dumps(mapping(coverage), sort_keys=True)
                    )
                except Exception as e:
                    status_text.empty()
                    st.error(str(e))
                    st.info(
                        "Calculation stopped because building and shadow data are unavailable."
                    )
                    st.stop()
                try:
                    save_buildings(coverage, downloaded, BUILDING_CACHE_PATH)
                    st.session_state.building_data_source = "new download saved locally"
                except OSError as exc:
                    st.warning(
                        f"Building data was downloaded but could not be saved: {exc}"
                    )
                    st.session_state.building_data_source = "new download (not saved)"
                buildings = downloaded.loc[
                    downloaded.geometry.intersects(buffered_area)
                ].copy()

            shadow_geometries = []
            shadow_paths = []
            building_data = []
            building_shapes = []

            # 3. Process Shadows
            if buildings is not None and not buildings.empty:
                status_text.info("🏗️ Step 3/4: Generating shadow vectors...")
                buildings["geometry"] = buildings["geometry"].simplify(0.000005)

                def estimate_height(row):
                    if "height" in row and pd.notna(row["height"]):
                        try:
                            return float(str(row["height"]).replace("m", "").strip())
                        except:
                            pass
                    if "building:levels" in row and pd.notna(row["building:levels"]):
                        try:
                            return float(row["building:levels"]) * 3.0
                        except:
                            pass
                    return 6.0

                buildings["estimated_height"] = buildings.apply(estimate_height, axis=1)

                for idx, building in buildings.iterrows():
                    b_geom = building.geometry
                    if b_geom.geom_type not in ["Polygon", "MultiPolygon"]:
                        continue
                    if not b_geom.is_valid:
                        b_geom = b_geom.buffer(0)

                    height = building["estimated_height"]
                    building_shapes.append({"shape": b_geom, "height": height})
                    roof_tags = {
                        key: str(value)
                        for key, value in building.items()
                        if key.startswith("roof:") and pd.notna(value)
                    }
                    building_data.append(
                        {"geom": mapping(b_geom), "height": height, "roof": roof_tags}
                    )

            raised_shapes = []
            for roof in higher_roofs:
                support = max(
                    building_shapes,
                    key=lambda building: roof["shape"]
                    .intersection(building["shape"])
                    .area,
                    default=None,
                )
                if (
                    support is not None
                    and roof["shape"].intersection(support["shape"]).area == 0
                ):
                    support = None
                base_height = support["height"] if support is not None else 6.0
                raised_shapes.append(
                    {
                        "shape": roof["shape"],
                        "height": base_height + roof["extra_height"],
                        "extra_height": roof["extra_height"],
                        "support_shape": (
                            support["shape"] if support is not None else None
                        ),
                        "base_height": base_height,
                    }
                )

            # The main building casts its own ground shadow. A raised part adds
            # ground shade only when its roof-level shadow clears the roof edge.
            for item in building_shapes + raised_shapes:
                if "extra_height" in item:
                    ground_shadow = raised_ground_shadow(
                        item["shape"],
                        item["extra_height"],
                        item["support_shape"],
                        item["base_height"],
                    )
                else:
                    ground_shadow = ground_shadow_behind(item["shape"], item["height"])
                if ground_shadow is None:
                    continue
                visible_shadow = ground_shadow.difference(
                    unary_union([item["shape"], unified_targets])
                )
                if visible_shadow.is_empty:
                    continue
                source = (
                    f"Higher roof (+{item['extra_height']:.1f} m)"
                    if "extra_height" in item
                    else f"Mapped building ({item['height']:.1f} m)"
                )
                shadow_paths.append(
                    {
                        "geom": mapping(visible_shadow),
                        "label": f"Ground shadow from {source}",
                    }
                )

            # 4. Math and Intersections
            status_text.info("🧮 Step 4/4: Computing targeted intersections...")
            results_list = []
            mapped_targets = []

            for idx, poly in enumerate(target_polygons):
                total_area = calculate_true_area(poly, geod)

                panel_height = roof_height(poly, building_shapes, raised_shapes)
                shadowed_geom = panel_shadows(
                    poly, panel_height, building_shapes, raised_shapes
                )
                shadowed_area = calculate_true_area(shadowed_geom, geod)
                if not shadowed_geom.is_empty:
                    shadow_geometries.append(shadowed_geom)

                shadowed_area = min(shadowed_area, total_area)
                if target_overrides[idx] is not None and total_area > 0:
                    shadowed_area *= target_overrides[idx] / total_area
                    total_area = target_overrides[idx]
                clear_area = total_area - shadowed_area
                effective_area = clear_area + shadowed_area * (1 - SHADE_PENALTY)

                results_list.append(
                    {
                        "Include": True,
                        "Polygon ID": f"Polygon {idx + 1}",
                        "Roof height (m)": round(panel_height, 1),
                        "Total Area (m²)": round(total_area, 1),
                        "Clear Area (m²)": round(clear_area, 1),
                        "Shadowed Area (m²)": round(shadowed_area, 1),
                        "Effective Area (m²)": round(effective_area, 1),
                    }
                )
                mapped_targets.append(mapping(poly))

            st.session_state.polygon_results = results_list
            st.session_state.map_layers = {
                "targets": mapped_targets,
                "buildings": building_data,
                "shadows": [mapping(s) for s in shadow_geometries],
                "shadow_paths": shadow_paths,
            }

            status_text.empty()
            st.rerun()

        except Exception as e:
            status_text.empty()
            st.error(f"Calculation Error: {e}")

# --- Display Data Table and Financial Inputs ---
if st.session_state.polygon_results:
    st.markdown("---")
    st.subheader("Shading results")
    summary_left, summary_middle, summary_right = st.columns(3)
    summary_left.metric("Panel areas", len(st.session_state.polygon_results))
    summary_middle.metric(
        "Total panel area",
        f"{sum(row['Total Area (m²)'] for row in st.session_state.polygon_results):,.1f} m²",
    )
    summary_right.metric(
        "Area in shade",
        f"{sum(row['Shadowed Area (m²)'] for row in st.session_state.polygon_results):,.1f} m²",
    )
    st.caption(
        "Select which panel areas to include in the energy and financial estimate."
    )

    df = pd.DataFrame(st.session_state.polygon_results)
    shade_penalty = st.number_input(
        "Output penalty on shaded area (%)", 0.0, 100.0,
        SHADE_PENALTY * 100, step=0.01, format="%.2f",
    ) / 100
    df["Effective Area (m²)"] = (
        df["Total Area (m²)"] - df["Shadowed Area (m²)"] * shade_penalty
    )
    df["Placement Efficiency (%)"] = (
        df["Effective Area (m²)"] / df["Total Area (m²)"] * 100
    ).round(2)

    # Define which columns should be formatted as integers
    numeric_cols = [
        "Total Area (m²)",
        "Clear Area (m²)",
        "Shadowed Area (m²)",
        "Effective Area (m²)",
        "Placement Efficiency (%)",
    ]

    # ---> NEW: Style the dataframe to highlight specific columns <---
    styled_df = (
        df.style.format("{:.0f}", subset=numeric_cols)
        .set_properties(
            **{"background-color": "rgba(255, 99, 71, 0.2)", "color": "black"},
            subset=["Shadowed Area (m²)"],
        )
        .set_properties(
            **{"background-color": "rgba(144, 238, 144, 0.2)", "color": "black"},
            subset=["Clear Area (m²)"],
        )
    )

    # Make the dataframe interactive!
    edited_df = st.data_editor(
        styled_df,
        column_config={
            "Include": st.column_config.CheckboxColumn(
                "Include in Total?",
                help="Check to include this area in the ROI calculations.",
                default=True,
            )
        },
        disabled=[
            "Polygon ID",
            "Total Area (m²)",
            "Clear Area (m²)",
            "Shadowed Area (m²)",
            "Effective Area (m²)",
        ],
        use_container_width=True,
        hide_index=True,
    )

    # Filter the math based on the checkboxes!
    active_polygons = edited_df[edited_df["Include"] == True]
    sum_total_area = active_polygons["Total Area (m²)"].sum()
    sum_shaded_area = active_polygons["Shadowed Area (m²)"].sum()
    sum_effective_area = active_polygons["Effective Area (m²)"].sum()

    st.markdown("---")
    st.markdown("### ⚡ Energy and cost assumptions")

    selected_name = st.session_state.selected_case[0] if st.session_state.selected_case else ""
    default_efficiency, default_irradiance = CASE_INPUTS.get(selected_name, (0.20, 981))
    st.markdown("**Basic Panel & Cost Metrics**")
    col1, col2 = st.columns(2)
    with col1:
        efficiency = st.number_input(
            "Panel Efficiency (%)",
            min_value=0.0,
            max_value=100.0,
            value=default_efficiency * 100,
            step=0.01,
            format="%.4f",
            key=f"module_efficiency_{selected_name}",
            help=(
                "Conversion efficiency of the active solar cells. If using a "
                "panel datasheet's whole-module efficiency, set solar-cell "
                "coverage to 100% to avoid counting inactive area twice."
            ),
        )
    with col2:
        cell_coverage = st.slider(
            "Panel area covered by solar cells (%)",
            min_value=0,
            max_value=100,
            value=100,
            step=1,
            help=(
                "Share of the drawn panel area occupied by active solar cells. "
                "Adjust this for your panel design."
            ),
        )
    st.caption(
        "Using a whole-panel efficiency from a product datasheet? "
        "Set solar-cell coverage to 100%."
    )

    col1, col2 = st.columns(2)
    with col1:
        grid_price = st.slider(
            "Grid Electricity Price (pence/kWh)",
            min_value=5,
            max_value=100,
            value=25,
            step=1,
        )
    with col2:
        capex_per_kwp = st.number_input(
            "Installed cost (£/kWp)", min_value=0.0, value=1000.0, step=50.0
        )

    scenario = st.selectbox("Consumption scenario", list(SCENARIOS), index=1)
    scenario_share, scenario_tariff = SCENARIOS[scenario]
    system_loss = st.number_input("General system correction (%)", 0.0, 100.0,
                                  SYSTEM_LOSS * 100, step=0.1) / 100
    with st.expander("⚙️ Advanced Investor Assumptions (Click to expand)"):
        st.markdown(
            "*(Click on any number in the 'Value' column to edit it. The graph will update instantly!)*"
        )

        # Combined all other variables into the clean data editor
        default_assumptions = pd.DataFrame(
            [
                {
                    "Metric": "Solar Irradiance (kWh/m²/year)",
                    "Value": float(default_irradiance),
                    "Hint": "Average solar energy received per square meter per year.",
                },
                {
                    "Metric": "Time Span (Years)",
                    "Value": 20.0,
                    "Hint": "Total years for the financial projection.",
                },
                {
                    "Metric": "Annual O&M (% of initial investment)",
                    "Value": 1.5,
                    "Hint": "Fixed annual expense, independent of generation.",
                },
                {
                    "Metric": "Discount Rate (%)",
                    "Value": 5.0,
                    "Hint": "Minimum required annual return.",
                },
                {
                    "Metric": "Energy Inflation (%)",
                    "Value": 3.0,
                    "Hint": "Expected annual increase in grid electricity prices.",
                },
                {
                    "Metric": "Panel Degradation (%)",
                    "Value": 0.5,
                    "Hint": "Efficiency lost by the solar panels each year.",
                },
                {
                    "Metric": "Self-Consumption (%)",
                    "Value": scenario_share * 100,
                    "Hint": "Percentage of generation consumed on site.",
                },
                {
                    "Metric": "Export Tariff (p/kWh)",
                    "Value": scenario_tariff * 100,
                    "Hint": "Price paid for selling unused energy back to the grid.",
                },
                {"Metric": "Inverter replacement (% of CAPEX)", "Value": 10.0,
                 "Hint": "One replacement at the end of the selected year."},
                {"Metric": "Inverter replacement year", "Value": 12.0,
                 "Hint": "0 disables the first replacement."},
                {"Metric": "Residual value (% of CAPEX)", "Value": 0.0,
                 "Hint": "Asset value received at the end of the assessment period."},
            ]
        )

        edited_assumptions = st.data_editor(
            default_assumptions,
            key=f"financial_assumptions_{selected_name}_{scenario}",
            column_config={
                "Metric": st.column_config.TextColumn("Assumption", disabled=True),
                "Value": st.column_config.NumberColumn("Value (✎ Edit)", format="%.2f"),
                "Hint": st.column_config.TextColumn(
                    "What does this mean?", disabled=True
                ),
            },
            hide_index=True,
            use_container_width=True,
        )
        second_replacement = st.checkbox("Include a second inverter replacement in year 24")

    # Extract variables from the advanced table
    solar_irradiance = edited_assumptions.loc[0, "Value"]
    years = int(edited_assumptions.loc[1, "Value"])
    om_rate = edited_assumptions.loc[2, "Value"] / 100
    discount_rate = edited_assumptions.loc[3, "Value"] / 100.0
    inflation_rate = edited_assumptions.loc[4, "Value"] / 100.0
    degradation_rate = edited_assumptions.loc[5, "Value"] / 100.0
    self_consumption = edited_assumptions.loc[6, "Value"] / 100.0
    export_tariff = edited_assumptions.loc[7, "Value"]
    replacement_rate = edited_assumptions.loc[8, "Value"] / 100
    replacement_year = int(edited_assumptions.loc[9, "Value"])
    residual_rate = edited_assumptions.loc[10, "Value"] / 100
    if not (1 <= years <= 25 and years == edited_assumptions.loc[1, "Value"]
            and solar_irradiance >= 0 and om_rate >= 0
            and discount_rate > -1 and inflation_rate > -1 and 0 <= degradation_rate <= 1
            and 0 <= self_consumption <= 1 and export_tariff >= 0 and replacement_rate >= 0
            and replacement_year >= 0 and replacement_year == edited_assumptions.loc[9, "Value"]
            and 0 <= residual_rate <= 1):
        st.error("Check the financial assumptions: years must be whole numbers from 1–25, and rates and costs must be in their valid ranges.")
        st.stop()

    # --- INVESTOR-GRADE DCF MATH ENGINE ---
    model_inputs = dict(
        total_area=sum_total_area, shaded_area=sum_shaded_area,
        coverage=cell_coverage / 100, efficiency=efficiency / 100,
        irradiance=solar_irradiance, system_loss=system_loss,
        capex_per_kwp=capex_per_kwp, years=years, om_rate=om_rate,
        discount=discount_rate, growth=inflation_rate, degradation=degradation_rate,
        self_consumption=self_consumption, grid_price=grid_price / 100,
        export_tariff=export_tariff / 100, replacement_rate=replacement_rate,
        replacement_year=replacement_year, residual_rate=residual_rate,
        second_replacement=second_replacement,
    )
    result = screening_cash_flows(**model_inputs, shade_penalty=shade_penalty)
    no_shade = screening_cash_flows(**model_inputs, shade_penalty=0)
    initial_investment = result["initial"]
    net_cell_area = sum_total_area * (cell_coverage / 100.0)
    effective_cell_area = sum_effective_area * (cell_coverage / 100.0)
    base_annual_energy = result["year_one"]

    years_list = list(range(0, years + 1))
    yearly_cash_flows = result["cash_flows"]
    cumulative_dcf = pd.Series(result["discounted"]).cumsum().tolist()
    nominal_cumulative = pd.Series(yearly_cash_flows).cumsum().tolist()
    total_energy_produced = sum(result["energy"])
    dcf_total = result["npv"]
    first_year_savings = yearly_cash_flows[1]
    lcoe_pence_per_kwh = result["lcoe"] * 100 if result["lcoe"] is not None else None

    st.markdown("#### **Placement Results**")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Physical Area", f"{sum_total_area:,.1f} m²")

    placement_eff = (
        (sum_effective_area * 100 / sum_total_area) if sum_total_area > 0 else 0
    )
    m2.metric("Placement Efficiency", f"{placement_eff:.2f}%")
    m3.metric("Year 1 Energy Produced", f"{base_annual_energy:,.0f} kWh")

    m4.metric(
        f"{years}-Year Total Energy Produced", f"{total_energy_produced:,.0f} kWh"
    )
    st.caption(
        f"Solar-cell area: {net_cell_area:,.1f} m² · "
        f"Effective solar-cell area after shading: {effective_cell_area:,.1f} m²"
    )

    st.markdown("#### **Overall Financial Results Summary**")
    m1, m2, m3, m4 = st.columns(4)

    m1.metric("Total Initial Investment", f"£{initial_investment:,.2f}")
    m2.metric("1st Year Net Cash Flow", f"£{first_year_savings:,.2f}")
    m3.metric(f"{years}-Year Net Present Value (NPV)", f"£{dcf_total:,.2f}")

    net_roi = (
        ((dcf_total + initial_investment) / initial_investment * 100) - 100
        if initial_investment > 0
        else 0
    )
    m4.metric(f"{years}-Year Net ROI (%)", f"{net_roi:.2f}%")
    st.caption(f"Mapped capacity: {result['capacity']:,.2f} kWp · Annual O&M: £{initial_investment * om_rate:,.2f}")
    comparison = st.columns(3)
    comparison[0].metric("NPV without shade penalty", f"£{no_shade['npv']:,.0f}")
    comparison[1].metric("NPV lost to shade", f"£{no_shade['npv'] - dcf_total:,.0f}")
    comparison[2].metric("Maximum acceptable investment", f"£{result['ceiling']:,.0f}" if result['ceiling'] is not None else "n.a.")
    full_shade = screening_cash_flows(**{**model_inputs, "shaded_area": sum_total_area},
                                      shade_penalty=shade_penalty)
    npv_delta = no_shade["npv"] - full_shade["npv"]
    break_even_share = no_shade["npv"] / npv_delta if npv_delta > 0 else None
    st.caption(
        f"Break-even shaded share: {break_even_share:.1%}"
        if break_even_share is not None and 0 <= break_even_share <= 1
        else "Break-even shaded share: no crossing between 0% and 100%."
    )
    st.info("Above hurdle" if dcf_total > 0 else "At or below hurdle — investigate cost, layout or yield.")

    payback_year = next((t for t, val in enumerate(cumulative_dcf) if val >= 0), None)

    # --- BIG PAYBACK BANNER (The Risk Test) ---
    if payback_year is not None and payback_year <= 10:
        payback_bg = "#28a745"  # Green
        payback_heading = f"{payback_year} Years"
        payback_text = f"Discounted cumulative cash flow first reaches zero in year {payback_year}."
    else:
        payback_bg = "#dc3545"  # Red
        if payback_year is None:
            payback_heading = "Beyond Range"
            payback_text = f"Discounted cumulative cash flow stays below zero throughout the {years}-year assessment."
        else:
            payback_heading = f"{payback_year} Years"
            payback_text = (
                f"Discounted payback exceeds the 10-year screening guideline."
            )

    st.markdown(
        f"""
        <div style="background-color: {payback_bg}; padding: 5px; border-radius: 10px; text-align: center; margin-top: 25px; margin-bottom: 25px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
            <h3 style="color: white; margin: 0 0 3px 0; font-family: sans-serif;">⏱️ Payback Period (Break-Even)</h3>
            <h2 style="color: white; margin: 0; font-family: sans-serif;">{payback_heading}</h2>
            <hr style="border-color: rgba(255,255,255,0.3); margin: 3px 0;">
            <p style="color: white; font-size: 16px; margin: 0;"><em>{payback_text}</em></p>
        </div>
    """,
        unsafe_allow_html=True,
    )

    # --- BIG IRR BANNER (The Capital Test) ---
    irr_rate = screening_irr(yearly_cash_flows)
    irr_display = f"{irr_rate * 100:.2f}%" if irr_rate is not None else "n.a."

    # We compare the IRR directly against the investor's Discount Rate (Opportunity Cost)
    if irr_rate is None:
        irr_bg = "#64748b"
        irr_text = "IRR is not reported for non-conventional cash flows or when no unique return can be calculated. Use NPV for the screening decision."
    elif irr_rate >= discount_rate:
        irr_bg = "#28a745"  # Green
        irr_text = f"IRR meets the {discount_rate * 100:.2f}% required return. Use NPV as the primary screening measure."
    elif irr_rate > 0:
        irr_bg = "#fd7e14"  # Orange for caution
        irr_text = f"IRR falls below the {discount_rate * 100:.2f}% required return."
    else:
        irr_bg = "#dc3545"  # Red
        irr_text = "The calculated annual return is zero or negative."

    st.markdown(
        f"""
        <div style="background-color: {irr_bg}; padding: 5px; border-radius: 10px; text-align: center; margin-top: 25px; margin-bottom: 25px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
            <h3 style="color: white; margin: 0 0 3px 0; font-family: sans-serif;">📈 Internal Rate of Return (IRR)</h3>
            <h2 style="color: white; margin: 0; font-family: sans-serif;">{irr_display}</h2>
            <hr style="border-color: rgba(255,255,255,0.3); margin: 3px 0;">
            <p style="color: white; font-size: 16px; margin: 0;"><em>{irr_text}</em></p>
        </div>
    """,
        unsafe_allow_html=True,
    )
    positive_pv = sum(max(cf, 0) for cf in result["discounted"])
    negative_pv = -sum(min(cf, 0) for cf in result["discounted"])
    if positive_pv > 0 and negative_pv > 0:
        err = (positive_pv / negative_pv) ** (1 / years) * (1 + discount_rate) - 1
        st.caption(f"External rate of return (ERR): {err:.2%}, using the discount rate for financing and reinvestment.")

    # --- BIG LCOE BANNER (The Efficiency Test) ---
    if lcoe_pence_per_kwh is None:
        lcoe_bg = "#64748b"
        lcoe_text = "LCOE is unavailable when generation is zero."
    elif lcoe_pence_per_kwh < grid_price:
        lcoe_bg = "#28a745"  # Green
        lcoe_text = f"✅ SUCCESS: Your system produces energy at {lcoe_pence_per_kwh:.2f} p/kWh, which is cheaper than buying it from the grid at {grid_price} p/kWh."
    else:
        lcoe_bg = "#dc3545"  # Red
        lcoe_text = f"❌ CAUTION: Your system produces energy at {lcoe_pence_per_kwh:.2f} p/kWh. It is currently cheaper to just buy it from the grid at {grid_price} p/kWh."

    st.markdown(
        f"""
        <div style="background-color: {lcoe_bg}; padding: 5px; border-radius: 10px; text-align: center; margin-top: 25px; margin-bottom: 25px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
            <h3 style="color: white; margin: 0 0 3px 0; font-family: sans-serif;">🏭 Levelized Cost of Energy (LCOE)</h3>
            <h2 style="color: white; margin: 0; font-family: sans-serif;">{f"{lcoe_pence_per_kwh:.2f} pence / kWh" if lcoe_pence_per_kwh is not None else "n.a."}</h2>
            <hr style="border-color: rgba(255,255,255,0.3); margin: 3px 0;">
            <p style="color: white; font-size: 16px; margin: 0;"><em>{lcoe_text}</em></p>
        </div>
    """,
        unsafe_allow_html=True,
    )

    st.markdown("---")
    st.markdown("### 📈 ROI & Break-Even Projection Over Time")
    st.markdown(
        "The chart below starts below zero (reflecting your initial investment) and shows when your solar setup pays for itself."
    )

    chart_data = pd.DataFrame(
        {
            "Year": years_list,
            "Discounted Cumulative Savings (£)": cumulative_dcf,
            "Nominal Cumulative Savings (£)": nominal_cumulative,
        }
    ).set_index("Year")

    st.line_chart(chart_data)
