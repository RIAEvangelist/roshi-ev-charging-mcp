"""Electrify America modular DC Fast connector."""

from __future__ import annotations

from typing import Any

from connectors.base import BaseVendorConnector
from connectors.nrel_afdc import NrelAfdcConnector


class ElectrifyAmericaConnector(BaseVendorConnector):
    vendor_id = "electrify_america"
    display_name = "Electrify America"
    networks = ("Electrify America", "Electrify Canada")
    connectors_supported = ("CCS1", "CHAdeMO", "NACS (select sites)")
    requires_api_key = False
    description = (
        "Electrify America hyper-fast DC charging network (150-350 kW CCS1). "
        "VW ID. Buzz includes Plug & Charge / Pass+ plan metadata; live stall telemetry requires "
        "TWiN's Bridge signed-in session (registry metadata used otherwise)."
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
            net_low = f"{st.get('network', '')} {st.get('name', '')}".lower()
            if "electrify" not in net_low:
                continue
            item = dict(st)
            item["network"] = "Electrify America"
            item["vendor_id"] = self.vendor_id
            if not item.get("kw"):
                item["kw"] = 350
            item["power_tier"] = "350kW_hyper_fast" if int(item["kw"]) >= 300 else "150kW_ultra_fast"
            item["plug_and_charge"] = True
            item["vw_plan_eligible"] = True
            item["live_availability_source"] = "registry_only_attach_twin_bridge_for_live_stalls"
            out.append(item)
        return out
