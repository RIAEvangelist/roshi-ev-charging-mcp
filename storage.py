"""OS-native Zero-PII storage & SQLite FTS5 vault for Roshi's EV Charging MCP.

Default data directory (strictly outside source repositories):
  - Windows: %LOCALAPPDATA%\\TWiN\\Roshi-MCP\\ev-charging\\
  - macOS:   ~/Library/Application Support/TWiN/Roshi-MCP/ev-charging/
  - Linux:   ${XDG_DATA_HOME:-~/.local/share}/TWiN/Roshi-MCP/ev-charging/

Overridable via ROSHI_EV_CHARGING_HOME or TWIN_ROSHI_HOME.
"""

from __future__ import annotations

import json
import math
import os
import platform
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


def get_storage_root() -> Path:
    explicit = os.environ.get("ROSHI_EV_CHARGING_HOME", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()

    twin_home = os.environ.get("TWIN_ROSHI_HOME", "").strip()
    if twin_home:
        return Path(twin_home).expanduser().resolve() / "ev-charging"

    system = platform.system().lower()
    if system == "windows":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "TWiN" / "Roshi-MCP" / "ev-charging"
    if system == "darwin":
        return Path.home() / "Library" / "Application Support" / "TWiN" / "Roshi-MCP" / "ev-charging"
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "TWiN" / "Roshi-MCP" / "ev-charging"


def get_vault_db_path() -> Path:
    p = get_storage_root() / "vault" / "ev_charging.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def get_tesla_cache_path() -> Path:
    p = get_storage_root() / "cache" / "tesla_nacs_cache.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


class ChargingVault:
    """Local-first SQLite FTS5 vault and offline dead-zone cache for EV stations & trips."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_vault_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stations (
                    station_uid TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    vendor_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    network TEXT NOT NULL,
                    kw INTEGER NOT NULL DEFAULT 0,
                    stalls INTEGER NOT NULL DEFAULT 0,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    address TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT '',
                    connectors_json TEXT NOT NULL DEFAULT '[]',
                    access_code TEXT NOT NULL DEFAULT 'public',
                    restricted_access INTEGER NOT NULL DEFAULT 0,
                    facility_type TEXT NOT NULL DEFAULT '',
                    buzz_compatible INTEGER NOT NULL DEFAULT 0,
                    buzz_status TEXT NOT NULL DEFAULT 'unknown',
                    buzz_badge TEXT NOT NULL DEFAULT '',
                    reliability_score INTEGER NOT NULL DEFAULT 0,
                    amenities_json TEXT NOT NULL DEFAULT '[]',
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_stations_geo ON stations(lat, lon);
                CREATE INDEX IF NOT EXISTS idx_stations_network ON stations(network);

                CREATE VIRTUAL TABLE IF NOT EXISTS stations_fts USING fts5(
                    station_uid UNINDEXED,
                    name,
                    network,
                    address,
                    city,
                    state,
                    buzz_status,
                    source,
                    amenities
                );

                CREATE TABLE IF NOT EXISTS query_cache (
                    cache_key TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    radius_mi REAL NOT NULL,
                    fetched_at REAL NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS route_cache (
                    cache_key TEXT PRIMARY KEY,
                    fetched_at REAL NOT NULL,
                    coords_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trip_plans (
                    trip_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    origin_label TEXT NOT NULL,
                    destination_label TEXT NOT NULL,
                    vehicle_profile TEXT NOT NULL,
                    total_miles REAL NOT NULL DEFAULT 0,
                    total_stops INTEGER NOT NULL DEFAULT 0,
                    plan_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sync_meta (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            # Safe additive migrations for older v0.1.0 vault DBs
            cols = {r[1] for r in conn.execute("PRAGMA table_info(stations)").fetchall()}
            if "reliability_score" not in cols:
                conn.execute("ALTER TABLE stations ADD COLUMN reliability_score INTEGER NOT NULL DEFAULT 0;")
            if "amenities_json" not in cols:
                conn.execute("ALTER TABLE stations ADD COLUMN amenities_json TEXT NOT NULL DEFAULT '[]';")
            fts_cols = {r[1] for r in conn.execute("PRAGMA table_info(stations_fts)").fetchall()}
            if "amenities" not in fts_cols:
                conn.execute("DROP TABLE IF EXISTS stations_fts;")
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE stations_fts USING fts5(
                        station_uid UNINDEXED, name, network, address, city, state, buzz_status, source, amenities
                    );
                    """
                )
            conn.commit()
        finally:
            conn.close()

    def upsert_stations(self, stations: list[dict[str, Any]]) -> int:
        if not stations:
            return 0
        now = time.time()
        conn = self._connect()
        count = 0
        try:
            for st in stations:
                source = str(st.get("source") or "unknown")
                sid = str(st.get("id") or f"{st.get('lat')}:{st.get('lon')}")
                uid = f"{source}:{sid}"
                name = str(st.get("name") or "")
                network = str(st.get("network") or "")
                address = str(st.get("address") or "")
                city = str(st.get("city") or "")
                state = str(st.get("state") or "")
                buzz_status = str(st.get("buzz_status") or "unknown")
                amenities = [str(a) for a in (st.get("amenities") or [])]
                reliability = int(st.get("reliability_score") or 0)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO stations
                    (station_uid, source, vendor_id, name, network, kw, stalls, lat, lon,
                     address, city, state, connectors_json, access_code, restricted_access,
                     facility_type, buzz_compatible, buzz_status, buzz_badge, reliability_score,
                     amenities_json, raw_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uid,
                        source,
                        str(st.get("vendor_id") or source),
                        name,
                        network,
                        int(st.get("kw") or 0),
                        int(st.get("stalls") or 0),
                        float(st.get("lat") or 0.0),
                        float(st.get("lon") or 0.0),
                        address,
                        city,
                        state,
                        json.dumps(st.get("connectors") or []),
                        str(st.get("access_code") or "public"),
                        1 if st.get("restricted_access") else 0,
                        str(st.get("facility_type") or ""),
                        1 if st.get("buzz_compatible") else 0,
                        buzz_status,
                        str(st.get("buzz_badge") or ""),
                        reliability,
                        json.dumps(amenities),
                        json.dumps(st),
                        now,
                    ),
                )
                conn.execute("DELETE FROM stations_fts WHERE station_uid = ?", (uid,))
                conn.execute(
                    """
                    INSERT INTO stations_fts
                    (station_uid, name, network, address, city, state, buzz_status, source, amenities)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (uid, name, network, address, city, state, buzz_status, source, " ".join(amenities)),
                )
                count += 1
            conn.commit()
        finally:
            conn.close()
        return count

    def search_fts(
        self,
        query: str,
        *,
        network: str | None = None,
        buzz_only: bool = False,
        min_kw: int = 0,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        clean = " ".join(tok for tok in query.replace('"', " ").replace("'", " ").replace("*", " ").split() if tok)
        conn = self._connect()
        try:
            params: list[Any] = []
            if clean:
                fts_expr = " AND ".join(f'"{t}"*' for t in clean.split()[:8])
                sql = """
                    SELECT s.raw_json, s.buzz_compatible, s.buzz_status, s.buzz_badge,
                           s.network, s.kw, s.stalls, s.name, s.address, s.lat, s.lon,
                           s.source, s.reliability_score, s.amenities_json
                    FROM stations_fts f
                    JOIN stations s ON s.station_uid = f.station_uid
                    WHERE stations_fts MATCH ?
                """
                params.append(fts_expr)
            else:
                sql = """
                    SELECT raw_json, buzz_compatible, buzz_status, buzz_badge,
                           network, kw, stalls, name, address, lat, lon,
                           source, reliability_score, amenities_json
                    FROM stations
                    WHERE 1=1
                """
            if network:
                sql += " AND lower(s.network) LIKE ?" if clean else " AND lower(network) LIKE ?"
                params.append(f"%{network.strip().lower()}%")
            if buzz_only:
                sql += " AND s.buzz_compatible = 1" if clean else " AND buzz_compatible = 1"
            if int(min_kw or 0) > 0:
                sql += " AND s.kw >= ?" if clean else " AND kw >= ?"
                params.append(int(min_kw))
            sql += " ORDER BY kw DESC, stalls DESC LIMIT ?"
            params.append(max(1, min(200, int(limit))))

            rows = conn.execute(sql, params).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                try:
                    item = json.loads(row["raw_json"])
                except Exception:
                    item = {}
                item.setdefault("name", row["name"])
                item.setdefault("network", row["network"])
                item.setdefault("kw", row["kw"])
                item.setdefault("stalls", row["stalls"])
                item.setdefault("address", row["address"])
                item.setdefault("lat", row["lat"])
                item.setdefault("lon", row["lon"])
                item.setdefault("source", row["source"])
                item["buzz_compatible"] = bool(row["buzz_compatible"])
                item["buzz_status"] = row["buzz_status"]
                item["buzz_badge"] = row["buzz_badge"]
                if not item.get("reliability_score") and row["reliability_score"]:
                    item["reliability_score"] = int(row["reliability_score"])
                if not item.get("amenities") and row["amenities_json"]:
                    try:
                        item["amenities"] = json.loads(row["amenities_json"])
                    except Exception:
                        pass
                out.append(item)
            return out
        finally:
            conn.close()

    def query_box(self, lat: float, lon: float, radius_mi: float) -> list[dict[str, Any]]:
        lat_d = radius_mi / 68.5
        lon_d = radius_mi / max(15.0, 68.5 * math.cos(math.radians(lat)))
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT raw_json FROM stations WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                (lat - lat_d, lat + lat_d, lon - lon_d, lon + lon_d),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                try:
                    out.append(json.loads(r["raw_json"]))
                except Exception:
                    continue
            return out
        finally:
            conn.close()

    def get_query_cache(self, cache_key: str, max_age_sec: float) -> list[dict[str, Any]] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT fetched_at, payload_json FROM query_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row and (time.time() - float(row["fetched_at"])) <= max_age_sec:
                return json.loads(row["payload_json"])
        except Exception:
            pass
        finally:
            conn.close()
        return None

    def put_query_cache(
        self,
        cache_key: str,
        source: str,
        lat: float,
        lon: float,
        radius_mi: float,
        stations: list[dict[str, Any]],
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO query_cache
                (cache_key, source, lat, lon, radius_mi, fetched_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cache_key, source, lat, lon, radius_mi, time.time(), json.dumps(stations)),
            )
            conn.commit()
        finally:
            conn.close()

    def get_route_cache(self, cache_key: str, max_age_sec: float = 1800.0) -> list[tuple[float, float]] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT fetched_at, coords_json FROM route_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row and (time.time() - float(row["fetched_at"])) <= max_age_sec:
                return [(float(p[0]), float(p[1])) for p in json.loads(row["coords_json"])]
        except Exception:
            pass
        finally:
            conn.close()
        return None

    def put_route_cache(self, cache_key: str, coords: list[tuple[float, float]]) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO route_cache (cache_key, fetched_at, coords_json) VALUES (?, ?, ?)",
                (cache_key, time.time(), json.dumps([[round(c[0], 5), round(c[1], 5)] for c in coords])),
            )
            conn.commit()
        finally:
            conn.close()

    def save_trip_plan(self, plan: dict[str, Any], *, title: str = "") -> dict[str, Any]:
        trip_id = str(plan.get("trip_id") or f"trip-{uuid.uuid4().hex[:10]}")
        origin_label = str((plan.get("origin") or {}).get("label") or "")
        dest_label = str((plan.get("destination") or {}).get("label") or "")
        final_title = (title or plan.get("title") or f"{origin_label} -> {dest_label}").strip() or trip_id
        vehicle = str(plan.get("vehicle_profile") or "vw_id_buzz_2025")
        total_miles = float(plan.get("total_miles") or 0.0)
        stops = plan.get("stops") or []
        now = time.time()
        stored = dict(plan)
        stored["trip_id"] = trip_id
        stored["title"] = final_title
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO trip_plans
                (trip_id, title, origin_label, destination_label, vehicle_profile,
                 total_miles, total_stops, plan_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (trip_id, final_title, origin_label, dest_label, vehicle, total_miles, len(stops), json.dumps(stored), now),
            )
            conn.commit()
        finally:
            conn.close()
        return {"trip_id": trip_id, "title": final_title, "total_miles": total_miles, "total_stops": len(stops), "created_at": now}

    def list_trip_plans(self, limit: int = 25) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT trip_id, title, origin_label, destination_label, vehicle_profile,
                       total_miles, total_stops, plan_json, created_at
                FROM trip_plans ORDER BY created_at DESC LIMIT ?
                """,
                (max(1, min(100, int(limit))),),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                try:
                    payload = json.loads(r["plan_json"])
                except Exception:
                    payload = {}
                out.append(
                    {
                        "trip_id": r["trip_id"],
                        "title": r["title"],
                        "origin_label": r["origin_label"],
                        "destination_label": r["destination_label"],
                        "vehicle_profile": r["vehicle_profile"],
                        "total_miles": float(r["total_miles"]),
                        "total_stops": int(r["total_stops"]),
                        "created_at": float(r["created_at"]),
                        "plan": payload,
                    }
                )
            return out
        finally:
            conn.close()

    def set_meta(self, key: str, value: dict[str, Any]) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO sync_meta (key, value_json, updated_at) VALUES (?, ?, ?)",
                (key, json.dumps(value), time.time()),
            )
            conn.commit()
        finally:
            conn.close()

    def get_meta(self, key: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT value_json FROM sync_meta WHERE key = ?", (key,)).fetchone()
            if row:
                val = json.loads(row["value_json"])
                if isinstance(val, dict):
                    return val
        except Exception:
            pass
        finally:
            conn.close()
        return None

    def export_vault_json(self, output_path: Path | None = None, *, buzz_only: bool = False) -> dict[str, Any]:
        stations = self.search_fts("", buzz_only=buzz_only, limit=200)
        out_path = output_path or (get_storage_root() / "exports" / f"ev_vault_{int(time.time())}.json")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"exported_at": time.time(), "buzz_only": buzz_only, "count": len(stations), "stations": stations}
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return {"ok": True, "path": str(out_path), "count": len(stations)}

    def stats(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            total = conn.execute("SELECT COUNT(*) FROM stations").fetchone()[0]
            compat = conn.execute("SELECT COUNT(*) FROM stations WHERE buzz_compatible = 1").fetchone()[0]
            tesla_excl = conn.execute("SELECT COUNT(*) FROM stations WHERE buzz_status = 'tesla_only'").fetchone()[0]
            magic_dock = conn.execute("SELECT COUNT(*) FROM stations WHERE buzz_status = 'magic_dock'").fetchone()[0]
            nacs_open = conn.execute("SELECT COUNT(*) FROM stations WHERE buzz_status = 'nacs_partner'").fetchone()[0]
            trips = conn.execute("SELECT COUNT(*) FROM trip_plans").fetchone()[0]
            nets = conn.execute(
                "SELECT network, COUNT(*) as cnt FROM stations GROUP BY network ORDER BY cnt DESC LIMIT 12"
            ).fetchall()
            return {
                "db_path": str(self.db_path),
                "total_stations": int(total),
                "buzz_compatible_stations": int(compat),
                "tesla_open_nacs_stations": int(nacs_open),
                "tesla_magic_dock_stations": int(magic_dock),
                "tesla_only_excluded": int(tesla_excl),
                "saved_trips": int(trips),
                "top_networks": {r["network"]: int(r["cnt"]) for r in nets},
                "tesla_last_sync": self.get_meta("tesla_supercharge_sync"),
            }
        finally:
            conn.close()
