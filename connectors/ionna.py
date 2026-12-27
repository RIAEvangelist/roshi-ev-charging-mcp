"""IONNA Rechargery modular DC Fast connector."""

from __future__ import annotations

from typing import Any

from connectors.base import BaseVendorConnector
from connectors.nrel_afdc import NrelAfdcConnector


class IonnaConnector(BaseVendorConnector):
    vendor_id = "ionna"
    display_name = "IONNA Rechargery"
    networks = ("IONNA",)
    connectors_supported = ("CCS1", "NACS")
    requires_api_key = False
    description = (
        "IONNA high-power highway Rechargeries (up to 400 kW) offering both native CCS1 and NACS cables."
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
            if "ionna" not in blob:
                continue
            item = dict(st)
            item["network"] = "IONNA"
            item["vendor_id"] = self.vendor_id
            if not item.get("kw"):
                item["kw"] = 400
            item["covered_canopy_likely"] = True
            item["native_ccs_and_nacs"] = True
            item["amenity_tier"] = "rechargery"
            out.append(item)
        return out
