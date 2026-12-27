"""EVgo + Pilot Flying J / GM Energy modular DC Fast connector."""

from __future__ import annotations

from typing import Any

from connectors.base import BaseVendorConnector
from connectors.nrel_afdc import NrelAfdcConnector


class EvgoConnector(BaseVendorConnector):
    vendor_id = "evgo"
    display_name = "EVgo + Pilot Flying J / GM Energy"
    networks = ("EVgo", "eVgo Network", "EVgo / Pilot Flying J", "GM Energy")
    connectors_supported = ("CCS1", "NACS (select stalls)", "CHAdeMO")
    requires_api_key = False
    description = (
        "EVgo DC fast network including the nationwide Pilot Flying J / GM Energy "
        "interstate travel-center pull-through 350 kW canopies ideal for road trips and trailers."
    )

    def __init__(self, afdc: NrelAfdcConnector | None = None) -> None:
        self._afdc = afdc or NrelAfdcConnector()

    async def fetch_near(
        self,
        lat: float,
        lon: float,
        radius_miles: float,
        *,
        vault: Any | None = None,
    ) -> list[dict[str, Any]]:
        # Query unified AFDC cache so standalone Pilot Flying J & GM Energy entries are never missed!
        stations = await self._afdc.fetch_near(lat, lon, radius_miles, vault=vault)
        out: list[dict[str, Any]] = []
        for st in stations:
            blob = f"{st.get('network', '')} {st.get('name', '')}".lower()
            if not any(k in blob for k in ("evgo", "pilot", "flying j", "gm energy")):
                continue
            item = dict(st)
            is_pilot = "pilot" in blob or "flying j" in blob
            item["network"] = "EVgo / Pilot Flying J" if is_pilot else "EVgo"
            item["vendor_id"] = self.vendor_id
            if not item.get("kw"):
                item["kw"] = 350 if is_pilot else 150
            if is_pilot:
                item["pull_through_likely"] = True
                item["covered_canopy_likely"] = True
                item["travel_center"] = True
                existing_am = list(item.get("amenities") or [])
                for am in ("restrooms", "coffee", "food", "pull_through", "covered", "24h"):
                    if am not in existing_am:
                        existing_am.append(am)
                item["amenities"] = existing_am
                item.setdefault("amenity_provenance", "metadata_inferred")
            item["live_availability_source"] = "registry_only_attach_twin_bridge_for_live_stalls"
            out.append(item)
        return out
