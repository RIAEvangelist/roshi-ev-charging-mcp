"""Modular EV Charging Network Connectors Registry."""

from __future__ import annotations

from connectors.base import BaseVendorConnector, ChargerStation
from connectors.chargepoint import ChargePointConnector
from connectors.electrify_america import ElectrifyAmericaConnector
from connectors.evgo import EvgoConnector
from connectors.ionna import IonnaConnector
from connectors.nrel_afdc import NrelAfdcConnector
from connectors.openchargemap import OpenChargeMapConnector
from connectors.rivian import RivianConnector
from connectors.tesla_supercharger import TeslaSuperchargerConnector


def build_default_connectors() -> dict[str, BaseVendorConnector]:
    afdc = NrelAfdcConnector()
    return {
        "tesla_supercharger": TeslaSuperchargerConnector(),
        "electrify_america": ElectrifyAmericaConnector(afdc=afdc),
        "evgo": EvgoConnector(afdc=afdc),
        "chargepoint": ChargePointConnector(afdc=afdc),
        "ionna": IonnaConnector(afdc=afdc),
        "rivian": RivianConnector(afdc=afdc),
        "nrel_afdc": afdc,
        "openchargemap": OpenChargeMapConnector(),
    }


__all__ = [
    "BaseVendorConnector",
    "ChargerStation",
    "ChargePointConnector",
    "ElectrifyAmericaConnector",
    "EvgoConnector",
    "IonnaConnector",
    "NrelAfdcConnector",
    "OpenChargeMapConnector",
    "RivianConnector",
    "TeslaSuperchargerConnector",
    "build_default_connectors",
]
