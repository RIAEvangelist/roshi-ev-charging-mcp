"""OpenChargeMap v3 community DC fast-charging connector.

Uses optional OPENCHARGEMAP_API_KEY / OCM_API_KEY (or `<state_dir>/config.json`).
Reports an explicit warning status when no API key is configured or if OpenChargeMap
returns HTTP 403/429 — never fails silently with hidden empty stubs.
"""

from __future__ import annotations

import math
from typing import Any

import httpx

from connectors.base import BaseVendorConnector

OCM_API_URL = "https://api.openchargemap.io/v3/poi/"
USER_AGENT = "Roshi-EV-Charging-MCP/0.1 (openchargemap-connector)"
CACHE_TTL_SEC = 12 * 3600
HTTP_TIMEOUT_SEC = 7.5

# OpenChargeMap ConnectionTypeID mapping
_CONN_MAP = {
    32: "J1772COMBO",  # CCS Type 1
    33: "J1772COMBO",  # CCS Type 2 (rare in US)
    27: "TESLA",       # Tesla Supercharger / NACS
    1041: "NACS",      # NACS SAE J3400
    2: "CHADEMO",
    1: "J1772",
}


def _resolve_ocm_key() -> str:
    try:
        from ev_charging_mcp.config import resolve_api_key

        return resolve_api_key("openchargemap")
    except Exception:
        import os

        return (os.environ.get("OPENCHARGEMAP_API_KEY") or os.environ.get("OCM_API_KEY") or "").strip()


class OpenChargeMapConnector(BaseVendorConnector):
    vendor_id = "openchargemap"
    display_name = "OpenChargeMap (Community DC Fast Registry)"
    networks = ("OpenChargeMap", "Multi-Network Community")
    connectors_supported = ("CCS1", "NACS", "CHAdeMO")
    requires_api_key = True
    description = (
        "OpenChargeMap v3 community EV station & amenity registry. Works best with a free "
        "OPENCHARGEMAP_API_KEY stored in OS-native state config. Degrades honestly with cache "
        "or status warning when unconfigured."
    )

    def __init__(self) -> None:
        self.last_status: dict[str, Any] = {"state": "idle"}

    @staticmethod
    def _parse_poi(poi: dict[str, Any]) -> dict[str, Any] | None:
        addr = poi.get("AddressInfo") or {}
        lat, lon = addr.get("Latitude"), addr.get("Longitude")
        if lat is None or lon is None:
            return None
        status = poi.get("StatusType") or {}
        if status and status.get("IsOperational") is False:
            return None

        conns_raw = poi.get("Connections") or []
        connectors: list[str] = []
        max_kw = 0.0
        dc_points = 0
        for c in conns_raw:
            ctype = int(c.get("ConnectionTypeID") or 0)
            mapped = _CONN_MAP.get(ctype)
            if mapped and mapped not in connectors:
                connectors.append(mapped)
            pkw = float(c.get("PowerKW") or 0.0)
            if pkw > max_kw:
                max_kw = pkw
            lvl = int(c.get("LevelID") or 0)
            if lvl == 3 or pkw >= 40:
                dc_points += int(c.get("Quantity") or 1)
        if dc_points == 0 and max_kw < 40:
            return None

        op = poi.get("OperatorInfo") or {}
        net_name = str(op.get("Title") or "Public DC Fast").strip()
        street = str(addr.get("AddressLine1") or "").strip()
        city = str(addr.get("Town") or "").strip()
        state = str(addr.get("StateOrProvince") or "").strip()
        zip_code = str(addr.get("Postcode") or "").strip()
        full_addr = ", ".join(p for p in [street, city, f"{state} {zip_code}".strip()] if p)
        usage_type = poi.get("UsageType") or {}
        is_private = bool(usage_type.get("IsAccessKeyRequired")) or "private" in str(usage_type.get("Title") or "").lower()

        return {
            "id": f"ocm-{poi.get('ID')}",
            "name": str(addr.get("Title") or net_name).strip(),
            "network": net_name,
            "kw": int(round(max_kw)),
            "stalls": int(poi.get("NumberOfPoints") or dc_points or 0),
            "lat": float(lat),
            "lon": float(lon),
            "address": full_addr,
            "city": city,
            "state": state,
            "connectors": connectors,
            "access_code": "private" if is_private else "public",
            "restricted_access": bool(usage_type.get("IsMembershipRequired") or is_private),
            "facility_type": "",
            "usage_cost": str(poi.get("UsageCost") or ""),
            "usage_notes": str(addr.get("AccessComments") or ""),
            "live_availability_source": "community_registry",
            "source": "openchargemap",
            "vendor_id": "openchargemap",
        }

    async def fetch_near(
        self,
        lat: float,
        lon: float,
        radius_miles: float,
        *,
        vault: Any | None = None,
    ) -> list[dict[str, Any]]:
        q_lat, q_lon = round(lat, 1), round(lon, 1)
        q_rad = int(min(75, max(15, math.ceil(radius_miles / 10.0) * 10)))
        cache_key = f"ocm:{q_lat:.1f}:{q_lon:.1f}:{q_rad}"
        if vault is not None:
            cached = vault.get_query_cache(cache_key, CACHE_TTL_SEC)
            if cached is not None:
                self.last_status = {"state": "cached", "count": len(cached)}
                return cached

        api_key = _resolve_ocm_key()
        headers = {"User-Agent": USER_AGENT}
        if api_key:
            headers["X-API-Key"] = api_key

        params = {
            "output": "json",
            "latitude": f"{lat:.5f}",
            "longitude": f"{lon:.5f}",
            "distance": str(q_rad),
            "distanceunit": "Miles",
            "levelid": "3",
            "maxresults": "60",
            "compact": "false",
            "verbose": "false",
        }
        try:
            async with httpx.AsyncClient(headers=headers, timeout=HTTP_TIMEOUT_SEC) as client:
                resp = await client.get(OCM_API_URL, params=params)
                if resp.status_code in (401, 403):
                    self.last_status = {
                        "state": "needs_api_key",
                        "http_status": resp.status_code,
                        "message": "OpenChargeMap requires a free API key (set OPENCHARGEMAP_API_KEY via manage_config).",
                    }
                    return []
                if resp.status_code == 429:
                    self.last_status = {"state": "rate_limited", "http_status": 429}
                    return []
                resp.raise_for_status()
                raw = resp.json() or []
            parsed = [p for poi in raw if (p := self._parse_poi(poi)) is not None]
            if vault is not None and parsed:
                vault.put_query_cache(cache_key, "openchargemap", lat, lon, float(q_rad), parsed)
            self.last_status = {"state": "ok", "count": len(parsed), "api_key_configured": bool(api_key)}
            return parsed
        except Exception as exc:
            self.last_status = {"state": "error", "error": str(exc)}
            if vault is not None:
                stale = vault.get_query_cache(cache_key, 30 * 24 * 3600)
                if stale:
                    self.last_status["state"] = "stale_cache"
                    return stale
            return []
