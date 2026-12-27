"""Roshi's EV Charging MCP (`roshi-ev-charging-mcp`).

100% local-first unified EV fast-charging MCP server, CLI, modular per-vendor connector
suite (with strict Tesla Open-to-NACS / Magic Dock vs Tesla-only filtering), route-corridor
distance & tiredness queries, SQLite FTS5 interstate dead-zone vault, EV Trip Planner
foundation, and Studio Dashboard (`https://roshi.charging.local/`).
"""

from __future__ import annotations

__version__ = "0.1.0"

SERVICE_ID = "roshi-ev-charging-mcp"
SERVICE_NAME = "Roshi's EV Charging MCP"
SERVICE_SHORT_NAME = "Roshi EV Charging"
CANONICAL_HOSTNAME = "roshi.charging.local"
CANONICAL_URL = f"https://{CANONICAL_HOSTNAME}"
DEFAULT_DASHBOARD_PORT = 8842
