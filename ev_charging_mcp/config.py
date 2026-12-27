"""OS-native Zero-PII configuration & secrets storage for Roshi's EV Charging MCP.

Storage Standard (`TWiN/Roshi-MCP`):
  - Windows: `%LOCALAPPDATA%\\TWiN\\Roshi-MCP\\ev-charging\\` (`state/`, `vault/`, `cache/`, `exports/`, `logs/`)
  - macOS:   `~/Library/Application Support/TWiN/Roshi-MCP/ev-charging/`
  - Linux:   `${XDG_DATA_HOME:-~/.local/share}/TWiN/Roshi-MCP/ev-charging/`
  - Overridable via `TWIN_ROSHI_HOME` or `ROSHI_EV_CHARGING_HOME`.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from storage import get_storage_root, get_tesla_cache_path, get_vault_db_path

from . import CANONICAL_HOSTNAME, DEFAULT_DASHBOARD_PORT

DEFAULT_PORT = int(os.environ.get("EV_CHARGING_MCP_PORT") or DEFAULT_DASHBOARD_PORT)
DEFAULT_HOSTNAME = CANONICAL_HOSTNAME

_CONFIG_LOCK = threading.Lock()
_SECRET_KEYS = ("nrel_api_key", "openchargemap_api_key")


def ensure_private_dir(path: Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(resolved, 0o700)
        except OSError:
            pass
    return resolved


def tighten_file_permissions(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def get_service_root() -> Path:
    return get_storage_root()


def get_state_dir() -> Path:
    return ensure_private_dir(get_service_root() / "state")


def get_vault_dir() -> Path:
    return ensure_private_dir(get_service_root() / "vault")


def get_cache_dir() -> Path:
    return ensure_private_dir(get_service_root() / "cache")


def get_exports_dir() -> Path:
    return ensure_private_dir(get_service_root() / "exports")


def get_logs_dir() -> Path:
    return ensure_private_dir(get_service_root() / "logs")


def get_config_path(state_dir: Path | None = None) -> Path:
    return ensure_private_dir(state_dir or get_state_dir()) / "config.json"


def _mask_secret(value: str) -> str:
    clean = (value or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "****"
    return f"{clean[:4]}...{clean[-4:]}"


def load_config(state_dir: Path | None = None) -> dict[str, Any]:
    path = get_config_path(state_dir)
    cfg: dict[str, Any] = {
        "default_vehicle": "vw_id_buzz_2025",
        "default_speed_mph": 70.0,
        "default_temp_f": 65.0,
        "nrel_api_key": "",
        "openchargemap_api_key": "",
        "preferred_networks": [],
        "offline_mode": False,
        "default_max_off_route_miles": 5.0,
    }
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    return cfg


def get_public_config(state_dir: Path | None = None) -> dict[str, Any]:
    cfg = load_config(state_dir)
    out = dict(cfg)
    env_nrel = bool((os.environ.get("NREL_API_KEY") or os.environ.get("NLR_API_KEY") or "").strip())
    env_ocm = bool((os.environ.get("OPENCHARGEMAP_API_KEY") or os.environ.get("OCM_API_KEY") or "").strip())
    out["nrel_api_key_configured"] = bool(cfg.get("nrel_api_key")) or env_nrel
    out["nrel_api_key_preview"] = _mask_secret(str(cfg.get("nrel_api_key") or "")) or ("env" if env_nrel else "DEMO_KEY")
    out["openchargemap_api_key_configured"] = bool(cfg.get("openchargemap_api_key")) or env_ocm
    out["openchargemap_api_key_preview"] = _mask_secret(str(cfg.get("openchargemap_api_key") or "")) or ("env" if env_ocm else "")
    for key in _SECRET_KEYS:
        out.pop(key, None)
    out["config_path"] = str(get_config_path(state_dir))
    return out


def save_config(updates: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    allowed = {
        "default_vehicle",
        "default_speed_mph",
        "default_temp_f",
        "nrel_api_key",
        "openchargemap_api_key",
        "preferred_networks",
        "offline_mode",
        "default_max_off_route_miles",
    }
    with _CONFIG_LOCK:
        cur = load_config(state_dir)
        for k, v in (updates or {}).items():
            if k in allowed:
                cur[k] = v
        path = get_config_path(state_dir)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cur, indent=2) + "\n", encoding="utf-8")
        tighten_file_permissions(tmp)
        tmp.replace(path)
        tighten_file_permissions(path)
    return get_public_config(state_dir)


def resolve_api_key(name: str, state_dir: Path | None = None) -> str:
    """Resolve an optional API key from env first, then local `config.json` (never logged)."""
    if name == "nrel":
        env = (os.environ.get("NREL_API_KEY") or os.environ.get("NLR_API_KEY") or "").strip()
        if env:
            return env
        return str(load_config(state_dir).get("nrel_api_key") or "").strip()
    if name == "openchargemap":
        env = (os.environ.get("OPENCHARGEMAP_API_KEY") or os.environ.get("OCM_API_KEY") or "").strip()
        if env:
            return env
        return str(load_config(state_dir).get("openchargemap_api_key") or "").strip()
    return ""


__all__ = [
    "DEFAULT_HOSTNAME",
    "DEFAULT_PORT",
    "ensure_private_dir",
    "get_cache_dir",
    "get_config_path",
    "get_exports_dir",
    "get_logs_dir",
    "get_public_config",
    "get_service_root",
    "get_state_dir",
    "get_tesla_cache_path",
    "get_vault_db_path",
    "get_vault_dir",
    "load_config",
    "resolve_api_key",
    "save_config",
    "tighten_file_permissions",
]
