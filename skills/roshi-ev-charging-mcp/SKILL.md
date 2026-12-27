---
name: roshi-ev-charging-mcp
description: 100% local-first unified EV charging MCP server, CLI, and Studio dashboard (https://roshi.charging.local/, port 8842) with modular vendor connectors (Tesla Open-to-NACS / Magic Dock vs Tesla-only, Electrify America, EVgo / Pilot Flying J / GM Energy, ChargePoint, IONNA, Rivian, NREL AFDC, OpenChargeMap), route-corridor distance queries, SQLite FTS5 offline dead-zone vault, cold-weather 2025 VW ID. Buzz range physics, and multi-stop EV Trip Planner foundation. Use whenever searching EV fast chargers, verifying Tesla/Rivian compatibility, estimating winter highway range, prefetching dead-zone corridors, or planning EV road trips.
---

# Roshi's EV Charging MCP

100% local-first EV fast-charging hub for **Hermes**, **Antigravity**, **Codex**, **Claude Code**, **VS Code**, and custom clients (`https://roshi.charging.local/`, port `8842`, `auto_start=False`).

## Core Tools

- `charging_doctor` — Diagnostics: offline vault stats, vendor registry, masked config, hosting mode, TWiN's Bridge hooks, Roshi ecosystem health.
- `list_vendors` / `list_vehicle_profiles` — Inspect modular connectors and EV profiles (default: `vw_id_buzz_2025` — 91/86 kWh, 200 kW curve, CCS1 + NACS adapter, rear-passenger port).
- `sync_tesla_superchargers(force_refresh=False)` — Sync North America `supercharge.info` dataset (Open-to-NACS V3/V4, Magic Dock, Tesla-only V2/V3 excluded, V3 short-cable vs V4 long-cable guidance).
- `find_chargers_ahead(lat, lon, target_miles=100, window_miles=25, max_off_route_miles=5, route_coords=..., heading_deg=..., vehicle="vw_id_buzz_2025", temp_f=65, offline_only=False)` — Route-corridor tiredness/distance queries (*"What Buzz-compatible chargers are in ~100 miles along our route?"*).
- `search_chargers_near(lat, lon, radius_miles=35, ...)` — Radius search across modular vendor connectors.
- `classify_station_compatibility(network, station_name, connectors, kw, lat, lon, vehicle="vw_id_buzz_2025")` — Strict compatibility verification (cross-referencing Tesla cache & Rivian open-to-all status).
- `estimate_ev_range(vehicle="vw_id_buzz_2025", speed_mph=70, temp_f=27, start_soc=80, min_arrival_soc=10, charge_from_soc=...)` — Real-world highway mi/kWh adjusted for aerodynamic speed, cold weather (e.g. 27°F winter highway), headwind, and wet/snow conditions, plus piecewise DC charge-curve minutes.
- `plan_ev_trip(origin, destination, start_soc=90, speed_mph=70, temp_f=27, required_amenities=[...], preferred_networks=[...], save_plan=False)` — Multi-stop EV trip planner foundation with backup chargers, amenity relaxation warnings, and charging-desert detection.
- `list_saved_trips` — List trips persisted in SQLite.
- `prefetch_corridor_offline(origin, destination, corridor_radius_miles=35)` — Cache a full interstate corridor into SQLite FTS5 for zero-signal dead zones.
- `search_offline_vault(query, network="", buzz_only=False, min_kw=0)` — Instant offline FTS5 search.
- `inspect_vendor_account_hook(vendor_id="")` — Read-only TWiN's Bridge hooks (EA, EVgo, ChargePoint, Tesla, PlugShare).
- `manage_config(action="get"|"set", updates={...})` — Optional `nrel_api_key` / `openchargemap_api_key` stored outside repo (masked on read).
- `manage_hosting(action="status"|"enable_intranet"|"disable_intranet"|"rotate_token"|"register"|"start")` / `open_dashboard` — Canonical Studio UI at `https://roshi.charging.local/`.

## Standalone CLI

```powershell
roshi-ev-charging-cli doctor
roshi-ev-charging-cli sync-tesla
roshi-ev-charging-cli ahead 35.26 -112.19 --miles 100 --heading 85 --temp-f 27
roshi-ev-charging-cli range --vehicle vw_id_buzz_2025 --speed 70 --temp-f 27 --start-soc 80 --min-soc 10
roshi-ev-charging-cli plan-trip "Albuquerque, NM" "Flagstaff, AZ" --temp-f 27 --save
roshi-ev-charging-cli prefetch "Albuquerque, NM" "Flagstaff, AZ" --radius 35
roshi-ev-charging-cli search "Winslow" --buzz-only
```
