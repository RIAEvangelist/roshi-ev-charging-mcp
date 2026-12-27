"""Zero-Node local Studio Dashboard & REST API for Roshi's EV Charging MCP.

Serves `https://roshi.charging.local/` (default port 8842, local-only by default, opt-in
Intranet LAN sharing via `lan_share.py` with offline SVG QR + `#pair=<token>` HMAC cookie).
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from compat import VEHICLE_PROFILES, estimate_charge_minutes, estimate_vehicle_range
from storage import ChargingVault

from . import CANONICAL_HOSTNAME, CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, __version__
from .config import get_public_config, get_state_dir
from .corridor import find_chargers_ahead, list_vendor_catalog, search_chargers_near, sync_tesla_superchargers
from .desktop_app import (
    SERVICE_WORKER_JS,
    build_web_manifest,
    get_app_install_status,
    mark_app_install_state,
    open_dashboard_window,
)
from .hosting import (
    disable_intranet,
    enable_intranet,
    get_hosting_status,
    is_loopback_request,
    load_hosting_config,
    rotate_token,
    verify_bearer_token,
)
from .lan_share import bind_http_server_with_fallback, wrap_handler_with_lan_share
from .roshi_ecosystem import get_ecosystem_status, register_with_server_manager
from .trip_planner import plan_ev_trip, prefetch_corridor_offline
from .twin_bridge_hooks import list_vendor_account_hooks

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Roshi's EV Charging Studio</title>
<link rel="icon" type="image/png" href="/assets/logo.png" />
<link rel="manifest" href="/manifest.webmanifest" />
<meta name="theme-color" content="#08101c" />
<style>
:root{
  --bg:#08101c; --bg-elev:#0d192b; --card:#101f35; --card-hover:#152843;
  --border:rgba(212,168,83,.24); --border-cyan:rgba(56,189,248,.30);
  --gold:#d4a853; --gold-soft:#f3d58d; --cyan:#38bdf8; --ok:#34d399; --warn:#fbbf24; --danger:#f87171;
  --text:#e6edf7; --muted:#93a6c2;
}
*{box-sizing:border-box}
body{margin:0;font-family:'Segoe UI',system-ui,-apple-system,sans-serif;background:radial-gradient(circle at 18% 0%,#122544 0%,var(--bg) 52%);color:var(--text);min-height:100vh}
a{color:var(--cyan);text-decoration:none}
a:hover{text-decoration:underline}
.topbar{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:12px 20px;background:rgba(8,16,28,.92);border-bottom:1px solid var(--border);backdrop-filter:blur(10px);position:sticky;top:0;z-index:20;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:12px}
.brand img{width:40px;height:40px;object-fit:contain;filter:drop-shadow(0 0 10px rgba(56,189,248,.3))}
.brand h1{margin:0;font-size:17px;letter-spacing:.3px;color:var(--gold-soft)}
.brand small{display:block;color:var(--muted);font-size:11.5px}
.top-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.pill{display:inline-flex;align-items:center;gap:6px;padding:5px 11px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid var(--border);background:rgba(16,31,53,.88);color:var(--text)}
.pill.ok{border-color:rgba(52,211,153,.4);color:#6ee7b7}
.pill.warn{border-color:rgba(251,191,36,.45);color:#fde68a}
.pill.cyan{border-color:var(--border-cyan);color:#7dd3fc}
.btn{cursor:pointer;border:1px solid var(--border);background:linear-gradient(180deg,#172c4a,#101f35);color:var(--text);padding:7px 13px;border-radius:9px;font-size:12.5px;font-weight:600;transition:.15s}
.btn:hover{border-color:var(--gold);transform:translateY(-1px)}
.btn.primary{background:linear-gradient(135deg,#c9973b,#d4a853);color:#08101c;border-color:#f3d58d}
.btn.cyan{border-color:var(--border-cyan);color:#bae6fd}
.shell{display:grid;grid-template-columns:228px 1fr;min-height:calc(100vh - 66px)}
.sidebar{border-right:1px solid var(--border);background:rgba(11,22,38,.78);padding:14px 10px;display:flex;flex-direction:column;gap:4px}
.nav-btn{width:100%;text-align:left;background:transparent;border:1px solid transparent;color:var(--muted);padding:9px 12px;border-radius:10px;font-size:13px;font-weight:600;cursor:pointer;display:flex;align-items:center;justify-content:space-between}
.nav-btn:hover{background:rgba(212,168,83,.09);color:var(--text)}
.nav-btn.active{background:rgba(212,168,83,.16);border-color:var(--border);color:var(--gold-soft)}
.nav-count{font-size:11px;background:rgba(56,189,248,.14);color:var(--cyan);padding:2px 7px;border-radius:999px}
.main{padding:20px 24px;max-width:1380px}
.hero-banner{border:1px solid var(--border);border-radius:16px;overflow:hidden;background:var(--card);margin-bottom:18px;display:grid;grid-template-columns:1.15fr 1fr;align-items:center}
.hero-copy{padding:18px 22px}
.hero-copy h2{margin:0 0 6px;color:var(--gold-soft);font-size:20px}
.hero-copy p{margin:0 0 12px;color:var(--muted);font-size:13.5px;line-height:1.5}
.hero-art{background:#08101c;display:flex;align-items:center;justify-content:center;padding:8px}
.hero-art img{width:100%;height:auto;max-height:220px;object-fit:contain;border-radius:10px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:12px;margin-bottom:18px}
.kpi{background:var(--card);border:1px solid var(--border);border-radius:13px;padding:14px 16px}
.kpi .label{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.6px}
.kpi .val{font-size:26px;font-weight:700;color:var(--gold-soft);margin-top:4px}
.kpi .sub{font-size:11.5px;color:var(--cyan);margin-top:4px}
.panel{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:16px 18px;margin-bottom:16px}
.panel h3{margin:0 0 12px;color:var(--gold-soft);font-size:15.5px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.form-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:12px}
.field label{display:block;font-size:11.5px;color:var(--muted);margin-bottom:4px;font-weight:600}
.field input,.field select{width:100%;background:#08101c;border:1px solid var(--border);border-radius:9px;padding:8px 10px;color:var(--text);font-size:13px}
.field input:focus,.field select:focus{outline:none;border-color:var(--cyan)}
.checks{display:flex;flex-wrap:wrap;gap:10px;margin:8px 0 12px;font-size:12.5px;color:var(--muted)}
.checks label{display:inline-flex;align-items:center;gap:5px;cursor:pointer}
.list{display:flex;flex-direction:column;gap:9px}
.row{background:rgba(8,16,28,.62);border:1px solid rgba(147,166,194,.16);border-radius:11px;padding:12px 14px;display:flex;justify-content:space-between;gap:12px;align-items:flex-start;flex-wrap:wrap}
.row-title{font-weight:600;color:var(--text);font-size:13.5px}
.row-sub{color:var(--muted);font-size:12px;margin-top:3px;line-height:1.45}
.tags{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.tag{font-size:11px;padding:3px 8px;border-radius:999px;border:1px solid var(--border-cyan);color:#bae6fd;white-space:nowrap}
.tag.gold{border-color:var(--border);color:var(--gold-soft)}
.tag.ok{border-color:rgba(52,211,153,.45);color:#6ee7b7}
.tag.bad{border-color:rgba(248,113,113,.45);color:#fca5a5}
.search-bar{display:flex;gap:8px;margin-bottom:14px;flex-wrap:wrap}
.search-bar input,.search-bar select{background:#08101c;border:1px solid var(--border);border-radius:9px;padding:9px 12px;color:var(--text);font-size:13px}
.search-bar input{flex:1;min-width:200px}
.tab{display:none}
.tab.active{display:block}
pre.code{background:#060c16;border:1px solid rgba(56,189,248,.22);border-radius:10px;padding:12px;overflow:auto;font-size:12px;color:#cbd5e1}
.warn-box{padding:10px 12px;border-radius:10px;border:1px solid rgba(251,191,36,.45);background:rgba(251,191,36,.08);color:#fde68a;font-size:12.5px;margin-bottom:10px}
/* Zen Mokugyo Loader */
.mokugyo-overlay{position:fixed;inset:0;background:rgba(8,16,28,.76);backdrop-filter:blur(5px);display:none;align-items:center;justify-content:center;z-index:60}
.mokugyo-overlay.show{display:flex}
.mokugyo-card{background:#0d192b;border:1px solid var(--border);border-radius:18px;padding:22px 28px;text-align:center;min-width:290px;box-shadow:0 16px 48px rgba(0,0,0,.55)}
.mokugyo-stage{position:relative;width:128px;height:106px;margin:0 auto 10px}
.mokugyo-fish{position:absolute;left:18px;bottom:6px;width:86px;height:auto;animation:mokugyoPulse 1.1s ease-in-out infinite}
.mokugyo-mallet{position:absolute;right:6px;top:6px;width:62px;height:auto;transform-origin:80% 75%;animation:malletTap 1.1s ease-in-out infinite}
.mokugyo-ripple{position:absolute;left:36px;top:24px;width:48px;height:48px;border-radius:50%;border:2px solid rgba(212,168,83,.65);animation:rippleOut 1.1s ease-out infinite}
@keyframes malletTap{0%,100%{transform:rotate(14deg)}35%{transform:rotate(-20deg)}55%{transform:rotate(8deg)}}
@keyframes mokugyoPulse{0%,100%{transform:scale(1)}36%{transform:scale(1.04,.97)}}
@keyframes rippleOut{0%{transform:scale(.5);opacity:0}35%{transform:scale(.7);opacity:.9}100%{transform:scale(1.8);opacity:0}}
.install-modal{position:fixed;right:20px;bottom:20px;background:#0d192b;border:1px solid var(--gold);border-radius:14px;padding:14px 16px;max-width:340px;box-shadow:0 14px 40px rgba(0,0,0,.6);display:none;z-index:45}
.install-modal.show{display:block}
@media(max-width:860px){.shell{grid-template-columns:1fr}.hero-banner{grid-template-columns:1fr}}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <img src="/assets/logo.png" alt="Roshi EV Charging MCP" />
    <div>
      <h1>Roshi's EV Charging MCP</h1>
      <small>100% Local-First · VW ID. Buzz Tesla NACS / Magic Dock Filtering · Offline Dead-Zone Vault</small>
    </div>
  </div>
  <div class="top-actions">
    <span id="teslaPill" class="pill warn">Tesla Cache: Checking…</span>
    <span id="hostingPill" class="pill cyan">LOCAL ONLY</span>
    <button id="installBtn" class="btn cyan" style="display:none" onclick="installLocalApp()">Install App</button>
    <button class="btn primary" onclick="syncTesla(false)">Sync Tesla NACS</button>
  </div>
</header>

<div class="shell">
  <aside class="sidebar">
    <button class="nav-btn active" data-tab="overview" onclick="showTab('overview',this)">Overview</button>
    <button class="nav-btn" data-tab="corridor" onclick="showTab('corridor',this)">Corridor Finder</button>
    <button class="nav-btn" data-tab="planner" onclick="showTab('planner',this)">EV Trip Planner <span id="cnt-trips" class="nav-count">0</span></button>
    <button class="nav-btn" data-tab="vendors" onclick="showTab('vendors',this)">Vendors &amp; Hooks <span id="cnt-vendors" class="nav-count">8</span></button>
    <button class="nav-btn" data-tab="vault" onclick="showTab('vault',this)">Offline FTS5 Vault <span id="cnt-vault" class="nav-count">0</span></button>
    <button class="nav-btn" data-tab="hosting" onclick="showTab('hosting',this)">Hosting &amp; LAN QR</button>
    <button class="nav-btn" data-tab="connect" onclick="showTab('connect',this)">Connect Any AI</button>
  </aside>

  <main class="main">
    <section id="tab-overview" class="tab active">
      <div class="hero-banner">
        <div class="hero-copy">
          <h2>Road-Trip Sanctuary for Herbie &amp; Every EV</h2>
          <p>Filter Tesla Superchargers with surgical accuracy (<strong>Open-to-NACS / Magic Dock</strong> vs <strong>Tesla-only V2/V3</strong> that refuse VW ID. Buzz), query chargers <em>~100 miles ahead</em> along your route or heading, adjust real-world highway range for <strong>27°F winter driving</strong>, and keep rural interstate dead zones cached offline.</p>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button class="btn primary" onclick="jumpTab('corridor')">Find Chargers Ahead</button>
            <button class="btn cyan" onclick="jumpTab('planner')">Plan Winter Trip</button>
            <button class="btn" onclick="syncTesla(true)">Force Refresh Tesla Cache</button>
          </div>
        </div>
        <div class="hero-art">
          <img src="/assets/roshi-ev-charging-mcp-header.png" alt="Roshi's EV Charging Sanctuary" onerror="this.style.display='none'" />
        </div>
      </div>

      <div class="grid">
        <div class="kpi"><div class="label">Vaulted Stations</div><div id="kpi-total" class="val">0</div><div class="sub">SQLite FTS5 Dead-Zone Cache</div></div>
        <div class="kpi"><div class="label">Buzz-Compatible</div><div id="kpi-compat" class="val">0</div><div class="sub">CCS1 + NACS Partner + Magic Dock</div></div>
        <div class="kpi"><div class="label">Tesla Open-to-NACS</div><div id="kpi-nacs" class="val">0</div><div class="sub">V3/V4 VW-Compatible</div></div>
        <div class="kpi"><div class="label">Tesla Magic Dock</div><div id="kpi-md" class="val">0</div><div class="sub">Built-in CCS Adapter</div></div>
        <div class="kpi"><div class="label">Tesla-Only Excluded</div><div id="kpi-excl" class="val">0</div><div class="sub">Legacy V2 / Restricted</div></div>
      </div>

      <div class="panel">
        <h3>2025 VW ID. Buzz Quick Range Calculator (Winter / Speed Impact) <button class="btn cyan" onclick="calcRange()">Recalculate</button></h3>
        <div class="form-grid">
          <div class="field"><label>Vehicle</label><select id="rngVehicle"></select></div>
          <div class="field"><label>Highway Speed (mph)</label><input id="rngSpeed" type="number" value="70" min="35" max="85" /></div>
          <div class="field"><label>Outside Temp (°F)</label><input id="rngTemp" type="number" value="27" min="-20" max="115" /></div>
          <div class="field"><label>Start SOC (%)</label><input id="rngStart" type="number" value="80" min="10" max="100" /></div>
          <div class="field"><label>Min Arrival SOC (%)</label><input id="rngMin" type="number" value="10" min="0" max="50" /></div>
        </div>
        <div id="rngOut" class="row"><div class="row-sub">Adjust speed or temperature (default: 70 mph at 27°F winter highway) to inspect real-world mi/kWh and usable leg miles.</div></div>
      </div>
    </section>

    <section id="tab-corridor" class="tab">
      <div class="panel">
        <h3>Route-Corridor Distance &amp; Tiredness Finder ("Chargers ~100 miles ahead")</h3>
        <div class="form-grid">
          <div class="field"><label>Current Lat</label><input id="corLat" type="number" step="0.0001" value="35.26" /></div>
          <div class="field"><label>Current Lon</label><input id="corLon" type="number" step="0.0001" value="-112.19" /></div>
          <div class="field"><label>Heading Deg (optional)</label><input id="corHeading" type="number" value="85" min="0" max="360" /></div>
          <div class="field"><label>Target Miles Ahead</label><input id="corTarget" type="number" value="100" min="5" max="300" /></div>
          <div class="field"><label>Window (± miles)</label><input id="corWindow" type="number" value="25" min="5" max="100" /></div>
          <div class="field"><label>Max Off-Route (mi)</label><input id="corDetour" type="number" value="5" min="1" max="30" /></div>
          <div class="field"><label>Vehicle</label><select id="corVehicle"></select></div>
          <div class="field"><label>Network Filter</label><input id="corNetwork" placeholder="Any (or Tesla, EA, EVgo, IONNA...)" /></div>
        </div>
        <div class="checks">
          <label><input type="checkbox" id="corCompat" checked /> Compatible Only (exclude Tesla-only V2/V3 &amp; Rivian-only)</label>
          <label><input type="checkbox" id="corOffline" /> Offline Vault Only (dead-zone mode)</label>
        </div>
        <button class="btn primary" onclick="runCorridorSearch()">Find Chargers Ahead</button>
      </div>
      <div id="corridorMeta" class="warn-box" style="display:none"></div>
      <div id="corridorResults" class="list"></div>
    </section>

    <section id="tab-planner" class="tab">
      <div class="panel">
        <h3>Multi-Stop Winter-Aware EV Trip Planner</h3>
        <div class="form-grid">
          <div class="field"><label>Origin (city, address, lat,lon)</label><input id="tpOrigin" placeholder="e.g. Albuquerque, NM" value="35.0844, -106.6504" /></div>
          <div class="field"><label>Destination (city, address, lat,lon)</label><input id="tpDest" placeholder="e.g. Flagstaff, AZ" value="35.1983, -111.6513" /></div>
          <div class="field"><label>Vehicle</label><select id="tpVehicle"></select></div>
          <div class="field"><label>Start SOC (%)</label><input id="tpStartSoc" type="number" value="90" min="15" max="100" /></div>
          <div class="field"><label>Speed (mph)</label><input id="tpSpeed" type="number" value="70" min="35" max="85" /></div>
          <div class="field"><label>Temp (°F)</label><input id="tpTemp" type="number" value="27" min="-20" max="115" /></div>
          <div class="field"><label>Preferred Networks</label><input id="tpPrefNet" placeholder="Electrify America, Tesla, IONNA" /></div>
          <div class="field"><label>Max Detour (mi)</label><input id="tpDetour" type="number" value="6" min="1" max="30" /></div>
        </div>
        <div class="checks">
          <label><input type="checkbox" class="tp-am" value="restrooms" /> Restrooms</label>
          <label><input type="checkbox" class="tp-am" value="coffee" /> Coffee</label>
          <label><input type="checkbox" class="tp-am" value="food" /> Food</label>
          <label><input type="checkbox" class="tp-am" value="pull_through" /> Pull-Through / Trailer</label>
          <label><input type="checkbox" class="tp-am" value="covered" /> Covered Canopy</label>
          <label><input type="checkbox" id="tpSave" checked /> Save Plan to Local Vault</label>
          <label><input type="checkbox" id="tpWet" /> Rain / Snow</label>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn primary" onclick="runTripPlan()">Plan Trip</button>
          <button class="btn cyan" onclick="prefetchCorridor()">Prefetch Corridor for Dead Zones</button>
        </div>
      </div>
      <div id="tripOutput" class="list"></div>
      <div class="panel" style="margin-top:16px">
        <h3>Saved Trip Plans</h3>
        <div id="savedTrips" class="list"></div>
      </div>
    </section>

    <section id="tab-vendors" class="tab">
      <div class="panel">
        <h3>Modular Per-Vendor Charger Connectors <button class="btn primary" onclick="syncTesla(true)">Refresh Tesla Open-to-NACS</button></h3>
        <div id="vendorsList" class="list"></div>
      </div>
      <div class="panel">
        <h3>Read-Only TWiN's Bridge Live Vendor Account Hooks</h3>
        <div id="hooksList" class="list"></div>
      </div>
    </section>

    <section id="tab-vault" class="tab">
      <div class="panel">
        <h3>Offline SQLite FTS5 Dead-Zone Vault</h3>
        <div class="search-bar">
          <input id="vaultQuery" placeholder="Search city, highway, station name, network, amenity (e.g. Winslow, pilot, pull_through)..." onkeydown="if(event.key==='Enter')runVaultSearch()" />
          <select id="vaultNet">
            <option value="">All Networks</option>
            <option value="Tesla Supercharger">Tesla Supercharger</option>
            <option value="Electrify America">Electrify America</option>
            <option value="EVgo">EVgo / Pilot Flying J</option>
            <option value="ChargePoint">ChargePoint</option>
            <option value="IONNA">IONNA</option>
            <option value="Rivian Adventure Network">Rivian Adventure Network</option>
          </select>
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:12.5px;color:var(--muted)"><input type="checkbox" id="vaultBuzz" checked /> Buzz-Compatible</label>
          <button class="btn primary" onclick="runVaultSearch()">Search Vault</button>
        </div>
        <div id="vaultResults" class="list"></div>
      </div>
    </section>

    <section id="tab-hosting" class="tab">
      <div class="panel" id="hosting-card">
        <h3>Hosting &amp; Intranet (LAN) Access</h3>
        <div id="hostingBox" class="list"></div>
      </div>
    </section>

    <section id="tab-connect" class="tab">
      <div class="panel">
        <h3>Connect Any AI (Hermes, Antigravity, Codex, Claude Code, VS Code, Herbie's Zendo)</h3>
        <p style="color:var(--muted);font-size:13px">100% local-first MCP (<code>stdio</code>), standalone CLI (<code>roshi-ev-charging-cli</code>), and canonical HTTPS REST API (<a href="https://roshi.charging.local/">https://roshi.charging.local/</a>).</p>
        <pre class="code">{
  "mcpServers": {
    "roshi-ev-charging-mcp": {
      "command": "python",
      "args": ["C:/Users/&lt;USER&gt;/.gemini/config/plugins/roshi-ev-charging-mcp/bootstrap_mcp.py"]
    }
  }
}</pre>
        <p style="color:var(--muted);font-size:12.5px;margin-top:10px">CLI examples:</p>
        <pre class="code">roshi-ev-charging-cli sync-tesla
roshi-ev-charging-cli ahead 35.26 -112.19 --miles 100 --heading 85 --temp-f 27
roshi-ev-charging-cli plan-trip "Albuquerque, NM" "Flagstaff, AZ" --temp-f 27 --save
roshi-ev-charging-cli prefetch "Albuquerque, NM" "Los Angeles, CA" --radius 35</pre>
      </div>
    </section>
  </main>
</div>

<div id="mokugyoOverlay" class="mokugyo-overlay">
  <div class="mokugyo-card">
    <div class="mokugyo-stage">
      <div class="mokugyo-ripple"></div>
      <img class="mokugyo-fish" src="/assets/mokugyo.png" alt="Mokugyo" />
      <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="Mallet" />
    </div>
    <div id="mokugyoMsg" style="color:#f3d58d;font-weight:600;font-size:14px">Checking chargers along the road…</div>
  </div>
</div>

<div id="installModal" class="install-modal">
  <div style="font-weight:700;color:var(--gold-soft);margin-bottom:6px">Install Roshi's EV Charging as a Desktop App</div>
  <div style="font-size:12.5px;color:var(--muted);margin-bottom:10px">Launch cleanly from your taskbar or Start menu on <strong style="color:var(--cyan)">https://roshi.charging.local/</strong>.</div>
  <div style="display:flex;gap:8px">
    <button class="btn primary" onclick="installLocalApp()">Install App</button>
    <button class="btn" onclick="dismissInstall()">Not now</button>
  </div>
</div>

<script>
const CANONICAL_HOST = 'roshi.charging.local';
let deferredPrompt = null;

function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function showLoad(msg){document.getElementById('mokugyoMsg').textContent=msg||'Loading…';document.getElementById('mokugyoOverlay').classList.add('show');}
function hideLoad(){document.getElementById('mokugyoOverlay').classList.remove('show');}

function showTab(id, btn){
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(b=>b.classList.remove('active'));
  document.getElementById('tab-'+id).classList.add('active');
  if(btn) btn.classList.add('active');
}
function jumpTab(id){
  const btn=document.querySelector('.nav-btn[data-tab="'+id+'"]');
  showTab(id,btn);
}

async function api(url, opts){
  const res = await fetch(url, opts);
  return await res.json();
}

function renderStationRow(s){
  const badgeCls = s.buzz_compatible ? 'ok' : 'bad';
  const amen = (s.amenities||[]).map(a=>`<span class="tag">${esc(a)}</span>`).join('');
  const ahead = s.miles_ahead != null ? ` · <strong>${esc(s.miles_ahead)} mi ahead</strong> (${esc(s.off_route_miles||0)} mi off-route)` : (s.distance_miles != null ? ` · ${esc(s.distance_miles)} mi away` : '');
  const maps = s.google_maps_url ? `<a href="${esc(s.google_maps_url)}" target="_blank" rel="noopener">Google Maps</a>` : '';
  const apple = s.apple_maps_url ? ` · <a href="${esc(s.apple_maps_url)}" target="_blank" rel="noopener">Apple Maps</a>` : '';
  const cable = s.cable_note ? `<div class="row-sub" style="color:#fde68a">ℹ ${esc(s.cable_note)}</div>` : '';
  return `<div class="row">
    <div style="flex:1;min-width:240px">
      <div class="row-title">${esc(s.name)}</div>
      <div class="row-sub">${esc(s.network)} · ${esc(s.kw||0)} kW · ${esc(s.stalls||0)} stalls${ahead}<br>${esc(s.address||'')} ${maps}${apple}</div>
      ${cable}
      <div class="tags" style="margin-top:6px">${amen}</div>
    </div>
    <div class="tags">
      <span class="tag ${badgeCls}">${esc(s.buzz_badge||s.buzz_status)}</span>
      <span class="tag gold">Rel ${esc(s.reliability_score||'-')}</span>
    </div>
  </div>`;
}

async function loadStatus(){
  const st = await api('/api/v1/status');
  const v = st.vault||{};
  document.getElementById('kpi-total').textContent = v.total_stations||0;
  document.getElementById('cnt-vault').textContent = v.total_stations||0;
  document.getElementById('kpi-compat').textContent = v.buzz_compatible_stations||0;
  document.getElementById('kpi-nacs').textContent = v.tesla_open_nacs_stations||0;
  document.getElementById('kpi-md').textContent = v.tesla_magic_dock_stations||0;
  document.getElementById('kpi-excl').textContent = v.tesla_only_excluded||0;
  document.getElementById('cnt-trips').textContent = v.saved_trips||0;
  document.getElementById('cnt-vendors').textContent = (st.vendors||[]).length;
  const tp = document.getElementById('teslaPill');
  if(v.tesla_last_sync && v.tesla_last_sync.ok){
    tp.className='pill ok';
    tp.textContent=`Tesla Cache: ${v.tesla_last_sync.total_sites} sites`;
  } else {
    tp.className='pill warn';
    tp.textContent='Tesla Cache: Sync Needed';
  }
  const hp = document.getElementById('hostingPill');
  hp.textContent = (st.hosting&&st.hosting.mode==='intranet') ? 'INTRANET (LAN)' : 'LOCAL ONLY';
  hp.className = (st.hosting&&st.hosting.mode==='intranet') ? 'pill ok' : 'pill cyan';

  // Populate vehicles dropdowns
  const vs = st.vehicles||{};
  ['rngVehicle','corVehicle','tpVehicle'].forEach(id=>{
    const el=document.getElementById(id);
    if(!el || el.options.length>0) return;
    Object.entries(vs).forEach(([k,info])=>{
      const o=document.createElement('option');
      o.value=k; o.textContent=info.display_name;
      el.appendChild(o);
    });
  });

  // Vendors & Hooks
  document.getElementById('vendorsList').innerHTML = (st.vendors||[]).map(c=>`
    <div class="row">
      <div><div class="row-title">${esc(c.display_name)}</div>
        <div class="row-sub">${esc(c.description)}</div>
        <div class="tags" style="margin-top:5px">${(c.connectors_supported||[]).map(p=>`<span class="tag">${esc(p)}</span>`).join('')}</div>
      </div>
      <span class="tag ${c.requires_api_key?'gold':'ok'}">${c.requires_api_key?'Optional Key':'Zero-Key'}</span>
    </div>`).join('');

  const hooks = (st.twin_bridge_hooks&&st.twin_bridge_hooks.hooks)||[];
  document.getElementById('hooksList').innerHTML = hooks.map(h=>`
    <div class="row">
      <div><div class="row-title">${esc(h.display_name)}</div>
        <div class="row-sub">${esc(h.notes)} · <a href="${esc(h.portal_url)}" target="_blank" rel="noopener">${esc(h.portal_url)}</a></div>
      </div>
      <span class="tag">Read-Only Hook</span>
    </div>`).join('');

  renderHosting(st.hosting||{});
}

function renderHosting(h){
  const isLan = h.mode==='intranet';
  document.getElementById('hostingBox').innerHTML = `
    <div class="row">
      <div><div class="row-title">Exposure Mode: ${isLan?'INTRANET (LAN)':'LOCAL ONLY'}</div>
        <div class="row-sub">Canonical URL: <a href="${esc(h.canonical_url||'https://roshi.charging.local/')}">${esc(h.canonical_url||'https://roshi.charging.local/')}</a> · Port ${esc(h.port||8842)} · Auth token: ${esc(h.token_preview||'not generated')}</div>
      </div>
      <div class="tags">
        ${isLan
          ? `<button class="btn" onclick="toggleHosting('disable_intranet')">Switch to Local Only</button><button class="btn cyan" onclick="toggleHosting('rotate_token')">Rotate Token</button>`
          : `<button class="btn primary" onclick="toggleHosting('enable_intranet')">Enable Intranet (LAN)</button>`}
      </div>
    </div>`;
}

async function toggleHosting(action){
  showLoad('Updating hosting policy…');
  try {
    const res = await api('/api/v1/hosting',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});
    renderHosting(res);
    await loadStatus();
  } finally { hideLoad(); }
}

async function syncTesla(force){
  showLoad('Syncing Tesla Open-to-NACS / Magic Dock database…');
  try {
    const res = await api('/api/v1/tesla/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({force_refresh:!!force})});
    await loadStatus();
    if(!res.ok) alert('Tesla sync failed: '+(res.error||'unknown'));
  } finally { hideLoad(); }
}

async function calcRange(){
  const body = {
    vehicle: document.getElementById('rngVehicle').value||'vw_id_buzz_2025',
    speed_mph: Number(document.getElementById('rngSpeed').value||70),
    temp_f: Number(document.getElementById('rngTemp').value||27),
    start_soc: Number(document.getElementById('rngStart').value||80),
    min_arrival_soc: Number(document.getElementById('rngMin').value||10)
  };
  const r = await api('/api/v1/range/estimate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  document.getElementById('rngOut').innerHTML = `
    <div>
      <div class="row-title">${esc(r.usable_leg_miles)} mi usable (${esc(r.start_soc)}%→${esc(r.min_arrival_soc)}%) · ${esc(r.mi_per_kwh)} mi/kWh</div>
      <div class="row-sub">Full 100→0%: ${esc(r.full_range_100_to_0_miles)} mi · Temp impact: -${esc(r.winter_or_temp_penalty_pct)}% · Speed impact: -${esc(r.speed_penalty_pct)}% · Est. 10→80% DC charge: ~${esc(r.estimated_charge_10_80_min)} min</div>
    </div>
    <span class="tag gold">${esc(r.wh_per_mile)} Wh/mi</span>`;
}

async function runCorridorSearch(){
  showLoad('Scanning chargers along corridor…');
  try {
    const hVal = document.getElementById('corHeading').value.trim();
    const body = {
      lat: Number(document.getElementById('corLat').value),
      lon: Number(document.getElementById('corLon').value),
      heading_deg: hVal===''?null:Number(hVal),
      target_miles: Number(document.getElementById('corTarget').value||100),
      window_miles: Number(document.getElementById('corWindow').value||25),
      max_off_route_miles: Number(document.getElementById('corDetour').value||5),
      vehicle: document.getElementById('corVehicle').value||'vw_id_buzz_2025',
      network_filter: document.getElementById('corNetwork').value.trim(),
      compatible_only: document.getElementById('corCompat').checked,
      offline_only: document.getElementById('corOffline').checked,
    };
    const res = await api('/api/v1/corridor/search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const meta = document.getElementById('corridorMeta');
    meta.style.display='block';
    meta.textContent = `Found ${res.count} compatible charger(s) via ${res.anchor.source} · Excluded ${res.filtered_out_tesla_only||0} Tesla-only & ${res.filtered_out_rivian_only||0} Rivian-only sites · Sources: ${(res.sources_used||[]).join(', ')||'cache'}`;
    document.getElementById('corridorResults').innerHTML = (res.chargers||[]).map(renderStationRow).join('') || '<div class="row"><div class="row-sub">No matching chargers in window.</div></div>';
    await loadStatus();
  } finally { hideLoad(); }
}

async function runTripPlan(){
  showLoad('Planning winter-aware multi-stop EV trip…');
  try {
    const am = [...document.querySelectorAll('.tp-am:checked')].map(x=>x.value);
    const pref = document.getElementById('tpPrefNet').value.split(',').map(x=>x.trim()).filter(Boolean);
    const body = {
      origin: document.getElementById('tpOrigin').value.trim(),
      destination: document.getElementById('tpDest').value.trim(),
      vehicle: document.getElementById('tpVehicle').value||'vw_id_buzz_2025',
      start_soc: Number(document.getElementById('tpStartSoc').value||90),
      speed_mph: Number(document.getElementById('tpSpeed').value||70),
      temp_f: Number(document.getElementById('tpTemp').value||27),
      max_off_route_miles: Number(document.getElementById('tpDetour').value||6),
      preferred_networks: pref,
      required_amenities: am,
      save_plan: document.getElementById('tpSave').checked,
      wet_or_snow: document.getElementById('tpWet').checked,
    };
    const res = await api('/api/v1/trip/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(!res.ok){
      document.getElementById('tripOutput').innerHTML = `<div class="warn-box">${esc(res.error||'Trip planning failed')}</div>`;
      return;
    }
    const warns = (res.warnings||[]).map(w=>`<div class="warn-box">${esc(w)}</div>`).join('');
    const summary = `<div class="row"><div><div class="row-title">${esc(res.origin.label)} → ${esc(res.destination.label)} (${esc(res.total_miles)} mi)</div><div class="row-sub">${esc(res.total_stops)} stop(s) · Drive: ${esc(res.total_drive_minutes)} min · Charge: ${esc(res.total_charge_minutes)} min · ${esc(res.conditions.mi_per_kwh)} mi/kWh at ${esc(res.conditions.temp_f)}°F / ${esc(res.conditions.speed_mph)} mph · Excluded ${esc(res.filtered_out_tesla_only||0)} Tesla-only</div></div><span class="tag ok">${esc(res.total_trip_minutes)} min total</span></div>`;
    const stops = (res.stops||[]).map(st=>`<div class="row"><div style="flex:1"><div class="row-title">Stop ${st.stop_number}: ${esc(st.name)} (mi ${esc(st.route_mile)})</div><div class="row-sub">${esc(st.network)} · ${esc(st.kw)} kW · ${esc(st.stalls)} stalls · Arrive ${esc(st.arrive_soc)}% → Depart ${esc(st.depart_soc)}% (~${esc(st.charge_minutes)} min, +${esc(st.kwh_added)} kWh)${st.backup_station?`<br>Backup: ${esc(st.backup_station.name)} (${esc(st.backup_station.kw)} kW)`:''}</div><div class="tags" style="margin-top:5px">${(st.amenities||[]).map(a=>`<span class="tag">${esc(a)}</span>`).join('')}</div></div><span class="tag ok">${esc(st.buzz_badge)}</span></div>`).join('');
    document.getElementById('tripOutput').innerHTML = warns + summary + stops;
    await loadSavedTrips();
    await loadStatus();
  } finally { hideLoad(); }
}

async function prefetchCorridor(){
  showLoad('Downloading interstate corridor for dead zones…');
  try {
    const body = {
      origin: document.getElementById('tpOrigin').value.trim(),
      destination: document.getElementById('tpDest').value.trim(),
      vehicle: document.getElementById('tpVehicle').value||'vw_id_buzz_2025',
    };
    const res = await api('/api/v1/corridor/prefetch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    document.getElementById('tripOutput').innerHTML = `<div class="warn-box">${res.ok?`Cached ${esc(res.stations_indexed)} stations (${esc(res.buzz_compatible_indexed)} Buzz-compatible, ${esc(res.tesla_only_flagged)} Tesla-only flagged) along ${esc(res.total_miles)} mi corridor.`:esc(res.error||'Failed')}</div>`;
    await loadStatus();
  } finally { hideLoad(); }
}

async function loadSavedTrips(){
  const res = await api('/api/v1/trip/plans');
  document.getElementById('savedTrips').innerHTML = (res.trips||[]).map(t=>`<div class="row"><div><div class="row-title">${esc(t.title)}</div><div class="row-sub">${esc(t.total_miles)} mi · ${esc(t.total_stops)} stop(s) · ${esc(t.vehicle_profile)}</div></div><span class="tag gold">Saved</span></div>`).join('') || '<div class="row"><div class="row-sub">No saved trip plans yet.</div></div>';
}

async function runVaultSearch(){
  const q = encodeURIComponent(document.getElementById('vaultQuery').value.trim());
  const net = encodeURIComponent(document.getElementById('vaultNet').value);
  const buzz = document.getElementById('vaultBuzz').checked ? '1' : '0';
  const res = await api(`/api/v1/vault/search?q=${q}&network=${net}&buzz_only=${buzz}`);
  document.getElementById('vaultResults').innerHTML = (res.results||[]).map(renderStationRow).join('') || '<div class="row"><div class="row-sub">No cached stations match.</div></div>';
}

function isCanonicalOrigin(){
  return window.location.protocol === 'https:' && window.location.hostname.toLowerCase() === CANONICAL_HOST;
}
window.addEventListener('beforeinstallprompt', (e)=>{
  if(!isCanonicalOrigin()) return;
  e.preventDefault();
  deferredPrompt = e;
  document.getElementById('installBtn').style.display='inline-flex';
});
async function installLocalApp(){
  if(deferredPrompt){ deferredPrompt.prompt(); await deferredPrompt.userChoice; deferredPrompt=null; }
  await api('/api/v1/app/install',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  document.getElementById('installModal').classList.remove('show');
  document.getElementById('installBtn').style.display='none';
}
async function dismissInstall(){
  await api('/api/v1/app/dismiss-install',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  document.getElementById('installModal').classList.remove('show');
}

(async function init(){
  if('serviceWorker' in navigator && isCanonicalOrigin()){
    navigator.serviceWorker.register('/sw.js').catch(()=>{});
  }
  await loadStatus();
  await calcRange();
  await loadSavedTrips();
  if(isCanonicalOrigin()){
    const appSt = await api('/api/v1/app/status').catch(()=>({installed:true}));
    if(!appSt.installed && !appSt.dismissed) document.getElementById('installModal').classList.add('show');
  }
})();
</script>
</body>
</html>
"""


def make_handler(vault: ChargingVault) -> type[BaseHTTPRequestHandler]:
    state_dir = get_state_dir()

    class ChargingHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _is_authorized(self) -> bool:
            if is_loopback_request(self.client_address[0], self.headers):
                return True
            cfg = load_hosting_config(state_dir)
            if cfg["mode"] != "intranet":
                return False
            if not cfg.get("require_auth", True):
                return True
            return verify_bearer_token(self.headers.get("Authorization", ""), state_dir)

        def _send_json(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_raw(self, raw: bytes, ctype: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 256 * 1024))
            try:
                val = json.loads(raw.decode("utf-8", errors="replace"))
                return val if isinstance(val, dict) else {}
            except Exception:
                return {}

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/v1/health":
                self._send_json({"status": "ok", "service_id": SERVICE_ID, "version": __version__, "canonical_url": f"{CANONICAL_URL}/"})
                return
            if path == "/manifest.webmanifest":
                self._send_raw(json.dumps(build_web_manifest()).encode("utf-8"), "application/manifest+json")
                return
            if path == "/sw.js":
                self._send_raw(SERVICE_WORKER_JS.encode("utf-8"), "application/javascript; charset=utf-8")
                return
            if path.startswith("/assets/"):
                fname = Path(path.removeprefix("/assets/")).name
                fp = (ASSETS_DIR / fname).resolve()
                if fp.parent == ASSETS_DIR.resolve() and fp.is_file():
                    ctype, _ = mimetypes.guess_type(str(fp))
                    self._send_raw(fp.read_bytes(), ctype or "application/octet-stream")
                    return
                self._send_json({"error": "Asset not found"}, status=404)
                return

            if not self._is_authorized():
                self._send_json({"error": "Unauthorized"}, status=401)
                return

            if path in ("/", "/index.html"):
                self._send_raw(DASHBOARD_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/v1/status":
                self._send_json(
                    {
                        "service_id": SERVICE_ID,
                        "service_name": SERVICE_NAME,
                        "version": __version__,
                        "canonical_url": f"{CANONICAL_URL}/",
                        "vault": vault.stats(),
                        "vendors": list_vendor_catalog(),
                        "vehicles": VEHICLE_PROFILES,
                        "config": get_public_config(state_dir),
                        "hosting": get_hosting_status(state_dir),
                        "twin_bridge_hooks": list_vendor_account_hooks(),
                        "ecosystem": get_ecosystem_status(),
                    }
                )
                return
            if path == "/api/v1/vendors":
                self._send_json({"vendors": list_vendor_catalog()})
                return
            if path == "/api/v1/vehicles":
                self._send_json({"vehicles": VEHICLE_PROFILES})
                return
            if path == "/api/v1/vault/stats":
                self._send_json(vault.stats())
                return
            if path == "/api/v1/vault/search":
                q = (qs.get("q") or [""])[0]
                net = (qs.get("network") or [""])[0]
                buzz_only = (qs.get("buzz_only") or ["0"])[0] in ("1", "true", "yes")
                min_kw = int((qs.get("min_kw") or ["0"])[0] or 0)
                limit = int((qs.get("limit") or ["40"])[0] or 40)
                self._send_json({"results": vault.search_fts(q, network=net or None, buzz_only=buzz_only, min_kw=min_kw, limit=limit)})
                return
            if path == "/api/v1/trip/plans":
                self._send_json({"trips": vault.list_trip_plans()})
                return
            if path == "/api/v1/hosting":
                self._send_json(get_hosting_status(state_dir))
                return
            if path == "/api/v1/app/status":
                self._send_json(get_app_install_status(state_dir))
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            if not self._is_authorized():
                self._send_json({"error": "Unauthorized"}, status=401)
                return
            body = self._read_json()

            if path == "/api/v1/range/estimate":
                res = estimate_vehicle_range(
                    str(body.get("vehicle") or "vw_id_buzz_2025"),
                    speed_mph=float(body.get("speed_mph") or 70.0),
                    temp_f=float(body.get("temp_f") if body.get("temp_f") is not None else 65.0),
                    start_soc=float(body.get("start_soc") or 80.0),
                    min_arrival_soc=float(body.get("min_arrival_soc") or 10.0),
                    headwind_mph=float(body.get("headwind_mph") or 0.0),
                    wet_or_snow=bool(body.get("wet_or_snow")),
                )
                if body.get("charge_from_soc") is not None:
                    res["charge_estimate"] = estimate_charge_minutes(
                        str(body.get("vehicle") or "vw_id_buzz_2025"),
                        float(body["charge_from_soc"]),
                        float(body.get("charge_to_soc") or 80.0),
                        float(body.get("charger_kw") or 200.0),
                        temp_f=float(body.get("temp_f") if body.get("temp_f") is not None else 65.0),
                    )
                self._send_json(res)
                return

            if path == "/api/v1/tesla/sync":
                res = asyncio.run(sync_tesla_superchargers(force_refresh=bool(body.get("force_refresh")), vault=vault))
                self._send_json(res)
                return

            if path == "/api/v1/corridor/search":
                res = asyncio.run(
                    find_chargers_ahead(
                        float(body.get("lat") or 0.0),
                        float(body.get("lon") or 0.0),
                        target_miles=float(body.get("target_miles") or 100.0),
                        window_miles=float(body.get("window_miles") or 25.0),
                        max_off_route_miles=float(body.get("max_off_route_miles") or 5.0),
                        route_coords=body.get("route_coords"),
                        heading_deg=float(body["heading_deg"]) if body.get("heading_deg") is not None else None,
                        vehicle=str(body.get("vehicle") or "vw_id_buzz_2025"),
                        compatible_only=bool(body.get("compatible_only", True)),
                        network_filter=str(body.get("network_filter") or ""),
                        min_kw=int(body.get("min_kw") or 0),
                        min_stalls=int(body.get("min_stalls") or 0),
                        required_amenities=body.get("required_amenities"),
                        speed_mph=float(body.get("speed_mph") or 70.0),
                        temp_f=float(body.get("temp_f") if body.get("temp_f") is not None else 65.0),
                        limit=int(body.get("limit") or 10),
                        offline_only=bool(body.get("offline_only")),
                        vault=vault,
                    )
                )
                self._send_json(res)
                return

            if path == "/api/v1/near":
                res = asyncio.run(
                    search_chargers_near(
                        float(body.get("lat") or 0.0),
                        float(body.get("lon") or 0.0),
                        radius_miles=float(body.get("radius_miles") or 35.0),
                        vehicle=str(body.get("vehicle") or "vw_id_buzz_2025"),
                        compatible_only=bool(body.get("compatible_only", True)),
                        network_filter=str(body.get("network_filter") or ""),
                        offline_only=bool(body.get("offline_only")),
                        vault=vault,
                    )
                )
                self._send_json(res)
                return

            if path == "/api/v1/trip/plan":
                res = asyncio.run(
                    plan_ev_trip(
                        str(body.get("origin") or ""),
                        str(body.get("destination") or ""),
                        vehicle=str(body.get("vehicle") or "vw_id_buzz_2025"),
                        start_soc=float(body.get("start_soc") or 90.0),
                        min_arrival_soc=float(body.get("min_arrival_soc") or 12.0),
                        destination_min_soc=float(body.get("destination_min_soc") or 15.0),
                        max_charge_soc=float(body.get("max_charge_soc") or 80.0),
                        speed_mph=float(body.get("speed_mph") or 70.0),
                        temp_f=float(body.get("temp_f") if body.get("temp_f") is not None else 65.0),
                        headwind_mph=float(body.get("headwind_mph") or 0.0),
                        wet_or_snow=bool(body.get("wet_or_snow")),
                        max_off_route_miles=float(body.get("max_off_route_miles") or 6.0),
                        preferred_networks=body.get("preferred_networks"),
                        required_amenities=body.get("required_amenities"),
                        save_plan=bool(body.get("save_plan")),
                        title=str(body.get("title") or ""),
                        offline_only=bool(body.get("offline_only")),
                        vault=vault,
                    )
                )
                self._send_json(res)
                return

            if path == "/api/v1/corridor/prefetch":
                res = asyncio.run(
                    prefetch_corridor_offline(
                        str(body.get("origin") or ""),
                        str(body.get("destination") or ""),
                        corridor_radius_miles=float(body.get("corridor_radius_miles") or 35.0),
                        vehicle=str(body.get("vehicle") or "vw_id_buzz_2025"),
                        vault=vault,
                    )
                )
                self._send_json(res)
                return

            if path == "/api/v1/hosting":
                if not is_loopback_request(self.client_address[0], self.headers):
                    self._send_json({"error": "Hosting changes are host-only."}, status=403)
                    return
                act = str(body.get("action") or "status").lower()
                if act == "enable_intranet":
                    self._send_json(enable_intranet(state_dir))
                elif act == "disable_intranet":
                    self._send_json(disable_intranet(state_dir))
                elif act == "rotate_token":
                    self._send_json(rotate_token(state_dir))
                else:
                    self._send_json(get_hosting_status(state_dir))
                return

            if path == "/api/v1/app/install":
                self._send_json(mark_app_install_state(installed=True, state_dir=state_dir))
                return
            if path == "/api/v1/app/dismiss-install":
                self._send_json(mark_app_install_state(dismissed=True, state_dir=state_dir))
                return
            if path == "/api/v1/app/open":
                if not is_loopback_request(self.client_address[0], self.headers):
                    self._send_json({"error": "App open is host-only."}, status=403)
                    return
                self._send_json(open_dashboard_window())
                return

            self._send_json({"error": "Not found"}, status=404)

    def _get_share_state(_handler: Any) -> dict[str, Any]:
        cfg = load_hosting_config(state_dir)
        return {
            "intranet_enabled": cfg["mode"] == "intranet",
            "require_auth": bool(cfg.get("require_auth", True)),
            "bearer_token": str(cfg.get("bearer_token") or ""),
            "port": int(cfg.get("port") or DEFAULT_DASHBOARD_PORT),
        }

    return wrap_handler_with_lan_share(
        ChargingHandler,
        service_name=SERVICE_NAME,
        local_hostname=CANONICAL_HOSTNAME,
        get_state_fn=_get_share_state,
    )


def serve_dashboard(port: int = DEFAULT_DASHBOARD_PORT, *, vault: ChargingVault | None = None) -> None:
    v = vault or ChargingVault()
    state_dir = get_state_dir()
    cfg = load_hosting_config(state_dir, port=port)
    bind_host = cfg["bind_host"]
    handler_cls = make_handler(v)
    httpd, actual_port, fell_back = bind_http_server_with_fallback(ThreadingHTTPServer, bind_host, int(port), handler_cls)
    register_with_server_manager(port=actual_port, exposure_policy=cfg["mode"], auto_start=False)
    note = " (fallback open port)" if fell_back else ""
    print(f"[roshi-ev-charging-mcp] Studio listening on {bind_host}:{actual_port}{note} -> {CANONICAL_URL}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
