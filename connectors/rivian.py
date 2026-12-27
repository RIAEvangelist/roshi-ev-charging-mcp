"""Rivian Adventure Network (RAN) modular DC Fast connector with open-to-all filtering."""

from __future__ import annotations

from typing import Any

from connectors.base import BaseVendorConnector
from connectors.nrel_afdc import NrelAfdcConnector


class RivianConnector(BaseVendorConnector):
    vendor_id = "rivian"
    display_name = "Rivian Adventure Network (Open-to-All Filter)"
    networks = ("Rivian Adventure Network", "RIVIAN_ADVENTURE")
    connectors_supported = ("CCS1", "NACS (newer sites)")
    requires_api_key = False
    description = (
        "Rivian Adventure Network (RAN) highway & national-park DC fast chargers (up to 300 kW). "
        "Filters open-to-all public RAN sites vs Rivian-only restricted stations."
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
        stations = await self._afdc.fetch_near(lat, lon, radius_miles, vault=vault)
        out: list[dict[str, Any]] = []
        for st in stations:
            blob = f"{st.get('network', '')} {st.get('name', '')}".lower()
            if "rivian" not in blob:
                continue
            item = dict(st)
            item["network"] = "Rivian Adventure Network"
            item["vendor_id"] = self.vendor_id
            if not item.get("kw"):
                item["kw"] = 300
            notes = " ".join(
                str(item.get(k) or "") for k in ("name", "access_detail_code", "ev_other_evse", "usage_notes")
            ).lower()
            rivian_only = (
                "rivian only" in notes
                or "rivian vehicles only" in notes
                or (bool(item.get("restricted_access")) and "open to all" not in notes)
            )
            item["rivian_only"] = rivian_only
            item["open_to_all_evs"] = not rivian_only
            out.append(item)
        return out
