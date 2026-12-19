"""Editable screening assumptions and cash flows from the capstone methodology."""

SYSTEM_LOSS = 0.03
SHADE_PENALTY = 0.1052
SCENARIOS = {
    "Optimistic": (1.0, 0.15),
    "Realistic": (0.5, 0.075),
    "Pessimistic": (0.3, 0.05),
}

# Whole-module efficiency and irradiance from the benchmark cases.
CASE_INPUTS = {
    "Cardross Golf Club": (30.08 / 155.8, 902),
    "British Library South West Face": (27.56 / 123.5, 986),
    "Tongland Power Station": (94.50 / 426.3, 949),
    "British Library B31": (213.06 / 954.6, 986),
    "Plymouth Peninsular Dental School": (66.74 / 282.9, 1095),
}


def screening_cash_flows(
    total_area, shaded_area, coverage=1, efficiency=0.20, irradiance=981,
    shade_penalty=SHADE_PENALTY, system_loss=SYSTEM_LOSS, capex_per_kwp=1000,
    years=20, om_rate=0.015, discount=0.05, growth=0.03, degradation=0.005,
    self_consumption=0.5, grid_price=0.25, export_tariff=0.075,
    replacement_rate=0.10, replacement_year=12, second_replacement=False,
    residual_rate=0,
):
    capacity = total_area * coverage * efficiency
    initial = capacity * capex_per_kwp
    year_one = (total_area - shaded_area * shade_penalty) * coverage * efficiency * irradiance * (1 - system_loss)
    cash_flows = [-initial]
    energy = [0.0]
    cost_factors = [1.0]
    for year in range(1, years + 1):
        generation = year_one * (1 - degradation) ** (year - 1)
        grid = grid_price * (1 + growth) ** (year - 1)
        revenue = generation * (self_consumption * grid + (1 - self_consumption) * export_tariff)
        replacement = initial * replacement_rate if (
            year == replacement_year or (second_replacement and year == 24)
        ) else 0
        residual = initial * residual_rate if year == years else 0
        costs = initial * om_rate + replacement
        cash_flows.append(revenue - costs + residual)
        energy.append(generation)
        cost_factors.append((om_rate
                             + (replacement_rate if year == replacement_year or
                                (second_replacement and year == 24) else 0)
                             - (residual_rate if year == years else 0))
                            / (1 + discount) ** year)
    discounted = [cf / (1 + discount) ** t for t, cf in enumerate(cash_flows)]
    discounted_energy = sum(e / (1 + discount) ** t for t, e in enumerate(energy))
    npv = sum(discounted)
    # All investment-dependent costs scale with the price being solved for.
    cost_factor = sum(cost_factors)
    ceiling = (npv + initial * cost_factor) / cost_factor if cost_factor > 0 else None
    return {
        "capacity": capacity, "initial": initial, "year_one": year_one,
        "energy": energy, "cash_flows": cash_flows, "discounted": discounted,
        "npv": npv, "ceiling": ceiling,
        "lcoe": initial * cost_factor / discounted_energy if discounted_energy > 0 else None,
    }


def screening_irr(cash_flows):
    """Return IRR only for conventional cash flows with one sign change."""
    signs = [cf > 0 for cf in cash_flows if cf != 0]
    if not signs or signs[0] or sum(a != b for a, b in zip(signs, signs[1:])) != 1:
        return None
    low, high = -0.999, 1.0
    def npv(rate):
        return sum(cf / (1 + rate) ** t for t, cf in enumerate(cash_flows))
    while npv(high) > 0:
        high = high * 2 + 1
    if npv(low) < 0:
        return None
    for _ in range(100):
        mid = (low + high) / 2
        if npv(mid) > 0:
            low = mid
        else:
            high = mid
    return (low + high) / 2
