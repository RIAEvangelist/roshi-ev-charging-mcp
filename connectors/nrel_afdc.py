"""US DOE NLR/NREL Alternative Fuels Data Center (AFDC) DC Fast Connector + Overpass OSM fallback."""

from __future__ import annotations

import math
import re
from typing import Any

import httpx

from connectors.base import BaseVendorConnector

AFDC_ENDPOINTS = [
    "https://developer.nlr.gov/api/alt-fuel-stations/v1/nearest.json",
    "https://developer.nrel.gov/api/alt-fuel-stations/v1/nearest.json",
]
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
USER_AGENT = "Roshi-EV-Charging-MCP/0.1 (nrel-afdc-connector)"
CACHE_TTL_SEC = 12 * 3600
HTTP_TIMEOUT_SEC = 7.5


def _resolve_nrel_key() -> str:
    try:
        from ev_charging_mcp.config import resolve_api_key

        return resolve_api_key("nrel") or "DEMO_KEY"
    except Exception:
        import os

        return (os.environ.get("NREL_API_KEY") or os.environ.get("NLR_API_KEY") or "DEMO_KEY").strip()


def _extract_afdc_kw(st: dict[str, Any]) -> int:
    best = 0.0
    for unit in st.get("ev_charging_units") or []:
        conns = unit.get("connectors") if isinstance(unit, dict) else None
        if isinstance(conns, dict):
            for cname, cdata in conns.items():
                if cname in ("J1772COMBO", "TESLA", "J3400", "CHADEMO") and isinstance(cdata, dict):
                    pkw = cdata.get("power_kw")
                    if isinstance(pkw, (int, float)) and pkw > best:
                        best = float(pkw)
    if best > 0:
        return int(round(best))
    for field in ("ev_other_evse", "intersection_directions", "station_name"):
        m = re.search(r"(\d{2,3})\s*kW", str(st.get(field) or ""), re.IGNORECASE)
        if m and 24 <= int(m.group(1)) <= 600:
            return int(m.group(1))
    return 0


def _parse_afdc(st: dict[str, Any]) -> dict[str, Any] | None:
    lat, lon = st.get("latitude"), st.get("longitude")
    if lat is None or lon is None:
        return None
    if str(st.get("status_code") or "E").upper() not in ("E", ""):
        return None
    street = str(st.get("street_address") or "").strip()
    city = str(st.get("city") or "").strip()
    state = str(st.get("state") or "").strip()
    zip_code = str(st.get("zip") or "").strip()
    address = ", ".join(p for p in [street, city, f"{state} {zip_code}".strip()] if p)
    return {
        "id": f"afdc-{st.get('id')}",
        "name": str(st.get("station_name") or "EV Fast Charger").strip(),
        "network": str(st.get("ev_network") or "Non-Networked").strip(),
        "kw": _extract_afdc_kw(st),
        "stalls": int(st.get("ev_dc_fast_num") or 0),
        "lat": float(lat),
        "lon": float(lon),
        "address": address,
        "city": city,
        "state": state,
        "connectors": list(st.get("ev_connector_types") or []),
        "access_code": str(st.get("access_code") or "public"),
        "access_detail_code": str(st.get("access_detail_code") or ""),
        "access_days_time": str(st.get("access_days_time") or ""),
        "restricted_access": bool(st.get("restricted_access")),
        "facility_type": str(st.get("facility_type") or ""),
        "ev_other_evse": str(st.get("ev_other_evse") or ""),
        "ev_pricing": str(st.get("ev_pricing") or ""),
        "station_phone": str(st.get("station_phone") or ""),
        "live_availability_source": "federal_registry",
        "source": "nrel_afdc",
        "vendor_id": "nrel_afdc",
    }


def _parse_osm_kw(tags: dict[str, Any]) -> int:
    best = 0.0
    for key, val in tags.items():
        if any(tok in key.lower() for tok in ("output", "power", "watt", "kw")):
            m = re.search(r"(\d+(?:\.\d+)?)\s*(kW|kw|KW|W|w)?", str(val))
            if m:
                num = float(m.group(1))
                if (m.group(2) or "").lower() == "w" and num > 1000:
                    num /= 1000.0
                if best < num <= 600:
                    best = num
    return int(round(best))


def _parse_osm_connectors(tags: dict[str, Any]) -> list[str]:
    conns: list[str] = []
    for key, val in tags.items():
        if not key.startswith("socket:") or str(val).lower() in ("0", "no", "false"):
            continue
        k = key.lower()
        if any(t in k for t in ("ccs", "type1_combo", "combo")):
            if "J1772COMBO" not in conns:
                conns.append("J1772COMBO")
        elif any(t in k for t in ("nacs", "tesla_supercharger", "j3400")):
            if "TESLA" not in conns:
                conns.append("TESLA")
        elif "chademo" in k:
            if "CHADEMO" not in conns:
                conns.append("CHADEMO")
    return conns


def _parse_osm_amenities(tags: dict[str, Any]) -> list[str]:
    amen: list[str] = []
    if str(tags.get("covered") or "").lower() in ("yes", "roof"):
        amen.append("covered")
    if str(tags.get("hgv") or "").lower() in ("yes", "designated") or str(tags.get("trailer") or "").lower() == "yes":
        amen.append("pull_through")
    if str(tags.get("toilets") or "").lower() == "yes":
        amen.append("restrooms")
    if "24/7" in str(tags.get("opening_hours") or "").lower():
        amen.append("24h")
    return amen


class NrelAfdcConnector(BaseVendorConnector):
    vendor_id = "nrel_afdc"
    display_name = "US DOE NLR/NREL AFDC + OpenStreetMap Fallback"
    networks = (
        "Electrify America",
        "EVgo",
        "EVgo / Pilot Flying J",
        "ChargePoint",
        "IONNA",
        "Rivian Adventure Network",
        "Tesla Supercharger",
        "Shell Recharge",
        "bp pulse",
        "Francis Energy",
    )
    connectors_supported = ("CCS1", "NACS", "CHAdeMO")
    requires_api_key = False
    description = (
        "US Dept of Energy Alternative Fuels Data Center (developer.nlr.gov) DC fast directory "
        "using NREL_API_KEY/NLR_API_KEY or free DEMO_KEY, with SQLite caching and Overpass OSM fallback."
    )

    def __init__(self) -> None:
        self.last_status: dict[str, Any] = {"state": "idle"}

    async def fetch_near(
        self,
        lat: float,
        lon: float,
        radius_miles: float,
        *,
        vault: Any | None = None,
        ev_network: str | None = None,
    ) -> list[dict[str, Any]]:
        q_lat = round(lat, 1)
        q_lon = round(lon, 1)
        q_rad = int(min(85, max(20, math.ceil(radius_miles / 10.0) * 10)))
        net_key = (ev_network or "all").lower()
        cache_key = f"afdc:{net_key}:{q_lat:.1f}:{q_lon:.1f}:{q_rad}"

        if vault is not None:
            cached = vault.get_query_cache(cache_key, CACHE_TTL_SEC)
            if cached is not None:
                self.last_status = {"state": "cached", "source": "nrel_afdc", "count": len(cached)}
                return cached

        api_key = _resolve_nrel_key()
        params: dict[str, Any] = {
            "api_key": api_key,
            "fuel_type": "ELEC",
            "ev_charging_level": "dc_fast",
            "status": "E",
            "access": "public",
            "latitude": f"{lat:.5f}",
            "longitude": f"{lon:.5f}",
            "radius": str(q_rad),
            "limit": "100",
        }
        if ev_network:
            params["ev_network"] = ev_network

        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_SEC) as client:
            for url in AFDC_ENDPOINTS:
                try:
                    resp = await client.get(url, params=params)
                    if resp.status_code == 429:
                        self.last_status = {"state": "rate_limited", "source": "nrel_afdc"}
                        break
                    resp.raise_for_status()
                    raw = resp.json().get("fuel_stations") or []
                    parsed = [p for st in raw if (p := _parse_afdc(st)) is not None]
                    if vault is not None:
                        vault.put_query_cache(cache_key, "nrel_afdc", lat, lon, float(q_rad), parsed)
                    self.last_status = {"state": "ok", "source": "nrel_afdc", "count": len(parsed)}
                    return parsed
                except Exception as exc:
                    self.last_status = {"state": "error", "error": str(exc)}
                    continue

        if vault is not None:
            stale = vault.get_query_cache(cache_key, 30 * 24 * 3600)
            if stale:
                self.last_status = {"state": "stale_cache", "source": "nrel_afdc", "count": len(stale)}
                return stale

        osm_results = await self._fetch_overpass_fallback(lat, lon, min(45.0, float(q_rad)), vault=vault)
        if osm_results:
            self.last_status = {"state": "fallback_osm", "source": "osm_overpass", "count": len(osm_results)}
            return osm_results

        if vault is not None:
            box = vault.query_box(lat, lon, float(q_rad))
            self.last_status = {"state": "offline_vault", "source": "sqlite_vault", "count": len(box)}
            return box
        return []

    async def _fetch_overpass_fallback(
        self,
        lat: float,
        lon: float,
        radius_miles: float,
        *,
        vault: Any | None = None,
    ) -> list[dict[str, Any]]:
        q_lat, q_lon = round(lat, 1), round(lon, 1)
        q_rad = int(min(50, max(15, math.ceil(radius_miles / 10.0) * 10)))
        cache_key = f"osm:{q_lat:.1f}:{q_lon:.1f}:{q_rad}"
        if vault is not None:
            cached = vault.get_query_cache(cache_key, CACHE_TTL_SEC)
            if cached is not None:
                return cached

        radius_m = int(min(65000, q_rad * 1609.344))
        query = (
            f"[out:json][timeout:7];\n(\n"
            f'  node["amenity"="charging_station"](around:{radius_m},{lat:.5f},{lon:.5f});\n'
            f'  way["amenity"="charging_station"](around:{radius_m},{lat:.5f},{lon:.5f});\n'
            f");\nout center tags 120;"
        )
        elements: list[dict[str, Any]] = []
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_SEC) as client:
            for endpoint in OVERPASS_URLS:
                try:
                    r = await client.post(endpoint, data={"data": query})
                    r.raise_for_status()
                    elements = r.json().get("elements") or []
                    break
                except Exception:
                    continue

        parsed: list[dict[str, Any]] = []
        for el in elements:
            tags = el.get("tags") or {}
            elat = el.get("lat") if "lat" in el else (el.get("center") or {}).get("lat")
            elon = el.get("lon") if "lon" in el else (el.get("center") or {}).get("lon")
            if elat is None or elon is None:
                continue
            conns = _parse_osm_connectors(tags)
            kw = _parse_osm_kw(tags)
            blob = " ".join(str(tags.get(k, "")) for k in ("name", "operator", "brand", "network")).lower()
            if not (
                kw >= 50
                or "J1772COMBO" in conns
                or "TESLA" in conns
                or any(b in blob for b in ("electrify", "evgo", "supercharger", "ionna", "rivian", "pilot", "flying j"))
            ):
                continue
            cap_m = re.search(r"\d+", str(tags.get("capacity") or ""))
            address = " ".join(
                p
                for p in [
                    tags.get("addr:housenumber", ""),
                    tags.get("addr:street", ""),
                    tags.get("addr:city", ""),
                    tags.get("addr:state", ""),
                ]
                if p
            ).strip()
            amenities = _parse_osm_amenities(tags)
            parsed.append(
                {
                    "id": f"osm-{el.get('id')}",
                    "name": str(tags.get("name") or tags.get("operator") or tags.get("brand") or "EV Fast Charger"),
                    "network": str(tags.get("network") or tags.get("operator") or tags.get("brand") or "Public DC Fast"),
                    "kw": kw,
                    "stalls": int(cap_m.group(0)) if cap_m else 0,
                    "lat": float(elat),
                    "lon": float(elon),
                    "address": address,
                    "city": str(tags.get("addr:city") or ""),
                    "state": str(tags.get("addr:state") or ""),
                    "connectors": conns,
                    "amenities": amenities,
                    "amenity_provenance": "osm_tag" if amenities else "none_reported",
                    "access_code": "private" if str(tags.get("access", "")).lower() == "private" else "public",
                    "restricted_access": str(tags.get("access", "")).lower() in ("customers", "private"),
                    "facility_type": "",
                    "live_availability_source": "osm_registry",
                    "source": "osm_overpass",
                    "vendor_id": "nrel_afdc",
                }
            )
        if parsed and vault is not None:
            vault.put_query_cache(cache_key, "osm_overpass", lat, lon, float(q_rad), parsed)
        return parsed
