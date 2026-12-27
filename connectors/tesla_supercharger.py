"""Tesla Supercharger connector with authoritative Open-to-NACS / VW / Magic Dock filtering.

Uses supercharge.info live dataset cached locally for 24h in OS-native storage
so interstate dead zones stay fast (<10ms) and legacy Tesla V2 / Tesla-only V3 sites
are NEVER falsely reported as Buzz/CCS-compatible.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from pathlib import Path
from typing import Any

import httpx

from compat import haversine_miles
from connectors.base import BaseVendorConnector
from storage import get_tesla_cache_path

SUPERCHARGE_INFO_URL = "https://supercharge.info/service/supercharge/allSites"
USER_AGENT = "Roshi-EV-Charging-MCP/0.1 (tesla-nacs-connector)"
TESLA_CACHE_TTL_SEC = 24 * 3600


class TeslaSuperchargerConnector(BaseVendorConnector):
    vendor_id = "tesla_supercharger"
    display_name = "Tesla Supercharger (NACS Partner / VW / Magic Dock)"
    networks = ("Tesla Supercharger", "Tesla")
    connectors_supported = ("NACS", "Magic Dock CCS1")
    requires_api_key = False
    description = (
        "Authoritative Tesla Supercharger connector backed by supercharge.info with 24h local cache. "
        "Separates Open-to-NACS V3/V4 (VW-compatible with adapter) and Magic Dock from Tesla-only V2/V3 sites, "
        "and reports V3 short-cable vs V4 long-cable guidance for rear-passenger port EVs like VW ID. Buzz."
    )

    def __init__(self, cache_path: Path | None = None) -> None:
        self.cache_path = cache_path or get_tesla_cache_path()
        self._mem_loaded_at: float = 0.0
        self._mem_sites: list[dict[str, Any]] = []
        self._lock: asyncio.Lock | None = None

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    @staticmethod
    def _parse_site(raw: dict[str, Any]) -> dict[str, Any] | None:
        status = str(raw.get("status") or "").upper()
        if status not in ("OPEN", "EXPANDING"):
            return None
        gps = raw.get("gps") or {}
        lat, lon = gps.get("latitude"), gps.get("longitude")
        if lat is None or lon is None:
            return None
        addr = raw.get("address") or {}
        country = str(addr.get("country") or "")
        if country and country.upper() not in ("USA", "UNITED STATES", "CANADA", "MEXICO"):
            return None
        plugs = raw.get("plugs") if isinstance(raw.get("plugs"), dict) else {}
        stalls_obj = raw.get("stalls") if isinstance(raw.get("stalls"), dict) else {}
        v2_cnt = int(stalls_obj.get("v2") or 0)
        v3_cnt = int(stalls_obj.get("v3") or 0)
        v4_cnt = int(stalls_obj.get("v4") or 0)
        urban_cnt = int(stalls_obj.get("urban") or 0)
        total_stalls = int(raw.get("stallCount") or 0) or (v2_cnt + v3_cnt + v4_cnt + urban_cnt)

        ccs1 = int(plugs.get("ccs1") or 0)
        multi = int(plugs.get("multi") or 0)
        nacs = int(plugs.get("nacs") or 0)
        tpc = int(plugs.get("tpc") or 0)
        other_evs = bool(raw.get("otherEVs"))
        magic_dock = (ccs1 > 0 or multi > 0) and other_evs

        if v4_cnt > 0:
            generation = "V4"
            cable_note = "V4 longer cables — easy pull-in for VW ID. Buzz rear-passenger port."
        elif v3_cnt > 0:
            generation = "V3"
            cable_note = (
                "V3 shorter cables — rear-passenger port may use right-most stall or adjacent bay per Tesla guidance."
                if other_evs
                else "Tesla-only V3 site."
            )
        elif v2_cnt > 0:
            generation = "V2"
            cable_note = "Legacy V2 (150 kW) — incompatible with non-Tesla CCS/NACS partner EVs."
        elif urban_cnt > 0:
            generation = "Urban"
            cable_note = "Urban Supercharger (72 kW) — generally Tesla-only."
        else:
            generation = "Unknown"
            cable_note = ""

        street = str(addr.get("street") or "").strip()
        city = str(addr.get("city") or "").strip()
        state = str(addr.get("state") or "").strip()
        zip_code = str(addr.get("zip") or "").strip()
        address = ", ".join(p for p in [street, city, f"{state} {zip_code}".strip()] if p)
        raw_name = str(raw.get("name") or "").strip()
        name = raw_name if raw_name.lower().startswith("tesla") else f"Tesla Supercharger - {raw_name}"

        conns = []
        if magic_dock:
            conns.extend(["J1772COMBO", "TESLA"])
        elif other_evs or nacs > 0:
            conns.append("NACS")
        else:
            conns.append("TESLA")

        return {
            "id": f"sc-{raw.get('id')}",
            "name": name,
            "network": "Tesla Supercharger",
            "kw": int(raw.get("powerKilowatt") or 0),
            "stalls": total_stalls,
            "stalls_v2": v2_cnt,
            "stalls_v3": v3_cnt,
            "stalls_v4": v4_cnt,
            "stalls_urban": urban_cnt,
            "generation": generation,
            "cable_note": cable_note,
            "lat": float(lat),
            "lon": float(lon),
            "address": address,
            "city": city,
            "state": state,
            "connectors": conns,
            "access_code": "public",
            "restricted_access": False,
            "facility_type": "",
            "other_evs": other_evs,
            "magic_dock": magic_dock,
            "plugs": {"nacs": nacs, "ccs1": ccs1, "multi": multi, "tpc": tpc},
            "status": status,
            "live_availability_source": "supercharge_info_registry",
            "source": "supercharge_info",
            "vendor_id": "tesla_supercharger",
        }

    def _read_disk_cache(self) -> tuple[float, list[dict[str, Any]]]:
        if not self.cache_path.exists():
            return 0.0, []
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
            sites = payload.get("sites") or []
            if isinstance(sites, list):
                return float(payload.get("fetched_at", 0.0)), sites
        except Exception:
            pass
        return 0.0, []

    async def sync_sites(self, force_refresh: bool = False, vault: Any | None = None) -> dict[str, Any]:
        now = time.time()
        if not force_refresh and self._mem_sites and (now - self._mem_loaded_at) < TESLA_CACHE_TTL_SEC:
            return self._summary(self._mem_sites, cached=True)

        async with self._get_lock():
            now = time.time()
            if not force_refresh and self._mem_sites and (now - self._mem_loaded_at) < TESLA_CACHE_TTL_SEC:
                return self._summary(self._mem_sites, cached=True)

            disk_ts, disk_sites = self._read_disk_cache()
            if not force_refresh and disk_sites and (now - disk_ts) < TESLA_CACHE_TTL_SEC:
                self._mem_loaded_at = disk_ts
                self._mem_sites = disk_sites
                return self._summary(disk_sites, cached=True)

            try:
                async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=10.0) as client:
                    resp = await client.get(SUPERCHARGE_INFO_URL)
                    resp.raise_for_status()
                    raw_sites = resp.json()
                parsed = [s for item in raw_sites if (s := self._parse_site(item)) is not None]
                if parsed:
                    self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self.cache_path.with_suffix(".tmp")
                    tmp.write_text(
                        json.dumps({"fetched_at": now, "count": len(parsed), "sites": parsed}),
                        encoding="utf-8",
                    )
                    tmp.replace(self.cache_path)
                    self._mem_loaded_at = now
                    self._mem_sites = parsed
                    summary = self._summary(parsed, cached=False)
                    if vault is not None:
                        vault.set_meta("tesla_supercharge_sync", summary)
                    return summary
            except Exception as exc:
                if disk_sites:
                    self._mem_loaded_at = disk_ts
                    self._mem_sites = disk_sites
                    out = self._summary(disk_sites, cached=True)
                    out["warning"] = f"Live sync failed ({exc}); serving cached dataset."
                    return out
                return {"ok": False, "error": str(exc), "total_sites": 0}

            if disk_sites:
                self._mem_loaded_at = disk_ts
                self._mem_sites = disk_sites
                return self._summary(disk_sites, cached=True)
            return {"ok": False, "error": "Empty response from supercharge.info", "total_sites": 0}

    def _summary(self, sites: list[dict[str, Any]], cached: bool) -> dict[str, Any]:
        nacs_open = sum(1 for s in sites if s.get("other_evs") and not s.get("magic_dock"))
        magic_dock = sum(1 for s in sites if s.get("magic_dock"))
        tesla_only = sum(1 for s in sites if not s.get("other_evs"))
        v4_count = sum(1 for s in sites if s.get("generation") == "V4")
        return {
            "ok": True,
            "cached": cached,
            "cache_path": str(self.cache_path),
            "synced_at": self._mem_loaded_at or time.time(),
            "total_sites": len(sites),
            "open_to_nacs_partners": nacs_open,
            "magic_dock_sites": magic_dock,
            "tesla_only_excluded": tesla_only,
            "v4_long_cable_sites": v4_count,
        }

    async def get_all_sites(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        await self.sync_sites(force_refresh=force_refresh)
        return self._mem_sites

    async def fetch_near(
        self,
        lat: float,
        lon: float,
        radius_miles: float,
        *,
        vault: Any | None = None,
    ) -> list[dict[str, Any]]:
        sites = await self.get_all_sites()
        lat_m = radius_miles / 68.0
        lon_m = radius_miles / max(15.0, 68.0 * math.cos(math.radians(lat)))
        matches: list[dict[str, Any]] = []
        for s in sites:
            if abs(s["lat"] - lat) > lat_m or abs(s["lon"] - lon) > lon_m:
                continue
            if haversine_miles(lat, lon, s["lat"], s["lon"]) <= radius_miles:
                matches.append(dict(s))
        return matches
