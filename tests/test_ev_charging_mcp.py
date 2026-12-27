"""Offline-safe comprehensive unit & integration tests for roshi-ev-charging-mcp (Zero-PII)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compat import (
    VEHICLE_PROFILES,
    classify_station_for_vehicle,
    estimate_charge_minutes,
    estimate_vehicle_range,
    normalize_route_coords,
)
from connectors import build_default_connectors
from connectors.openchargemap import OpenChargeMapConnector
from connectors.tesla_supercharger import TeslaSuperchargerConnector
from ev_charging_mcp import CANONICAL_HOSTNAME, DEFAULT_DASHBOARD_PORT, SERVICE_ID
from ev_charging_mcp import server as ev_server
from ev_charging_mcp.corridor import dedupe_stations, find_chargers_ahead
from ev_charging_mcp.dashboard import make_handler
from ev_charging_mcp.hosting import (
    disable_intranet,
    enable_intranet,
    get_hosting_status,
    rotate_token,
    verify_bearer_token,
)
from ev_charging_mcp.lan_share import build_lan_share_payload, render_qr_svg
from ev_charging_mcp.trip_planner import plan_trip_along_polyline
from storage import ChargingVault


SYNTHETIC_TESLA_SITES = [
    {
        "id": "sc-open-v4",
        "name": "Tesla Supercharger - Example Open V4",
        "network": "Tesla Supercharger",
        "kw": 325,
        "stalls": 16,
        "generation": "V4",
        "cable_note": "V4 longer cables — easy pull-in for VW ID. Buzz rear-passenger port.",
        "lat": 35.25,
        "lon": -111.00,
        "address": "100 Main St, Sampletown, AZ 86001",
        "city": "Sampletown",
        "state": "AZ",
        "connectors": ["NACS"],
        "other_evs": True,
        "magic_dock": False,
        "source": "supercharge_info",
    },
    {
        "id": "sc-magic-dock",
        "name": "Tesla Supercharger - Example Magic Dock",
        "network": "Tesla Supercharger",
        "kw": 250,
        "stalls": 12,
        "generation": "V3",
        "cable_note": "V3 shorter cables — rear-passenger port may use right-most stall.",
        "lat": 35.26,
        "lon": -110.50,
        "address": "200 Dock Rd, Exampleton, AZ 86002",
        "city": "Exampleton",
        "state": "AZ",
        "connectors": ["J1772COMBO", "TESLA"],
        "other_evs": True,
        "magic_dock": True,
        "source": "supercharge_info",
    },
    {
        "id": "sc-tesla-only-v2",
        "name": "Tesla Supercharger - Legacy V2",
        "network": "Tesla Supercharger",
        "kw": 150,
        "stalls": 8,
        "generation": "V2",
        "cable_note": "Legacy V2 (150 kW) — incompatible with non-Tesla CCS/NACS partner EVs.",
        "lat": 35.25,
        "lon": -110.95,
        "address": "300 Old Hwy, Sampletown, AZ 86001",
        "city": "Sampletown",
        "state": "AZ",
        "connectors": ["TESLA"],
        "other_evs": False,
        "magic_dock": False,
        "source": "supercharge_info",
    },
]


def test_vendor_registry_includes_all_required_connectors() -> None:
    conns = build_default_connectors()
    expected = {
        "tesla_supercharger",
        "electrify_america",
        "evgo",
        "chargepoint",
        "ionna",
        "rivian",
        "nrel_afdc",
        "openchargemap",
    }
    assert expected.issubset(conns.keys())


def test_tesla_open_vs_magic_dock_vs_tesla_only_filtering() -> None:
    # Open-to-NACS V4 -> Buzz YES, CCS1-no-adapter NO, Tesla YES
    v4 = SYNTHETIC_TESLA_SITES[0]
    r_buzz = classify_station_for_vehicle(v4, vehicle="vw_id_buzz_2025", tesla_sites=SYNTHETIC_TESLA_SITES)
    assert r_buzz["buzz_compatible"] is True
    assert r_buzz["buzz_status"] == "nacs_partner"
    assert r_buzz["tesla_generation"] == "V4"

    r_noadapt = classify_station_for_vehicle(v4, vehicle="ccs1_no_adapter", tesla_sites=SYNTHETIC_TESLA_SITES)
    assert r_noadapt["buzz_compatible"] is False
    assert r_noadapt["buzz_status"] == "adapter_required"

    # Magic Dock -> BOTH Buzz and CCS1-no-adapter YES
    md = SYNTHETIC_TESLA_SITES[1]
    assert classify_station_for_vehicle(md, vehicle="vw_id_buzz_2025", tesla_sites=SYNTHETIC_TESLA_SITES)["buzz_status"] == "magic_dock"
    assert classify_station_for_vehicle(md, vehicle="ccs1_no_adapter", tesla_sites=SYNTHETIC_TESLA_SITES)["buzz_compatible"] is True

    # Legacy V2 Tesla-only -> Buzz NO, Tesla YES
    v2 = SYNTHETIC_TESLA_SITES[2]
    r_v2_buzz = classify_station_for_vehicle(v2, vehicle="vw_id_buzz_2025", tesla_sites=SYNTHETIC_TESLA_SITES)
    assert r_v2_buzz["buzz_compatible"] is False
    assert r_v2_buzz["buzz_status"] == "tesla_only"
    assert classify_station_for_vehicle(v2, vehicle="tesla_vehicle", tesla_sites=SYNTHETIC_TESLA_SITES)["buzz_compatible"] is True

    # Unmatched Tesla site must default strictly to tesla_only for non-Tesla EVs
    unmatched = {"name": "Tesla Mystery Site", "network": "Tesla", "connectors": ["TESLA"], "lat": 40.0, "lon": -90.0}
    assert classify_station_for_vehicle(unmatched, vehicle="vw_id_buzz_2025", tesla_sites=[])["buzz_status"] == "tesla_only"


def test_rivian_open_vs_restricted_and_pilot_amenities() -> None:
    ran_closed = {
        "name": "Rivian Adventure Network - Members",
        "network": "Rivian Adventure Network",
        "connectors": ["J1772COMBO"],
        "rivian_only": True,
        "kw": 300,
        "stalls": 6,
    }
    res_closed = classify_station_for_vehicle(ran_closed, vehicle="vw_id_buzz_2025")
    assert res_closed["buzz_compatible"] is False
    assert res_closed["buzz_status"] == "rivian_only"

    pilot = {
        "name": "Pilot Flying J #123 - EVgo / GM Energy",
        "network": "EVgo / Pilot Flying J",
        "connectors": ["J1772COMBO"],
        "kw": 350,
        "stalls": 4,
    }
    res_pilot = classify_station_for_vehicle(pilot, vehicle="vw_id_buzz_2025")
    assert res_pilot["buzz_compatible"] is True
    assert "pull_through" in res_pilot["amenities"]
    assert "covered" in res_pilot["amenities"]
    assert "restrooms" in res_pilot["amenities"]


def test_vw_id_buzz_winter_range_and_charge_curve() -> None:
    mild = estimate_vehicle_range("vw_id_buzz_2025", speed_mph=70, temp_f=65, start_soc=80, min_arrival_soc=10)
    winter = estimate_vehicle_range("vw_id_buzz_2025", speed_mph=70, temp_f=27, start_soc=80, min_arrival_soc=10)
    assert winter["mi_per_kwh"] < mild["mi_per_kwh"]
    assert winter["winter_or_temp_penalty_pct"] > 15.0
    assert 85.0 <= winter["usable_leg_miles"] <= 135.0
    assert mild["estimated_charge_10_80_min"] <= 35

    chg_200 = estimate_charge_minutes("vw_id_buzz_2025", 10, 80, 200, temp_f=65)
    chg_50 = estimate_charge_minutes("vw_id_buzz_2025", 10, 80, 50, temp_f=65)
    assert chg_200["minutes"] < chg_50["minutes"]


def test_tesla_parse_v4_and_ocm_parse() -> None:
    parsed = TeslaSuperchargerConnector._parse_site(
        {
            "id": 999,
            "name": "Example Plaza",
            "status": "OPEN",
            "gps": {"latitude": 35.1, "longitude": -111.5},
            "address": {"street": "1 Rd", "city": "Demo", "state": "AZ", "zip": "86001", "country": "USA"},
            "powerKilowatt": 325,
            "stallCount": 16,
            "stalls": {"v4": 16},
            "plugs": {"nacs": 16, "ccs1": 0, "multi": 0, "tpc": 0},
            "otherEVs": True,
        }
    )
    assert parsed is not None
    assert parsed["generation"] == "V4"
    assert "V4 longer cables" in parsed["cable_note"]

    ocm = OpenChargeMapConnector._parse_poi(
        {
            "ID": 42,
            "StatusType": {"IsOperational": True},
            "AddressInfo": {"Title": "Sample Plaza DCFC", "Latitude": 35.2, "Longitude": -111.4, "Town": "Demo", "StateOrProvince": "AZ"},
            "OperatorInfo": {"Title": "Electrify America"},
            "NumberOfPoints": 6,
            "Connections": [{"ConnectionTypeID": 32, "PowerKW": 350, "LevelID": 3, "Quantity": 6}],
        }
    )
    assert ocm is not None
    assert ocm["kw"] == 350
    assert "J1772COMBO" in ocm["connectors"]


def test_route_corridor_and_lonlat_swap() -> None:
    # Build synthetic east-west highway polyline from (-112.8 -> -110.0) along lat=35.25 (~160 mi)
    poly_lonlat = [[-112.8 + i * 0.2, 35.25] for i in range(15)]
    norm = normalize_route_coords(poly_lonlat, 35.25, -112.8)
    assert norm[0][0] == pytest.approx(35.25, abs=0.01)

    ea_station = {
        "id": "ea-100mi",
        "name": "Electrify America - Mile 100",
        "network": "Electrify America",
        "kw": 350,
        "stalls": 6,
        "lat": 35.25,
        "lon": -111.02,
        "connectors": ["J1772COMBO"],
        "source": "nrel_afdc",
    }

    with tempfile.TemporaryDirectory() as tmp:
        vault = ChargingVault(Path(tmp) / "ev.db")
        with patch(
            "ev_charging_mcp.corridor.gather_raw_stations_near",
            new=AsyncMock(return_value=([ea_station, *SYNTHETIC_TESLA_SITES], SYNTHETIC_TESLA_SITES, ["mock"])),
        ):
            res = asyncio.run(
                find_chargers_ahead(
                    35.25,
                    -112.8,
                    target_miles=100.0,
                    window_miles=25.0,
                    max_off_route_miles=5.0,
                    route_coords=poly_lonlat,
                    vehicle="vw_id_buzz_2025",
                    compatible_only=True,
                    vault=vault,
                )
            )
        assert res["ok"] is True
        assert res["anchor"]["source"] == "route_polyline"
        assert res["filtered_out_tesla_only"] >= 1
        assert all(c["buzz_compatible"] for c in res["chargers"])
        # Verify offline FTS5 vault indexed stations automatically
        fts = vault.search_fts("Sampletown", buzz_only=True)
        assert len(fts) >= 1


def test_trip_planner_winter_stops_and_desert_warning() -> None:
    coords = [(35.0, -112.0 + i * 0.25) for i in range(17)]  # ~225 miles east-west
    stations = [
        classify_station_for_vehicle(
            {
                "id": "ea-mid",
                "name": "EA Travel Plaza",
                "network": "Electrify America",
                "kw": 350,
                "stalls": 6,
                "lat": 35.0,
                "lon": -110.55,  # ~82 miles east (inside 27°F winter reachable buffer)
                "connectors": ["J1772COMBO"],
                "amenities": ["restrooms", "coffee"],
                "source": "nrel_afdc",
            }
        ),
        classify_station_for_vehicle(
            {
                "id": "pilot-backup",
                "name": "Pilot Flying J EVgo",
                "network": "EVgo / Pilot Flying J",
                "kw": 350,
                "stalls": 4,
                "lat": 35.01,
                "lon": -110.50,
                "connectors": ["J1772COMBO"],
                "source": "nrel_afdc",
            }
        ),
        classify_station_for_vehicle(
            {
                "id": "ea-leg2",
                "name": "EA East Plaza",
                "network": "Electrify America",
                "kw": 350,
                "stalls": 6,
                "lat": 35.0,
                "lon": -109.25,  # ~156 miles east
                "connectors": ["J1772COMBO"],
                "amenities": ["restrooms", "coffee"],
                "source": "nrel_afdc",
            }
        ),
        classify_station_for_vehicle(SYNTHETIC_TESLA_SITES[2], tesla_sites=SYNTHETIC_TESLA_SITES),
    ]
    plan = plan_trip_along_polyline(
        coords,
        stations,
        origin_label="West Start",
        dest_label="East Finish",
        vehicle="vw_id_buzz_2025",
        start_soc=85,
        speed_mph=70,
        temp_f=27,
        required_amenities=["restrooms", "coffee"],
    )
    assert plan["ok"] is True
    assert plan["total_stops"] >= 1
    assert plan["stops"][0]["backup_station"] is not None
    assert plan["filtered_out_tesla_only"] >= 1

    # Also verify charging-desert safety warning when NO station is within winter range!
    gap_plan = plan_trip_along_polyline(
        coords,
        [],
        origin_label="West Start",
        dest_label="East Finish",
        vehicle="vw_id_buzz_2025",
        start_soc=85,
        speed_mph=70,
        temp_f=27,
    )
    assert gap_plan["total_stops"] == 0
    assert any("Charging gap warning" in w for w in gap_plan["warnings"])

    # Save and list persisted trip plan
    with tempfile.TemporaryDirectory() as tmp:
        vault = ChargingVault(Path(tmp) / "ev.db")
        saved = vault.save_trip_plan(plan, title="Winter Test Run")
        listed = vault.list_trip_plans()
        assert len(listed) == 1
        assert listed[0]["trip_id"] == saved["trip_id"]


def test_hosting_lan_share_and_dashboard_http() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / "state"
        db_path = Path(tmp) / "ev.db"
        vault = ChargingVault(db_path)

        st0 = get_hosting_status(state_dir)
        assert st0["mode"] == "local_only"
        assert st0["canonical_url"] == "https://roshi.charging.local/"

        with patch("ev_charging_mcp.hosting.register_with_server_manager", return_value={"registered": False}):
            lan = enable_intranet(state_dir)
            assert lan["mode"] == "intranet"
            assert lan["token_configured"] is True
            assert "bearer_token" not in lan  # masked only!
            rot = rotate_token(state_dir)
            assert rot["token_preview"] != lan["token_preview"]
            off = disable_intranet(state_dir)
            assert off["mode"] == "local_only"

        svg = render_qr_svg("http://example.local/#pair=rsh_test")
        assert svg.startswith("<svg") and "QR Code" in svg
        share = build_lan_share_payload(
            service_name="Roshi's EV Charging MCP",
            local_hostname=CANONICAL_HOSTNAME,
            port=DEFAULT_DASHBOARD_PORT,
            lan_ips=["192.168.1.25"],
            bearer_token="rsh_unit_test_token_123456",
            intranet_enabled=True,
            port_80_active=True,
        )
        assert share["status"] == "ok" and share["mdns_qr_svg"].startswith("<svg")

        # HTTP smoke test
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(vault))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=5).read())
            assert health["status"] == "ok" and health["service_id"] == SERVICE_ID
            html_body = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
            assert "Roshi's EV Charging MCP" in html_body and "mokugyo.png" in html_body
            manifest = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/manifest.webmanifest", timeout=5).read())
            assert manifest["display"] == "standalone"
        finally:
            srv.shutdown()
            srv.server_close()


def test_fastmcp_tools_registered() -> None:
    tools = asyncio.run(ev_server.mcp.list_tools())
    names = {t.name for t in tools}
    for required in (
        "charging_doctor",
        "list_vendors",
        "list_vehicle_profiles",
        "sync_tesla_superchargers",
        "find_chargers_ahead",
        "search_chargers_near",
        "classify_station_compatibility",
        "estimate_ev_range",
        "plan_ev_trip",
        "list_saved_trips",
        "prefetch_corridor_offline",
        "search_offline_vault",
        "inspect_vendor_account_hook",
        "manage_config",
        "manage_hosting",
        "open_dashboard",
    ):
        assert required in names, f"Missing MCP tool: {required}"
