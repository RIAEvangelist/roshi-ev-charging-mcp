"""Read-only TWiN's Bridge MV3 vendor account hooks for live charging networks.

Allows optional inspection of signed-in web sessions (Electrify America, EVgo,
ChargePoint, Tesla, PlugShare) through the user's real browser via Roshi Server Manager's
TWiN's Bridge relay — strictly read-only, never automates passwords, never bypasses
2FA/CAPTCHAs, and never logs or persists session cookies/tokens.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from .roshi_ecosystem import SERVER_MANAGER_URL, get_local_opener

VENDOR_WEB_HOOKS: dict[str, dict[str, Any]] = {
    "electrify_america": {
        "vendor_id": "electrify_america",
        "display_name": "Electrify America",
        "portal_url": "https://account.electrifyamerica.com/",
        "map_url": "https://www.electrifyamerica.com/locate-charger/",
        "capabilities": ["vw_plan_balance", "plug_and_charge_status", "live_stall_map"],
        "notes": "Read-only session inspection via TWiN's Bridge when signed in (no passwords stored).",
    },
    "evgo": {
        "vendor_id": "evgo",
        "display_name": "EVgo / Pilot Flying J",
        "portal_url": "https://account.evgo.com/",
        "map_url": "https://www.evgo.com/find-a-charger/",
        "capabilities": ["live_stall_availability", "autocharge_plus_status", "session_history"],
        "notes": "Supports EVgo + Pilot Flying J / GM Energy highway travel centers.",
    },
    "chargepoint": {
        "vendor_id": "chargepoint",
        "display_name": "ChargePoint",
        "portal_url": "https://driver.chargepoint.com/",
        "map_url": "https://driver.chargepoint.com/mapCenter/",
        "capabilities": ["live_port_status", "waitlist_visibility", "pricing_preview"],
        "notes": "Read-only map/port status inspection via signed-in Chrome profile.",
    },
    "tesla_supercharger": {
        "vendor_id": "tesla_supercharger",
        "display_name": "Tesla Supercharger",
        "portal_url": "https://www.tesla.com/teslaaccount",
        "map_url": "https://www.tesla.com/findus?v=2&filters=nacs%2Cparty",
        "capabilities": ["open_to_nacs_filter", "membership_pricing_preview", "live_stall_count"],
        "notes": "Uses supercharge.info offline cache primarily; TWiN's Bridge supplements live pricing/stalls.",
    },
    "plugshare": {
        "vendor_id": "plugshare",
        "display_name": "PlugShare (Community Reliability)",
        "portal_url": "https://www.plugshare.com/",
        "map_url": "https://www.plugshare.com/",
        "capabilities": ["recent_checkins", "broken_stall_warnings", "amenity_photos"],
        "notes": "Read-only community check-in hook via TWiN's Bridge (respects user login & rate limits).",
    },
}


def get_twin_bridge_status() -> dict[str, Any]:
    """Probe whether Roshi Server Manager's TWiN's Bridge relay is currently online."""
    for path in ("/api/v1/bridge/status", "/api/v1/twin-bridge/status"):
        url = f"{SERVER_MANAGER_URL}{path}"
        req = urllib.request.Request(url, method="GET")
        try:
            with get_local_opener().open(req, timeout=0.6) as resp:
                if 200 <= resp.status < 300:
                    data = json.loads(resp.read().decode("utf-8"))
                    return {
                        "available": True,
                        "endpoint": url,
                        "status": data,
                    }
        except Exception:
            continue
    return {
        "available": False,
        "endpoint": f"{SERVER_MANAGER_URL}/api/v1/bridge/status",
        "status": "offline_or_uninstalled",
        "message": (
            "TWiN's Bridge relay is not currently reachable on Roshi Server Manager. "
            "Public vendor connectors (Tesla supercharge.info, NREL AFDC, Overpass OSM, OpenChargeMap) "
            "remain 100% functional without TWiN's Bridge."
        ),
    }


def list_vendor_account_hooks() -> dict[str, Any]:
    bridge = get_twin_bridge_status()
    return {
        "twin_bridge": bridge,
        "mode": "read_only_only",
        "hooks": list(VENDOR_WEB_HOOKS.values()),
    }


def inspect_vendor_hook(vendor_id: str) -> dict[str, Any]:
    key = (vendor_id or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "ea": "electrify_america",
        "tesla": "tesla_supercharger",
        "pilot": "evgo",
        "cp": "chargepoint",
    }
    key = aliases.get(key, key)
    hook = VENDOR_WEB_HOOKS.get(key)
    if not hook:
        return {
            "ok": False,
            "error": f"Unknown vendor hook '{vendor_id}'.",
            "available_vendors": sorted(VENDOR_WEB_HOOKS.keys()),
        }
    bridge = get_twin_bridge_status()
    return {
        "ok": True,
        "mode": "read_only_only",
        "hook": hook,
        "twin_bridge": bridge,
        "next_step": (
            f"Open {hook['portal_url']} in your signed-in Chrome profile with TWiN's Bridge enabled "
            "to inspect live stall status or account plan metadata (passwords & cookies are never read)."
            if bridge.get("available")
            else f"Public data works offline without TWiN's Bridge; install/enable TWiN's Bridge to attach live {hook['display_name']} sessions."
        ),
    }
