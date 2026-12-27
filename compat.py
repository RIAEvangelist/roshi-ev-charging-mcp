"""EV Vehicle Compatibility, Range Physics, Charge Curves, Amenities & Corridor Geometry Engine."""

from __future__ import annotations

import math
from typing import Any

import httpx

EARTH_RADIUS_MILES = 3958.7613
OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving"
USER_AGENT = "Roshi-EV-Charging-MCP/0.1 (local-first-ev-routing)"

# Real-world EV profiles with battery usable kWh, EPA range, aero/cold sensitivity,
# and piecewise DC fast-charging power curve points [(soc_pct, max_kw), ...].
VEHICLE_PROFILES: dict[str, dict[str, Any]] = {
    "vw_id_buzz_2025": {
        "display_name": "2025 Volkswagen ID. Buzz (US LWB — RWD/AWD)",
        "native_port": "CCS1",
        "charge_port_location": "rear_passenger",
        "has_nacs_adapter": True,
        "tesla_nacs_partner_access": True,
        "max_dc_kw": 200,
        "battery_kwh": 91.0,
        "usable_battery_kwh": 86.0,
        "epa_range_miles": 234.0,
        "highway_65_mi_per_kwh": 2.48,
        "aero_drag_factor": 1.18,
        "cold_loss_factor": 1.08,
        "heat_pump": False,
        "plug_and_charge_networks": ["Electrify America"],
        "charge_curve_kw": [
            (0, 140), (10, 190), (20, 198), (30, 195), (40, 178),
            (50, 152), (60, 128), (70, 105), (80, 82), (90, 48), (100, 18),
        ],
        "notes": (
            "91 kWh gross / 86 kWh usable, peak 200 kW (~26 min 10-80%), native CCS1 + approved "
            "NACS-to-CCS adapter for Tesla V3/V4 Open-to-NACS & Magic Dock. Rear-passenger port means "
            "V3 short-cable Tesla sites may require careful stall positioning; V4 long cables are effortless."
        ),
    },
    "vw_id_buzz_2025_awd": {
        "display_name": "2025 Volkswagen ID. Buzz 4MOTION (AWD)",
        "native_port": "CCS1",
        "charge_port_location": "rear_passenger",
        "has_nacs_adapter": True,
        "tesla_nacs_partner_access": True,
        "max_dc_kw": 200,
        "battery_kwh": 91.0,
        "usable_battery_kwh": 86.0,
        "epa_range_miles": 231.0,
        "highway_65_mi_per_kwh": 2.42,
        "aero_drag_factor": 1.18,
        "cold_loss_factor": 1.08,
        "heat_pump": False,
        "plug_and_charge_networks": ["Electrify America"],
        "charge_curve_kw": [
            (0, 140), (10, 190), (20, 198), (30, 195), (40, 178),
            (50, 152), (60, 128), (70, 105), (80, 82), (90, 48), (100, 18),
        ],
        "notes": "US LWB 4MOTION AWD (~231 mi EPA). Same 91/86 kWh pack and 200 kW curve as RWD.",
    },
    "ccs1_no_adapter": {
        "display_name": "CCS1 EV (No NACS Adapter)",
        "native_port": "CCS1",
        "charge_port_location": "side",
        "has_nacs_adapter": False,
        "tesla_nacs_partner_access": False,
        "max_dc_kw": 250,
        "battery_kwh": 82.0,
        "usable_battery_kwh": 77.0,
        "epa_range_miles": 260.0,
        "highway_65_mi_per_kwh": 3.05,
        "aero_drag_factor": 1.0,
        "cold_loss_factor": 1.0,
        "heat_pump": True,
        "plug_and_charge_networks": [],
        "charge_curve_kw": [
            (0, 160), (10, 220), (30, 200), (50, 155), (70, 110), (80, 75), (90, 42), (100, 15),
        ],
        "notes": "Requires native CCS1 or Tesla Magic Dock (built-in CCS adapter).",
    },
    "nacs_partner_ev": {
        "display_name": "NACS Partner EV (Native NACS or Adapter)",
        "native_port": "NACS",
        "charge_port_location": "side",
        "has_nacs_adapter": True,
        "tesla_nacs_partner_access": True,
        "max_dc_kw": 250,
        "battery_kwh": 85.0,
        "usable_battery_kwh": 80.0,
        "epa_range_miles": 290.0,
        "highway_65_mi_per_kwh": 3.25,
        "aero_drag_factor": 0.96,
        "cold_loss_factor": 0.96,
        "heat_pump": True,
        "plug_and_charge_networks": [],
        "charge_curve_kw": [
            (0, 180), (10, 240), (30, 210), (50, 160), (70, 105), (80, 72), (90, 38), (100, 14),
        ],
        "notes": "Works on CCS1 (with adapter), public NACS, Tesla Magic Dock, and Tesla V3/V4 Open-to-NACS.",
    },
    "tesla_vehicle": {
        "display_name": "Tesla Vehicle (All Superchargers)",
        "native_port": "NACS",
        "charge_port_location": "rear_driver",
        "has_nacs_adapter": True,
        "tesla_nacs_partner_access": True,
        "tesla_native": True,
        "max_dc_kw": 250,
        "battery_kwh": 81.0,
        "usable_battery_kwh": 75.0,
        "epa_range_miles": 310.0,
        "highway_65_mi_per_kwh": 3.70,
        "aero_drag_factor": 0.85,
        "cold_loss_factor": 0.92,
        "heat_pump": True,
        "plug_and_charge_networks": ["Tesla Supercharger"],
        "charge_curve_kw": [
            (0, 190), (10, 250), (25, 220), (45, 160), (65, 108), (80, 62), (90, 36), (100, 12),
        ],
        "notes": "Works on all Tesla Superchargers (V2/V3/V4) plus CCS1 via CCS adapter.",
    },
    "chademo_ev": {
        "display_name": "CHAdeMO EV (e.g. Nissan LEAF)",
        "native_port": "CHADEMO",
        "charge_port_location": "front",
        "has_nacs_adapter": False,
        "tesla_nacs_partner_access": False,
        "max_dc_kw": 100,
        "battery_kwh": 62.0,
        "usable_battery_kwh": 59.0,
        "epa_range_miles": 212.0,
        "highway_65_mi_per_kwh": 3.20,
        "aero_drag_factor": 1.02,
        "cold_loss_factor": 1.05,
        "heat_pump": True,
        "plug_and_charge_networks": [],
        "charge_curve_kw": [
            (0, 75), (10, 92), (30, 82), (50, 65), (70, 48), (80, 32), (90, 20), (100, 10),
        ],
        "notes": "Requires CHAdeMO DC fast connector.",
    },
}


def resolve_vehicle_profile(vehicle: str | None) -> tuple[str, dict[str, Any]]:
    key = (vehicle or "vw_id_buzz_2025").strip().lower().replace("-", "_").replace(" ", "_")
    if "awd" in key or "4motion" in key or "pro_s_plus_awd" in key:
        if "buzz" in key or "vw" in key:
            return "vw_id_buzz_2025_awd", VEHICLE_PROFILES["vw_id_buzz_2025_awd"]
    if "buzz" in key or "vw" in key or "herbie" in key or "id4" in key or "id_4" in key:
        return "vw_id_buzz_2025", VEHICLE_PROFILES["vw_id_buzz_2025"]
    if "tesla" in key:
        return "tesla_vehicle", VEHICLE_PROFILES["tesla_vehicle"]
    if "chademo" in key or "leaf" in key:
        return "chademo_ev", VEHICLE_PROFILES["chademo_ev"]
    if "no_adapter" in key or "ccs_only" in key:
        return "ccs1_no_adapter", VEHICLE_PROFILES["ccs1_no_adapter"]
    if key in VEHICLE_PROFILES:
        return key, VEHICLE_PROFILES[key]
    return "vw_id_buzz_2025", VEHICLE_PROFILES["vw_id_buzz_2025"]


def _interp_curve(curve: list[tuple[float, float]], soc: float) -> float:
    s = max(0.0, min(100.0, float(soc)))
    if not curve:
        return 100.0
    if s <= curve[0][0]:
        return float(curve[0][1])
    if s >= curve[-1][0]:
        return float(curve[-1][1])
    for i in range(len(curve) - 1):
        x0, y0 = curve[i]
        x1, y1 = curve[i + 1]
        if x0 <= s <= x1:
            t = (s - x0) / max(1e-9, x1 - x0)
            return float(y0 + t * (y1 - y0))
    return float(curve[-1][1])


def estimate_charge_minutes(
    vehicle: str | None,
    from_soc_pct: float,
    to_soc_pct: float,
    charger_kw: int | float = 200,
    *,
    temp_f: float = 65.0,
) -> dict[str, Any]:
    """Integrate piecewise vehicle DC charge curve capped by `charger_kw` (with cold-battery derate)."""
    key, prof = resolve_vehicle_profile(vehicle)
    s0 = max(0.0, min(100.0, float(from_soc_pct)))
    s1 = max(s0, min(100.0, float(to_soc_pct)))
    usable = float(prof.get("usable_battery_kwh", 86.0))
    cap_kw = max(25.0, min(float(charger_kw or prof.get("max_dc_kw", 150)), float(prof.get("max_dc_kw", 200))))
    # Mild cold-battery derate when un-preconditioned in freezing temperatures
    cold_derate = 1.0
    if temp_f < 40.0:
        cold_derate = max(0.72, 1.0 - (40.0 - float(temp_f)) * 0.008)
    curve = prof.get("charge_curve_kw") or [(0, 150), (80, 75), (100, 15)]

    kwh_added = usable * ((s1 - s0) / 100.0)
    if kwh_added <= 0.01:
        return {
            "vehicle_profile": key,
            "from_soc": round(s0, 1),
            "to_soc": round(s1, 1),
            "charger_kw": int(round(cap_kw)),
            "kwh_added": 0.0,
            "avg_kw": 0.0,
            "minutes": 0,
        }

    # 1%-step trapezoidal integration accounting for ~6% DC-to-pack thermal loss
    total_hours = 0.0
    step = 1.0
    cur = s0
    while cur < s1:
        nxt = min(s1, cur + step)
        mid = 0.5 * (cur + nxt)
        step_kwh = usable * ((nxt - cur) / 100.0) * 1.06
        pw = max(12.0, min(cap_kw, _interp_curve(curve, mid) * cold_derate))
        total_hours += step_kwh / pw
        cur = nxt

    minutes = int(round(total_hours * 60.0))
    avg_kw = (kwh_added / total_hours) if total_hours > 0 else 0.0
    return {
        "vehicle_profile": key,
        "from_soc": round(s0, 1),
        "to_soc": round(s1, 1),
        "charger_kw": int(round(charger_kw or cap_kw)),
        "effective_max_kw": int(round(cap_kw * cold_derate)),
        "kwh_added": round(kwh_added, 1),
        "avg_kw": round(avg_kw, 1),
        "minutes": max(1, minutes),
        "cold_charge_derate_pct": round((1.0 - cold_derate) * 100.0, 1),
    }


def estimate_vehicle_range(
    vehicle: str | None = "vw_id_buzz_2025",
    *,
    speed_mph: float = 70.0,
    temp_f: float = 65.0,
    start_soc: float = 80.0,
    min_arrival_soc: float = 10.0,
    headwind_mph: float = 0.0,
    wet_or_snow: bool = False,
) -> dict[str, Any]:
    """Compute real-world highway mi/kWh and usable leg distance adjusted for speed & cold weather."""
    key, prof = resolve_vehicle_profile(vehicle)
    usable = float(prof.get("usable_battery_kwh", 86.0))
    base_65 = float(prof.get("highway_65_mi_per_kwh", 2.48))
    aero = float(prof.get("aero_drag_factor", 1.0))
    cold_f = float(prof.get("cold_loss_factor", 1.0))
    has_hp = bool(prof.get("heat_pump", False))

    eff_speed = max(25.0, float(speed_mph) + max(-25.0, min(40.0, float(headwind_mph))))
    # Speed penalty relative to 65 mph (taller vans suffer steeper aero drag above 65 mph)
    if eff_speed > 65.0:
        ratio = eff_speed / 65.0
        speed_mult = 1.0 / (1.0 + aero * 0.85 * ((ratio ** 2) - 1.0))
    else:
        ratio = max(0.55, eff_speed / 65.0)
        speed_mult = min(1.22, 1.0 + (1.0 - ratio) * 0.42)

    # Ambient temperature multiplier (65°F optimal; 27°F winter highway ~19-24% loss for ID. Buzz)
    t = float(temp_f)
    if t >= 65.0:
        if t > 85.0:
            temp_mult = max(0.88, 1.0 - (t - 85.0) * 0.004)
        else:
            temp_mult = 1.0
    else:
        drop = 65.0 - t
        # Non-heat-pump resistive cabin heater uses more energy below 45°F
        rate = 0.0044 if has_hp else 0.0058
        if t < 35.0:
            rate += 0.0014 if not has_hp else 0.0008
        temp_mult = max(0.56, 1.0 - (drop * rate * cold_f))

    surface_mult = 0.92 if wet_or_snow else 1.0
    mi_per_kwh = max(0.9, base_65 * speed_mult * temp_mult * surface_mult)
    full_range = usable * mi_per_kwh
    usable_soc = max(0.0, float(start_soc) - float(min_arrival_soc))
    usable_leg = full_range * (usable_soc / 100.0)
    charge_10_80 = estimate_charge_minutes(key, 10, 80, prof.get("max_dc_kw", 200), temp_f=t)

    return {
        "vehicle_profile": key,
        "display_name": prof["display_name"],
        "battery_kwh_gross": float(prof.get("battery_kwh", usable)),
        "battery_kwh_usable": usable,
        "speed_mph": round(float(speed_mph), 1),
        "temp_f": round(t, 1),
        "headwind_mph": round(float(headwind_mph), 1),
        "wet_or_snow": bool(wet_or_snow),
        "mi_per_kwh": round(mi_per_kwh, 2),
        "wh_per_mile": int(round(1000.0 / mi_per_kwh)),
        "full_range_100_to_0_miles": round(full_range, 1),
        "start_soc": round(float(start_soc), 1),
        "min_arrival_soc": round(float(min_arrival_soc), 1),
        "usable_leg_miles": round(usable_leg, 1),
        "speed_penalty_pct": round((1.0 - speed_mult) * 100.0, 1),
        "winter_or_temp_penalty_pct": round((1.0 - temp_mult) * 100.0, 1),
        "surface_penalty_pct": round((1.0 - surface_mult) * 100.0, 1),
        "estimated_charge_10_80_min": charge_10_80["minutes"],
        "charge_curve_notes": prof.get("notes", ""),
    }


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def project_point(lat: float, lon: float, bearing_deg: float, distance_miles: float) -> tuple[float, float]:
    d = distance_miles / EARTH_RADIUS_MILES
    brg = math.radians(bearing_deg % 360.0)
    lat1 = math.radians(lat)
    lon1 = math.radians(lon)
    lat2 = math.asin(
        max(-1.0, min(1.0, math.sin(lat1) * math.cos(d) + math.cos(lat1) * math.sin(d) * math.cos(brg)))
    )
    lon2 = lon1 + math.atan2(
        math.sin(brg) * math.sin(d) * math.cos(lat1),
        math.cos(d) - math.sin(lat1) * math.sin(lat2),
    )
    lon_deg = (math.degrees(lon2) + 540.0) % 360.0 - 180.0
    return math.degrees(lat2), lon_deg


def normalize_route_coords(
    route_coords: list[Any] | None,
    ref_lat: float,
    ref_lon: float,
) -> list[tuple[float, float]]:
    if not route_coords or len(route_coords) < 2:
        return []
    pairs: list[tuple[float, float]] = []
    for pt in route_coords:
        if isinstance(pt, dict):
            a = pt.get("lat", pt.get("latitude"))
            b = pt.get("lon", pt.get("lng", pt.get("longitude")))
            if a is not None and b is not None:
                pairs.append((float(a), float(b)))
        elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
            pairs.append((float(pt[0]), float(pt[1])))
    if len(pairs) < 2:
        return []
    if isinstance(route_coords[0], dict):
        return pairs
    if any(abs(p[0]) > 90.0 for p in pairs[: min(20, len(pairs))]):
        return [(p[1], p[0]) for p in pairs]
    if any(abs(p[1]) > 90.0 for p in pairs[: min(20, len(pairs))]):
        return pairs
    stride = max(1, len(pairs) // 40)
    sample = pairs[::stride]
    d_latlon = min(haversine_miles(ref_lat, ref_lon, p[0], p[1]) for p in sample)
    d_lonlat = min(haversine_miles(ref_lat, ref_lon, p[1], p[0]) for p in sample)
    if d_lonlat + 1.0 < d_latlon:
        return [(p[1], p[0]) for p in pairs]
    return pairs


def build_cumulative_miles(coords: list[tuple[float, float]]) -> list[float]:
    cum = [0.0]
    for i in range(1, len(coords)):
        cum.append(cum[-1] + haversine_miles(coords[i - 1][0], coords[i - 1][1], coords[i][0], coords[i][1]))
    return cum


def closest_point_on_polyline(
    lat: float,
    lon: float,
    coords: list[tuple[float, float]],
    cum: list[float],
    start_idx: int = 0,
) -> tuple[float, float, int]:
    best_dist = float("inf")
    best_mile = cum[start_idx]
    best_idx = start_idx
    for i in range(start_idx, len(coords) - 1):
        a, b = coords[i], coords[i + 1]
        if best_dist < 50.0:
            margin = (best_dist / 55.0) + 0.08
            if lat < min(a[0], b[0]) - margin or lat > max(a[0], b[0]) + margin:
                continue
            if lon < min(a[1], b[1]) - margin * 1.4 or lon > max(a[1], b[1]) + margin * 1.4:
                continue
        cos_lat = max(0.05, math.cos(math.radians((a[0] + b[0]) * 0.5)))
        mi_lat = 69.047
        mi_lon = 69.047 * cos_lat
        bx = (b[1] - a[1]) * mi_lon
        by = (b[0] - a[0]) * mi_lat
        px = (lon - a[1]) * mi_lon
        py = (lat - a[0]) * mi_lat
        seg_sq = bx * bx + by * by
        if seg_sq < 1e-10:
            d = haversine_miles(lat, lon, a[0], a[1])
            m = cum[i]
        else:
            t = max(0.0, min(1.0, (px * bx + py * by) / seg_sq))
            d = math.hypot(px - t * bx, py - t * by)
            m = cum[i] + t * (cum[i + 1] - cum[i])
        if d < best_dist:
            best_dist = d
            best_mile = m
            best_idx = i
    return best_dist, best_mile, best_idx


def point_at_route_mile(
    coords: list[tuple[float, float]],
    cum: list[float],
    target_mile: float,
) -> tuple[float, float]:
    if not coords:
        return (0.0, 0.0)
    if target_mile <= cum[0]:
        return coords[0]
    if target_mile >= cum[-1]:
        return coords[-1]
    lo, hi = 0, len(cum) - 1
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if cum[mid] <= target_mile:
            lo = mid
        else:
            hi = mid
    seg_len = max(1e-9, cum[lo + 1] - cum[lo])
    frac = (target_mile - cum[lo]) / seg_len
    return (
        coords[lo][0] + frac * (coords[lo + 1][0] - coords[lo][0]),
        coords[lo][1] + frac * (coords[lo + 1][1] - coords[lo][1]),
    )


async def project_osrm_corridor(
    lat: float,
    lon: float,
    heading_deg: float,
    min_route_miles: float,
    vault: Any | None = None,
) -> tuple[list[tuple[float, float]], str]:
    """Return (polyline_coords, source_tag) following real highways via OSRM with straight fallback."""
    proj_dist = max(min_route_miles, 115.0)
    cache_key = (
        f"osrm:{round(lat, 2):.2f}:{round(lon, 2):.2f}:"
        f"{int(round(heading_deg / 5.0) * 5) % 360}:{int(math.ceil(proj_dist / 25.0) * 25)}"
    )
    if vault is not None:
        cached = vault.get_route_cache(cache_key)
        if cached and len(cached) >= 2:
            return cached, "osrm_heading_cached"

    dest_lat, dest_lon = project_point(lat, lon, heading_deg, proj_dist)
    url = f"{OSRM_ROUTE_URL}/{lon:.5f},{lat:.5f};{dest_lon:.5f},{dest_lat:.5f}"
    try:
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=7.5) as client:
            resp = await client.get(url, params={"overview": "full", "geometries": "geojson"})
            resp.raise_for_status()
            routes = resp.json().get("routes") or []
            if routes:
                rt = routes[0]
                dist_mi = float(rt.get("distance", 0.0)) / 1609.344
                if 1.0 < dist_mi <= proj_dist * 2.1:
                    coords = [(float(c[1]), float(c[0])) for c in rt["geometry"]["coordinates"]]
                    if len(coords) >= 2:
                        if vault is not None:
                            vault.put_route_cache(cache_key, coords)
                        return coords, "osrm_heading"
    except Exception:
        pass

    steps = 24
    return (
        [(lat, lon)] + [project_point(lat, lon, heading_deg, proj_dist * (i / steps)) for i in range(1, steps + 1)],
        "heading_straight_fallback",
    )


def normalize_network_name(raw_network: str, station_name: str = "") -> str:
    net = (raw_network or "").strip()
    low = f"{net} {station_name}".lower()
    if "tesla" in low or "supercharger" in low:
        return "Tesla Supercharger"
    if "electrify america" in low or "electrify canada" in low:
        return "Electrify America"
    if "pilot" in low or "flying j" in low:
        return "EVgo / Pilot Flying J"
    if "evgo" in low or "gm energy" in low:
        return "EVgo"
    if "ionna" in low:
        return "IONNA"
    if "rivian" in low:
        return "Rivian Adventure Network"
    if "chargepoint" in low:
        return "ChargePoint"
    if "shell recharge" in low or "greenlots" in low:
        return "Shell Recharge"
    if "bp pulse" in low or "bppulse" in low:
        return "bp pulse"
    if "francis" in low:
        return "Francis Energy"
    if "mercedes" in low:
        return "Mercedes-Benz High-Power"
    if net and net.lower() not in ("non-networked", "unknown", "none"):
        return net
    return "Public DC Fast"


def infer_station_amenities(station: dict[str, Any]) -> tuple[list[str], str]:
    """Extract explicit OSM/vendor amenities or transparently tag metadata-inferred travel amenities."""
    explicit = [str(a).strip().lower() for a in (station.get("amenities") or []) if str(a).strip()]
    provenance = str(station.get("amenity_provenance") or "")
    tags_set = set(explicit)

    blob = " ".join(
        str(station.get(k) or "")
        for k in ("name", "network", "facility_type", "address", "access_days_time", "usage_notes")
    ).lower()

    if any(k in blob for k in ("pilot", "flying j", "love's", "loves", "ta travel", "buckee", "buc-ee", "sheetz", "wawa", "maverik", "quiktrip", "racetrac", "travel center")):
        tags_set.update(("restrooms", "coffee", "food", "24h"))
        if any(k in blob for k in ("pilot", "flying j", "love's", "loves", "ionna")):
            tags_set.update(("pull_through", "covered"))
        provenance = provenance or "metadata_inferred"
    if "ionna" in blob:
        tags_set.update(("covered", "restrooms", "coffee", "food"))
        provenance = provenance or "metadata_inferred"
    if any(k in blob for k in ("walmart", "target", "meijer", "costco", "hy-vee", "fred meyer", "safeway")):
        tags_set.update(("restrooms", "food"))
        provenance = provenance or "metadata_inferred"
    if any(k in blob for k in ("starbucks", "coffee", "panera", "dunkin")):
        tags_set.update(("coffee", "restrooms"))
        provenance = provenance or "metadata_inferred"
    if "24 hours" in blob or "24/7" in blob:
        tags_set.add("24h")
        provenance = provenance or "metadata_inferred"
    if station.get("pull_through_likely"):
        tags_set.add("pull_through")
    if station.get("covered_canopy_likely"):
        tags_set.add("covered")

    return sorted(tags_set), (provenance or "none_reported")


def compute_reliability_score(station: dict[str, Any]) -> dict[str, Any]:
    """Compute an honest 0-100 road-trip reliability heuristic (never fabricated live telemetry)."""
    net = str(station.get("network") or "")
    kw = int(station.get("kw") or 0)
    stalls = int(station.get("stalls") or 0)
    src = str(station.get("source") or "")
    status = str(station.get("buzz_status") or "")

    score = 50
    net_bonus = {
        "Tesla Supercharger": 22,
        "IONNA": 18,
        "EVgo / Pilot Flying J": 16,
        "Rivian Adventure Network": 14,
        "Electrify America": 8,
        "EVgo": 8,
        "ChargePoint": 7,
        "Mercedes-Benz High-Power": 14,
    }
    score += net_bonus.get(net, 0)

    if stalls >= 12:
        score += 16
    elif stalls >= 8:
        score += 12
    elif stalls >= 4:
        score += 7
    elif stalls >= 2:
        score += 2
    else:
        score -= 8

    if kw >= 250:
        score += 8
    elif kw >= 150:
        score += 5
    elif kw < 60:
        score -= 12

    if src == "supercharge_info":
        score += 4
    elif src == "nrel_afdc":
        score += 2

    if status == "magic_dock":
        score += 2
    if not station.get("buzz_compatible", True):
        score = min(score, 20)

    clamped = max(5, min(98, score))
    tier = "high" if clamped >= 78 else ("medium" if clamped >= 58 else "caution")
    return {
        "reliability_score": clamped,
        "reliability_tier": tier,
        "reliability_basis": "heuristic_stall_power_network",
    }


def _match_tesla_site(
    lat: float,
    lon: float,
    tesla_sites: list[dict[str, Any]],
    max_miles: float = 0.28,
) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_d = max_miles
    lat_m = max_miles / 68.0
    lon_m = max_miles / max(15.0, 68.0 * math.cos(math.radians(lat)))
    for s in tesla_sites:
        if abs(s["lat"] - lat) > lat_m or abs(s["lon"] - lon) > lon_m:
            continue
        d = haversine_miles(lat, lon, s["lat"], s["lon"])
        if d < best_d:
            best_d = d
            best = s
    return best


def classify_station_for_vehicle(
    station: dict[str, Any],
    *,
    vehicle: str = "vw_id_buzz_2025",
    tesla_sites: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Classify station compatibility, amenities, and reliability for the vehicle profile."""
    profile_key, profile = resolve_vehicle_profile(vehicle)
    out = dict(station)
    name = str(station.get("name") or "")
    raw_net = str(station.get("network") or station.get("operator") or "")
    network = normalize_network_name(raw_net, name)
    out["network"] = network

    conns = {str(c).upper().strip() for c in (station.get("connectors") or station.get("ev_connector_types") or [])}
    has_ccs = any(tok in c for c in conns for tok in ("J1772COMBO", "CCS", "COMBO"))
    has_nacs = any(tok in c for c in conns for tok in ("TESLA", "NACS", "J3400"))
    has_chademo = any("CHADEMO" in c for c in conns)

    kw = int(station.get("kw") or station.get("power_kw") or 0)
    stalls = int(station.get("stalls") or station.get("ev_dc_fast_num") or 0)
    access_code = str(station.get("access_code") or "public").lower()
    restricted = bool(station.get("restricted_access"))
    facility_type = str(station.get("facility_type") or "").upper()
    notes_blob = " ".join(
        str(station.get(k) or "") for k in ("name", "access_detail_code", "ev_other_evse", "usage_notes")
    ).lower()

    is_tesla = network == "Tesla Supercharger" or "tesla" in raw_net.lower() or "supercharger" in name.lower()
    sc_match: dict[str, Any] | None = None
    if station.get("source") == "supercharge_info":
        sc_match = station
    elif (is_tesla or (has_nacs and not has_ccs)) and tesla_sites:
        if station.get("lat") is not None and station.get("lon") is not None:
            sc_match = _match_tesla_site(float(station["lat"]), float(station["lon"]), tesla_sites)
            if sc_match and not is_tesla:
                is_tesla = True
                network = "Tesla Supercharger"
                out["network"] = network

    def _finalize(payload: dict[str, Any]) -> dict[str, Any]:
        out.update(payload)
        amenities, amen_prov = infer_station_amenities(out)
        out["amenities"] = amenities
        out["amenity_provenance"] = amen_prov
        out.update(compute_reliability_score(out))
        if out.get("buzz_compatible") and out.get("kw", 0) > 0:
            est = estimate_charge_minutes(profile_key, 10, 80, out["kw"])
            out["estimated_charge_10_80_min"] = est["minutes"]
        else:
            out["estimated_charge_10_80_min"] = None
        if out.get("lat") is not None and out.get("lon") is not None:
            lat_f, lon_f = float(out["lat"]), float(out["lon"])
            out.setdefault("google_maps_url", f"https://www.google.com/maps/dir/?api=1&destination={lat_f},{lon_f}&travelmode=driving")
            out.setdefault("apple_maps_url", f"https://maps.apple.com/?daddr={lat_f},{lon_f}&dirflg=d")
        return out

    # CHAdeMO vehicle profile
    if profile["native_port"] == "CHADEMO":
        compat = has_chademo and access_code != "private"
        return _finalize(
            {
                "kw": kw or (50 if compat else 0),
                "stalls": stalls or (1 if compat else 0),
                "vehicle_profile": profile_key,
                "buzz_compatible": compat,
                "compatible": compat,
                "buzz_status": "chademo_native" if compat else "incompatible",
                "buzz_badge": "✅ CHAdeMO" if compat else "⛔ No CHAdeMO",
                "compat_reason": "CHAdeMO DC fast connector present." if compat else "No CHAdeMO connector.",
            }
        )

    # Rivian Adventure Network strict open-to-all vs Rivian-only filter
    if network == "Rivian Adventure Network" and (
        station.get("rivian_only")
        or "rivian only" in notes_blob
        or "rivian vehicles only" in notes_blob
        or (restricted and "open to all" not in notes_blob)
    ):
        return _finalize(
            {
                "kw": kw or 300,
                "stalls": stalls or 4,
                "vehicle_profile": profile_key,
                "buzz_compatible": False,
                "compatible": False,
                "buzz_status": "rivian_only",
                "buzz_badge": "⛔ Rivian-Only",
                "compat_reason": "Rivian Adventure Network site restricted to Rivian vehicles only.",
            }
        )

    # Tesla Supercharger evaluation
    if is_tesla:
        gen = str((sc_match or {}).get("generation") or station.get("generation") or "").strip()
        cable_note = str((sc_match or {}).get("cable_note") or station.get("cable_note") or "").strip()
        extra_sc: dict[str, Any] = {}
        if gen:
            extra_sc["tesla_generation"] = gen
        if cable_note:
            extra_sc["cable_note"] = cable_note

        if sc_match:
            if kw <= 0 and sc_match.get("kw"):
                kw = int(sc_match["kw"])
            if stalls <= 0 and sc_match.get("stalls"):
                stalls = int(sc_match["stalls"])
            if profile.get("tesla_native"):
                return _finalize(
                    {
                        **extra_sc,
                        "kw": kw or 250,
                        "stalls": stalls or 8,
                        "vehicle_profile": profile_key,
                        "buzz_compatible": True,
                        "compatible": True,
                        "buzz_status": "tesla_native",
                        "buzz_badge": "✅ Tesla Native",
                        "compat_reason": "Native Tesla Supercharger.",
                    }
                )
            if sc_match.get("magic_dock"):
                return _finalize(
                    {
                        **extra_sc,
                        "kw": kw or 250,
                        "stalls": stalls or 8,
                        "vehicle_profile": profile_key,
                        "buzz_compatible": True,
                        "compatible": True,
                        "buzz_status": "magic_dock",
                        "buzz_badge": "✅ Magic Dock",
                        "compat_reason": "Tesla Supercharger with built-in CCS Magic Dock adapter.",
                    }
                )
            if sc_match.get("other_evs"):
                can_use = bool(profile.get("has_nacs_adapter") and profile.get("tesla_nacs_partner_access"))
                return _finalize(
                    {
                        **extra_sc,
                        "kw": kw or 250,
                        "stalls": stalls or 8,
                        "vehicle_profile": profile_key,
                        "buzz_compatible": can_use,
                        "compatible": can_use,
                        "buzz_status": "nacs_partner" if can_use else "adapter_required",
                        "buzz_badge": "✅ Buzz+NACS" if can_use else "⚠️ Needs NACS Adapter",
                        "compat_reason": (
                            f"Tesla {gen or 'V3/V4'} Supercharger open to VW / NACS partners (requires NACS-to-CCS adapter)."
                            if can_use
                            else "Open to NACS partners, but selected vehicle profile lacks a NACS adapter."
                        ),
                    }
                )
            return _finalize(
                {
                    **extra_sc,
                    "kw": kw or 150,
                    "stalls": stalls or 8,
                    "vehicle_profile": profile_key,
                    "buzz_compatible": False,
                    "compatible": False,
                    "buzz_status": "tesla_only",
                    "buzz_badge": "⛔ Tesla-Only",
                    "compat_reason": f"Legacy Tesla {gen or 'V2'} or Tesla-only Supercharger — incompatible with non-Tesla EVs.",
                }
            )

        if profile.get("tesla_native"):
            return _finalize(
                {
                    **extra_sc,
                    "kw": kw or 150,
                    "stalls": stalls or 8,
                    "vehicle_profile": profile_key,
                    "buzz_compatible": True,
                    "compatible": True,
                    "buzz_status": "tesla_native",
                    "buzz_badge": "✅ Tesla Native",
                    "compat_reason": "Native Tesla Supercharger.",
                }
            )
        if has_ccs:
            return _finalize(
                {
                    **extra_sc,
                    "kw": kw or 250,
                    "stalls": stalls or 8,
                    "vehicle_profile": profile_key,
                    "buzz_compatible": True,
                    "compatible": True,
                    "buzz_status": "magic_dock",
                    "buzz_badge": "✅ Magic Dock",
                    "compat_reason": "Tesla Supercharger listing CCS connector (Magic Dock).",
                }
            )
        return _finalize(
            {
                **extra_sc,
                "kw": kw or 150,
                "stalls": stalls or 8,
                "vehicle_profile": profile_key,
                "buzz_compatible": False,
                "compatible": False,
                "buzz_status": "tesla_only",
                "buzz_badge": "⛔ Tesla-Only",
                "compat_reason": "Unverified Tesla Supercharger — excluded unless confirmed Open-to-NACS or Magic Dock.",
            }
        )

    # Private / Restricted non-Tesla
    if access_code == "private" or (restricted and facility_type in ("CAR_DEALER", "FLEET_GARAGE", "OFFICE_BLDG")):
        return _finalize(
            {
                "kw": kw or 50,
                "stalls": stalls or 1,
                "vehicle_profile": profile_key,
                "buzz_compatible": False,
                "compatible": False,
                "buzz_status": "incompatible",
                "buzz_badge": "⛔ Restricted",
                "compat_reason": "Private or restricted dealership/fleet charger.",
            }
        )

    default_kw_map = {
        "Electrify America": 350,
        "IONNA": 400,
        "EVgo / Pilot Flying J": 350,
        "Rivian Adventure Network": 300,
        "EVgo": 150,
        "ChargePoint": 125,
    }
    inferred_kw = kw or default_kw_map.get(network, 100)

    if has_ccs or (not conns and network in default_kw_map):
        pnc = network in (profile.get("plug_and_charge_networks") or [])
        return _finalize(
            {
                "kw": inferred_kw,
                "stalls": stalls or 2,
                "vehicle_profile": profile_key,
                "buzz_compatible": True,
                "compatible": True,
                "buzz_status": "ccs_native",
                "buzz_badge": "✅ CCS + P&C" if pnc else "✅ CCS",
                "plug_and_charge": pnc,
                "compat_reason": f"Native CCS1 DC fast charger ({network})" + (" — supports VW Plug & Charge." if pnc else "."),
            }
        )

    if has_nacs:
        can_use = bool(profile.get("has_nacs_adapter") or profile["native_port"] == "NACS")
        return _finalize(
            {
                "kw": inferred_kw,
                "stalls": stalls or 2,
                "vehicle_profile": profile_key,
                "buzz_compatible": can_use,
                "compatible": can_use,
                "buzz_status": "nacs_partner" if can_use else "adapter_required",
                "buzz_badge": "✅ Buzz+NACS" if can_use else "⚠️ Needs NACS Adapter",
                "compat_reason": f"Public non-Tesla NACS DC fast charger ({network}).",
            }
        )

    return _finalize(
        {
            "kw": kw,
            "stalls": stalls,
            "vehicle_profile": profile_key,
            "buzz_compatible": False,
            "compatible": False,
            "buzz_status": "incompatible",
            "buzz_badge": "⛔ Incompatible",
            "compat_reason": "No compatible DC fast connector detected.",
        }
    )
