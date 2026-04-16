import streamlit as st
import folium
from folium.plugins import Draw
from streamlit_folium import st_folium
import osmnx as ox
import pandas as pd
from shapely.geometry import shape, GeometryCollection, mapping
from shapely.affinity import translate
from shapely.ops import unary_union
import warnings
from pyproj import Geod
import os
import geopandas as gpd

warnings.filterwarnings("ignore")

# Configure OSMnx to timeout quickly
ox.settings.timeout = 25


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
def load_local_buildings():
    """Loads the pre-downloaded 10km building dataset into memory"""
    if os.path.exists("local_buildings_10km.geojson"):
        return gpd.read_file("local_buildings_10km.geojson")
    else:
        st.error(
            "Local building data not found! Please run the downloader script first."
        )
        return None


def approximate_irr(cash_flows, iterations=100):
    """
    Approximates the Internal Rate of Return (IRR) using the bisection method.
    cash_flows: List of floats, where index 0 is the initial investment (negative),
                and subsequent indices are the nominal cash flows for each year.
    """
    # If the total nominal return is less than the investment, IRR is guaranteed to be negative.
    if sum(cash_flows) < 0:
        return -1.0  # Placeholder for "total loss" scenarios

    lower_bound = -0.99  # Lowest possible return (losing 99% of value)
    upper_bound = 2.0  # Assuming a max 200% annual return to be safe

    for _ in range(iterations):
        guess_rate = (lower_bound + upper_bound) / 2.0

        # Calculate NPV at the current guessed rate
        npv = 0.0
        for t, cf in enumerate(cash_flows):
            npv += cf / ((1 + guess_rate) ** t)

        # If NPV is positive, our discount rate isn't high enough yet
        if npv > 0:
            lower_bound = guess_rate
        # If NPV is negative, our discount rate is too high
        else:
            upper_bound = guess_rate

    # Return the final converged rate
    return (lower_bound + upper_bound) / 2.0


# Load the data into memory
local_buildings_gdf = load_local_buildings()

# --- UI Setup ---
st.set_page_config(layout="wide", page_title="Solar Area & Shadow Calculator")
st.title("☀️ LuxOxford: Smart Solar ROI & Placement Calculator")
st.markdown(
    """
**How to use this tool:**
1. Select your preferred **Base Map View** (OpenStreetMap is now default).
2. Use the **Polygon Tool** (hexagon icon) to draw your areas.
3. Click **"Calculate Solar Energy"**. Numbers will appear on your drawn polygons to match the table.
4. Adjust your inputs (⚙️ panel efficiency, grid electricity price, panel costs and others) at the bottom.
"""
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

# --- Map Layout Preserver ---
# Initialize the map with OpenStreetMap natively built-in as the base pancake
m = folium.Map(
    location=st.session_state.map_center, zoom_start=18, tiles="OpenStreetMap"
)

# Add the Satellite layer, but hide it by default
folium.TileLayer(
    tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attr="Tiles &copy; Esri",
    name="Satellite View",
    show=False,  # <--- THIS KEEPS IT HIDDEN UNTIL CLICKED
    control=True,
).add_to(m)

# Add the Standard Clean view, but hide it by default
folium.TileLayer(
    "cartodbpositron",
    name="Standard Clean View",
    show=False,  # <--- THIS KEEPS IT HIDDEN UNTIL CLICKED
    control=True,
).add_to(m)


# --- Render Calculated Layers ---
if st.session_state.map_layers:
    fg_target = folium.FeatureGroup(name="Calculated Areas", show=True)

    # Render polygons and their ID numbers
    for idx, t_geom in enumerate(st.session_state.map_layers["targets"]):
        # Draw the orange polygon
        folium.GeoJson(
            t_geom, style_function=lambda x: {"color": "orange", "fillOpacity": 0.5}
        ).add_to(fg_target)

        # Calculate the center point for the label
        poly_shape = shape(t_geom)
        centroid = poly_shape.centroid

        # Add the numbered label on the map
        folium.Marker(
            location=[centroid.y, centroid.x],
            icon=folium.DivIcon(
                html=f"""<div style="font-family: Arial; font-size: 18pt; font-weight: bold; color: white; 
                            text-shadow: 2px 2px 4px #000000, -1px -1px 2px #000000; text-align: center;">
                            {idx + 1}
                         </div>""",
                icon_size=(30, 30),
                icon_anchor=(15, 15),
            ),
        ).add_to(fg_target)

    fg_target.add_to(m)

    fg_buildings = folium.FeatureGroup(name="Buildings", show=True)
    for b_dict in st.session_state.map_layers["buildings"]:
        folium.GeoJson(
            b_dict["geom"],
            style_function=lambda x: {
                "color": "#3498db",
                "weight": 2,
                "fillOpacity": 0.4,
            },
        ).add_to(fg_buildings)
    fg_buildings.add_to(m)

    fg_shadows = folium.FeatureGroup(name="Shadows", show=True)
    for s_geom in st.session_state.map_layers["shadows"]:
        folium.GeoJson(
            s_geom,
            style_function=lambda x: {
                "color": "black",
                "weight": 0,
                "fillOpacity": 0.5,
            },
        ).add_to(fg_shadows)
    fg_shadows.add_to(m)

draw = Draw(
    draw_options={
        "polyline": False,
        "rectangle": False,
        "circle": False,
        "marker": False,
        "circlemarker": False,
        "polygon": True,
    },
    edit_options={"edit": False},
)
draw.add_to(m)
folium.LayerControl(position="topright").add_to(m)

output = st_folium(
    m, width=1000, height=500, key="main_map", returned_objects=["all_drawings"]
)

# --- Calculation Trigger ---
if st.button("Calculate Solar Energy", type="primary"):
    all_drawings = output.get("all_drawings")

    if not all_drawings:
        st.warning("Please draw at least one polygon on the map first!")
    else:
        status_text = st.empty()

        try:
            # 1. Clean and validate drawn shapes
            status_text.info("⚡ Step 1/4: Optimizing geometries...")
            geod = Geod(ellps="WGS84")
            target_polygons = []

            for d in all_drawings:
                if d["geometry"]["type"] in ["Polygon", "MultiPolygon"]:
                    geom = shape(d["geometry"])
                    if not geom.is_valid:
                        geom = geom.buffer(0)
                    target_polygons.append(geom)

            if not target_polygons:
                st.error(
                    "No valid polygons found. Please ensure you drew a closed shape."
                )
                st.stop()

            # Buffer logic to pull nearby buildings
            unified_targets = unary_union(target_polygons)
            buffered_area = unified_targets.buffer(0.0004)

            # 2. Fetch Buildings (Local First, API Fallback)
            status_text.info("📡 Step 2/4: Fetching building data...")
            buildings = None

            # Attempt 1: Try local data
            if local_buildings_gdf is not None:
                try:
                    local_match = local_buildings_gdf[
                        local_buildings_gdf.intersects(buffered_area)
                    ].copy()
                    if not local_match.empty:
                        buildings = local_match
                except Exception as e:
                    print(
                        f"Error processing local building data: {e}. Falling back to API."
                    )
                    pass  # If this fails, we just let it fall through to Attempt 2

            # Attempt 2: If Attempt 1 failed OR returned empty, use Overpass API
            if buildings is None or buildings.empty:
                status_text.info(
                    "📡 Step 2/4: Local data empty/missing. Fetching from API..."
                )
                try:
                    buildings = ox.features_from_polygon(
                        buffered_area, {"building": True}
                    )
                except Exception as e:
                    print(f"Error fetching building data from API: {e}")
                    buildings = None

            shadow_geometries = []
            building_data = []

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
                    y_offset = height * 0.000030
                    x_offset = 0.00000

                    shadow_tip = translate(b_geom, xoff=x_offset, yoff=y_offset)
                    full_shadow_geom = GeometryCollection(
                        [b_geom, shadow_tip]
                    ).convex_hull
                    shadow_geometries.append(full_shadow_geom)
                    building_data.append({"geom": mapping(b_geom), "height": height})

            # 4. Math and Intersections
            status_text.info("🧮 Step 4/4: Computing targeted intersections...")
            results_list = []
            mapped_targets = []

            for idx, poly in enumerate(target_polygons):
                total_area = calculate_true_area(poly, geod)

                relevant_shadows = [s for s in shadow_geometries if s.intersects(poly)]

                if relevant_shadows:
                    try:
                        merged_local_shadows = unary_union(relevant_shadows)
                        shadowed_geom = poly.intersection(merged_local_shadows)
                        shadowed_area = calculate_true_area(shadowed_geom, geod)
                    except Exception:
                        shadowed_area = 0.0
                else:
                    shadowed_area = 0.0

                shadowed_area = min(shadowed_area, total_area)
                clear_area = total_area - shadowed_area
                effective_area = clear_area + (shadowed_area * 0.5)

                results_list.append(
                    {
                        "Include": True,
                        "Polygon ID": f"Polygon {idx + 1}",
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
            }
            st.session_state.map_center = [
                unified_targets.centroid.y,
                unified_targets.centroid.x,
            ]

            status_text.empty()
            st.rerun()

        except Exception as e:
            status_text.empty()
            st.error(f"Calculation Error: {e}")

# --- Display Data Table and Financial Inputs ---
if st.session_state.polygon_results:
    st.markdown("---")
    st.markdown("### 📊 Polygon Breakdown")

    df = pd.DataFrame(st.session_state.polygon_results)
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
            **{
                "background-color": "rgba(255, 99, 71, 0.2)",
            },
            subset=["Shadowed Area (m²)"],
        )
        .set_properties(
            **{
                "background-color": "rgba(144, 238, 144, 0.2)",
            },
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
    sum_effective_area = active_polygons["Effective Area (m²)"].sum()

    st.markdown("---")
    st.markdown("### ⚡ Financial & Energy Projections")

    st.markdown("**Basic Panel & Cost Metrics**")
    # Only 3 simple sliders for the standard user
    col1, col2, col3 = st.columns(3)
    with col1:
        efficiency = st.slider(
            "Panel Efficiency (%)", min_value=10, max_value=40, value=20, step=1
        )
    with col2:
        grid_price = st.slider(
            "Grid Electricity Price (pence/kWh)",
            min_value=5,
            max_value=100,
            value=25,
            step=1,
        )
    with col3:
        panel_cost_m2 = st.slider(
            "Panel Cost (£/m²)", min_value=100, max_value=700, value=200, step=10
        )

    # Hide the complex stuff inside an expander
    with st.expander("⚙️ Advanced Investor Assumptions (Click to expand)"):
        st.markdown(
            "*(Click on any number in the 'Value' column to edit it. The graph will update instantly!)*"
        )

        # Combined all other variables into the clean data editor
        default_assumptions = pd.DataFrame(
            [
                {
                    "Metric": "Solar Irradiance (kWh/m²/year)",
                    "Value": 981.0,
                    "Hint": "Average solar energy received per square meter per year.",
                },
                {
                    "Metric": "Time Span (Years)",
                    "Value": 10.0,
                    "Hint": "Total years for the financial projection.",
                },
                {
                    "Metric": "O&M Costs (pence/kWh)",
                    "Value": 2.0,
                    "Hint": "Operations & Maintenance costs over time.",
                },
                {
                    "Metric": "Discount Rate (%)",
                    "Value": 3.85,
                    "Hint": "Accounts for inflation and the time value of money.",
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
                    "Value": 100.0,
                    "Hint": "Percentage of energy used directly (100% for hospitals).",
                },
                {
                    "Metric": "Export Tariff (p/kWh)",
                    "Value": 15.0,
                    "Hint": "Price paid for selling unused energy back to the grid.",
                },
            ]
        )

        edited_assumptions = st.data_editor(
            default_assumptions,
            column_config={
                "Metric": st.column_config.TextColumn("Assumption", disabled=True),
                "Value": st.column_config.NumberColumn("Value (✎ Edit)", format="%.1f"),
                "Hint": st.column_config.TextColumn(
                    "What does this mean?", disabled=True
                ),
            },
            hide_index=True,
            use_container_width=True,
        )

    # Extract variables from the advanced table
    solar_irradiance = edited_assumptions.loc[0, "Value"]
    years = int(edited_assumptions.loc[1, "Value"])
    om_cost_pence = edited_assumptions.loc[2, "Value"]
    discount_rate = edited_assumptions.loc[3, "Value"] / 100.0
    inflation_rate = edited_assumptions.loc[4, "Value"] / 100.0
    degradation_rate = edited_assumptions.loc[5, "Value"] / 100.0
    self_consumption = edited_assumptions.loc[6, "Value"] / 100.0
    export_tariff = edited_assumptions.loc[7, "Value"]

    # --- INVESTOR-GRADE DCF MATH ENGINE ---
    initial_investment = sum_total_area * panel_cost_m2
    base_annual_energy = sum_effective_area * solar_irradiance * (efficiency / 100.0)

    years_list = list(range(0, years + 1))
    cumulative_dcf = [-initial_investment]
    nominal_cumulative = [-initial_investment]

    current_sum_dcf = -initial_investment
    current_sum_nominal = -initial_investment
    total_energy_produced = 0.0

    # Variables for Levelized Cost of Energy (LCOE)
    npv_costs = initial_investment
    npv_energy = 0.0

    # New list for IRR math
    yearly_cash_flows = [-initial_investment]

    for t in range(1, years + 1):
        # Apply panel degradation
        current_energy = base_annual_energy * ((1 - degradation_rate) ** (t - 1))
        total_energy_produced += current_energy

        # Split energy into used vs sold
        energy_used = current_energy * self_consumption
        energy_sold = current_energy * (1 - self_consumption)

        # Apply inflation to grid prices
        current_grid_price = grid_price * ((1 + inflation_rate) ** (t - 1))

        # Calculate cash generated this year (£) accounting for O&M
        savings_from_use = energy_used * (current_grid_price / 100.0)
        earnings_from_sale = energy_sold * (export_tariff / 100.0)
        maintenance_deduction = current_energy * (om_cost_pence / 100.0)

        total_cash_flow_this_year = (
            savings_from_use + earnings_from_sale - maintenance_deduction
        )
        yearly_cash_flows.append(total_cash_flow_this_year)

        # Discount it back to Present Value
        discounted_cf = total_cash_flow_this_year / ((1 + discount_rate) ** t)

        # Add to cumulative totals
        current_sum_nominal += total_cash_flow_this_year
        nominal_cumulative.append(current_sum_nominal)

        current_sum_dcf += discounted_cf
        cumulative_dcf.append(current_sum_dcf)

        # 1. Discounted Costs for this year
        discounted_om = maintenance_deduction / ((1 + discount_rate) ** t)
        npv_costs += discounted_om

        # 2. Discounted Energy for this year
        discounted_energy = current_energy / ((1 + discount_rate) ** t)
        npv_energy += discounted_energy

    dcf_total = cumulative_dcf[-1] if cumulative_dcf else 0
    first_year_savings = (
        (nominal_cumulative[1] - nominal_cumulative[0])
        if len(nominal_cumulative) > 1
        else 0
    )

    # Calculate final LCOE (converted back to pence for readability)
    lcoe_pence_per_kwh = (npv_costs / npv_energy) * 100 if npv_energy > 0 else 0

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

    st.markdown("#### **Overall Financial Results Summary**")
    m1, m2, m3, m4 = st.columns(4)

    m1.metric("Total Initial Investment", f"£{initial_investment:,.2f}")
    m2.metric("1st Year Cash Savings", f"£{first_year_savings:,.2f}")
    m3.metric(f"{years}-Year Net Present Value (NPV)", f"£{dcf_total:,.2f}")

    net_roi = (
        ((dcf_total + initial_investment) / initial_investment * 100) - 100
        if initial_investment > 0
        else 0
    )
    m4.metric(f"{years}-Year Net ROI (%)", f"{net_roi:.2f}%")

    payback_year = next((t for t, val in enumerate(cumulative_dcf) if val >= 0), None)

    # --- BIG PAYBACK BANNER (The Risk Test) ---
    if payback_year is not None and payback_year <= 10:
        payback_bg = "#28a745"  # Green
        payback_heading = f"{payback_year} Years"
        payback_text = f"✅ FAST RECOVERY: The project pays for itself in {payback_year} years, leaving {years - payback_year} years of pure profit before the project lifespan ends."
    else:
        payback_bg = "#dc3545"  # Red
        if payback_year is None:
            payback_heading = "Beyond Range"
            payback_text = f"❌ NO GO: The system will not break even within the {years}-year lifespan. The upfront cost outweighs the long-term savings."
        else:
            payback_heading = f"{payback_year} Years"
            payback_text = (
                f"❌ HIGH RISK: Taking {payback_year} years to break even is risky."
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

    compound_annual_growth_rate = (
        ((((net_roi / 100) + 1) ** (1 / years)) - 1)
        if (years > 0 and net_roi > -100)
        else 0
    )

    # --- BIG IRR BANNER (The Capital Test) ---
    irr_rate = approximate_irr(yearly_cash_flows)

    # We compare the IRR directly against the investor's Discount Rate (Opportunity Cost)
    if irr_rate >= discount_rate:
        irr_bg = "#28a745"  # Green
        irr_text = f"✅ STRONG YIELD: Your project generates an Internal Rate of Return of {irr_rate * 100:.2f}%. This beats your target bank/discount rate of {discount_rate * 100:.2f}%, meaning this is a smart use of capital."
    elif irr_rate > 0:
        irr_bg = "#fd7e14"  # Orange for caution
        irr_text = f"⚠️ WEAK YIELD: Your project generates an IRR of {irr_rate * 100:.2f}%. Because this is lower than your target bank rate of {discount_rate * 100:.2f}%, you mathematically might be better off leaving your money in the bank."
    else:
        irr_bg = "#dc3545"  # Red
        irr_text = "❌ NEGATIVE YIELD: This project will never recover its costs over the given timeframe. It operates at a fundamental loss."

    st.markdown(
        f"""
        <div style="background-color: {irr_bg}; padding: 5px; border-radius: 10px; text-align: center; margin-top: 25px; margin-bottom: 25px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
            <h3 style="color: white; margin: 0 0 3px 0; font-family: sans-serif;">📈 Internal Rate of Return (IRR)</h3>
            <h2 style="color: white; margin: 0; font-family: sans-serif;">{irr_rate * 100:.2f}%</h2>
            <hr style="border-color: rgba(255,255,255,0.3); margin: 3px 0;">
            <p style="color: white; font-size: 16px; margin: 0;"><em>{irr_text}</em></p>
        </div>
    """,
        unsafe_allow_html=True,
    )

    # --- BIG LCOE BANNER (The Efficiency Test) ---
    if lcoe_pence_per_kwh < grid_price:
        lcoe_bg = "#28a745"  # Green
        lcoe_text = f"✅ SUCCESS: Your system produces energy at {lcoe_pence_per_kwh:.2f} p/kWh, which is cheaper than buying it from the grid at {grid_price} p/kWh."
    else:
        lcoe_bg = "#dc3545"  # Red
        lcoe_text = f"❌ CAUTION: Your system produces energy at {lcoe_pence_per_kwh:.2f} p/kWh. It is currently cheaper to just buy it from the grid at {grid_price} p/kWh."

    st.markdown(
        f"""
        <div style="background-color: {lcoe_bg}; padding: 5px; border-radius: 10px; text-align: center; margin-top: 25px; margin-bottom: 25px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
            <h3 style="color: white; margin: 0 0 3px 0; font-family: sans-serif;">🏭 Levelized Cost of Energy (LCOE)</h3>
            <h2 style="color: white; margin: 0; font-family: sans-serif;">{lcoe_pence_per_kwh:.2f} pence / kWh</h2>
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
