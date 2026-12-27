"""FastMCP server for Roshi's EV Charging MCP (`roshi-ev-charging-mcp`).

100% local-first unified EV charging server (`https://roshi.charging.local/`, port 8842,
`auto_start=False`, Zero-PII-in-code, SQLite FTS5 dead-zone vault under OS-native TWiN/Roshi-MCP).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Ensure top-level sibling modules (`compat`, `storage`, `connectors`) import cleanly in all modes
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from mcp.server.mcpserver import MCPServer as _FastMCP  # mcp >= 2.x
except ImportError:
    try:
        from mcp.server.fastmcp import FastMCP as _FastMCP  # mcp 1.x
    except ImportError:
        from fastmcp import FastMCP as _FastMCP  # standalone fastmcp

from compat import (
    VEHICLE_PROFILES,
    classify_station_for_vehicle,
    estimate_charge_minutes,
    estimate_vehicle_range,
    resolve_vehicle_profile,
)
from storage import ChargingVault, get_storage_root

from . import CANONICAL_HOSTNAME, CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, __version__
from .config import get_public_config, get_state_dir, save_config
from .corridor import (
    find_chargers_ahead as _find_chargers_ahead,
    get_connectors,
    list_vendor_catalog,
    search_chargers_near as _search_chargers_near,
    sync_tesla_superchargers as _sync_tesla_superchargers,
)
from .desktop_app import open_dashboard_window
from .hosting import disable_intranet, enable_intranet, get_hosting_status, rotate_token
from .process_identity import apply_current_process_identity
from .roshi_ecosystem import (
    ensure_service_started_via_server_manager,
    get_ecosystem_status,
    register_with_server_manager,
)
from .trip_planner import (
    plan_ev_trip as _plan_ev_trip,
    prefetch_corridor_offline as _prefetch_corridor_offline,
)
from .twin_bridge_hooks import inspect_vendor_hook, list_vendor_account_hooks

mcp = _FastMCP(
    SERVICE_ID,
    instructions=(
        "100% local-first unified EV fast-charging MCP (Roshi's EV Charging MCP). "
        "Distinguishes Tesla Open-to-NACS / VW / Magic Dock vs Tesla-only V2/V3 Superchargers, "
        "filters Rivian open-to-all sites, integrates Electrify America, EVgo / Pilot Flying J / GM Energy, "
        "ChargePoint, IONNA, NREL AFDC, and OpenChargeMap, supports route-corridor distance queries, "
        "SQLite FTS5 dead-zone caching, cold-weather 2025 VW ID. Buzz range physics, and multi-stop EV trip planning."
    ),
)

_VAULT: ChargingVault | None = None


def get_vault() -> ChargingVault:
    global _VAULT
    if _VAULT is None:
        _VAULT = ChargingVault()
    return _VAULT


def _j(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False)


@mcp.tool()
def charging_doctor() -> str:
    """Run diagnostics on Roshi's EV Charging MCP: vault stats, vendor registry,
    config (masked keys), hosting mode, TWiN's Bridge hook availability, and sibling Roshi services."""
    vault = get_vault()
    return _j(
        {
            "service_id": SERVICE_ID,
            "service_name": SERVICE_NAME,
            "version": __version__,
            "canonical_url": f"{CANONICAL_URL}/",
            "hostname": CANONICAL_HOSTNAME,
            "port": DEFAULT_DASHBOARD_PORT,
            "auto_start": False,
            "storage_root": str(get_storage_root()),
            "vault": vault.stats(),
            "vendors": list_vendor_catalog(),
            "config": get_public_config(get_state_dir()),
            "hosting": get_hosting_status(get_state_dir()),
            "twin_bridge_hooks": list_vendor_account_hooks(),
            "ecosystem": get_ecosystem_status(),
        }
    )


@mcp.tool()
def list_vendors() -> str:
    """List all modular EV charging network connectors and their supported plugs/live status."""
    return _j(
        {
            "ok": True,
            "canonical_url": f"{CANONICAL_URL}/",
            "vendors": list_vendor_catalog(),
        }
    )


@mcp.tool()
def list_vehicle_profiles() -> str:
    """List supported EV vehicle profiles (battery kWh, ports, NACS adapter, charge curve, cold-weather notes)."""
    return _j({"ok": True, "default_vehicle": "vw_id_buzz_2025", "vehicles": VEHICLE_PROFILES})


@mcp.tool()
async def sync_tesla_superchargers(force_refresh: bool = False) -> str:
    """Sync North America Tesla Superchargers from supercharge.info into local cache & FTS5 vault,
    separating Open-to-NACS / Magic Dock sites from legacy Tesla-only V2/V3 sites."""
    res = await _sync_tesla_superchargers(force_refresh=force_refresh, vault=get_vault())
    return _j(res)


@mcp.tool()
async def find_chargers_ahead(
    lat: float,
    lon: float,
    target_miles: float = 100.0,
    window_miles: float = 25.0,
    max_off_route_miles: float = 5.0,
    route_coords: list[list[float]] | None = None,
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
) -> str:
    """Answer route-corridor distance & tiredness queries like 'What Buzz-compatible chargers are in about 100 miles along our route?'
    Supports route polylines (auto-detects [lat,lon] or [lon,lat]), heading_deg OSRM highway projection,
    and offline SQLite dead-zone fallback."""
    res = await _find_chargers_ahead(
        lat,
        lon,
        target_miles=target_miles,
        window_miles=window_miles,
        max_off_route_miles=max_off_route_miles,
        route_coords=route_coords,
        heading_deg=heading_deg,
        vehicle=vehicle,
        compatible_only=compatible_only,
        network_filter=network_filter,
        min_kw=min_kw,
        min_stalls=min_stalls,
        required_amenities=required_amenities,
        speed_mph=speed_mph,
        temp_f=temp_f,
        limit=limit,
        offline_only=offline_only,
        vault=get_vault(),
    )
    return _j(res)


@mcp.tool()
async def search_chargers_near(
    lat: float,
    lon: float,
    radius_miles: float = 35.0,
    vehicle: str = "vw_id_buzz_2025",
    compatible_only: bool = True,
    network_filter: str = "",
    min_kw: int = 0,
    min_stalls: int = 0,
    required_amenities: list[str] | None = None,
    limit: int = 15,
    offline_only: bool = False,
) -> str:
    """Search DC fast chargers within `radius_miles` of (lat, lon) across all modular vendor connectors."""
    res = await _search_chargers_near(
        lat,
        lon,
        radius_miles=radius_miles,
        vehicle=vehicle,
        compatible_only=compatible_only,
        network_filter=network_filter,
        min_kw=min_kw,
        min_stalls=min_stalls,
        required_amenities=required_amenities,
        limit=limit,
        offline_only=offline_only,
        vault=get_vault(),
    )
    return _j(res)


@mcp.tool()
async def classify_station_compatibility(
    network: str,
    station_name: str = "",
    connectors: list[str] | None = None,
    kw: int = 0,
    lat: float | None = None,
    lon: float | None = None,
    vehicle: str = "vw_id_buzz_2025",
    access_code: str = "public",
    restricted_access: bool = False,
) -> str:
    """Check strict vehicle compatibility for a specific station (e.g. Tesla Open-to-NACS / Magic Dock vs Tesla-only, Rivian-only vs open)."""
    tesla_sites: list[dict[str, Any]] | None = None
    if lat is not None and lon is not None:
        tesla_sites = await get_connectors()["tesla_supercharger"].get_all_sites()
    vkey, prof = resolve_vehicle_profile(vehicle)
    station = {
        "name": station_name or network,
        "network": network,
        "connectors": connectors or [],
        "kw": kw,
        "lat": lat,
        "lon": lon,
        "access_code": access_code,
        "restricted_access": restricted_access,
    }
    res = classify_station_for_vehicle(station, vehicle=vkey, tesla_sites=tesla_sites)
    return _j({"ok": True, "vehicle_profile": vkey, "vehicle_name": prof["display_name"], "station": res})


@mcp.tool()
def estimate_ev_range(
    vehicle: str = "vw_id_buzz_2025",
    speed_mph: float = 70.0,
    temp_f: float = 65.0,
    start_soc: float = 80.0,
    min_arrival_soc: float = 10.0,
    headwind_mph: float = 0.0,
    wet_or_snow: bool = False,
    charge_from_soc: float | None = None,
    charge_to_soc: float = 80.0,
    charger_kw: int = 200,
) -> str:
    """Estimate real-world highway mi/kWh, full & usable range, and winter impact (e.g. 27°F at 70 mph in a 2025 VW ID. Buzz).
    Optionally include `charge_from_soc` to estimate charging time on a given kW stall."""
    rng = estimate_vehicle_range(
        vehicle,
        speed_mph=speed_mph,
        temp_f=temp_f,
        start_soc=start_soc,
        min_arrival_soc=min_arrival_soc,
        headwind_mph=headwind_mph,
        wet_or_snow=wet_or_snow,
    )
    out: dict[str, Any] = {"ok": True, "range": rng}
    if charge_from_soc is not None:
        out["charge_estimate"] = estimate_charge_minutes(
            vehicle, charge_from_soc, charge_to_soc, charger_kw, temp_f=temp_f
        )
    return _j(out)


@mcp.tool()
async def plan_ev_trip(
    origin: str,
    destination: str,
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
) -> str:
    """Plan a multi-stop EV road trip with winter/speed range physics, strict compatibility filtering,
    amenity filters (restrooms, coffee, food, pull_through, covered, 24h), reliability scoring, and backup stations."""
    res = await _plan_ev_trip(
        origin,
        destination,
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
        save_plan=save_plan,
        title=title,
        offline_only=offline_only,
        vault=get_vault(),
    )
    return _j(res)


@mcp.tool()
def list_saved_trips(limit: int = 20) -> str:
    """List saved EV trip plans stored locally in the OS-native SQLite vault."""
    return _j({"ok": True, "trips": get_vault().list_trip_plans(limit=limit)})


@mcp.tool()
async def prefetch_corridor_offline(
    origin: str,
    destination: str,
    corridor_radius_miles: float = 35.0,
    vehicle: str = "vw_id_buzz_2025",
) -> str:
    """Download and index chargers + highway polyline between origin and destination into the local
    SQLite FTS5 vault so rural interstate dead zones work 100% offline."""
    res = await _prefetch_corridor_offline(
        origin,
        destination,
        corridor_radius_miles=corridor_radius_miles,
        vehicle=vehicle,
        vault=get_vault(),
    )
    return _j(res)


@mcp.tool()
def search_offline_vault(
    query: str = "",
    network: str = "",
    buzz_only: bool = False,
    min_kw: int = 0,
    limit: int = 25,
) -> str:
    """Instant 100% offline SQLite FTS5 search across cached chargers (city, highway, amenities, network)."""
    vault = get_vault()
    items = vault.search_fts(query, network=network or None, buzz_only=buzz_only, min_kw=min_kw, limit=limit)
    return _j({"ok": True, "query": query, "count": len(items), "results": items, "vault_stats": vault.stats()})


@mcp.tool()
def inspect_vendor_account_hook(vendor_id: str = "") -> str:
    """Inspect read-only TWiN's Bridge live account hook options (EA, EVgo, ChargePoint, Tesla, PlugShare)."""
    if not vendor_id.strip():
        return _j(list_vendor_account_hooks())
    return _j(inspect_vendor_hook(vendor_id))


@mcp.tool()
def manage_config(action: str = "get", updates: dict[str, Any] | None = None) -> str:
    """Get or update local EV Charging MCP config (API keys masked on read, stored strictly outside repo)."""
    if (action or "get").strip().lower() == "set":
        return _j({"ok": True, "config": save_config(updates or {}, state_dir=get_state_dir())})
    return _j({"ok": True, "config": get_public_config(get_state_dir())})


@mcp.tool()
def manage_hosting(action: str = "status", port: int = DEFAULT_DASHBOARD_PORT) -> str:
    """Manage Local-Only vs opt-in Intranet (LAN) hosting, Server Manager registration, and Bearer token rotation."""
    act = (action or "status").strip().lower()
    if act == "enable_intranet":
        return _j(enable_intranet(get_state_dir(), port=port))
    if act == "disable_intranet":
        return _j(disable_intranet(get_state_dir(), port=port))
    if act == "rotate_token":
        return _j(rotate_token(get_state_dir(), port=port))
    if act == "register":
        return _j(register_with_server_manager(port=port, auto_start=False))
    if act == "start":
        reg = register_with_server_manager(port=port, auto_start=False)
        st = ensure_service_started_via_server_manager(port=port)
        return _j({"status": "start_requested", "registration": reg, "server_manager": st, "hosting": get_hosting_status(get_state_dir(), port=port)})
    return _j(get_hosting_status(get_state_dir(), port=port))


@mcp.tool()
def open_dashboard(port: int = DEFAULT_DASHBOARD_PORT) -> str:
    """Open Roshi's EV Charging Studio desktop app at canonical HTTPS URL `https://roshi.charging.local/`."""
    return _j(open_dashboard_window(port=port))


def main() -> None:
    apply_current_process_identity(SERVICE_ID, SERVICE_NAME)
    mcp.run()


if __name__ == "__main__":
    main()
