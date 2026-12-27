<!-- mcp-name: io.github.RIAEvangelist/roshi-ev-charging-mcp -->

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-ev-charging-mcp/">
    <img src="assets/roshi-ev-charging-mcp-header.png" alt="Roshi's EV Charging MCP Sanctuary" width="100%" />
  </a>
</p>

<h1 align="center">Roshi's EV Charging MCP</h1>

<p align="center">
  <strong>100% local-first unified EV DC fast-charging MCP, offline dead-zone vault, cold-weather 2025 VW ID. Buzz range physics, and multi-stop EV Trip Planner foundation.</strong>
</p>

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-ev-charging-mcp/">Documentation Site</a> ·
  <a href="https://riaevangelist.github.io/roshi-ev-charging-mcp/vendors.html">Vendor Connectors</a> ·
  <a href="https://riaevangelist.github.io/roshi-ev-charging-mcp/trip-planner.html">Trip Planner</a> ·
  <a href="https://riaevangelist.github.io/roshi-ev-charging-mcp/setup.html">Setup</a> ·
  <a href="https://github.com/RIAEvangelist/roshi-ev-charging-mcp">GitHub Repository</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.1.0-d4a853" alt="Version" />
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-38bdf8" alt="Python" />
  <img src="https://img.shields.io/badge/MCP-stdio%20%7C%20REST-08101c" alt="MCP" />
  <img src="https://img.shields.io/badge/hosts-Hermes%20%7C%20Antigravity%20%7C%20Claude%20%7C%20Codex%20%7C%20VS%20Code-d4a853" alt="Hosts" />
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-38bdf8" alt="Platforms" />
  <img src="https://img.shields.io/badge/license-MIT-green" alt="License" />
</p>

> **100% Local-First Notice:** This MCP server is designed to be **installed and run locally on your own machine, device, or private server** — never a cloud SaaS. All cached charging stations, SQLite FTS5 dead-zone vaults, saved trip plans, and optional API keys stay strictly on hardware you control (`%LOCALAPPDATA%\TWiN\Roshi-MCP\ev-charging\` on Windows). Optional Intranet (LAN) sharing is strictly opt-in and Bearer-authenticated.

## Built for Real Road Trips (including 2025 VW ID. Buzz "Herbie")

- **Strict Tesla Supercharger Filtering** — Cross-references North America `supercharge.info` locally to separate **Open-to-NACS V3/V4** (VW partner + adapter) and **Magic Dock** sites from legacy **Tesla-only V2/V3** stations that refuse non-Tesla EVs — plus **V3 short-cable vs V4 long-cable** warnings for the Buzz's rear-passenger port.
- **Modular Per-Vendor Connectors** — Tesla Supercharger, Electrify America (150/350 kW + VW Plug & Charge metadata), EVgo + Pilot Flying J / GM Energy (pull-through travel-center canopies), ChargePoint (DC fast + Omni Port), IONNA (400 kW Rechargeries), Rivian Adventure Network (open-to-all filter), US DOE NLR/NREL AFDC (+ Overpass OSM fallback), and OpenChargeMap v3.
- **Route-Corridor Distance & Tiredness Queries** — Ask *"What Buzz-compatible chargers are in about 100 miles along our route?"* with route polyline auto-detection (`[lat,lon]` or `[lon,lat]`) or live highway `heading_deg` OSRM projection.
- **Cold-Weather EV Trip Planner Foundation** — 2025 VW ID. Buzz battery kWh (`91/86 kWh`), piecewise `10–80%` charge curve (`200 kW` peak), highway `mi/kWh` adjusted for cruising speed and **27°F winter highway driving**, amenity filtering (`restrooms`, `coffee`, `food`, `pull_through`, `covered`, `24h`), reliability heuristics, backup nearby stations, and offline corridor prefetching.
- **First-Class Across Open-Source & Local AI Hosts** — Works natively with **Hermes**, OpenClaw, goose, Cline, Continue, VS Code, Antigravity, Codex, Claude Code, standalone CLI (`roshi-ev-charging-cli`), and canonical Studio Dashboard (`https://roshi.charging.local/`, port `8842`, `auto_start=False`).

## Quick Start

```powershell
# Zero-touch stdio MCP launch (auto-creates venv & branded launcher)
python bootstrap_mcp.py

# Or install editable for CLI & Studio development
pip install -e ".[dev]"
roshi-ev-charging-cli sync-tesla
roshi-ev-charging-cli range --vehicle vw_id_buzz_2025 --speed 70 --temp-f 27
roshi-ev-charging-cli ahead 35.26 -112.19 --miles 100 --heading 85 --temp-f 27
roshi-ev-charging-cli hosting serve --port 8842
```

Open **`https://roshi.charging.local/`** (registered automatically with `roshi-server-manager-mcp` when running, `auto_start=False`).
