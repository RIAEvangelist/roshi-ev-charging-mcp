"""Base abstraction and shared models for modular EV charging network connectors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ChargerStation:
    id: str
    name: str
    network: str
    lat: float
    lon: float
    kw: int = 0
    stalls: int = 0
    address: str = ""
    city: str = ""
    state: str = ""
    connectors: list[str] = field(default_factory=list)
    access_code: str = "public"
    restricted_access: bool = False
    facility_type: str = ""
    source: str = "unknown"
    vendor_id: str = "unknown"
    other_evs: bool | None = None
    magic_dock: bool | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        extra = d.pop("extra", {})
        if extra:
            d.update(extra)
        return d


class BaseVendorConnector(ABC):
    """Base contract for every modular EV charging network connector."""

    vendor_id: str = "base"
    display_name: str = "Base Connector"
    networks: tuple[str, ...] = ()
    connectors_supported: tuple[str, ...] = ("CCS1",)
    requires_api_key: bool = False
    description: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "vendor_id": self.vendor_id,
            "display_name": self.display_name,
            "networks": list(self.networks),
            "connectors_supported": list(self.connectors_supported),
            "requires_api_key": self.requires_api_key,
            "description": self.description,
        }

    @abstractmethod
    async def fetch_near(
        self,
        lat: float,
        lon: float,
        radius_miles: float,
        *,
        vault: Any | None = None,
    ) -> list[dict[str, Any]]:
        """Return raw/normalized station dicts near (lat, lon) within radius_miles."""
