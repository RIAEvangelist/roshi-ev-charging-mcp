"""Unified multi-vendor charger lookup, deduplication, and route-corridor engine."""

from __future__ import annotations

import math
from typing import Any

from compat import (
    build_cumulative_miles,
    classify_station_for_vehicle,
    closest_point_on_polyline,
    estimate_vehicle_range,
    haversine_miles,
    normalize_route_coords,
    point_at_route_mile,
    project_osrm_corridor,
    resolve_vehicle_profile,
)
from connectors import build_default_connectors
from storage import ChargingVault

_CONNECTORS = build_default_connectors()


def get_connectors() -> dict[str, Any]:
    return _CONNECTORS


def list_vendor_catalog() -> list[dict[str, Any]]:
    out = []
    for vid, conn in _CONNECTORS.items():
        d = conn.describe()
        if hasattr(conn, "last_status"):
            d["last_status"] = conn.last_status
        out.append(d)
    return out


def dedupe_stations(stations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge duplicate stations within 0.12 mi (~190m) belonging to the same network."""
    deduped: list[dict[str, Any]] = []
    source_rank = {
        "supercharge_info": 4,
        "nrel_afdc": 3,
        "openchargemap": 2,
        "osm_overpass": 1,
        "sqlite_vault": 0,
    }
    ordered = sorted(
        stations,
        key=lambda s: (
            -(
                source_rank.get(str(s.get("source") or ""), 0)
                if s.get("network") == "Tesla Supercharger"
                else (3 if s.get("source") == "nrel_afdc" else source_rank.get(str(s.get("source") or ""), 0))
            ),
            -int(s.get("kw") or 0),
            -int(s.get("stalls") or 0),
        ),
    )

    for cand in ordered:
        merged = False
        clat, clon = float(cand.get("lat") or 0.0), float(cand.get("lon") or 0.0)
        for existing in deduped:
            if existing.get("network") != cand.get("network"):
                continue
            d_mi = haversine_miles(float(existing["lat"]), float(existing["lon"]), clat, clon)
            if d_mi <= 0.12:
                if int(cand.get("kw") or 0) > int(existing.get("kw") or 0):
                    existing["kw"] = int(cand["kw"])
                if int(cand.get("stalls") or 0) > int(existing.get("stalls") or 0):
                    existing["stalls"] = int(cand["stalls"])
                if not existing.get("address") and cand.get("address"):
                    existing["address"] = cand["address"]
                # Merge union of amenities
                am_ex = set(existing.get("amenities") or [])
                am_cd = set(cand.get("amenities") or [])
                if am_cd:
                    existing["amenities"] = sorted(am_ex | am_cd)
                if not existing.get("usage_cost") and cand.get("usage_cost"):
                    existing["usage_cost"] = cand["usage_cost"]
                if cand.get("source") == "supercharge_info" and existing.get("source") != "supercharge_info":
                    for k in (
                        "buzz_compatible", "compatible", "buzz_status", "buzz_badge",
                        "compat_reason", "kw", "stalls", "source", "name", "address",
                        "tesla_generation", "cable_note", "stalls_v2", "stalls_v3", "stalls_v4",
                    ):
                        if cand.get(k) is not None and cand.get(k) != "":
                            existing[k] = cand[k]
                merged = True
                break
        if not merged:
            deduped.append(dict(cand))
    return deduped


async def sync_tesla_superchargers(
    *,
    force_refresh: bool = False,
    vault: ChargingVault | None = None,
) -> dict[str, Any]:
    tc = _CONNECTORS["tesla_supercharger"]
    summary = await tc.sync_sites(force_refresh=force_refresh, vault=vault)
    if summary.get("ok") and vault is not None:
        sites = await tc.get_all_sites(force_refresh=False)
        classified = [classify_station_for_vehicle(s, vehicle="vw_id_buzz_2025", tesla_sites=sites) for s in sites]
        indexed = vault.upsert_stations(classified)
        summary["vault_indexed_stations"] = indexed
    return summary


async def gather_raw_stations_near(
    lat: float,
    lon: float,
    radius_miles: float,
    *,
    vault: ChargingVault,
    include_ocm: bool = True,
    offline_only: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Gather multi-vendor stations + Tesla cache + offline SQLite fallback.

    Returns `(raw_candidates, tesla_sites, sources_used)`.
    """
    raw: list[dict[str, Any]] = []
    sources_used: list[str] = []

    tesla_conn = _CONNECTORS["tesla_supercharger"]
    tesla_sites: list[dict[str, Any]] = []
    if offline_only:
        _, disk_sites = tesla_conn._read_disk_cache()
        tesla_sites = disk_sites
        if tesla_sites:
            sources_used.append("supercharge_info_offline_cache")
    else:
        tesla_sites = await tesla_conn.get_all_sites()
        if tesla_sites:
            sources_used.append("supercharge_info")

    if not offline_only:
        afdc_conn = _CONNECTORS["nrel_afdc"]
        afdc_rows = await afdc_conn.fetch_near(lat, lon, radius_miles, vault=vault)
        if afdc_rows:
            raw.extend(afdc_rows)
            sources_used.append(str(afdc_conn.last_status.get("source") or "nrel_afdc"))

        if include_ocm:
            ocm_conn = _CONNECTORS["openchargemap"]
            ocm_rows = await ocm_conn.fetch_near(lat, lon, radius_miles, vault=vault)
            if ocm_rows:
                raw.extend(ocm_rows)
                sources_used.append("openchargemap")

    # Offline SQLite box fallback / supplement
    box_rows = vault.query_box(lat, lon, radius_miles)
    if box_rows:
        raw.extend(box_rows)
        if "sqlite_vault" not in sources_used:
            sources_used.append("sqlite_vault")

    # Always merge matching Tesla sites from cache
    lat_m = (radius_miles + 5.0) / 68.0
    lon_m = (radius_miles + 5.0) / max(15.0, 68.0 * math.cos(math.radians(lat)))
    for sc in tesla_sites:
        if abs(sc["lat"] - lat) > lat_m or abs(sc["lon"] - lon) > lon_m:
            continue
        if haversine_miles(lat, lon, sc["lat"], sc["lon"]) <= radius_miles + 5.0:
            raw.append(dict(sc))

    return raw, tesla_sites, sorted(set(sources_used))


async def search_chargers_near(
    lat: float,
    lon: float,
    *,
    radius_miles: float = 35.0,
    vehicle: str = "vw_id_buzz_2025",
    compatible_only: bool = True,
    network_filter: str = "",
    min_kw: int = 0,
    min_stalls: int = 0,
    required_amenities: list[str] | None = None,
    limit: int = 15,
    offline_only: bool = False,
    vault: ChargingVault | None = None,
) -> dict[str, Any]:
    v = vault or ChargingVault()
    vkey, vprof = resolve_vehicle_profile(vehicle)
    radius_miles = max(2.0, min(100.0, float(radius_miles)))
    raw, tesla_sites, sources_used = await gather_raw_stations_near(
        lat, lon, radius_miles, vault=v, offline_only=offline_only
    )
    classified = [classify_station_for_vehicle(st, vehicle=vkey, tesla_sites=tesla_sites) for st in raw]
    deduped = dedupe_stations(classified)
    if deduped:
        v.upsert_stations(deduped)

    net_low = network_filter.strip().lower()
    req_am = {a.strip().lower() for a in (required_amenities or []) if a.strip()}
    results: list[dict[str, Any]] = []
    filtered_tesla_only = 0
    filtered_rivian_only = 0

    for st in deduped:
        dist = haversine_miles(lat, lon, float(st["lat"]), float(st["lon"]))
        if dist > radius_miles:
            continue
        if net_low and net_low not in f"{st.get('network', '')} {st.get('name', '')}".lower():
            continue
        if int(min_kw or 0) > 0 and int(st.get("kw") or 0) < int(min_kw):
            continue
        if int(min_stalls or 0) > 0 and int(st.get("stalls") or 0) < int(min_stalls):
            continue
        if req_am and not req_am.issubset({a.lower() for a in (st.get("amenities") or [])}):
            continue
        if compatible_only and not st.get("compatible", st.get("buzz_compatible")):
            if st.get("buzz_status") == "tesla_only":
                filtered_tesla_only += 1
            elif st.get("buzz_status") == "rivian_only":
                filtered_rivian_only += 1
            continue
        item = dict(st)
        item["distance_miles"] = round(dist, 1)
        results.append(item)

    results.sort(key=lambda c: (c["distance_miles"], -int(c.get("reliability_score") or 0), -int(c.get("kw") or 0)))
    return {
        "ok": True,
        "vehicle_profile": vkey,
        "vehicle_name": vprof["display_name"],
        "origin": {"lat": round(lat, 6), "lon": round(lon, 6)},
        "radius_miles": radius_miles,
        "compatible_only": compatible_only,
        "sources_used": sources_used,
        "offline_only": offline_only,
        "filtered_out_tesla_only": filtered_tesla_only,
        "filtered_out_rivian_only": filtered_rivian_only,
        "count": len(results[:limit]),
        "chargers": results[: max(1, min(50, int(limit)))],
    }


async def find_chargers_ahead(
    lat: float,
    lon: float,
    *,
    target_miles: float = 100.0,
    window_miles: float = 25.0,
    max_off_route_miles: float = 5.0,
    route_coords: list[Any] | None = None,
    heading_deg: float | None = None,
    vehicle: str = "vw_id_buzz_2025",
    compatible_only: bool = True,
    network_filter: str = "",
    min_kw: int = 0,
    min_stalls: int = 0,
    required_amenities: list[str] | None = None,
    speed_mph: float = 70.0,
    temp_f: float = 65.0,
    limit: int = 10,
    offline_only: bool = False,
    vault: ChargingVault | None = None,
) -> dict[str, Any]:
    """Answer route-corridor tiredness/distance queries like 'Buzz-compatible chargers in ~100 miles'."""
    v = vault or ChargingVault()
    vkey, vprof = resolve_vehicle_profile(vehicle)
    target_miles = max(0.0, float(target_miles))
    window_miles = max(5.0, float(window_miles))
    max_off_route_miles = max(0.5, float(max_off_route_miles))
    limit = max(1, min(50, int(limit)))

    norm_poly = normalize_route_coords(route_coords, lat, lon)
    anchor_source = "current_gps"
    corridor_poly: list[tuple[float, float]] | None = None
    corridor_cum: list[float] | None = None
    curr_route_mile = 0.0
    curr_seg_idx = 0
    sample_anchors: list[tuple[float, float]] = []

    if norm_poly and len(norm_poly) >= 2:
        anchor_source = "route_polyline"
        corridor_poly = norm_poly
        corridor_cum = build_cumulative_miles(corridor_poly)
        _, curr_route_mile, curr_seg_idx = closest_point_on_polyline(lat, lon, corridor_poly, corridor_cum)
        anchor_lat, anchor_lon = point_at_route_mile(corridor_poly, corridor_cum, curr_route_mile + target_miles)
        for offset in (-window_miles * 0.5, 0.0, window_miles * 0.5):
            sample_anchors.append(point_at_route_mile(corridor_poly, corridor_cum, max(curr_route_mile, curr_route_mile + target_miles + offset)))
    elif heading_deg is not None:
        min_needed = target_miles + window_miles + 20.0
        if offline_only:
            from compat import project_point

            steps = 24
            corridor_poly = [(lat, lon)] + [project_point(lat, lon, float(heading_deg), min_needed * (i / steps)) for i in range(1, steps + 1)]
            anchor_source = "heading_straight_offline"
        else:
            corridor_poly, anchor_source = await project_osrm_corridor(lat, lon, float(heading_deg), min_needed, vault=v)
        corridor_cum = build_cumulative_miles(corridor_poly)
        anchor_lat, anchor_lon = point_at_route_mile(corridor_poly, corridor_cum, target_miles)
        for offset in (-window_miles * 0.5, 0.0, window_miles * 0.5):
            sample_anchors.append(point_at_route_mile(corridor_poly, corridor_cum, max(0.0, target_miles + offset)))
    else:
        anchor_lat, anchor_lon = float(lat), float(lon)
        sample_anchors = [(anchor_lat, anchor_lon)]

    if anchor_source == "current_gps":
        search_radius = min(85.0, max(25.0, target_miles + window_miles))
    else:
        max_span = max((haversine_miles(anchor_lat, anchor_lon, sa[0], sa[1]) for sa in sample_anchors), default=window_miles * 0.5)
        search_radius = min(85.0, max(25.0, max_span + max_off_route_miles + 12.0))

    raw, tesla_sites, sources_used = await gather_raw_stations_near(
        anchor_lat, anchor_lon, search_radius, vault=v, offline_only=offline_only
    )
    classified = [classify_station_for_vehicle(st, vehicle=vkey, tesla_sites=tesla_sites) for st in raw]
    deduped = dedupe_stations(classified)
    if deduped:
        v.upsert_stations(deduped)

    min_ahead = max(0.0, target_miles - window_miles)
    max_ahead = target_miles + window_miles
    net_low = network_filter.strip().lower()
    req_am = {a.strip().lower() for a in (required_amenities or []) if a.strip()}

    matches: list[dict[str, Any]] = []
    filtered_tesla_only = 0
    filtered_rivian_only = 0

    for st in deduped:
        slat, slon = float(st["lat"]), float(st["lon"])
        if corridor_poly and corridor_cum:
            off_mi, st_route_mi, _ = closest_point_on_polyline(slat, slon, corridor_poly, corridor_cum, start_idx=curr_seg_idx)
            ahead_mi = st_route_mi - curr_route_mile
            if ahead_mi < -0.5 or off_mi > max_off_route_miles:
                continue
        else:
            ahead_mi = haversine_miles(lat, lon, slat, slon)
            off_mi = 0.0

        if ahead_mi < min_ahead or ahead_mi > max_ahead:
            continue
        if net_low and net_low not in f"{st.get('network', '')} {st.get('name', '')}".lower():
            continue
        if int(min_kw or 0) > 0 and int(st.get("kw") or 0) < int(min_kw):
            continue
        if int(min_stalls or 0) > 0 and int(st.get("stalls") or 0) < int(min_stalls):
            continue
        if req_am and not req_am.issubset({a.lower() for a in (st.get("amenities") or [])}):
            continue
        if compatible_only and not st.get("compatible", st.get("buzz_compatible")):
            if st.get("buzz_status") == "tesla_only":
                filtered_tesla_only += 1
            elif st.get("buzz_status") == "rivian_only":
                filtered_rivian_only += 1
            continue

        item = dict(st)
        item["miles_ahead"] = round(ahead_mi, 1)
        item["off_route_miles"] = round(off_mi, 1)
        matches.append(item)

    matches.sort(
        key=lambda c: (
            round(abs(c["miles_ahead"] - target_miles), 1),
            c["off_route_miles"],
            -int(c.get("reliability_score") or 0),
            -int(c.get("kw") or 0),
        )
    )

    range_est = estimate_vehicle_range(vkey, speed_mph=speed_mph, temp_f=temp_f, start_soc=80.0, min_arrival_soc=10.0)
    return {
        "ok": True,
        "vehicle_profile": vkey,
        "vehicle_name": vprof["display_name"],
        "target_miles": target_miles,
        "window_miles": window_miles,
        "max_off_route_miles": max_off_route_miles,
        "compatible_only": compatible_only,
        "anchor": {"lat": round(anchor_lat, 6), "lon": round(anchor_lon, 6), "source": anchor_source},
        "sources_used": sources_used,
        "offline_only": offline_only,
        "vehicle_range_estimate": {
            "speed_mph": range_est["speed_mph"],
            "temp_f": range_est["temp_f"],
            "mi_per_kwh": range_est["mi_per_kwh"],
            "usable_80_to_10_miles": range_est["usable_leg_miles"],
        },
        "filtered_out_tesla_only": filtered_tesla_only,
        "filtered_out_rivian_only": filtered_rivian_only,
        "count": len(matches[:limit]),
        "chargers": matches[:limit],
    }
