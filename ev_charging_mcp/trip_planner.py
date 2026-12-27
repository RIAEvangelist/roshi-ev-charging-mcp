"""EV Trip Planner Foundation & Interstate Dead-Zone Corridor Prefetcher.

Supports:
  - Geocoding places, addresses, `lat,lon`, or Google/Apple Maps share links
  - Full OSRM driving route computation (cached locally in SQLite)
  - Multi-stop winter-aware route planning using real vehicle charge curves & mi/kWh physics
  - Amenity filtering (restrooms, coffee, food, pull_through, covered, 24h)
  - Reliability scoring + backup nearby charger selection + charging-desert gap warnings
  - Offline interstate corridor prefetching into the SQLite FTS5 vault
"""

from __future__ import annotations

import math
import re
import urllib.parse
from typing import Any

import httpx

from compat import (
    OSRM_ROUTE_URL,
    USER_AGENT,
    build_cumulative_miles,
    classify_station_for_vehicle,
    closest_point_on_polyline,
    estimate_charge_minutes,
    estimate_vehicle_range,
    haversine_miles,
    point_at_route_mile,
    resolve_vehicle_profile,
)
from ev_charging_mcp.corridor import dedupe_stations, gather_raw_stations_near
from storage import ChargingVault

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"


async def resolve_place(query: str) -> dict[str, Any] | None:
    """Resolve 'lat, lon', Google/Apple Maps link, or place/city name via Nominatim."""
    raw = (query or "").strip()
    if not raw:
        return None

    m_coord = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", raw)
    if m_coord:
        lat, lon = float(m_coord.group(1)), float(m_coord.group(2))
        return {"label": f"{lat:.4f}, {lon:.4f}", "lat": lat, "lon": lon, "source": "coordinates"}

    url_m = re.search(r"https?://\S+", raw)
    if url_m:
        url = url_m.group(0).rstrip(".,);")
        final_url = url
        try:
            async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=8.0) as client:
                r = await client.get(url)
                final_url = str(r.url)
        except Exception:
            pass
        parsed = urllib.parse.urlparse(final_url)
        qs = urllib.parse.parse_qs(parsed.query)
        m_pin = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", final_url)
        if m_pin:
            lat, lon = float(m_pin.group(1)), float(m_pin.group(2))
            return {"label": raw[:60], "lat": lat, "lon": lon, "source": "maps_link"}
        for key in ("daddr", "destination", "q", "ll", "query"):
            val = (qs.get(key) or [""])[0].strip()
            mc = re.match(r"^(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)$", val)
            if mc:
                return {"label": val, "lat": float(mc.group(1)), "lon": float(mc.group(2)), "source": "maps_link"}
        m_at = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", final_url)
        if m_at:
            lat, lon = float(m_at.group(1)), float(m_at.group(2))
            return {"label": f"{lat:.4f}, {lon:.4f}", "lat": lat, "lon": lon, "source": "maps_link"}

    try:
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=8.0) as client:
            r = await client.get(NOMINATIM_URL, params={"q": raw, "format": "jsonv2", "limit": 1})
            r.raise_for_status()
            items = r.json() or []
            if items:
                it = items[0]
                return {
                    "label": str(it.get("display_name") or raw).split(",")[0].strip() or raw,
                    "display_name": str(it.get("display_name") or raw),
                    "lat": float(it["lat"]),
                    "lon": float(it["lon"]),
                    "source": "nominatim",
                }
    except Exception:
        pass
    return None


async def compute_driving_route(
    origin: tuple[float, float],
    destination: tuple[float, float],
    *,
    vault: ChargingVault | None = None,
) -> tuple[list[tuple[float, float]], float, float, str]:
    """Return `(coords_latlon, total_miles, total_minutes, route_source)`."""
    cache_key = f"trip:{origin[0]:.3f},{origin[1]:.3f}->{destination[0]:.3f},{destination[1]:.3f}"
    if vault is not None:
        cached = vault.get_route_cache(cache_key, max_age_sec=6 * 3600)
        if cached and len(cached) >= 2:
            cum = build_cumulative_miles(cached)
            dist = cum[-1]
            return cached, dist, (dist / 65.0) * 60.0, "osrm_cached"

    url = f"{OSRM_ROUTE_URL}/{origin[1]:.5f},{origin[0]:.5f};{destination[1]:.5f},{destination[0]:.5f}"
    try:
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=12.0) as client:
            resp = await client.get(url, params={"overview": "full", "geometries": "geojson"})
            resp.raise_for_status()
            routes = resp.json().get("routes") or []
            if routes:
                rt = routes[0]
                coords = [(float(c[1]), float(c[0])) for c in rt["geometry"]["coordinates"]]
                dist_mi = float(rt.get("distance") or 0.0) / 1609.344
                dur_min = float(rt.get("duration") or 0.0) / 60.0
                if vault is not None and len(coords) >= 2:
                    vault.put_route_cache(cache_key, coords)
                return coords, dist_mi, dur_min, "osrm_live"
    except Exception:
        pass

    # Great-circle fallback when offline
    steps = max(12, int(haversine_miles(origin[0], origin[1], destination[0], destination[1]) / 15.0))
    coords = []
    for i in range(steps + 1):
        t = i / steps
        coords.append((origin[0] + (destination[0] - origin[0]) * t, origin[1] + (destination[1] - origin[1]) * t))
    dist_mi = haversine_miles(origin[0], origin[1], destination[0], destination[1]) * 1.15
    return coords, dist_mi, (dist_mi / 65.0) * 60.0, "straight_line_fallback"


def _select_best_stop(
    candidates: list[dict[str, Any]],
    *,
    preferred_networks: set[str],
    required_amenities: set[str],
    min_mile: float,
    max_mile: float,
    ideal_mile: float,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    scored: list[tuple[float, dict[str, Any]]] = []
    for st in candidates:
        rm = float(st["route_mile"])
        if rm < min_mile or rm > max_mile:
            continue
        if not st.get("compatible", st.get("buzz_compatible")):
            continue
        am_set = {a.lower() for a in (st.get("amenities") or [])}
        if required_amenities and not required_amenities.issubset(am_set):
            continue
        rel = float(st.get("reliability_score") or 50)
        kw = min(350.0, float(st.get("kw") or 100))
        detour = float(st.get("off_route_miles") or 0.0)
        stalls = min(20.0, float(st.get("stalls") or 2))
        net_low = str(st.get("network") or "").lower()
        pref_bonus = 18.0 if any(p in net_low for p in preferred_networks) else 0.0
        # Reward going comfortably deep into the safe window without running dry
        progress_bonus = ((rm - min_mile) / max(1.0, max_mile - min_mile)) * 16.0
        dist_penalty = abs(rm - ideal_mile) * 0.25
        score = rel * 0.9 + (kw / 10.0) + stalls * 0.9 + pref_bonus + progress_bonus - detour * 4.5 - dist_penalty
        scored.append((score, st))

    if not scored:
        return None, None
    scored.sort(key=lambda x: -x[0])
    primary = scored[0][1]
    backup = None
    for _, cand in scored[1:]:
        if cand.get("id") != primary.get("id"):
            backup = {
                "id": cand.get("id"),
                "name": cand.get("name"),
                "network": cand.get("network"),
                "kw": cand.get("kw"),
                "stalls": cand.get("stalls"),
                "route_mile": cand.get("route_mile"),
                "buzz_badge": cand.get("buzz_badge"),
                "reliability_score": cand.get("reliability_score"),
            }
            break
    return primary, backup


def plan_trip_along_polyline(
    coords: list[tuple[float, float]],
    candidates: list[dict[str, Any]],
    *,
    origin_label: str,
    dest_label: str,
    vehicle: str = "vw_id_buzz_2025",
    start_soc: float = 90.0,
    min_arrival_soc: float = 12.0,
    destination_min_soc: float = 15.0,
    max_charge_soc: float = 80.0,
    speed_mph: float = 70.0,
    temp_f: float = 65.0,
    headwind_mph: float = 0.0,
    wet_or_snow: bool = False,
    max_off_route_miles: float = 6.0,
    preferred_networks: list[str] | None = None,
    required_amenities: list[str] | None = None,
    route_source: str = "osrm_live",
) -> dict[str, Any]:
    """Deterministic multi-stop EV trip planner over an arbitrary route polyline & charger pool."""
    vkey, vprof = resolve_vehicle_profile(vehicle)
    cum = build_cumulative_miles(coords)
    total_miles = cum[-1]
    range_full = estimate_vehicle_range(
        vkey,
        speed_mph=speed_mph,
        temp_f=temp_f,
        start_soc=100.0,
        min_arrival_soc=0.0,
        headwind_mph=headwind_mph,
        wet_or_snow=wet_or_snow,
    )
    full_miles = max(40.0, float(range_full["full_range_100_to_0_miles"]))
    mi_per_kwh = float(range_full["mi_per_kwh"])

    # Project compatible chargers onto polyline
    projected: list[dict[str, Any]] = []
    filtered_tesla_only = 0
    for st in candidates:
        if not st.get("compatible", st.get("buzz_compatible")):
            if st.get("buzz_status") == "tesla_only":
                filtered_tesla_only += 1
            continue
        off_mi, rm, _ = closest_point_on_polyline(float(st["lat"]), float(st["lon"]), coords, cum)
        if off_mi > max_off_route_miles:
            continue
        item = dict(st)
        item["route_mile"] = round(rm, 1)
        item["off_route_miles"] = round(off_mi, 1)
        projected.append(item)
    projected.sort(key=lambda s: float(s["route_mile"]))

    pref_nets = {p.strip().lower() for p in (preferred_networks or []) if p.strip()}
    req_am = {a.strip().lower() for a in (required_amenities or []) if a.strip()}

    cur_mile = 0.0
    cur_soc = max(10.0, min(100.0, float(start_soc)))
    stops: list[dict[str, Any]] = []
    legs: list[dict[str, Any]] = []
    warnings: list[str] = []
    total_charge_min = 0
    total_drive_min = 0
    max_iters = 40

    for _ in range(max_iters):
        rem_miles = total_miles - cur_mile
        soc_needed_dest = (rem_miles / full_miles) * 100.0
        arrive_dest_soc = cur_soc - soc_needed_dest
        if arrive_dest_soc >= destination_min_soc:
            drv_min = int(round((rem_miles / max(30.0, float(speed_mph))) * 60.0))
            total_drive_min += drv_min
            legs.append(
                {
                    "from": stops[-1]["name"] if stops else origin_label,
                    "to": dest_label,
                    "miles": round(rem_miles, 1),
                    "drive_minutes": drv_min,
                    "depart_soc": round(cur_soc, 1),
                    "arrive_soc": round(arrive_dest_soc, 1),
                }
            )
            break

        max_reachable_mile = cur_mile + max(0.0, (cur_soc - min_arrival_soc) / 100.0) * full_miles
        min_search_mile = cur_mile + max(15.0, (max_reachable_mile - cur_mile) * 0.35)
        ideal_mile = min(total_miles - 10.0, max_reachable_mile - 12.0)

        primary, backup = _select_best_stop(
            projected,
            preferred_networks=pref_nets,
            required_amenities=req_am,
            min_mile=min_search_mile,
            max_mile=max_reachable_mile,
            ideal_mile=ideal_mile,
        )
        if primary is None and req_am:
            # Relax amenity constraint rather than stranding the driver, and warn honestly!
            primary, backup = _select_best_stop(
                projected,
                preferred_networks=pref_nets,
                required_amenities=set(),
                min_mile=min_search_mile,
                max_mile=max_reachable_mile,
                ideal_mile=ideal_mile,
            )
            if primary is not None:
                warnings.append(
                    f"Relaxed amenity filter ({', '.join(sorted(req_am))}) near mile {round(max_reachable_mile)} "
                    "to prevent a winter/range gap."
                )
        if primary is None:
            warnings.append(
                f"Charging gap warning: no compatible station found between mile {round(min_search_mile, 1)} "
                f"and mile {round(max_reachable_mile, 1)} (max reachable at {round(cur_soc)}% SOC, {temp_f}°F, {speed_mph} mph)."
            )
            break

        leg_miles = max(0.1, float(primary["route_mile"]) - cur_mile)
        drv_min = int(round((leg_miles / max(30.0, float(speed_mph))) * 60.0))
        arrive_soc = max(0.0, cur_soc - (leg_miles / full_miles) * 100.0)

        # Charge only enough to comfortably reach destination (or max_charge_soc, whichever is lower)
        rem_after_stop = total_miles - float(primary["route_mile"])
        soc_to_finish = (rem_after_stop / full_miles) * 100.0 + destination_min_soc + 4.0
        target_soc = min(max(float(max_charge_soc), arrive_soc + 15.0), max(float(max_charge_soc), 10.0))
        if soc_to_finish <= max_charge_soc:
            target_soc = max(arrive_soc + 8.0, soc_to_finish)
        target_soc = min(92.0, target_soc)

        chg = estimate_charge_minutes(vkey, arrive_soc, target_soc, primary.get("kw") or 150, temp_f=temp_f)
        total_charge_min += int(chg["minutes"])
        total_drive_min += drv_min

        legs.append(
            {
                "from": stops[-1]["name"] if stops else origin_label,
                "to": primary["name"],
                "miles": round(leg_miles, 1),
                "drive_minutes": drv_min,
                "depart_soc": round(cur_soc, 1),
                "arrive_soc": round(arrive_soc, 1),
            }
        )
        stops.append(
            {
                "stop_number": len(stops) + 1,
                "id": primary.get("id"),
                "name": primary.get("name"),
                "network": primary.get("network"),
                "route_mile": primary["route_mile"],
                "off_route_miles": primary["off_route_miles"],
                "kw": primary.get("kw"),
                "stalls": primary.get("stalls"),
                "buzz_badge": primary.get("buzz_badge"),
                "buzz_status": primary.get("buzz_status"),
                "cable_note": primary.get("cable_note", ""),
                "reliability_score": primary.get("reliability_score"),
                "reliability_tier": primary.get("reliability_tier"),
                "amenities": primary.get("amenities") or [],
                "amenity_provenance": primary.get("amenity_provenance", "none_reported"),
                "arrive_soc": round(arrive_soc, 1),
                "depart_soc": round(target_soc, 1),
                "kwh_added": chg["kwh_added"],
                "charge_minutes": chg["minutes"],
                "avg_charge_kw": chg["avg_kw"],
                "address": primary.get("address", ""),
                "lat": primary.get("lat"),
                "lon": primary.get("lon"),
                "google_maps_url": primary.get("google_maps_url", ""),
                "apple_maps_url": primary.get("apple_maps_url", ""),
                "backup_station": backup,
            }
        )
        cur_mile = float(primary["route_mile"])
        cur_soc = target_soc

    return {
        "ok": True,
        "origin": {"label": origin_label, "lat": round(coords[0][0], 5), "lon": round(coords[0][1], 5)},
        "destination": {"label": dest_label, "lat": round(coords[-1][0], 5), "lon": round(coords[-1][1], 5)},
        "route_source": route_source,
        "vehicle_profile": vkey,
        "vehicle_name": vprof["display_name"],
        "conditions": {
            "speed_mph": speed_mph,
            "temp_f": temp_f,
            "headwind_mph": headwind_mph,
            "wet_or_snow": wet_or_snow,
            "mi_per_kwh": round(mi_per_kwh, 2),
            "full_range_miles": round(full_miles, 1),
            "winter_or_temp_penalty_pct": range_full["winter_or_temp_penalty_pct"],
            "speed_penalty_pct": range_full["speed_penalty_pct"],
        },
        "total_miles": round(total_miles, 1),
        "total_drive_minutes": total_drive_min,
        "total_charge_minutes": total_charge_min,
        "total_trip_minutes": total_drive_min + total_charge_min,
        "total_stops": len(stops),
        "stops": stops,
        "legs": legs,
        "filtered_out_tesla_only": filtered_tesla_only,
        "warnings": warnings,
    }


async def plan_ev_trip(
    origin: str,
    destination: str,
    *,
    vehicle: str = "vw_id_buzz_2025",
    start_soc: float = 90.0,
    min_arrival_soc: float = 12.0,
    destination_min_soc: float = 15.0,
    max_charge_soc: float = 80.0,
    speed_mph: float = 70.0,
    temp_f: float = 65.0,
    headwind_mph: float = 0.0,
    wet_or_snow: bool = False,
    max_off_route_miles: float = 6.0,
    preferred_networks: list[str] | None = None,
    required_amenities: list[str] | None = None,
    save_plan: bool = False,
    title: str = "",
    offline_only: bool = False,
    vault: ChargingVault | None = None,
) -> dict[str, Any]:
    v = vault or ChargingVault()
    o = await resolve_place(origin)
    d = await resolve_place(destination)
    if not o or not d:
        return {
            "ok": False,
            "error": "Could not geocode origin or destination. Pass city names, addresses, Maps URLs, or 'lat, lon'.",
            "origin_resolved": o,
            "destination_resolved": d,
        }
    coords, total_mi, _, route_source = await compute_driving_route((o["lat"], o["lon"]), (d["lat"], d["lon"]), vault=v)
    cum = build_cumulative_miles(coords)

    # Sample corridor every ~65 miles to stay within AFDC rate limits while covering the full highway
    sample_step = 65.0
    sample_miles = [0.0]
    m = sample_step
    while m < total_mi:
        sample_miles.append(m)
        m += sample_step
    sample_miles.append(total_mi)

    all_raw: list[dict[str, Any]] = []
    tesla_sites: list[dict[str, Any]] = []
    sources_used: set[str] = set()
    for sm in sample_miles[:14]:
        slat, slon = point_at_route_mile(coords, cum, sm)
        rows, sc_sites, srcs = await gather_raw_stations_near(
            slat, slon, 42.0, vault=v, include_ocm=False, offline_only=offline_only
        )
        all_raw.extend(rows)
        if sc_sites and not tesla_sites:
            tesla_sites = sc_sites
        sources_used.update(srcs)

    classified = [classify_station_for_vehicle(st, vehicle=vehicle, tesla_sites=tesla_sites) for st in all_raw]
    deduped = dedupe_stations(classified)
    if deduped:
        v.upsert_stations(deduped)

    plan = plan_trip_along_polyline(
        coords,
        deduped,
        origin_label=o["label"],
        dest_label=d["label"],
        vehicle=vehicle,
        start_soc=start_soc,
        min_arrival_soc=min_arrival_soc,
        destination_min_soc=destination_min_soc,
        max_charge_soc=max_charge_soc,
        speed_mph=speed_mph,
        temp_f=temp_f,
        headwind_mph=headwind_mph,
        wet_or_snow=wet_or_snow,
        max_off_route_miles=max_off_route_miles,
        preferred_networks=preferred_networks,
        required_amenities=required_amenities,
        route_source=route_source,
    )
    plan["sources_used"] = sorted(sources_used)
    plan["corridor_stations_cached"] = len(deduped)
    if save_plan:
        saved = v.save_trip_plan(plan, title=title)
        plan["saved_trip"] = saved
    return plan


async def prefetch_corridor_offline(
    origin: str,
    destination: str,
    *,
    corridor_radius_miles: float = 35.0,
    vehicle: str = "vw_id_buzz_2025",
    vault: ChargingVault | None = None,
) -> dict[str, Any]:
    """Download & index all chargers + route polyline into the local FTS5 dead-zone vault."""
    v = vault or ChargingVault()
    o = await resolve_place(origin)
    d = await resolve_place(destination)
    if not o or not d:
        return {"ok": False, "error": "Could not resolve origin or destination."}
    coords, total_mi, _, route_source = await compute_driving_route((o["lat"], o["lon"]), (d["lat"], d["lon"]), vault=v)
    cum = build_cumulative_miles(coords)
    step = max(35.0, corridor_radius_miles * 1.4)
    samples = [0.0]
    m = step
    while m < total_mi:
        samples.append(m)
        m += step
    samples.append(total_mi)

    all_raw: list[dict[str, Any]] = []
    tesla_sites: list[dict[str, Any]] = []
    sources_used: set[str] = set()
    for sm in samples[:20]:
        slat, slon = point_at_route_mile(coords, cum, sm)
        rows, sc_sites, srcs = await gather_raw_stations_near(
            slat, slon, corridor_radius_miles, vault=v, include_ocm=False
        )
        all_raw.extend(rows)
        if sc_sites and not tesla_sites:
            tesla_sites = sc_sites
        sources_used.update(srcs)

    classified = [classify_station_for_vehicle(st, vehicle=vehicle, tesla_sites=tesla_sites) for st in all_raw]
    deduped = dedupe_stations(classified)
    indexed = v.upsert_stations(deduped)
    compat_count = sum(1 for s in deduped if s.get("compatible", s.get("buzz_compatible")))
    tesla_excl = sum(1 for s in deduped if s.get("buzz_status") == "tesla_only")
    return {
        "ok": True,
        "origin": o["label"],
        "destination": d["label"],
        "total_miles": round(total_mi, 1),
        "route_source": route_source,
        "sample_points": len(samples[:20]),
        "stations_indexed": indexed,
        "buzz_compatible_indexed": compat_count,
        "tesla_only_flagged": tesla_excl,
        "sources_used": sorted(sources_used),
        "db_path": str(v.db_path),
    }
