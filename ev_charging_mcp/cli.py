"""Standalone CLI for Roshi's EV Charging MCP (`roshi-ev-charging-cli`)."""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from compat import VEHICLE_PROFILES, estimate_vehicle_range
from storage import ChargingVault

from . import CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, __version__
from .config import get_public_config, get_state_dir, save_config
from .corridor import find_chargers_ahead, list_vendor_catalog, search_chargers_near, sync_tesla_superchargers
from .dashboard import serve_dashboard
from .desktop_app import open_dashboard_window
from .hosting import disable_intranet, enable_intranet, get_hosting_status, rotate_token
from .process_identity import apply_current_process_identity
from .roshi_ecosystem import get_ecosystem_status, register_with_server_manager
from .trip_planner import plan_ev_trip, prefetch_corridor_offline


def _p(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    apply_current_process_identity(SERVICE_ID, SERVICE_NAME)
    parser = argparse.ArgumentParser(prog="roshi-ev-charging-cli", description="Roshi's EV Charging MCP CLI")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("doctor", help="Inspect offline vault, vendors, hosting, and Roshi ecosystem")
    sub.add_parser("vendors", help="List modular vendor connectors")
    sub.add_parser("vehicles", help="List supported EV vehicle profiles")

    p_ts = sub.add_parser("sync-tesla", help="Sync Tesla supercharge.info Open-to-NACS / Magic Dock cache")
    p_ts.add_argument("--force", action="store_true")

    p_ah = sub.add_parser("ahead", help="Find compatible chargers N miles ahead along route or heading")
    p_ah.add_argument("lat", type=float)
    p_ah.add_argument("lon", type=float)
    p_ah.add_argument("--miles", type=float, default=100.0)
    p_ah.add_argument("--window", type=float, default=25.0)
    p_ah.add_argument("--heading", type=float, default=None)
    p_ah.add_argument("--max-detour", type=float, default=5.0)
    p_ah.add_argument("--vehicle", default="vw_id_buzz_2025")
    p_ah.add_argument("--network", default="")
    p_ah.add_argument("--temp-f", type=float, default=65.0)
    p_ah.add_argument("--speed-mph", type=float, default=70.0)
    p_ah.add_argument("--offline", action="store_true")
    p_ah.add_argument("--include-incompatible", action="store_true")

    p_near = sub.add_parser("near", help="Find compatible chargers near (lat, lon)")
    p_near.add_argument("lat", type=float)
    p_near.add_argument("lon", type=float)
    p_near.add_argument("--radius", type=float, default=35.0)
    p_near.add_argument("--vehicle", default="vw_id_buzz_2025")
    p_near.add_argument("--network", default="")
    p_near.add_argument("--offline", action="store_true")

    p_rng = sub.add_parser("range", help="Estimate real-world highway range (adjusted for speed & cold weather)")
    p_rng.add_argument("--vehicle", default="vw_id_buzz_2025")
    p_rng.add_argument("--speed", type=float, default=70.0)
    p_rng.add_argument("--temp-f", type=float, default=65.0)
    p_rng.add_argument("--start-soc", type=float, default=80.0)
    p_rng.add_argument("--min-soc", type=float, default=10.0)

    p_trip = sub.add_parser("plan-trip", help="Plan a multi-stop EV trip between origin and destination")
    p_trip.add_argument("origin")
    p_trip.add_argument("destination")
    p_trip.add_argument("--vehicle", default="vw_id_buzz_2025")
    p_trip.add_argument("--start-soc", type=float, default=90.0)
    p_trip.add_argument("--speed", type=float, default=70.0)
    p_trip.add_argument("--temp-f", type=float, default=65.0)
    p_trip.add_argument("--amenities", nargs="*", default=[])
    p_trip.add_argument("--save", action="store_true")
    p_trip.add_argument("--offline", action="store_true")

    p_pre = sub.add_parser("prefetch", help="Prefetch an interstate corridor into the offline FTS5 vault")
    p_pre.add_argument("origin")
    p_pre.add_argument("destination")
    p_pre.add_argument("--radius", type=float, default=35.0)

    p_srch = sub.add_parser("search", help="Search the offline SQLite FTS5 vault")
    p_srch.add_argument("query", nargs="?", default="")
    p_srch.add_argument("--network", default="")
    p_srch.add_argument("--buzz-only", action="store_true")
    p_srch.add_argument("--limit", type=int, default=25)

    p_cfg = sub.add_parser("config", help="View or update local config (optional API keys)")
    p_cfg.add_argument("--set-nrel-key", default=None)
    p_cfg.add_argument("--set-ocm-key", default=None)
    p_cfg.add_argument("--default-vehicle", default=None)

    p_host = sub.add_parser("hosting", help="Manage Local-Only / Intranet hosting & Studio daemon")
    hs = p_host.add_subparsers(dest="host_cmd")
    hs.add_parser("status")
    hs.add_parser("enable-intranet")
    hs.add_parser("disable-intranet")
    hs.add_parser("rotate-token")
    hs.add_parser("register")
    hs.add_parser("open-dashboard")
    p_srv = hs.add_parser("serve", help="Run the EV Charging Studio HTTP server")
    p_srv.add_argument("--port", type=int, default=DEFAULT_DASHBOARD_PORT)

    args = parser.parse_args(argv)
    vault = ChargingVault()
    state_dir = get_state_dir()

    if args.cmd == "doctor":
        _p(
            {
                "service_id": SERVICE_ID,
                "version": __version__,
                "canonical_url": f"{CANONICAL_URL}/",
                "vault": vault.stats(),
                "vendors": list_vendor_catalog(),
                "config": get_public_config(state_dir),
                "hosting": get_hosting_status(state_dir),
                "ecosystem": get_ecosystem_status(),
            }
        )
        return 0
    if args.cmd == "vendors":
        _p({"vendors": list_vendor_catalog()})
        return 0
    if args.cmd == "vehicles":
        _p({"vehicles": VEHICLE_PROFILES})
        return 0
    if args.cmd == "sync-tesla":
        _p(asyncio.run(sync_tesla_superchargers(force_refresh=args.force, vault=vault)))
        return 0
    if args.cmd == "ahead":
        _p(
            asyncio.run(
                find_chargers_ahead(
                    args.lat,
                    args.lon,
                    target_miles=args.miles,
                    window_miles=args.window,
                    heading_deg=args.heading,
                    max_off_route_miles=args.max_detour,
                    vehicle=args.vehicle,
                    network_filter=args.network,
                    temp_f=args.temp_f,
                    speed_mph=args.speed_mph,
                    offline_only=args.offline,
                    compatible_only=not args.include_incompatible,
                    vault=vault,
                )
            )
        )
        return 0
    if args.cmd == "near":
        _p(
            asyncio.run(
                search_chargers_near(
                    args.lat,
                    args.lon,
                    radius_miles=args.radius,
                    vehicle=args.vehicle,
                    network_filter=args.network,
                    offline_only=args.offline,
                    vault=vault,
                )
            )
        )
        return 0
    if args.cmd == "range":
        _p(estimate_vehicle_range(args.vehicle, speed_mph=args.speed, temp_f=args.temp_f, start_soc=args.start_soc, min_arrival_soc=args.min_soc))
        return 0
    if args.cmd == "plan-trip":
        _p(
            asyncio.run(
                plan_ev_trip(
                    args.origin,
                    args.destination,
                    vehicle=args.vehicle,
                    start_soc=args.start_soc,
                    speed_mph=args.speed,
                    temp_f=args.temp_f,
                    required_amenities=args.amenities,
                    save_plan=args.save,
                    offline_only=args.offline,
                    vault=vault,
                )
            )
        )
        return 0
    if args.cmd == "prefetch":
        _p(asyncio.run(prefetch_corridor_offline(args.origin, args.destination, corridor_radius_miles=args.radius, vault=vault)))
        return 0
    if args.cmd == "search":
        _p({"results": vault.search_fts(args.query, network=args.network or None, buzz_only=args.buzz_only, limit=args.limit)})
        return 0
    if args.cmd == "config":
        updates: dict[str, Any] = {}
        if args.set_nrel_key is not None:
            updates["nrel_api_key"] = args.set_nrel_key
        if args.set_ocm_key is not None:
            updates["openchargemap_api_key"] = args.set_ocm_key
        if args.default_vehicle is not None:
            updates["default_vehicle"] = args.default_vehicle
        _p(save_config(updates, state_dir) if updates else get_public_config(state_dir))
        return 0
    if args.cmd == "hosting":
        if args.host_cmd == "serve":
            serve_dashboard(port=args.port, vault=vault)
            return 0
        if args.host_cmd == "enable-intranet":
            _p(enable_intranet(state_dir))
            return 0
        if args.host_cmd == "disable-intranet":
            _p(disable_intranet(state_dir))
            return 0
        if args.host_cmd == "rotate-token":
            _p(rotate_token(state_dir))
            return 0
        if args.host_cmd == "register":
            _p(register_with_server_manager(port=DEFAULT_DASHBOARD_PORT, auto_start=False))
            return 0
        if args.host_cmd == "open-dashboard":
            _p(open_dashboard_window(port=DEFAULT_DASHBOARD_PORT))
            return 0
        _p(get_hosting_status(state_dir))
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
