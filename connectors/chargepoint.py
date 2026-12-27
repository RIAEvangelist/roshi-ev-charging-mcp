"""ChargePoint DC Fast modular connector."""

from __future__ import annotations

from typing import Any

from connectors.base import BaseVendorConnector
from connectors.nrel_afdc import NrelAfdcConnector


class ChargePointConnector(BaseVendorConnector):
    vendor_id = "chargepoint"
    display_name = "ChargePoint DC Fast"
    networks = ("ChargePoint", "ChargePoint Network")
    connectors_supported = ("CCS1", "NACS (Omni Port)", "CHAdeMO")
    requires_api_key = False
    description = (
        "ChargePoint Express / Express Plus DC fast chargers (62.5-350 kW CCS1 & Omni Port NACS)."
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
            if "chargepoint" not in blob:
                continue
            item = dict(st)
            item["network"] = "ChargePoint"
            item["vendor_id"] = self.vendor_id
            if not item.get("kw"):
                item["kw"] = 125
            item["omni_port_possible"] = "omni" in blob or "nacs" in " ".join(str(c) for c in (item.get("connectors") or [])).lower()
            item["live_availability_source"] = "registry_only_attach_twin_bridge_for_live_ports"
            out.append(item)
        return out
