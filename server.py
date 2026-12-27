"""Backwards-compatible root entrypoint shim for Roshi's EV Charging MCP (`roshi-ev-charging-mcp`).

Re-exports the canonical FastMCP server from `ev_charging_mcp.server` plus convenience
wrappers matching the initial v0.1.0 scaffold.
"""

from __future__ import annotations

from typing import Any

from compat import VEHICLE_PROFILES, classify_station_for_vehicle, resolve_vehicle_profile
from connectors import build_default_connectors
from ev_charging_mcp import (
    CANONICAL_URL,
    DEFAULT_DASHBOARD_PORT as DEFAULT_PORT,
    SERVICE_ID as SERVER_NAME,
    __version__ as SERVER_VERSION,
)
from ev_charging_mcp.corridor import (
    find_chargers_ahead,
    list_vendor_catalog,
    sync_tesla_superchargers,
)
from ev_charging_mcp.server import get_vault, main, mcp
from storage import get_storage_root

AUTO_START = False

SERVER_REGISTRATION = {
    "id": SERVER_NAME,
    "name": "Roshi's EV Charging MCP",
    "canonical_url": f"{CANONICAL_URL}/",
    "host": "127.0.0.1",
    "port": DEFAULT_PORT,
    "auto_start": AUTO_START,
    "exposure": "local_only",
}


async def find_chargers_along_route(
    lat: float,
    lon: float,
    target_miles: float = 100.0,
    window_miles: float = 25.0,
    max_off_route_miles: float = 5.0,
    route_coords: list[list[float]] | None = None,
    heading_deg: float | None = None,
    vehicle: str = "vw_id_buzz_2025",
    compatible_only: bool = True,
    network_filter: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    return await find_chargers_ahead(
        lat,
        lon,
        target_miles=target_miles,
        window_miles=window_miles,
        max_off_route_miles=max_off_route_miles,
        route_coords=route_coords,
        heading_deg=heading_deg,
        vehicle=vehicle,
        compatible_only=compatible_only,
        network_filter=network_filter or "",
        limit=limit,
        vault=get_vault(),
    )


async def check_vehicle_compatibility(
    network: str,
    station_name: str = "",
    connectors: list[str] | None = None,
    kw: int = 0,
    lat: float | None = None,
    lon: float | None = None,
    vehicle: str = "vw_id_buzz_2025",
    access_code: str = "public",
    restricted_access: bool = False,
) -> dict[str, Any]:
    from ev_charging_mcp.corridor import get_connectors

    tesla_sites = None
    if lat is not None and lon is not None:
        tesla_sites = await get_connectors()["tesla_supercharger"].get_all_sites()
    vkey, prof = resolve_vehicle_profile(vehicle)
    res = classify_station_for_vehicle(
        {
            "name": station_name or network,
            "network": network,
            "connectors": connectors or [],
            "kw": kw,
            "lat": lat,
            "lon": lon,
            "access_code": access_code,
            "restricted_access": restricted_access,
        },
        vehicle=vkey,
        tesla_sites=tesla_sites,
    )
    return {
        "ok": True,
        "vehicle": vkey,
        "vehicle_profile": prof,
        "network": res["network"],
        "kw": res["kw"],
        "compatible": res["compatible"],
        "buzz_compatible": res["buzz_compatible"],
        "status": res["buzz_status"],
        "badge": res["buzz_badge"],
        "reason": res["compat_reason"],
    }


def list_vendor_connectors() -> dict[str, Any]:
    return {
        "ok": True,
        "server": SERVER_REGISTRATION,
        "storage_root": str(get_storage_root()),
        "connectors": list_vendor_catalog(),
        "vehicle_profiles": VEHICLE_PROFILES,
    }


async def sync_tesla_nacs_sites(force_refresh: bool = False, index_into_vault: bool = False) -> dict[str, Any]:
    res = await sync_tesla_superchargers(force_refresh=force_refresh, vault=get_vault() if index_into_vault else None)
    if index_into_vault and "vault_indexed_stations" in res:
        res["indexed_into_vault"] = res["vault_indexed_stations"]
    return res


def search_charging_vault(query: str = "", network: str | None = None, buzz_only: bool = False, limit: int = 20) -> dict[str, Any]:
    vault = get_vault()
    items = vault.search_fts(query=query, network=network, buzz_only=buzz_only, limit=limit)
    return {"ok": True, "query": query, "network": network, "buzz_only": buzz_only, "count": len(items), "results": items, "vault_stats": vault.stats()}


__all__ = [
    "AUTO_START",
    "CANONICAL_URL",
    "DEFAULT_PORT",
    "SERVER_NAME",
    "SERVER_REGISTRATION",
    "SERVER_VERSION",
    "build_default_connectors",
    "check_vehicle_compatibility",
    "find_chargers_along_route",
    "get_vault",
    "list_vendor_connectors",
    "main",
    "mcp",
    "search_charging_vault",
    "sync_tesla_nacs_sites",
]

if __name__ == "__main__":
    main()
