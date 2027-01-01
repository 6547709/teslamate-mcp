"""Tesla MCP Server -- TeslaMate vehicle analytics.

See README.md (中文) or README_en.md (English) for full documentation.

Single-file FastMCP server. Stdio transport. All data is read-only
from TeslaMate's PostgreSQL database -- no Owner API, no token decryption.

Read tools (TeslaMate):
  # Vehicle status
  tesla_cars              -- List all registered vehicles
  tesla_status            -- Current vehicle state (battery, range, location, climate)
  tesla_live              -- Latest polled vehicle state (from positions table)
  tesla_tpms_status        -- Current tyre pressures with anomaly warnings
  tesla_tpms_history       -- Recent TPMS history

  # Drives
  tesla_drives            -- Recent drives with distance, duration, efficiency
  tesla_driving_score    -- Driving behaviour score
  tesla_trips_by_category -- Trip classification (commute, long_trip, etc.)
  tesla_trip_categories   -- Count trips by category
  tesla_longest_trips     -- Top drives ranked by distance
  tesla_top_destinations  -- Most visited locations
  tesla_location_history  -- Where the car has been, time at each location

  # Battery & Charging
  tesla_charging_history  -- Charging sessions over N days
  tesla_charges           -- Detailed charging sessions with location and cost
  tesla_charging_by_location -- Charging patterns by location
  tesla_battery_health    -- Battery degradation trend
  tesla_vampire_drain     -- Battery loss while parked

  # Energy
  tesla_efficiency        -- Wh/mi consumption trends
  tesla_efficiency_by_temp -- Efficiency curve by temperature
  tesla_monthly_report    -- Single month summary with comparison
  tesla_monthly_summary   -- Monthly driving summary

  # Savings & Eco
  tesla_savings           -- Gas savings scorecard
  tesla_trip_cost         -- Estimate trip cost to a destination
  calculate_eco_savings_vs_icev -- ICEV vs EV cost/CO2 comparison

  # Achievements & Fun
  check_driving_achievements -- Driving achievements (eco, midnight, cold)
  generate_travel_narrative_context -- Travel timeline for LLM blogging
  generate_weekend_blindbox -- Rare one-time destinations as blindbox recommendation
  generate_monthly_driving_report -- Polished Markdown monthly report
  get_vehicle_persona_status -- Vehicle activity/fatigue/persona metrics
  get_charging_vintage_data -- Single charge detailed parameters
  get_driver_profile      -- Driver gamification profile (rank, milestones, Easter eggs)
  check_daily_quest       -- Today's random driving quest
  get_longest_trip_on_single_charge -- Longest distance on a single charge

  # System & History
  tesla_state_history     -- Vehicle state transitions (online/asleep/offline)
  tesla_software_updates  -- Firmware version history
  tesla_data_quality      -- Read-only data quality audit (unclosed records, gaps)

  # Trip decisions & fun (v1.5.1)
  tesla_trip_feasibility  -- Can I make it: arrival battery and departure charge
  tesla_energy_breakdown  -- Why a drive used more or less than usual
  tesla_charger_ranking   -- Fast-charger red/black list
  tesla_update_impact     -- Consumption before/after software updates
  generate_sale_report    -- Condition report for selling the car
  tesla_achievement_wall  -- 36 lifetime badges with progress
  generate_track_poster   -- PNG poster of a year's tracks
  get_car_diary_material  -- Material for a diary written by the car
  generate_car_trivia     -- Quiz from real driving data

Environment variables:
  # TeslaMate Postgres
  TESLAMATE_DB_HOST     -- Postgres host (e.g. localhost, 192.168.1.50)
  TESLAMATE_DB_PORT     -- Postgres port (default: 5432)
  TESLAMATE_DB_USER     -- Postgres user (default: teslamate)
  TESLAMATE_DB_PASS     -- Postgres password
  TESLAMATE_DB_NAME     -- Postgres database (default: teslamate)

  # Vehicle config (REQUIRED — no hardcoded defaults; missing = WARNING + zeros)
  TESLA_CAR_ID          -- TeslaMate car ID (defaults to 1 only for the id itself)
  TESLA_BATTERY_KWH     -- Usable battery capacity in kWh (REQUIRED if TESLA_CAR_PARAMS unset)
  TESLA_BATTERY_RANGE_KM -- EPA range at 100% in km (REQUIRED if TESLA_CAR_PARAMS unset)
  TESLA_CAR_PARAMS      -- JSON map of car_id -> {kwh, range_km}; preferred for multi-car

  # Cost defaults (overridable per-tool-call)
  TESLA_ELECTRICITY_RATE_USD -- USD/kWh (default: 0.12)
  TESLA_ELECTRICITY_RATE_RMB -- Electricity cost in RMB/kWh (default: 0.6)
  TESLA_GAS_PRICE        -- USD/gallon for comparison (default: 3.50)
  TESLA_GAS_MPG          -- Comparable gas vehicle MPG (default: 28)

  # Units (metric)
  USE_METRIC_UNITS       -- Set "true" for km, degC, kWh/100km, RMB (default: false/imperial)

  # Geocoding (optional, v1.2.0)
  AMAP_API_KEY           -- 高德地图 Web服务 Key. When set, trip_cost geocoding
                            prefers AMAP (high accuracy for Chinese addresses,
                            GCJ-02→WGS-84 converted) before Nominatim fallback.
                            Unset = behave exactly as before (Nominatim only).
  TESLA_AMAP_TIMEOUT     -- AMAP request timeout seconds (default: 8)

  # Weather — Open-Meteo (free, no key) by default; optional QWeather 和风天气
  WEATHER_PROVIDER       -- auto (default: QWeather if configured, else
                            Open-Meteo), open-meteo, qweather, or off.
  TESLA_OPEN_METEO_TIMEOUT -- Open-Meteo request timeout seconds (default: 8)
  QWEATHER_API_KEY       -- QWeather API KEY (classic auth). Optional; when set
                            together with QWEATHER_API_HOST, auto mode uses
                            QWeather instead of Open-Meteo.
  QWEATHER_API_HOST      -- Your dedicated API host, e.g. xxxx.re.qweatherapi.com
  TESLA_QWEATHER_TIMEOUT -- QWeather request timeout seconds (default: 8)
  TESLA_WEATHER_SAMPLE_MAX -- Max drives sampled by efficiency_by_weather (default: 60)
"""

from __future__ import annotations

import json
import hashlib
import logging
import math
import os
import random
import struct
import sys
import zlib
from array import array
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import time
import asyncio
import threading
import unicodedata
import atexit

# -- HTTP client (OPT-13: shared httpx client to amortize TLS handshake) ------
# A single module-level client reuses TCP connections across QWeather/AMAP/Nominatim
# calls. Created lazily on first use, closed at process exit.
_http_client: "httpx.AsyncClient | None" = None
_http_client_lock = threading.Lock()


def _get_http_client(timeout: float = 10.0) -> httpx.AsyncClient:
    """Return a module-level httpx.AsyncClient, creating it on first use.

    OPT-13: amortizes TCP/TLS handshake across all QWeather/AMAP/Nominatim calls.
    Each call site that previously did `async with httpx.AsyncClient(...)` saves
    ~50-200ms on subsequent invocations.
    """
    global _http_client
    with _http_client_lock:
        if _http_client is None:
            _http_client = httpx.AsyncClient(timeout=timeout)
            atexit.register(lambda: _http_client.aclose() if _http_client else None)
        return _http_client


# -- Version ------------------------------------------------------------------
# Source of truth for this release. Bump this constant when tagging a new
# release. Overridable at runtime via env (Docker build-arg) or git describe
# for development checkouts.
__version__ = "1.5.1"


def _detect_version() -> str:
    """Multi-level version resolution:

    1. VERSION env var (Docker build-arg injection) — authoritative when set
       to anything other than "dev" (Dockerfile default).
    2. __version__ constant above — always available, the normal case for
       installed packages.
    3. git describe — only reached if someone zapped __version__ and the
       env var, useful for working-tree development snapshots.
    """
    env_v = os.environ.get("VERSION")
    if env_v and env_v != "dev":
        return env_v
    if __version__ and __version__ != "dev":
        return __version__
    try:
        import subprocess
        out = subprocess.run(
            ["git", "describe", "--tags", "--always", "--dirty"],
            capture_output=True, text=True, timeout=1,
            cwd=os.path.dirname(os.path.abspath(__file__)),
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        # git not installed, not in PATH, or subprocess errored (timeout, etc.)
        # Fall through to "dev" — git metadata is best-effort, never required.
        pass
    return "dev"


VERSION = _detect_version()

# -- Debug mode: set MCP_DEBUG=true to enable verbose logging -----------------
MCP_DEBUG = os.environ.get("MCP_DEBUG", "false").lower() in ("true", "1", "yes")

# -- Logging setup with timestamps --------------------------------------------
logging.basicConfig(
    level=logging.DEBUG if MCP_DEBUG else logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S%z",
    # stdout carries the MCP protocol in stdio mode, so logs must go to stderr.
    stream=sys.stderr,
)
_log = logging.getLogger("teslamate-mcp")

# Silence noisy libraries
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

import psycopg2
import psycopg2.extras
import psycopg2.extensions
import psycopg2.pool
import httpx
from fastmcp import FastMCP
from fastmcp.apps import UI_MIME_TYPE, AppConfig
from fastmcp.tools.base import ToolResult
from fastmcp.utilities.types import Image
from mcp.types import TextContent

# -- Register Decimal→float adapter globally so psycopg2 returns float directly --
_DEC2FLOAT = psycopg2.extensions.new_type(
    psycopg2.extensions.DECIMAL.values,
    'DEC2FLOAT',
    lambda value, curs: float(value) if value is not None else None,
)
psycopg2.extensions.register_type(_DEC2FLOAT)

# -- Configuration ------------------------------------------------------------

# TeslaMate Postgres (read-only telemetry)
DB_HOST = os.environ.get("TESLAMATE_DB_HOST", "")
DB_PORT = int(os.environ.get("TESLAMATE_DB_PORT", "5432"))
DB_USER = os.environ.get("TESLAMATE_DB_USER", "teslamate")
DB_PASS = os.environ.get("TESLAMATE_DB_PASS", "")
DB_NAME = os.environ.get("TESLAMATE_DB_NAME", "teslamate")

# User timezone (for display/output -- DB stores UTC)
TIMEZONE = os.environ.get("TIMEZONE", "Asia/Shanghai")
USER_TZ = ZoneInfo(TIMEZONE)

# Owner API is no longer used -- all data comes from TeslaMate PostgreSQL

# -- Vehicle configuration (REQUIRED from env, no hardcoded constants) -------
#
# Car info MUST come from the environment. There are NO hardcoded numeric
# defaults for battery capacity, range, or car_id beyond what's documented
# below. Silently using fake values like "75 kWh" when the operator's actual
# car is 78.4 kWh (Model 3P) or 82 kWh (Model YL) would produce silently
# wrong energy estimates — so we warn loudly when config is missing and use
# safe placeholder values (kwh=0, range_km=1) to avoid division-by-zero.
#
# Two configuration modes (in priority order):
#   1. TESLA_CAR_PARAMS (JSON map of car_id -> {kwh, range_km})
#        — preferred for multi-car deployments.
#        Example: TESLA_CAR_PARAMS='{"1":{"kwh":78.4,"range_km":675},
#                                     "2":{"kwh":82,"range_km":751}}'
#   2. TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM
#        — for single-car deployments.
#        TESLA_CAR_ID selects which car_id this single-car config applies to.
#
# If NEITHER mode provides the requested car_id, a WARNING is logged at
# startup and placeholder values are used so the server still boots; energy
# and range estimates will be 0/incorrect until you fix the config.

# Default car_id: defaults to 1 if unset (TeslaMate single-car convention).
# This is the only car-related default; battery/range still must be configured.
CAR_ID = int(os.environ.get("TESLA_CAR_ID", "1"))

# Read raw env strings — empty string when unset, NOT a hardcoded fallback.
_RAW_CAR_PARAMS = os.environ.get("TESLA_CAR_PARAMS", "").strip()
_RAW_BATTERY_KWH = os.environ.get("TESLA_BATTERY_KWH", "").strip()
_RAW_BATTERY_RANGE_KM = os.environ.get("TESLA_BATTERY_RANGE_KM", "").strip()

# Parse TESLA_CAR_PARAMS (preferred mode).
_CAR_PARAMS: dict[int, dict] = {}
if _RAW_CAR_PARAMS:
    try:
        _raw_params = json.loads(_RAW_CAR_PARAMS)
    except json.JSONDecodeError as e:
        _log.warning(
            f"Failed to parse TESLA_CAR_PARAMS as JSON: {e}. "
            f"Falling back to single-car mode (TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM)."
        )
        _raw_params = {}
    for k, v in _raw_params.items():
        try:
            _cid = int(k)
            _kwh = float(v["kwh"])
            _range = float(v["range_km"])
            if _range <= 0:
                raise ValueError(f"range_km must be positive, got {_range}")
            _CAR_PARAMS[_cid] = {
                "kwh": _kwh,
                "range_km": _range,
                "kwh_per_km": _kwh / _range,
            }
        except KeyError as e:
            _log.warning(
                f"TESLA_CAR_PARAMS car_id={k!r}: missing required field {e}. "
                f"Expected 'kwh' and 'range_km'. Skipped."
            )
        except (TypeError, ValueError) as e:
            _log.warning(
                f"TESLA_CAR_PARAMS car_id={k!r}: invalid value ({e}). Skipped."
            )

# Register the default car from single-car env vars if TESLA_CAR_PARAMS
# didn't already define CAR_ID. NO hardcoded fallback to fake values.
if CAR_ID not in _CAR_PARAMS:
    if _RAW_BATTERY_KWH and _RAW_BATTERY_RANGE_KM:
        try:
            _kwh = float(_RAW_BATTERY_KWH)
            _range = float(_RAW_BATTERY_RANGE_KM)
            if _range <= 0:
                raise ValueError(f"range_km must be positive, got {_range}")
            _CAR_PARAMS[CAR_ID] = {
                "kwh": _kwh,
                "range_km": _range,
                "kwh_per_km": _kwh / _range,
            }
        except (TypeError, ValueError) as e:
            _log.error(
                f"Invalid TESLA_BATTERY_KWH/TESLA_BATTERY_RANGE_KM values: {e}. "
                f"Falling back to placeholders — energy estimates will be inaccurate."
            )
            _CAR_PARAMS[CAR_ID] = {"kwh": 0.0, "range_km": 1.0, "kwh_per_km": 0.0}
    else:
        # Loud warning so operators notice the missing config.
        _log.warning(
            f"No car configuration in environment for car_id={CAR_ID}. "
            f"Set TESLA_CAR_PARAMS (preferred) or TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM. "
            f"Energy, range, and efficiency estimates will be inaccurate until configured."
        )
        # Placeholder values to avoid division-by-zero; kwh=0 makes all
        # kWh-derived estimates come out to 0, which is at least obviously wrong.
        _CAR_PARAMS[CAR_ID] = {"kwh": 0.0, "range_km": 1.0, "kwh_per_km": 0.0}

def _get_car_config(car_id: int | None = None) -> dict:
    """Get car-specific config (kwh, range_km, kwh_per_km) for a given car_id.
    Returns default car config if car_id is None or not found in TESLA_CAR_PARAMS.
    """
    cid = car_id if car_id is not None else CAR_ID
    if cid in _CAR_PARAMS:
        return _CAR_PARAMS[cid]
    # Fallback to default
    return _CAR_PARAMS[CAR_ID]

def _effective_car_id(car_id: int | None = None) -> int:
    """Return effective car_id, falling back to global CAR_ID."""
    return car_id if car_id is not None else CAR_ID

# Cost defaults
ELECTRICITY_RATE_RMB = float(os.environ.get("TESLA_ELECTRICITY_RATE_RMB", "0.6"))  # RMB/kWh
ELECTRICITY_RATE = float(os.environ.get("TESLA_ELECTRICITY_RATE_USD", "0.12"))    # USD/kWh (fallback)
GAS_PRICE = float(os.environ.get("TESLA_GAS_PRICE", "3.50"))
GAS_MPG = int(os.environ.get("TESLA_GAS_MPG", "28"))

# Units: true = metric (km, degC, kWh/100km), false = imperial (mi, degF, Wh/mi)
USE_METRIC_UNITS = os.environ.get("USE_METRIC_UNITS", "false").lower() in ("true", "1", "yes")

# TPMS thresholds (bar)
TPMS_MIN = float(os.environ.get("TESLA_TPMS_MIN_THRESHOLD", "2.5"))
TPMS_MAX = float(os.environ.get("TESLA_TPMS_MAX_THRESHOLD", "3.5"))
TPMS_WARN_DELTA = 0.2  # bar -- warn if any tire differs from average by this much

# -- Vampire drain thresholds (shared by tesla_vampire_drain & monthly report) --
# BUG-4 fix: previously the standalone tool used 8h while the monthly report
# used 3h, producing contradictory results. Unify here so both agree.
VAMPIRE_MIN_HOURS = float(os.environ.get("TESLA_VAMPIRE_MIN_HOURS", "8"))   # parked >= this many hours
VAMPIRE_MAX_HOURS = float(os.environ.get("TESLA_VAMPIRE_MAX_HOURS", "168"))  # cap at 7 days
# v1.2.3: how many top drain events get parking-location weather (display-only).
# Bounded so a long list doesn't fan out into many QWeather calls; grid-dedup
# means repeated spots cost nothing extra.
VAMPIRE_WEATHER_MAX = int(os.environ.get("TESLA_VAMPIRE_WEATHER_MAX", "5"))
# v1.2.3: "camping mode" flag. A parked period is tagged camping when:
#   1) hours_parked > VAMPIRE_MIN_HOURS (= 8, enforced by SQL)
#   2) AVERAGE kWh consumed per hour over the parked period >= threshold
#
# The kWh conversion uses a FIXED 75 kWh reference battery so the threshold
# is independent of the actual car's battery size (75 kWh vs 82 kWh vs 100 kWh
# all use the same reference for comparison). The actual battery capacity
# (TESLA_BATTERY_KWH / _CAR_PARAMS) is NOT consulted here — we judge the
# drain RATE on a reference scale, not the absolute energy lost. Sentry and
# third-party-app activity are intentionally NOT distinguished from camping
# use: any aggregate drain rate above the threshold is flagged.
#
# Default 0.8 kWh/h on the 75 kWh reference = 1.067%/h battery drop rate.
# Configurable; 0/negative disables.
CAMPING_REFERENCE_BATTERY_KWH = 75.0  # fixed; does NOT read from env or car cfg
CAMPING_KWH_PER_HOUR = float(os.environ.get("TESLA_CAMPING_KWH_PER_HOUR", "0.8"))

# R-M2 fix: shared SQL fragments for the vampire-drain event model. Centralizing
# the events UNION, ordered LEAD(), and kind filter string means changes to the
# event model (e.g., adding a new event source) only need to be made in one place
# instead of 5. Each fragment uses %s placeholders for parameter binding; never
# interpolate VAMPIRE_MIN_HOURS / VAMPIRE_MAX_HOURS via f-string (env-controlled).
#
# Bind order for _VAMPIRE_EVENTS_CTE: (car_id, car_id, car_id)
_VAMPIRE_EVENTS_CTE = """
SELECT d.end_date AS ts, p.battery_level, 'drive_end' AS kind
FROM drives d
JOIN positions p ON p.id = d.end_position_id
WHERE d.car_id = %s AND d.end_date IS NOT NULL AND p.battery_level IS NOT NULL
UNION ALL
SELECT d.start_date AS ts, p.battery_level, 'drive_start' AS kind
FROM drives d
JOIN positions p ON p.id = d.start_position_id
WHERE d.car_id = %s AND p.battery_level IS NOT NULL
UNION ALL
SELECT start_date AS ts, start_battery_level AS battery_level, 'charge_start' AS kind
FROM charging_processes
WHERE car_id = %s AND start_battery_level IS NOT NULL
"""

# Variant: same UNION but also returns park_lat/park_lon for QWeather lookups.
# Used by tesla_vampire_drain. Bind order: same as above (car_id × 3).
_VAMPIRE_EVENTS_CTE_WITH_COORDS = """
SELECT d.end_date AS ts, p.battery_level,
       p.latitude AS lat, p.longitude AS lon, 'drive_end' AS kind
FROM drives d
JOIN positions p ON p.id = d.end_position_id
WHERE d.car_id = %s AND d.end_date IS NOT NULL AND p.battery_level IS NOT NULL
UNION ALL
SELECT d.start_date AS ts, p.battery_level,
       p.latitude AS lat, p.longitude AS lon, 'drive_start' AS kind
FROM drives d
JOIN positions p ON p.id = d.start_position_id
WHERE d.car_id = %s AND p.battery_level IS NOT NULL
UNION ALL
SELECT start_date AS ts, start_battery_level AS battery_level,
       NULL::double precision AS lat, NULL::double precision AS lon, 'charge_start' AS kind
FROM charging_processes
WHERE car_id = %s AND start_battery_level IS NOT NULL
"""

# Ordered CTE: lead window over a preceding `events` CTE. No params.
# Use: `, ordered AS (_VAMPIRE_ORDERED_CTE)`.
_VAMPIRE_ORDERED_CTE = """
SELECT ts, battery_level, kind,
       LEAD(ts) OVER (ORDER BY ts) AS next_ts,
       LEAD(battery_level) OVER (ORDER BY ts) AS next_battery_level,
       LEAD(kind) OVER (ORDER BY ts) AS next_kind
FROM events
"""

# Standard match filter: kind='drive_end' + next_kind IN (...) + thresholds as %s.
# Bind order: (VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS).
# Append to ordered CTE; filter for parked drain only.
_VAMPIRE_MATCH_FILTER = """
WHERE kind = 'drive_end'
  AND next_kind IN ('drive_start', 'charge_start')
  AND next_ts IS NOT NULL
  AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 >= %s
  AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 <= %s
  AND (battery_level - next_battery_level) > 0
"""

# -- Trip classification thresholds & geocode tuning --------------------------
# ISSUE-3: queries shorter than this are too ambiguous for fuzzy address match.
TRIP_COST_MIN_QUERY_LEN = 2
# ISSUE-4: cap the persistent geocode cache so the on-disk JSON cannot grow
# without bound (each miss rewrites the whole file).
GEOCODE_CACHE_MAX_ENTRIES = int(os.environ.get("TESLA_GEOCODE_CACHE_MAX", "1000"))

# -- AMAP (高德地图) geocoding (v1.2.0) ---------------------------------------
# Optional higher-accuracy geocoding source for Chinese addresses, tried BEFORE
# the international Nominatim fallback. When AMAP_API_KEY is unset the whole
# AMAP path is skipped, so existing deployments behave exactly as before.
#
# IMPORTANT — coordinate systems:
#   * TeslaMate stores raw GPS coordinates in WGS-84.
#   * AMAP returns GCJ-02 ("Mars") coordinates, offset ~50-500m from WGS-84.
# We therefore convert every AMAP result back to WGS-84 (gcj02_to_wgs84) before
# caching / distance math, otherwise the Haversine distance would be wrong.
AMAP_API_KEY = os.environ.get("AMAP_API_KEY", "").strip()
AMAP_GEOCODE_ENABLED = bool(AMAP_API_KEY)
AMAP_GEOCODE_URL = "https://restapi.amap.com/v3/geocode/geo"
AMAP_DRIVING_URL = "https://restapi.amap.com/v3/direction/driving"
AMAP_TIMEOUT = float(os.environ.get("TESLA_AMAP_TIMEOUT", "8"))

# -- QWeather (和风天气) integration (v1.2.1) ---------------------------------
# Optional weather enrichment. TeslaMate only records `outside_temp` (a single
# sensor value, captured only while the car is awake). QWeather adds humidity,
# wind, precipitation, conditions and — crucially — HISTORICAL weather, which
# lets us back-fill the weather of past drives for efficiency analysis.
#
# Auth: classic API KEY + the account's dedicated API Host (since 2024 QWeather
# moved every account to a private host like `xxxx.re.qweatherapi.com`; the old
# public devapi/api.qweather.com are rejected with 403 "Invalid Host").
# When key OR host is unset the whole weather path is skipped → existing
# deployments behave exactly as before. NEVER stored in source; env only.
#
# IMPORTANT — coordinates & location IDs:
#   * Real-time weather (/v7/weather/now) accepts raw WGS-84 "lon,lat" directly.
#   * Historical weather (/v7/historical/weather) needs a QWeather LocationID,
#     so we resolve coords → nearest LocationID via GeoAPI first (cached).
QWEATHER_API_KEY = os.environ.get("QWEATHER_API_KEY", "").strip()
# Accept host with or without scheme/trailing slash; normalise to bare host.
_qw_host_raw = os.environ.get("QWEATHER_API_HOST", "").strip()
_qw_host_raw = _qw_host_raw.replace("https://", "").replace("http://", "").rstrip("/")
QWEATHER_API_HOST = _qw_host_raw
QWEATHER_ENABLED = bool(QWEATHER_API_KEY and QWEATHER_API_HOST)
QWEATHER_TIMEOUT = float(os.environ.get("TESLA_QWEATHER_TIMEOUT", "8"))

# -- Open-Meteo (free, no API key) --------------------------------------------
# Default weather source when QWeather is not configured. Free for
# non-commercial use, ~10k calls/day, CC BY 4.0 attribution required.
# Current weather + ERA5 historical archive (1940-present) both need no key.
OPEN_METEO_API_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"
OPEN_METEO_TIMEOUT = float(os.environ.get("TESLA_OPEN_METEO_TIMEOUT", "8"))
OPEN_METEO_WIND_KMH = 39.0  # Beaufort force 6; classify clear/cloudy as wind above this
WEATHER_PROVIDER = os.environ.get("WEATHER_PROVIDER", "auto").strip().lower()


def _weather_provider() -> str | None:
    """Resolve active weather provider: 'qweather', 'open-meteo', or None (off)."""
    mode = str(WEATHER_PROVIDER or "auto").strip().lower()
    if mode in ("off", "none", "disabled", "false", "0"):
        return None
    if mode in ("qweather", "qw"):
        return "qweather" if QWEATHER_ENABLED else None
    if mode in ("open-meteo", "openmeteo", "open_meteo"):
        return "open-meteo"
    return "qweather" if QWEATHER_ENABLED else "open-meteo"

# Map QWeather condition text (Chinese, returned in `text`) to a coarse bucket
# used by efficiency analysis & trip-cost correction. QWeather also returns a
# numeric `icon` code; we classify on the human text because it is stable and
# self-documenting. Buckets: clear / cloudy / rain / snow / fog / wind / other.
def _classify_weather(text: str | None) -> str:
    """Bucket a QWeather condition string into clear/cloudy/rain/snow/fog/wind/other."""
    if not text:
        return "other"
    t = str(text).lower()  # case-insensitive for English; Chinese unaffected
    # Order matters: snow before rain (雨夹雪 → snow), specific before generic.
    if any(k in t for k in ("雪", "霰", "snow", "sleet")):
        return "snow"
    if any(k in t for k in ("雨", "rain", "drizzle", "shower", "thunder", "雷")):
        return "rain"
    if any(k in t for k in ("雾", "霾", "fog", "haze", "mist", "沙", "尘", "dust", "sand")):
        return "fog"
    if any(k in t for k in ("风", "wind", "飑", "gale", "台风", "龙卷")):
        return "wind"
    if any(k in t for k in ("晴", "clear", "sunny")):
        return "clear"
    if any(k in t for k in ("云", "阴", "cloud", "overcast")):
        return "cloudy"
    return "other"


# WMO weather interpretation codes used by Open-Meteo.
_WMO_WEATHER: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "clear"),
    1: ("Mainly clear", "clear"),
    2: ("Partly cloudy", "cloudy"),
    3: ("Overcast", "cloudy"),
    45: ("Fog", "fog"),
    48: ("Depositing rime fog", "fog"),
    51: ("Light drizzle", "rain"),
    53: ("Moderate drizzle", "rain"),
    55: ("Dense drizzle", "rain"),
    56: ("Light freezing drizzle", "rain"),
    57: ("Dense freezing drizzle", "rain"),
    61: ("Slight rain", "rain"),
    63: ("Moderate rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Light freezing rain", "rain"),
    67: ("Heavy freezing rain", "rain"),
    71: ("Slight snow", "snow"),
    73: ("Moderate snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Slight rain showers", "rain"),
    81: ("Moderate rain showers", "rain"),
    82: ("Violent rain showers", "rain"),
    85: ("Slight snow showers", "snow"),
    86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "rain"),
    96: ("Thunderstorm with hail", "rain"),
    99: ("Thunderstorm with heavy hail", "rain"),
}


def _wmo_weather_info(code) -> tuple[str, str]:
    """Map an Open-Meteo WMO weather code to (description, bucket)."""
    try:
        return _WMO_WEATHER.get(int(code), ("Unknown", "other"))
    except (TypeError, ValueError):
        return ("Unknown", "other")


_COMPASS_DIRS = (
    "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
    "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
)


def _compass_dir(degrees) -> str | None:
    """Convert wind direction in degrees to a 16-point compass label."""
    try:
        deg = float(degrees) % 360.0
    except (TypeError, ValueError):
        return None
    return _COMPASS_DIRS[int((deg + 11.25) // 22.5) % 16]


def _beaufort_scale(speed_kmh) -> int | None:
    """Convert wind speed in km/h to Beaufort force 0-12."""
    try:
        v = max(0.0, float(speed_kmh))
    except (TypeError, ValueError):
        return None
    thresholds = (1, 6, 12, 20, 29, 39, 50, 62, 75, 89, 103, 118)
    for i, limit in enumerate(thresholds):
        if v < limit:
            return i
    return 12


# NOTE (v1.2.3): weather no longer corrects the energy/cost estimate. It used to
# apply per-bucket multipliers to the baseline Wh/km in trip_cost, but that was
# removed by design — weather is now shown for reference only (origin +
# destination current conditions). The energy estimate is based solely on the
# 30-day average efficiency.


def _format_current_weather(w: dict) -> str:
    """Render a QWeather 'now' dict as a compact one-line summary for display.

    Purely informational — used by trip_cost (origin/destination) and any other
    place that wants a human-readable current-weather string. Missing fields are
    skipped gracefully.
    """
    text = w.get("text") or (w.get("bucket") or "unknown").capitalize()
    parts = [str(text)]
    temp = w.get("temp")
    if temp is not None and str(temp) != "":
        feels = w.get("feelsLike")
        if feels is not None and str(feels) != "" and str(feels) != str(temp):
            parts.append(f"{temp}°C (feels {feels}°C)")
        else:
            parts.append(f"{temp}°C")
    wind_dir = w.get("windDir")
    wind_scale = w.get("windScale")
    if wind_dir and wind_scale is not None and str(wind_scale) != "":
        parts.append(f"{wind_dir} force {wind_scale}")
    humidity = w.get("humidity")
    if humidity is not None and str(humidity) != "":
        parts.append(f"humidity {humidity}%")
    precip = w.get("precip")
    try:
        if precip is not None and float(precip) > 0:
            parts.append(f"precip {precip}mm")
    except (TypeError, ValueError):
        pass
    return ", ".join(parts)
# Generic in-memory cache entry cap (PERF-2) before pruning expired/oldest.
CACHE_MAX_ENTRIES = int(os.environ.get("TESLA_CACHE_MAX_ENTRIES", "500"))
# Max look-back days accepted by date-range tools (ISSUE-1).
MAX_LOOKBACK_DAYS = int(os.environ.get("TESLA_MAX_LOOKBACK_DAYS", "3650"))  # 10 years

# Backend availability
HAS_TESLAMATE = bool(DB_HOST and DB_PASS)

# HTTP server mode (for containerized deployment)
HTTP_HOST = os.environ.get("HTTP_HOST", "0.0.0.0")
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8080"))
MCP_TRANSPORT = os.environ.get("MCP_TRANSPORT", "stdio")  # "stdio" or "streamable-http"

# -- Query limits (set to -1 for no limit) ------------------------------------
def _limit_sql(raw_limit: int | None) -> str:
    """Return SQL LIMIT clause; -1 means no limit."""
    if raw_limit is None or raw_limit < 0:
        return ""
    return f"LIMIT {int(raw_limit)}"

LIMIT_DRIVES             = int(os.environ.get("TESLA_LIMIT_DRIVES", "1000"))
LIMIT_CHARGING           = int(os.environ.get("TESLA_LIMIT_CHARGING", "500"))
LIMIT_TRIP_CATEGORIES    = int(os.environ.get("TESLA_LIMIT_TRIP_CATEGORIES", "1000"))
LIMIT_BATTERY_HEALTH     = int(os.environ.get("TESLA_LIMIT_BATTERY_HEALTH", "60"))
LIMIT_BATTERY_SAMPLES    = int(os.environ.get("TESLA_LIMIT_BATTERY_SAMPLES", "30"))
LIMIT_LOCATION_HISTORY   = int(os.environ.get("TESLA_LIMIT_LOCATION_HISTORY", "50"))
LIMIT_STATE_HISTORY      = int(os.environ.get("TESLA_LIMIT_STATE_HISTORY", "500"))
LIMIT_SOFTWARE_UPDATES   = int(os.environ.get("TESLA_LIMIT_SOFTWARE_UPDATES", "30"))
LIMIT_CHARGING_BY_LOC    = int(os.environ.get("TESLA_LIMIT_CHARGING_BY_LOCATION", "50"))
LIMIT_TPMS_HISTORY       = int(os.environ.get("TESLA_LIMIT_TPMS_HISTORY", "180"))
LIMIT_VAMPIRE_DRAIN      = int(os.environ.get("TESLA_LIMIT_VAMPIRE_DRAIN", "50"))
# REGRESSION-v1.2.4 (B11): hard cap on the narrative tool. Without it, a
# caller asking for a multi-year window pulls every drive in the DB and
# blows up the MCP payload / response time.
LIMIT_NARRATIVE          = int(os.environ.get("TESLA_LIMIT_NARRATIVE", "500"))
LIMIT_DRIVE_DETAIL_POINTS = int(os.environ.get("TESLA_LIMIT_DRIVE_DETAIL_POINTS", "200"))
LIMIT_CURVE_ROWS         = int(os.environ.get("TESLA_LIMIT_CURVE_ROWS", "2000"))
LIMIT_SLEEP_STATES       = int(os.environ.get("TESLA_LIMIT_SLEEP_STATES", "2000"))
LIMIT_CHARGING_STABILITY_ROWS = int(os.environ.get("TESLA_LIMIT_CHARGING_STABILITY_ROWS", "30000"))
LIMIT_ROUTE_DRIVES       = int(os.environ.get("TESLA_LIMIT_ROUTE_DRIVES", "1000"))
LIMIT_TRIP_STITCH        = int(os.environ.get("TESLA_LIMIT_TRIP_STITCH", "1000"))
LIMIT_LIFE_DRIVES        = int(os.environ.get("TESLA_LIMIT_LIFE_DRIVES", "50000"))
LIMIT_ENERGY_SAMPLES     = int(os.environ.get("TESLA_LIMIT_ENERGY_SAMPLES", "10000"))
LIMIT_POSTER_POINTS      = int(os.environ.get("TESLA_LIMIT_POSTER_POINTS", "200000"))
ALERT_LOW_BATTERY_PCT    = int(os.environ.get("TESLA_ALERT_LOW_BATTERY_PCT", "15"))
ALERT_VAMPIRE_PCT        = float(os.environ.get("TESLA_ALERT_VAMPIRE_PCT", "5"))
ALERT_CHARGE_STUCK_HOURS = float(os.environ.get("TESLA_ALERT_CHARGE_STUCK_HOURS", "24"))
ALERT_PARKED_DAYS        = float(os.environ.get("TESLA_ALERT_PARKED_DAYS", "7"))
SLEEP_GOOD_RATIO         = float(os.environ.get("TESLA_SLEEP_GOOD_RATIO", "70"))

mcp = FastMCP(
    name="teslamate-mcp",
    version=VERSION,
    instructions=(
        "TeslaMate MCP server providing 67 read-only analytics tools over "
        "your TeslaMate PostgreSQL data. Call tesla_version() for build info."
    ),
    website_url="https://github.com/6547709/teslamate-mcp",
)

# -- v1.5.1 In-chat charts (MCP Apps) ---------------------------------------------
# One self-contained page renders every tool that declares `app=_VIEWER_APP`.
# It speaks the MCP Apps postMessage protocol directly (spec 2026-01-26), loads
# nothing from the network, and reads the same JSON text the model receives, so
# clients without MCP Apps support see exactly the old output.
_VIEWER_URI = "ui://teslamate/viewer.html"
_VIEWER_APP = AppConfig(resource_uri=_VIEWER_URI)
_VIEWER_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>TeslaMate</title>
<style>
:root{color-scheme:light;--bg:#fff;--ink:#191919;--ink2:#666;--line:#e4e4e4;--empty:#efefef;--s1:#257de0;
--l1:#b6d5f8;--l2:#6aabf1;--l3:#2370cd;--l4:#0e3d7e;--good:#0aac23;--bad:#dc3c3d}
:root[data-theme=dark]{color-scheme:dark;--bg:#191919;--ink:#efefef;--ink2:#9c9c9c;--line:#383838;--empty:#2b2b2b;--s1:#338ced;
--l1:#0e3d7e;--l2:#1b64be;--l3:#519ced;--l4:#b6d5f8}
*{box-sizing:border-box}body{margin:0;padding:16px;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif}
h1{font-size:16px;margin:0 0 4px}p{margin:0 0 12px;color:var(--ink2)}svg{display:block;width:100%;height:auto}
svg text{fill:var(--ink2);font-size:11px}.scroll{overflow-x:auto}.scroll svg{min-width:640px}
#tip{position:fixed;pointer-events:none;display:none;background:var(--ink);color:var(--bg);padding:4px 8px;border-radius:4px;font-size:12px;white-space:pre}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}.chips button{font:inherit;font-size:12px;padding:3px 10px;border:1px solid var(--line);
border-radius:99px;background:none;color:var(--ink);cursor:pointer}.chips button[aria-pressed=true]{background:var(--ink);color:var(--bg)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:8px}.card{border:1px solid var(--line);border-radius:8px;padding:10px}
.card b{display:block}.card small{color:var(--ink2);display:block}.card.locked b{color:var(--ink2)}
.bar{height:4px;border-radius:2px;background:var(--empty);margin-top:8px}.bar i{display:block;height:100%;border-radius:2px;background:var(--s1)}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:right;padding:6px 8px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--ink2);font-weight:500}th:first-child,td:first-child{text-align:left;white-space:normal}details{margin-top:12px;color:var(--ink2)}
</style></head><body><main id="root"><p>正在加载…</p></main><div id="tip"></div>
<script>
(function(){
"use strict";
var root=document.getElementById("root"),tip=document.getElementById("tip"),NS="http://www.w3.org/2000/svg";
function el(t,a,kids){var s=/^(svg|rect|path|line|circle|text|g)$/.test(t),e=s?document.createElementNS(NS,t):document.createElement(t);
 for(var k in a||{}){if(k==="text")e.textContent=a[k];else e.setAttribute(k,a[k]);}
 (kids||[]).forEach(function(c){e.appendChild(c)});return e}
function hover(e,text){e.addEventListener("pointermove",function(v){tip.textContent=text;tip.style.display="block";
  tip.style.left=Math.max(4,Math.min(v.clientX+12,innerWidth-tip.offsetWidth-4))+"px";tip.style.top=Math.max(4,v.clientY-tip.offsetHeight-8)+"px"});
 e.addEventListener("pointerleave",function(){tip.style.display="none"})}
function head(t,s){root.replaceChildren(el("h1",{text:t}),el("p",{text:s||""}))}
function table(cols,rows){return el("div",{"class":"scroll"},[el("table",{},[el("thead",{},[el("tr",{},cols.map(function(c){return el("th",{text:c})}))]),
 el("tbody",{},rows.map(function(r){return el("tr",{},r.map(function(v){return el("td",{text:v==null?"–":String(v)})}))}))])])}
function more(label,node){root.appendChild(el("details",{},[el("summary",{text:label}),node]))}

function heatmap(d){
 var names={distance:"里程",trips:"次数",energy:"用电",duration:"时长"},glyphs="·▁▃▅▇",fills=["--empty","--l1","--l2","--l3","--l4"];
 head(d.year+" 年出行热力图（"+names[d.metric]+"）","出行 "+d.active_days+" 天，合计 "+d.total_value+" "+d.unit+"，最长连续 "+d.longest_streak.days+" 天");
 var svg=el("svg",{viewBox:"0 0 "+(d.grid_lines.length*14+34)+" 122",role:"img","aria-label":"每日出行热力图"});
 var first=new Date(Date.UTC(d.year,0,1)),cur=new Date(first);cur.setUTCDate(1-(first.getUTCDay()+6)%7);var month=-1;
 ["一","三","五","日"].forEach(function(n,i){svg.appendChild(el("text",{x:4,y:28+i*28,text:n}))});
 d.grid_lines.forEach(function(w,x){for(var y=0;y<7;y++){var lv=glyphs.indexOf(w[y]);
  if(lv>=0){var day=cur.toISOString().slice(0,10),c=el("rect",{x:28+x*14,y:18+y*14,width:12,height:12,rx:2,style:"fill:var("+fills[lv]+")"});
   hover(c,day+(lv?"  强度 "+lv+"/4":"  没有出行")+(day===d.best_day.date?"\n全年最高 "+d.best_day.value+" "+d.unit:""));svg.appendChild(c);
   if(cur.getUTCMonth()!==month&&cur.getUTCDate()<=7){month=cur.getUTCMonth();svg.appendChild(el("text",{x:28+x*14,y:11,text:(month+1)+"月"}))}}
  cur.setUTCDate(cur.getUTCDate()+1)}});
 root.appendChild(el("div",{"class":"scroll"},[svg]));
 more("按月查看",table(["月份",d.unit],d.monthly.map(function(m){return[m.month+" 月",m.value]})))}

function curve(d){
 var pts=(d.curve||[]).filter(function(p){return p.power_kw!=null}),c=d.charge||{};
 head("充电曲线"+(c.location?"："+c.location:""),"峰值 "+(d.peak_power_kw==null?"–":d.peak_power_kw)+" kW，平均 "+(d.avg_power_kw==null?"–":d.avg_power_kw)+" kW");
 if(pts.length<2){root.appendChild(el("p",{text:d.note||"采样点太少，无法画出曲线。"}));return}
 var W=640,H=260,L=40,R=20,T=12,B=32,max=Math.max.apply(null,pts.map(function(p){return p.power_kw})),mag=Math.pow(10,Math.floor(Math.log10(max||1))),
  step=[1,2,5,10].map(function(k){return k*mag/2}).filter(function(s){return max/s<=5})[0]||mag*5,top=Math.ceil(max/step)*step||1;
 function X(s){return L+(W-L-R)*s/100}function Y(p){return T+(H-T-B)*(1-p/top)}
 var svg=el("svg",{viewBox:"0 0 "+W+" "+H,role:"img","aria-label":"不同电量下的充电功率"});
 for(var v=0;v<=top+1e-9;v+=step){svg.appendChild(el("line",{x1:L,x2:W-R,y1:Y(v),y2:Y(v),style:"stroke:var(--line)"}));svg.appendChild(el("text",{x:L-6,y:Y(v)+4,"text-anchor":"end",text:+v.toFixed(1)}))}
 [0,20,40,60,80,100].forEach(function(s){svg.appendChild(el("text",{x:X(s),y:H-12,"text-anchor":"middle",text:s+"%"}))});
 svg.appendChild(el("path",{d:pts.map(function(p,i){return(i?"L":"M")+X(p.soc)+" "+Y(p.power_kw)}).join(""),style:"fill:none;stroke:var(--s1);stroke-width:2;stroke-linejoin:round"}));
 var cross=el("line",{y1:T,y2:H-B,x1:0,x2:0,style:"stroke:var(--ink2);visibility:hidden"}),dot=el("circle",{r:4,cx:0,cy:0,style:"fill:var(--s1);stroke:var(--bg);stroke-width:2;visibility:hidden"});
 svg.appendChild(cross);svg.appendChild(dot);
 pts.forEach(function(p,i){var a=i?(X(pts[i-1].soc)+X(p.soc))/2:L,b=i<pts.length-1?(X(pts[i+1].soc)+X(p.soc))/2:W-R,
  z=el("rect",{x:a,y:T,width:Math.max(0,b-a),height:H-T-B,style:"fill:transparent"});
  hover(z,"电量 "+p.soc+"%\n"+p.power_kw+" kW");
  z.addEventListener("pointerenter",function(){cross.setAttribute("x1",X(p.soc));cross.setAttribute("x2",X(p.soc));dot.setAttribute("cx",X(p.soc));dot.setAttribute("cy",Y(p.power_kw));cross.style.visibility=dot.style.visibility="visible"});
  z.addEventListener("pointerleave",function(){cross.style.visibility=dot.style.visibility="hidden"});svg.appendChild(z)});
 root.appendChild(svg);root.appendChild(el("p",{text:"横轴为电量，纵轴为功率（kW）"}));
 more("查看数据",table(["电量 %","功率 kW","时间 分钟"],pts.map(function(p){return[p.soc,p.power_kw,p.time_min]})))}

function achievements(d){
 head("成就墙",d.summary);var rare={common:"普通",rare:"稀有",epic:"史诗",legendary:"传说"},pick="全部";
 var chips=el("div",{"class":"chips"}),grid=el("div",{"class":"grid"}),cats=["全部"];
 d.achievements.forEach(function(a){if(cats.indexOf(a.category)<0)cats.push(a.category)});
 function draw(){grid.replaceChildren.apply(grid,d.achievements.filter(function(a){return pick==="全部"||a.category===pick}).map(function(a){
   var k=[el("b",{text:(a.unlocked?"🏅 ":"🔒 ")+a.title}),el("small",{text:a.description}),
    el("small",{text:rare[a.rarity]+(a.unlocked?" · "+a.unlocked_on:a.current==null?" · 暂无数据":" · 当前 "+a.current+" "+a.unit)})];
   if(!a.unlocked){var i=el("i");i.style.width=a.progress_pct+"%";k.push(el("div",{"class":"bar"},[i]))}
   return el("div",{"class":"card"+(a.unlocked?"":" locked")},k)}));
  Array.prototype.forEach.call(chips.children,function(b){b.setAttribute("aria-pressed",b.textContent===pick)})}
 if(cats.length>2)cats.forEach(function(c){var b=el("button",{type:"button",text:c});b.addEventListener("click",function(){pick=c;draw()});chips.appendChild(b)});
 root.appendChild(chips);root.appendChild(grid);draw()}

function chargers(d){
 head("充电站红黑榜",d.summary);
 var t=table(["地点","评分","速度","峰值 kW","每度电","偏慢","次数"],d.ranking.map(function(r){
  return[r.place,(r.tag==="红榜"?"👍 ":r.tag==="黑榜"?"👎 ":"")+r.score,r.speed_vs_usual_pct+"%",r.peak_kw,r.price_per_kwh,r.slow_sessions,r.sessions]}));
 root.appendChild(t);(d.notes||[]).forEach(function(n){root.appendChild(el("p",{text:n}))})}

function show(result){
 var text=((result&&result.content)||[]).filter(function(c){return c.type==="text"}).map(function(c){return c.text}).join("\n"),d=null;
 try{d=JSON.parse(text)}catch(e){}
 try{
  if(d&&d.view==="achievements")achievements(d);else if(d&&d.view==="chargers")chargers(d);
  else if(d&&d.grid_lines)heatmap(d);else if(d&&d.curve)curve(d);
  else root.replaceChildren(el("p",{text:(d&&(d.note||d.summary))||text||"没有数据"}));
 }catch(e){root.replaceChildren(el("p",{text:"图表无法显示，请查看文字结果。"}))}
}
function theme(c){var t=c&&c.theme;if(t==="dark"||t==="light")document.documentElement.setAttribute("data-theme",t)}
function send(m){m.jsonrpc="2.0";parent.postMessage(m,"*")}
if(matchMedia("(prefers-color-scheme: dark)").matches)theme({theme:"dark"});
addEventListener("message",function(ev){
 if(ev.source!==parent)return;var m=ev.data;if(!m||m.jsonrpc!=="2.0")return;
 if(m.id===1&&!m.method){if(m.result){theme(m.result.hostContext);send({method:"ui/notifications/initialized",params:{}});size()}}
 else if(m.method==="ui/notifications/tool-result")show(m.params);
 else if(m.method==="ui/notifications/host-context-changed")theme(m.params);
 else if(m.method==="ui/notifications/tool-cancelled")root.replaceChildren(el("p",{text:"查询已取消。"}));
 else if(m.id!=null&&(m.method==="ping"||m.method==="ui/resource-teardown"))send({id:m.id,result:{}})});
var last=0;function size(){var h=Math.ceil(document.body.getBoundingClientRect().height);if(h!==last){last=h;send({method:"ui/notifications/size-changed",params:{width:innerWidth,height:h}})}}
new ResizeObserver(size).observe(document.body);
send({id:1,method:"ui/initialize",params:{protocolVersion:"2026-01-26",appInfo:{name:"teslamate-mcp",version:"1"},appCapabilities:{availableDisplayModes:["inline"]}}});
})();
</script></body></html>"""


@mcp.resource(_VIEWER_URI, name="teslamate_viewer", mime_type=UI_MIME_TYPE)
def _viewer_resource() -> str:
    return _VIEWER_HTML


# -- Timezone helpers ----------------------------------------------------------


def _utcnow() -> datetime:
    """Return current UTC time as a timezone-aware datetime."""
    return datetime.now(timezone.utc)


def _year_bounds_tz(year: int) -> tuple[datetime, datetime]:
    """Return [Jan 1, next Jan 1) for `year` in USER_TZ, converted to UTC.

    For the current local year the end is capped at now so partial-year
    aggregations never include future timestamps.
    """
    start = datetime(year, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
    if year == _utcnow().astimezone(USER_TZ).year:
        end = min(end, _utcnow())
    return start, end


def _drive_kwh(row: dict, kwh_per_km: float) -> float | None:
    """Estimate drive energy from ideal-range delta; None if unavailable."""
    start_r = row.get("start_ideal_range_km")
    end_r = row.get("end_ideal_range_km")
    if start_r is None or end_r is None or not kwh_per_km or kwh_per_km <= 0:
        return None
    return (start_r - end_r) * kwh_per_km


def _sample_points(rows: list[dict], key_time: str, max_points: int) -> list[dict]:
    """Evenly downsample rows to at most max_points, preserving first and last."""
    if max_points <= 0 or len(rows) <= max_points:
        return list(rows)
    if max_points == 1:
        return [rows[0]]
    n = len(rows)
    idx = [i * (n - 1) // (max_points - 1) for i in range(max_points)]
    return [rows[i] for i in idx]


def _parse_peak_hours(spec: str) -> list[tuple[int, int]]:
    """Parse 'HH:MM-HH:MM[,HH:MM-HH:MM...]' into sorted minute ranges.

    Supports wrap-around ranges (e.g. 22:00-08:00 -> [(1320,1440),(0,480)]).
    """
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("peak_hours must be a non-empty string like '08:00-22:00'")

    def _to_min(s: str) -> int:
        parts = s.strip().split(":")
        if len(parts) != 2:
            raise ValueError(f"Invalid time '{s}', expected HH:MM")
        try:
            h, m = int(parts[0]), int(parts[1])
        except ValueError:
            raise ValueError(f"Invalid time '{s}', expected HH:MM")
        if h < 0 or h > 24 or m < 0 or m > 59 or (h == 24 and m != 0):
            raise ValueError(f"Invalid time '{s}'")
        return h * 60 + m

    ranges: list[tuple[int, int]] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" not in part:
            raise ValueError(f"Invalid peak_hours segment '{part}', expected HH:MM-HH:MM")
        a, b = part.split("-", 1)
        start_m, end_m = _to_min(a), _to_min(b)
        if start_m >= 1440 or start_m == end_m:
            raise ValueError(f"Invalid peak_hours range '{part}'")
        if start_m < end_m:
            ranges.append((start_m, end_m))
        else:
            ranges.append((start_m, 1440))
            if end_m > 0:
                ranges.append((0, end_m))
    return ranges


def _is_peak_time(local_dt: datetime, ranges: list[tuple[int, int]]) -> bool:
    """Return True when local_dt's time-of-day falls in any [start, end) minute range."""
    m = local_dt.hour * 60 + local_dt.minute
    return any(start <= m < end for start, end in ranges)


def _escape_xml(text: str) -> str:
    """Escape text for inclusion in XML/SVG content or attributes."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _parse_date(date_str: str | None, default: datetime | None = None) -> datetime | None:
    """Parse YYYY-MM-DD date string to UTC datetime for database queries.

    IMPORTANT: Dates are parsed in USER_TZ (user's timezone), then converted to UTC.
    This ensures correct boundary handling:
    - start_date 00:00 in user TZ = start of that day
    - end_date 00:00 in user TZ + 1 day = exclusive end (start of next day)

    For example, in UTC+8 timezone:
    - start_date="2026-04-09" → 2026-04-09T00:00+08:00 → 2026-04-08T16:00:00+00:00 UTC
    - end_date="2026-04-09" → 2026-04-10T00:00+08:00 → 2026-04-09T16:00:00+00:00 UTC

    Query: start_date >= start_utc AND start_date < end_utc (half-open interval)

    Args:
        date_str: Date string in YYYY-MM-DD format
        default: Default datetime if date_str is None
    Raises:
        ValueError: If date_str is provided but invalid
    """
    if date_str is None:
        return default
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        # Parse in user's timezone, then convert to UTC for database
        local_dt = dt.replace(tzinfo=USER_TZ)
        # Convert to UTC for database query
        utc_dt = local_dt.astimezone(timezone.utc)
        return utc_dt
    except ValueError:
        raise ValueError(
            f"Invalid date format: '{date_str}'. Expected YYYY-MM-DD (e.g., '2024-01-01')."
        )


def _next_local_day(date_str: str) -> str:
    """BUG-C fix: return the next calendar day as YYYY-MM-DD in USER_TZ.

    Used to build an exclusive end boundary that survives DST transitions.
    Adding 24 hours to a UTC midnight is wrong on spring-forward (23h) /
    fall-back (25h) days; computing the next local date then re-parsing
    through _parse_date keeps the boundary on the local-midnight grid.

    Args:
        date_str: Date string in YYYY-MM-DD format.
    Returns:
        Next calendar date as YYYY-MM-DD string.
    Raises:
        ValueError: If date_str is not YYYY-MM-DD.
    """
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=USER_TZ)
    next_day = (dt + timedelta(days=1)).astimezone(USER_TZ).date()
    return next_day.isoformat()


def _validate_days(days: int | None, max_days: int = MAX_LOOKBACK_DAYS) -> int | None:
    """ISSUE-1: Validate a look-back `days` parameter.

    Returns the validated days value, or raises ValueError with a friendly
    message for negative / zero / oversized inputs. None is passed through
    (callers that allow "all time" handle None themselves).
    """
    if days is None:
        return None
    if not isinstance(days, int):
        raise ValueError(f"days must be an integer, got {days!r}.")
    if days <= 0:
        raise ValueError(f"days must be a positive integer, got {days}.")
    if days > max_days:
        raise ValueError(
            f"days too large ({days}); maximum is {max_days} (~{max_days // 365} years)."
        )
    return days


def _cutoff_from_days(days: int | None, default_days: int = MAX_LOOKBACK_DAYS) -> datetime:
    """REGRESSION-v1.2.4: return a UTC cutoff datetime for `days` look-back.

    `_validate_days(None)` legitimately passes through (callers use None to mean
    "all time"). But every previous caller then computed
    `_utcnow() - timedelta(days=days)` which raises TypeError when days is None.

    This helper converts None → default_days (effectively "all time" within the
    MAX_LOOKBACK_DAYS cap) so callers never need a None branch. The output is a
    concrete datetime usable directly in SQL.
    """
    d = days if days is not None else default_days
    return _utcnow() - timedelta(days=d)


def _check_car_config(car_id: int) -> str | None:
    """REGRESSION-v1.2.4: detect silently-zero energy calculations.

    When TESLA_CAR_PARAMS (or TESLA_BATTERY_KWH+TESLA_BATTERY_RANGE_KM) is unset
    at startup, _get_car_config returns the placeholder {kwh: 0, range_km: 1,
    kwh_per_km: 0}. Every `(range_start - range_end) * kwh_per_km` then yields
    0.0 silently — the user sees "0.0 kWh" with no warning. The startup WARNING
    log is often lost in stdout.

    Returns None if config is OK, or a user-facing error string the tool should
    return directly.
    """
    cfg = _get_car_config(car_id)
    if cfg.get("kwh_per_km", 0) <= 0:
        return (
            "⚠️ 未配置车辆能耗参数（TESLA_CAR_PARAMS 或 TESLA_BATTERY_KWH + "
            "TESLA_BATTERY_RANGE_KM）。所有能耗/电耗/效率类指标无法计算，"
            "返回 0.0 是占位值不是真实数据。请设置环境变量后重启。"
        )
    return None


def _format_dt(dt: datetime | None) -> str:
    """Convert a UTC datetime to user timezone string, or 'N/A' if None."""
    if dt is None:
        return "N/A"
    # Handle cases where a string was passed instead of datetime
    if isinstance(dt, str):
        if not dt:
            return "N/A"
        try:
            dt = datetime.fromisoformat(dt).replace(tzinfo=timezone.utc)
        except ValueError:
            return dt[:16]
    # Ensure UTC-aware
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(USER_TZ).strftime("%Y-%m-%d %H:%M")


# -- DB helper -----------------------------------------------------------------

# Connection pool (lazy-initialized, thread-safe)
_pool: psycopg2.pool.ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()


def _init_pool():
    """Lazily create the connection pool on first use."""
    global _pool
    if _pool is not None:
        return
    with _pool_lock:
        if _pool is not None:
            return
        if not HAS_TESLAMATE:
            raise RuntimeError(
                "TeslaMate database not configured. "
                "Set TESLAMATE_DB_HOST and TESLAMATE_DB_PASS environment variables. "
                "See README for setup instructions."
            )
        # OPT-2: pool size is now configurable via env. Old hardcoded 8 misled
        # operators who raised TESLA_DB_MAXCONN expecting an effect.
        maxconn = int(os.environ.get("TESLA_DB_MAXCONN", "8"))
        minconn = int(os.environ.get("TESLA_DB_MINCONN", "2"))
        _log.info(
            f"Creating connection pool to {DB_HOST}:{DB_PORT}/{DB_NAME} "
            f"(min={minconn}, max={maxconn})..."
        )
        _pool = psycopg2.pool.ThreadedConnectionPool(
            minconn=minconn,
            maxconn=maxconn,
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASS,
            dbname=DB_NAME,
            cursor_factory=psycopg2.extras.RealDictCursor,
            options="-c statement_timeout=30000",  # 30s query timeout
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
        )
        _log.info("Connection pool created successfully")
        atexit.register(lambda: _pool.closeall() if _pool else None)


def _get_conn():
    """Get a connection from the pool.

    Connections run in autocommit mode because this MCP server performs
    read-only queries. Autocommit prevents SELECTs from leaving the connection
    in 'idle in transaction' state after it's returned to the pool, which
    would otherwise accumulate until Postgres terminates the session.

    REGRESSION-v1.2.4 (B8): ThreadedConnectionPool raises PoolError
    immediately when all `maxconn` slots are checked out. Under bursty HTTP
    traffic, callers 9..N would surface a raw PoolError. Retry briefly with
    backoff so a slow query finishing within ~POOL_RETRY_WINDOW_SEC frees a
    slot; after that, raise a clean RuntimeError with a hint, since the user
    can fix it by raising TESLA_DB_MAXCONN or scaling the deployment.
    """
    _init_pool()
    deadline = time.monotonic() + _POOL_RETRY_WINDOW_SEC
    last_err: Exception | None = None
    while True:
        try:
            conn = _pool.getconn()
            if not conn.autocommit:
                conn.autocommit = True
            return conn
        except psycopg2.pool.PoolError as e:
            last_err = e
            if time.monotonic() >= deadline:
                break
            # Brief sleep — let any in-flight query finish and free a slot.
            time.sleep(_POOL_RETRY_SLEEP_SEC)
    raise RuntimeError(
        f"Database connection pool exhausted (max {_pool.maxconn} conns busy). "
        f"Waited {_POOL_RETRY_WINDOW_SEC:.1f}s for a free slot. "
        f"Either scale up TESLA_DB_MAXCONN (and Postgres max_connections), "
        f"or reduce concurrent requests. Last pool error: {last_err}"
    )


def _put_conn(conn):
    """Return a connection to the pool."""
    if _pool is not None:
        _pool.putconn(conn)


# REGRESSION-v1.2.4 (B8): pool-exhaustion retry budget. With maxconn=8 and
# statement_timeout=30s, a single stuck query can pin all 8 slots. Retrying
# briefly gives in-flight queries time to finish; once the budget elapses,
# the caller gets a friendly RuntimeError instead of a raw PoolError.
_POOL_RETRY_WINDOW_SEC = float(os.environ.get("TESLA_DB_POOL_RETRY_WINDOW_SEC", "2.0"))
_POOL_RETRY_SLEEP_SEC = float(os.environ.get("TESLA_DB_POOL_RETRY_SLEEP_SEC", "0.05"))


def _vkey(*parts) -> str:
    """REGRESSION-v1.2.4 (B9): namespace every cache key with __version__.

    Without this, an upgrade from v1.2.3 → v1.2.4 would silently serve stale
    cached values until the TTL elapses — even when the cached payload's
    format changed (column renamed, label wording, etc.). The version prefix
    invalidates every cached entry on startup because the key prefix no
    longer matches.

    Use this everywhere a `_cached_query*` or `_cached_result` key is built.
    """
    return f"v{__version__}:" + ":".join(str(p) for p in parts)


def _put_conn_safe(conn):
    """REGRESSION-v1.2.4 (B7): return a connection to the pool, closing it if
    it looks unhealthy so the next caller doesn't inherit a dead socket.

    A connection can become unusable mid-flight (Postgres restart, network
    blip, statement_timeout cancellation past the keepalive window, etc.).
    Putting it back unchanged lets the next 8 callers all hit the same broken
    connection and surface `InterfaceError("connection already closed")`.

    Detection: psycopg2's `conn.closed` is 0 when usable, non-zero otherwise.
    We also force-close on the exception path so a transient failure doesn't
    cascade to the next 8 callers.
    """
    if conn is None or _pool is None:
        return
    try:
        if conn.closed:
            _log.warning("[POOL] discarding closed connection instead of returning to pool")
            _pool.putconn(conn, close=True)
        else:
            _put_conn(conn)
    except Exception as e:
        # Last-resort: don't let a pool bookkeeping error mask the real cause.
        _log.warning(f"[POOL] putconn failed ({e}); closing connection outright")
        try:
            conn.close()
        except (OSError, psycopg2.Error):
            # R-M5 fix: narrowed from bare `except Exception: pass`. We are already
            # in the outer failure path (the connection is broken); if close()
            # itself fails (e.g. socket already torn down), there is nothing left
            # to do — the process will garbage-collect the FD.
            pass


def _query(sql: str, params: tuple = ()) -> list[dict]:
    """Execute a read-only query and return results as list of dicts."""
    conn = None
    broken = False
    try:
        conn = _get_conn()
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
    except (psycopg2.InterfaceError, psycopg2.OperationalError) as e:
        # The connection itself is suspect: mark it broken so the finally
        # block closes it instead of putting it back.
        broken = True
        _log.error(f"Query failed (connection suspect): {e} | SQL: {sql[:200]}... | Params: {params}")
        raise
    except Exception as e:
        _log.error(f"Query failed: {e} | SQL: {sql[:200]}... | Params: {params}")
        # P0-3: connections run in autocommit mode (see _get_conn), so there is
        # no open transaction to roll back. Calling rollback() here is a no-op
        # at best and can raise on some psycopg2 versions, masking the original
        # error. We simply re-raise the real exception.
        raise
    finally:
        if conn is not None:
            if broken or (hasattr(conn, 'closed') and conn.closed):
                _put_conn_safe(conn)
            else:
                _put_conn_safe(conn)


def _query_one(sql: str, params: tuple = ()) -> dict | None:
    """Execute a read-only query and return first result (fetchone)."""
    conn = None
    broken = False
    try:
        conn = _get_conn()
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return dict(row) if row else None
    except (psycopg2.InterfaceError, psycopg2.OperationalError) as e:
        broken = True
        _log.error(f"Query failed (connection suspect): {e} | SQL: {sql[:200]}... | Params: {params}")
        raise
    except Exception as e:
        _log.error(f"Query failed: {e} | SQL: {sql[:200]}... | Params: {params}")
        # P0-3: autocommit mode — no transaction to roll back; re-raise cleanly.
        raise
    finally:
        if conn is not None:
            _put_conn_safe(conn)


# REGRESSION-v1.2.4 (B1): async wrappers that offload the blocking psycopg2
# call to a worker thread so the event loop stays responsive in streamable-http
# mode. Use these from inside `async def` tools instead of calling _query /
# _query_one / _cached_query* directly.
async def _query_async(sql: str, params: tuple = ()) -> list[dict]:
    return await asyncio.to_thread(_query, sql, params)


async def _query_one_async(sql: str, params: tuple = ()) -> dict | None:
    return await asyncio.to_thread(_query_one, sql, params)


async def _gather_queries(coros, limit: int | None = None):
    if limit is None:
        limit = max(1, min(4, getattr(_pool, "maxconn", 4)))
    sem = asyncio.Semaphore(limit)

    async def _run(coro):
        async with sem:
            return await coro

    return await asyncio.gather(*(_run(c) for c in coros))


async def _cached_query_async(key: str, sql: str, params: tuple = (), ttl: int = 300) -> list[dict]:
    return await asyncio.to_thread(_cached_query, key, sql, params, ttl)


async def _cached_query_one_async(key: str, sql: str, params: tuple = (), ttl: int = 300) -> dict | None:
    return await asyncio.to_thread(_cached_query_one, key, sql, params, ttl)


# -- Simple TTL cache for low-frequency data -----------------------------------

_cache: dict[str, dict] = {}
_cache_lock = threading.Lock()


def _prune_cache(cache: dict[str, dict], now: float, max_entries: int = CACHE_MAX_ENTRIES) -> None:
    """PERF-2: lazily evict expired/oldest entries from an in-memory cache.

    Caller must hold the cache's lock. Strategy:
      1. Drop entries whose own ttl has elapsed (entry carries its own "ttl").
      2. If still over `max_entries`, evict the oldest by timestamp until within
         the cap. This bounds memory for long-running HTTP-mode servers where
         many (car_id, params) key combinations accumulate over time.
    """
    if len(cache) <= max_entries:
        # Fast path: still drop clearly-expired entries to avoid stale buildup.
        expired = [k for k, v in cache.items()
                   if v.get("ttl") is not None and now - v["ts"] >= v["ttl"]]
        for k in expired:
            cache.pop(k, None)
        return
    # Over cap: first drop expired, then oldest-first until within the cap.
    expired = [k for k, v in cache.items()
               if v.get("ttl") is not None and now - v["ts"] >= v["ttl"]]
    for k in expired:
        cache.pop(k, None)
    if len(cache) > max_entries:
        for k, _ in sorted(cache.items(), key=lambda kv: kv[1]["ts"])[: len(cache) - max_entries]:
            cache.pop(k, None)


def _cached_query_one(key: str, sql: str, params: tuple = (), ttl: int = 300) -> dict | None:
    """Query with TTL cache — ideal for rarely-changing data (car info, sw version).

    Thread-safe: reads/writes to _cache are protected by _cache_lock, but the
    underlying DB query runs outside the lock to avoid blocking other threads
    on slow queries. Under high concurrency, the same key may be fetched twice
    in parallel — that's acceptable (correctness preserved, duplicate work rare).
    """
    now = time.time()
    with _cache_lock:
        entry = _cache.get(key)
        if entry and now - entry["ts"] < ttl:
            return entry["data"]
    # Run query outside the lock
    result = _query_one(sql, params)
    with _cache_lock:
        _cache[key] = {"data": result, "ts": now, "ttl": ttl}
        _prune_cache(_cache, now)
    return result


def _cached_query(key: str, sql: str, params: tuple = (), ttl: int = 300) -> list[dict]:
    """Query with TTL cache — for multi-row results like geofences.

    Thread-safe (see _cached_query_one for details).
    """
    now = time.time()
    with _cache_lock:
        entry = _cache.get(key)
        if entry and now - entry["ts"] < ttl:
            return entry["data"]
    result = _query(sql, params)
    with _cache_lock:
        _cache[key] = {"data": result, "ts": now, "ttl": ttl}
        _prune_cache(_cache, now)
    return result


# -- Persistent geocode cache (cross-process, ~/.cache/teslamate-mcp/geocode.json) --
# Saves Nominatim round-trips for repeat trip_cost queries.
_GEOCODE_CACHE_FILE = Path.home() / ".cache" / "teslamate-mcp" / "geocode.json"
_geocode_cache: dict[str, list] = {}
_geocode_cache_loaded = False
_geocode_cache_lock = threading.Lock()


def _geocode_cache_load() -> dict:
    """Load persistent geocode cache from disk (lazy, once per process)."""
    global _geocode_cache_loaded
    if _geocode_cache_loaded:
        return _geocode_cache
    with _geocode_cache_lock:
        if _geocode_cache_loaded:  # double-check under lock
            return _geocode_cache
        try:
            if _GEOCODE_CACHE_FILE.exists():
                _geocode_cache.update(json.loads(_GEOCODE_CACHE_FILE.read_text(encoding="utf-8")))
                _log.info(f"[CACHE] geocode cache loaded: {len(_geocode_cache)} entries")
        except (OSError, ValueError) as e:
            _log.warning(f"[CACHE] geocode cache load failed: {e}")
        _geocode_cache_loaded = True
    return _geocode_cache


def _geocode_cache_get(query: str) -> tuple[float, float, str] | None:
    """Lookup a geocoded destination. Returns (lat, lon, name) or None."""
    cache = _geocode_cache_load()
    key = query.strip().lower()
    entry = cache.get(key)
    if entry and len(entry) == 3:
        return float(entry[0]), float(entry[1]), str(entry[2])
    return None


# OPT-14: write coalescing. Multiple _geocode_cache_put calls in quick
# succession (e.g., a batch of trip_cost calls) only trigger ONE disk write,
# scheduled GEOCODE_DEBOUNCE_SEC seconds after the first put. The in-memory
# dict is updated synchronously so subsequent gets see the new value.
_geocode_write_pending = False
_geocode_write_timer: "threading.Timer | None" = None
GEOCODE_DEBOUNCE_SEC = 1.0  # batch writes within this window


def _geocode_cache_put(query: str, lat: float, lon: float, name: str) -> None:
    """Persist a geocoded destination to disk. Best-effort; no error on IO failure.

    ISSUE-4: bound the cache at GEOCODE_CACHE_MAX_ENTRIES with simple insertion-
    order (FIFO/LRU-ish) eviction so the on-disk JSON cannot grow without bound.
    Python dicts preserve insertion order, so re-inserting an existing key keeps
    its old position; we delete-then-insert to refresh recency on overwrite.

    OPT-14: disk write is debounced. In-memory update is immediate; the JSON
    serialization + atomic rename happens after a short delay (default 1s),
    coalescing bursts of puts into one fsync.
    """
    # P0-1: keep the whole load→mutate sequence inside the lock so a concurrent
    # reader can never see a half-updated dict.
    _geocode_cache_load()  # ensure loaded (also guarded by the same lock)
    key = query.strip().lower()
    with _geocode_cache_lock:
        cache = _geocode_cache
        # Refresh recency: move/insert key to the end of insertion order.
        if key in cache:
            del cache[key]
        cache[key] = [lat, lon, name]
        # Evict oldest entries until within the cap.
        while len(cache) > GEOCODE_CACHE_MAX_ENTRIES:
            oldest_key = next(iter(cache))
            del cache[oldest_key]
    # Schedule a debounced disk write outside the lock so other puts can
    # add more entries without blocking on JSON serialization.
    global _geocode_write_pending, _geocode_write_timer
    with _geocode_cache_lock:
        if not _geocode_write_pending:
            _geocode_write_pending = True
            _geocode_write_timer = threading.Timer(GEOCODE_DEBOUNCE_SEC, _geocode_cache_flush)
            _geocode_write_timer.daemon = True
            _geocode_write_timer.start()


def _geocode_cache_flush() -> None:
    """OPT-14: serialize the cache to disk with compact JSON + atomic rename.

    Called by the debounced timer in _geocode_cache_put. Also exported so
    atexit can flush any pending writes before exit.
    """
    global _geocode_write_pending, _geocode_write_timer
    # Cancel the timer (we're running now)
    if _geocode_write_timer is not None:
        _geocode_write_timer.cancel()
        _geocode_write_timer = None
    with _geocode_cache_lock:
        if not _geocode_write_pending:
            # Nothing was added. The cache is loaded lazily, so writing here (e.g.
            # from atexit) would replace the file on disk with an empty dict.
            return
        _geocode_write_pending = False
        cache_snapshot = dict(_geocode_cache)  # snapshot under lock
    # OPT-14: compact JSON (no indent) — file is never human-edited, ~40%
    # smaller and faster than indent=2.
    tmp_path = _GEOCODE_CACHE_FILE.with_suffix(
        _GEOCODE_CACHE_FILE.suffix + f".tmp.{os.getpid()}"
    )
    try:
        _GEOCODE_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(cache_snapshot, ensure_ascii=False, separators=(",", ":"))
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, _GEOCODE_CACHE_FILE)
    except OSError as e:
        _log.warning(f"[CACHE] geocode cache flush failed: {e}")


# Ensure pending writes are flushed on exit.
atexit.register(_geocode_cache_flush)


# -- AMAP geocoding: coordinate conversion + lookup (v1.2.0) -------------------
# China's published map data uses the GCJ-02 datum, an intentional obfuscation
# of WGS-84. AMAP returns GCJ-02; TeslaMate stores WGS-84. Converting back is
# required for correct distance math. The transform below is the de-facto
# community implementation (accurate to ~1-2m, well within geocoding error).
_GCJ_A = 6378245.0            # semi-major axis of the Krasovsky 1940 ellipsoid
_GCJ_EE = 0.00669342162296594323  # eccentricity squared


def _gcj02_out_of_china(lat: float, lon: float) -> bool:
    """GCJ-02 offset only applies inside mainland China; outside, GCJ == WGS."""
    return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _gcj02_transform_lat(x: float, y: float) -> float:
    ret = (
        -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y
        + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    )
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _gcj02_transform_lon(x: float, y: float) -> float:
    ret = (
        300.0 + x + 2.0 * y + 0.1 * x * x
        + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    )
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def gcj02_to_wgs84(gcj_lat: float, gcj_lon: float) -> tuple[float, float]:
    """Convert a GCJ-02 (AMAP/Mars) coordinate to WGS-84 (raw GPS).

    Returns (wgs_lat, wgs_lon). Outside mainland China the input is returned
    unchanged (no GCJ offset is applied there).
    """
    if _gcj02_out_of_china(gcj_lat, gcj_lon):
        return gcj_lat, gcj_lon
    dlat = _gcj02_transform_lat(gcj_lon - 105.0, gcj_lat - 35.0)
    dlon = _gcj02_transform_lon(gcj_lon - 105.0, gcj_lat - 35.0)
    rad_lat = gcj_lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1 - _GCJ_EE * magic * magic
    sqrt_magic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_GCJ_A * (1 - _GCJ_EE)) / (magic * sqrt_magic) * math.pi)
    dlon = (dlon * 180.0) / (_GCJ_A / sqrt_magic * math.cos(rad_lat) * math.pi)
    # GCJ = WGS + delta  ⇒  WGS = GCJ - delta
    return gcj_lat - dlat, gcj_lon - dlon


async def _amap_geocode(query: str) -> tuple[float, float, str] | None:
    """Geocode an address via AMAP (高德). Returns (wgs_lat, wgs_lon, name) or None.

    - Returns None when AMAP is disabled (no key), on any network/parse error,
      or when AMAP finds no match, so callers can transparently fall back to
      Nominatim.
    - The returned coordinate is already converted to WGS-84 to match TeslaMate.
    """
    if not AMAP_GEOCODE_ENABLED:
        return None
    try:
        client = _get_http_client(timeout=AMAP_TIMEOUT)
        resp = await client.get(
            AMAP_GEOCODE_URL,
            params={"key": AMAP_API_KEY, "address": query, "output": "json"},
        )
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        _log.warning(f"[GEOCODE] AMAP request failed for '{query}': {e}")
        return None

    # AMAP success response: status == "1" and geocodes is a non-empty list.
    if str(data.get("status")) != "1":
        _log.warning(f"[GEOCODE] AMAP error for '{query}': {data.get('info')}")
        return None
    geocodes = data.get("geocodes") or []
    if not geocodes:
        return None
    first = geocodes[0]
    location = (first.get("location") or "").strip()  # "lon,lat" in GCJ-02
    if "," not in location:
        return None
    try:
        gcj_lon_str, gcj_lat_str = location.split(",", 1)
        gcj_lon, gcj_lat = float(gcj_lon_str), float(gcj_lat_str)
    except ValueError:
        return None
    wgs_lat, wgs_lon = gcj02_to_wgs84(gcj_lat, gcj_lon)
    name = (
        first.get("formatted_address")
        or first.get("district")
        or query
    )
    if isinstance(name, str):
        name = name.split(",")[0].strip()
    else:
        name = query
    _log.info(f"[GEOCODE] AMAP hit '{query}' → GCJ({gcj_lat:.5f},{gcj_lon:.5f}) → WGS({wgs_lat:.5f},{wgs_lon:.5f})")
    return wgs_lat, wgs_lon, name


# -- QWeather (和风天气) async helpers (v1.2.1) -------------------------------
# All return None on any failure (disabled / network / parse / API error) so
# callers degrade gracefully. QWeather accepts WGS-84 lon,lat for realtime.

# Process-local LocationID cache: grid-snapped (lat,lon) → LocationID string.
# Snapping to ~0.05° (~5km) means nearby drive midpoints reuse the same lookup,
# keeping GeoAPI calls minimal. Bounded with simple eviction.
_qw_locid_cache: dict[str, str] = {}
_qw_locid_lock = threading.Lock()
_QW_LOCID_GRID = 0.05  # ~5km snapping for LocationID reuse
_QW_LOCID_MAX = 2000

# Single-flight: one asyncio.Lock per grid key so that concurrent callers
# resolving the SAME cell don't each fire a (billed) GeoAPI lookup — only the
# first proceeds, the rest await it and reuse the cached result. The map itself
# is guarded by the threading lock above (creation is a fast, non-blocking op).
#
# REGRESSION-v1.2.4 (B5): store (loop_id, lock) instead of bare lock. asyncio.Lock
# binds to the event loop where it is first awaited; if a different loop later
# awaits the cached lock, Python raises
# `RuntimeError: got Future <..> attached to a different loop`.
# `test_all.py` creates fresh loops via `asyncio.run(...)` per smoke call, and
# deployments may run multiple loops (uvicorn workers, background tasks). Storing
# the loop_id lets us detect and replace stale locks on the new loop without
# blowing up.
_qw_locid_inflight: dict[str, tuple[int, asyncio.Lock]] = {}
_QW_INFLIGHT_MAX = 256


def _qw_locid_flight_lock(gkey: str) -> asyncio.Lock:
    """Return the per-grid-key single-flight lock, creating it if needed.

    REGRESSION-v1.2.4 (B5): if the cached lock belongs to a different event
    loop (e.g. test harness or uvicorn worker spawned a new loop), replace it
    with a fresh one bound to the running loop. Otherwise we'd raise
    `RuntimeError` on `async with`.
    """
    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    with _qw_locid_lock:
        entry = _qw_locid_inflight.get(gkey)
        if entry is not None:
            cached_loop_id, lock = entry
            if cached_loop_id == loop_id:
                return lock
            # Stale lock from a previous loop — drop and replace.
            del _qw_locid_inflight[gkey]

        # Opportunistically bound the map so a long-running process with
        # many distinct cells can't grow it without limit. Phase 1: drop
        # unlocked entries until below cap. Phase 2 (REGRESSION-v1.2.4 B6):
        # if the cap is STILL hit after phase 1 — i.e. every existing lock
        # is currently in flight — force-evict the OLDEST entry as a last
        # resort. The previous code would skip eviction entirely and then
        # add a 257th entry, silently breaking the cap invariant.
        if len(_qw_locid_inflight) >= _QW_INFLIGHT_MAX:
            for k in list(_qw_locid_inflight.keys()):
                _, lk = _qw_locid_inflight[k]
                if not lk.locked():
                    del _qw_locid_inflight[k]
                    if len(_qw_locid_inflight) < _QW_INFLIGHT_MAX:
                        break
            if len(_qw_locid_inflight) >= _QW_INFLIGHT_MAX:
                # Force-evict oldest (insertion-order dict → first key).
                oldest_key = next(iter(_qw_locid_inflight))
                _log.warning(
                    f"[QW] all {_QW_INFLIGHT_MAX} in-flight locks held; "
                    f"force-evicting oldest key={oldest_key} to make room for {gkey}"
                )
                del _qw_locid_inflight[oldest_key]
        lock = asyncio.Lock()
        _qw_locid_inflight[gkey] = (loop_id, lock)
        return lock


def _qw_url(path: str) -> str:
    """Build a full QWeather URL on the account's dedicated host."""
    return f"https://{QWEATHER_API_HOST}{path}"


async def _qweather_now(lat: float, lon: float) -> dict | None:
    """Real-time weather at a WGS-84 coordinate.

    Returns a dict {temp, feelsLike, humidity, windDir, windScale, windSpeed,
    precip, text, bucket, pressure, vis} or None.
    """
    if not QWEATHER_ENABLED:
        return None
    # QWeather expects "lon,lat" with <=2 decimals for the free tier.
    loc = f"{lon:.2f},{lat:.2f}"
    try:
        client = _get_http_client(timeout=QWEATHER_TIMEOUT)
        resp = await client.get(
            _qw_url("/v7/weather/now"),
            params={"location": loc, "key": QWEATHER_API_KEY},
        )
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        _log.warning(f"[WEATHER] QWeather now failed for {loc}: {e}")
        return None
    if str(data.get("code")) != "200":
        _log.warning(f"[WEATHER] QWeather now error for {loc}: code={data.get('code')}")
        return None
    now = data.get("now") or {}
    if not now:
        return None
    text = now.get("text")
    return {
        "temp": now.get("temp"),
        "feelsLike": now.get("feelsLike"),
        "humidity": now.get("humidity"),
        "windDir": now.get("windDir"),
        "windScale": now.get("windScale"),
        "windSpeed": now.get("windSpeed"),
        "precip": now.get("precip"),
        "pressure": now.get("pressure"),
        "vis": now.get("vis"),
        "text": text,
        "bucket": _classify_weather(text),
    }


async def _qweather_locationid(lat: float, lon: float) -> str | None:
    """Resolve a WGS-84 coordinate to the nearest QWeather LocationID (cached).

    Historical weather requires a LocationID rather than raw coordinates.
    """
    if not QWEATHER_ENABLED:
        return None
    # Grid-snap for cache reuse.
    gkey = f"{round(lat / _QW_LOCID_GRID) * _QW_LOCID_GRID:.3f},{round(lon / _QW_LOCID_GRID) * _QW_LOCID_GRID:.3f}"
    with _qw_locid_lock:
        hit = _qw_locid_cache.get(gkey)
    if hit is not None:
        return hit or None  # "" sentinel means "looked up, not found"

    # Single-flight: serialize concurrent lookups of the same cell so only one
    # billed GeoAPI call is made; the rest wait and reuse the cached result.
    flight = _qw_locid_flight_lock(gkey)
    async with flight:
        # Double-check: another coroutine may have filled the cache while we
        # were waiting for the flight lock.
        with _qw_locid_lock:
            hit = _qw_locid_cache.get(gkey)
        if hit is not None:
            return hit or None

        loc = f"{lon:.2f},{lat:.2f}"
        location_id = ""
        try:
            client = _get_http_client(timeout=QWEATHER_TIMEOUT)
            resp = await client.get(
                _qw_url("/geo/v2/city/lookup"),
                params={"location": loc, "key": QWEATHER_API_KEY, "number": "1"},
            )
            resp.raise_for_status()
            data = resp.json()
            if str(data.get("code")) == "200":
                locs = data.get("location") or []
                if locs:
                    location_id = str(locs[0].get("id") or "")
        except (httpx.HTTPError, ValueError) as e:
            _log.warning(f"[WEATHER] QWeather GeoAPI failed for {loc}: {e}")
            return None  # transient: don't cache a failure
        with _qw_locid_lock:
            if len(_qw_locid_cache) >= _QW_LOCID_MAX:
                # drop oldest insertion
                _qw_locid_cache.pop(next(iter(_qw_locid_cache)), None)
            _qw_locid_cache[gkey] = location_id  # cache "" to avoid re-looking-up misses
        return location_id or None


async def _qweather_historical(location_id: str, date_yyyymmdd: str) -> dict | None:
    """Daily historical weather for a LocationID on a given date (YYYYMMDD).

    Returns {tempMax, tempMin, humidity, precip, pressure, text, bucket} or None.
    The daily summary lacks a condition text, so the bucket is derived from the
    hourly samples (the most frequent non-clear bucket wins; precip>0 ⇒ rain).
    """
    if not QWEATHER_ENABLED or not location_id:
        return None
    try:
        client = _get_http_client(timeout=QWEATHER_TIMEOUT)
        resp = await client.get(
            _qw_url("/v7/historical/weather"),
            params={"location": location_id, "date": date_yyyymmdd, "key": QWEATHER_API_KEY},
        )
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        _log.warning(f"[WEATHER] QWeather historical failed for {location_id}/{date_yyyymmdd}: {e}")
        return None
    if str(data.get("code")) != "200":
        return None
    daily = data.get("weatherDaily") or {}
    if not daily:
        return None
    hourly = data.get("weatherHourly") or []
    # Derive a condition bucket from hourly text (most severe wins).
    severity = {"snow": 5, "rain": 4, "fog": 3, "wind": 2, "cloudy": 1, "clear": 0, "other": 0}
    best_bucket = "clear"
    best_sev = -1
    rep_text = None
    for h in hourly:
        b = _classify_weather(h.get("text"))
        s = severity.get(b, 0)
        if s > best_sev:
            best_sev, best_bucket, rep_text = s, b, h.get("text")
    # Fallback: precipitation on the day implies at least rain.
    try:
        if best_bucket in ("clear", "cloudy", "other") and float(daily.get("precip") or 0) > 0.5:
            best_bucket, rep_text = "rain", rep_text or "降水"
    except (TypeError, ValueError):
        pass
    return {
        "tempMax": daily.get("tempMax"),
        "tempMin": daily.get("tempMin"),
        "humidity": daily.get("humidity"),
        "precip": daily.get("precip"),
        "pressure": daily.get("pressure"),
        "text": rep_text,
        "bucket": best_bucket,
    }


# -- Open-Meteo weather provider (free, no API key) ---------------------------

async def _openmeteo_get(url: str, params: dict) -> dict | None:
    try:
        client = _get_http_client(timeout=OPEN_METEO_TIMEOUT)
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        _log.warning(f"[WEATHER] Open-Meteo request failed: {e}")
        return None
    if not isinstance(data, dict) or data.get("error"):
        _log.warning(f"[WEATHER] Open-Meteo error: {data.get('reason') if isinstance(data, dict) else data}")
        return None
    return data


async def _openmeteo_now(lat: float, lon: float) -> dict | None:
    """Real-time weather from Open-Meteo at a WGS-84 coordinate."""
    data = await _openmeteo_get(OPEN_METEO_API_URL, {
        "latitude": round(float(lat), 4),
        "longitude": round(float(lon), 4),
        "current": (
            "temperature_2m,relative_humidity_2m,apparent_temperature,"
            "precipitation,weather_code,pressure_msl,wind_speed_10m,"
            "wind_direction_10m,wind_gusts_10m,visibility"
        ),
        "timezone": "auto",
        "wind_speed_unit": "kmh",
    })
    if data is None:
        return None
    current = data.get("current") or {}
    if not current:
        return None
    text, bucket = _wmo_weather_info(current.get("weather_code"))
    wind_kmh = current.get("wind_speed_10m")
    if bucket in ("clear", "cloudy", "other"):
        try:
            if float(wind_kmh or 0) >= OPEN_METEO_WIND_KMH:
                bucket, text = "wind", "Windy"
        except (TypeError, ValueError):
            pass
    vis_m = current.get("visibility")
    try:
        vis_km = round(float(vis_m) / 1000.0, 1) if vis_m is not None else None
    except (TypeError, ValueError):
        vis_km = None
    try:
        wind_speed = round(float(wind_kmh), 1) if wind_kmh is not None else None
    except (TypeError, ValueError):
        wind_speed = wind_kmh
    wind_scale = _beaufort_scale(wind_kmh)
    return {
        "temp": current.get("temperature_2m"),
        "feelsLike": current.get("apparent_temperature"),
        "humidity": current.get("relative_humidity_2m"),
        "windDir": _compass_dir(current.get("wind_direction_10m")),
        "windScale": str(wind_scale) if wind_scale is not None else None,
        "windSpeed": wind_speed,
        "precip": current.get("precipitation"),
        "text": text,
        "bucket": bucket,
        "pressure": current.get("pressure_msl"),
        "vis": vis_km,
        "provider": "open-meteo",
    }


async def _openmeteo_historical(lat: float, lon: float, date_yyyymmdd: str) -> dict | None:
    """Daily historical weather from Open-Meteo archive for one date."""
    try:
        day = datetime.strptime(str(date_yyyymmdd), "%Y%m%d")
    except (TypeError, ValueError):
        return None
    date_iso = day.strftime("%Y-%m-%d")
    data = await _openmeteo_get(OPEN_METEO_ARCHIVE_URL, {
        "latitude": round(float(lat), 4),
        "longitude": round(float(lon), 4),
        "start_date": date_iso,
        "end_date": date_iso,
        "hourly": (
            "temperature_2m,precipitation,weather_code,wind_speed_10m,"
            "relative_humidity_2m,pressure_msl"
        ),
        "timezone": "auto",
        "wind_speed_unit": "kmh",
    })
    if data is None:
        return None
    hourly = data.get("hourly") or {}
    temps_raw = hourly.get("temperature_2m") or []
    precs_raw = hourly.get("precipitation") or []
    codes_raw = hourly.get("weather_code") or []
    winds_raw = hourly.get("wind_speed_10m") or []
    hums_raw = hourly.get("relative_humidity_2m") or []
    press_raw = hourly.get("pressure_msl") or []

    def _floats(vals):
        out = []
        for v in vals or []:
            try:
                out.append(float(v))
            except (TypeError, ValueError):
                pass
        return out

    temps = _floats(temps_raw)
    if not temps:
        return None
    precs = _floats(precs_raw)
    hums = _floats(hums_raw)
    presses = _floats(press_raw)

    severity = {"snow": 5, "rain": 4, "fog": 3, "wind": 2, "cloudy": 1, "clear": 0, "other": 0}
    best_bucket = "clear"
    best_sev = -1
    rep_text = None
    for i, code in enumerate(codes_raw or []):
        if code is None:
            continue
        text, bucket = _wmo_weather_info(code)
        try:
            wind = float(winds_raw[i]) if i < len(winds_raw) and winds_raw[i] is not None else 0.0
        except (TypeError, ValueError):
            wind = 0.0
        if bucket in ("clear", "cloudy", "other") and wind >= OPEN_METEO_WIND_KMH:
            bucket, text = "wind", "Windy"
        sev = severity.get(bucket, 0)
        if sev > best_sev:
            best_sev, best_bucket, rep_text = sev, bucket, text
    total_precip = round(sum(precs), 2) if precs else 0.0
    if best_bucket in ("clear", "cloudy", "other") and total_precip > 0.5:
        best_bucket, rep_text = "rain", rep_text or "Precipitation"
    return {
        "tempMax": round(max(temps), 1),
        "tempMin": round(min(temps), 1),
        "humidity": round(sum(hums) / len(hums)) if hums else None,
        "precip": total_precip,
        "pressure": round(sum(presses) / len(presses), 1) if presses else None,
        "text": rep_text,
        "bucket": best_bucket,
        "provider": "open-meteo",
    }


async def _weather_now(lat: float, lon: float) -> dict | None:
    """Dispatch current weather to the active provider."""
    provider = _weather_provider()
    if provider == "qweather":
        return await _qweather_now(lat, lon)
    if provider == "open-meteo":
        return await _openmeteo_now(lat, lon)
    return None


async def _weather_historical(lat: float, lon: float, date_yyyymmdd: str) -> dict | None:
    """Dispatch historical weather to the active provider."""
    provider = _weather_provider()
    if provider == "qweather":
        loc_id = await _qweather_locationid(lat, lon)
        if not loc_id:
            return None
        return await _qweather_historical(loc_id, date_yyyymmdd)
    if provider == "open-meteo":
        return await _openmeteo_historical(lat, lon, date_yyyymmdd)
    return None


# -- Result-level cache for slow aggregate tools --------------------------------
# Wrap an entire tool's output (string) instead of caching individual SQL rows.
# Useful for tools like battery_health (1.5s on 18.6M-row positions table)
# where the underlying data changes slowly (monthly granularity).
_result_cache: dict[str, dict] = {}
_result_cache_lock = threading.Lock()
# REGRESSION-v1.2.4 (B2): per-key in-flight future so N concurrent cold
# callers coalesce into a single `fn()` execution instead of all running the
# expensive aggregate. Pattern mirrors `_qw_locid_flight_lock`.
_result_inflight: dict[str, asyncio.Task] = {}


class _UncachedResult(str):
    """A result string that must not be cached (e.g. a transient failure)."""


async def _run_and_cache(key: str, ttl: int, fn) -> str:
    """Run `fn` and store its result; always clears this task's in-flight entry."""
    try:
        result = await fn()
        if isinstance(result, _UncachedResult):
            return str(result)
        with _result_cache_lock:
            now = time.time()
            _result_cache[key] = {"data": result, "ts": now, "ttl": ttl}
            _prune_cache(_result_cache, now)
        return result
    finally:
        with _result_cache_lock:
            if _result_inflight.get(key) is asyncio.current_task():
                _result_inflight.pop(key, None)


async def _cached_result(key: str, ttl: int, fn) -> str:
    """Cache an async producer's string result for `ttl` seconds.

    Args:
        key:  cache key (must include all relevant params, e.g. f"savings:{car_id}")
        ttl:  seconds to cache
        fn:   async callable that produces the string when cache miss

    Single-flight: if multiple coroutines hit a cold key simultaneously, only
    one `fn()` runs; every caller awaits the same task and shares its result.
    BUG-G: the work runs in its own task behind a shield, so one cancelled caller
    (e.g. a dropped HTTP client) neither aborts it nor fails the other callers.
    """
    loop = asyncio.get_running_loop()
    with _result_cache_lock:
        now = time.time()
        entry = _result_cache.get(key)
        if entry and now - entry["ts"] < ttl:
            _log.debug(f"[CACHE] result hit: {key} (age {now - entry['ts']:.1f}s)")
            return entry["data"]
        inflight = _result_inflight.get(key)
        if inflight is None or inflight.done() or inflight.get_loop() is not loop:
            inflight = loop.create_task(_run_and_cache(key, ttl, fn))
            # Retrieve the exception even when every caller has gone away.
            inflight.add_done_callback(lambda t: t.cancelled() or t.exception())
            _result_inflight[key] = inflight
    return await asyncio.shield(inflight)


def _find_nearby_geofence(lat: float, lon: float) -> str | None:
    """Find nearest geofence name using cached geofence data. Returns name or None."""
    geofences = _cached_query(
        _vkey("geofences_all"),
        "SELECT name, latitude, longitude, radius FROM geofences",
        ttl=3600,
    )
    best_name = None
    best_dist = float("inf")
    # ISSUE-2: a degree of longitude shrinks with latitude (× cos(lat)). Without
    # this correction the longitude axis is judged ~18% too loose at 40°N. Scale
    # the longitude delta so the planar distance approximates true ground distance.
    cos_lat = math.cos(math.radians(lat))
    for gf in geofences:
        dlat = gf["latitude"] - lat
        dlon = (gf["longitude"] - lon) * cos_lat
        dist_sq = dlat * dlat + dlon * dlon
        # Rough degree-to-meter: 1 degree ≈ 111km, so 0.01° ≈ 1.1km
        radius_deg = (gf.get("radius") or 50) / 111_000.0
        if dist_sq <= radius_deg * radius_deg and dist_sq < best_dist:
            best_dist = dist_sq
            best_name = gf["name"]
    return best_name


def _km_to_mi(km: float | None) -> float | None:
    """Convert km to miles, handling None."""
    if km is None:
        return None
    return round(km * 0.621371, 1)


def _c_to_f(c: float | None) -> int | None:
    """Convert Celsius to Fahrenheit, handling None."""
    return round(c * 9 / 5 + 32) if c is not None else None


def _format_distance(km: float) -> str:
    """Format distance based on USE_METRIC_UNITS."""
    if USE_METRIC_UNITS:
        return f"{round(km, 1)} km"
    return f"{_km_to_mi(km)} mi"


def _format_temp(c: float | None) -> str:
    """Format temperature based on USE_METRIC_UNITS."""
    if c is None:
        return "N/A"
    if USE_METRIC_UNITS:
        return f"{round(c)}degC"
    return f"{_c_to_f(c)}degF"


def _format_efficiency(kwh: float, km: float) -> str:
    """Format energy efficiency based on USE_METRIC_UNITS."""
    if km <= 0:
        return "N/A"
    if USE_METRIC_UNITS:
        wh_per_km = kwh * 1000 / km
        return f"{round(wh_per_km, 1)} Wh/km"
    mi = km * 0.621371
    wh_per_mi = kwh * 1000 / mi
    return f"{round(wh_per_mi)} Wh/mi"


def _format_cost(kwh: float) -> str:
    """Format electricity cost based on USE_METRIC_UNITS."""
    if USE_METRIC_UNITS:
        return f"RMB{round(kwh * ELECTRICITY_RATE_RMB, 2)}"
    return f"${round(kwh * ELECTRICITY_RATE, 2)}"


def _default_electricity_rate() -> float:
    """Default price per kWh in the currency the current unit mode displays."""
    return ELECTRICITY_RATE_RMB if USE_METRIC_UNITS else ELECTRICITY_RATE


async def _live_charge_sample(car_id: int) -> dict | None:
    """Newest `charges` sample of the charge in progress, or None.

    Charge telemetry goes to `charges`; `positions` may not advance and
    `charging_processes.charge_energy_added` may stay NULL until the session
    completes. Sessions open for over 48h are treated as abandoned records.
    """
    try:
        return await _query_one_async(
            """
            /* v15:live_charge_sample */
            SELECT c.date, c.battery_level, c.ideal_battery_range_km,
                   c.charge_energy_added
            FROM (
                SELECT id FROM charging_processes
                WHERE car_id = %s AND end_date IS NULL AND start_date > %s
                ORDER BY start_date DESC LIMIT 1
            ) cp
            JOIN charges c ON c.charging_process_id = cp.id
            ORDER BY c.date DESC
            LIMIT 1
            """,
            (car_id, (_utcnow() - timedelta(hours=48)).isoformat()),
        )
    except psycopg2.Error as exc:
        if getattr(exc, "pgcode", None) in ("42P01", "42703"):
            return None
        raise


def _overlay_charge_sample(row: dict, sample: dict | None, date_key: str = "date") -> dict:
    """Return `row` with battery/range/time from `sample` when the sample is newer."""
    sample_dt = _coerce_dt(sample.get("date")) if sample else None
    if sample_dt is None or sample.get("battery_level") is None:
        return row
    row_dt = _coerce_dt(row.get(date_key))
    if row_dt is not None and row_dt >= sample_dt:
        return row
    return {
        **row,
        "battery_level": sample["battery_level"],
        "ideal_battery_range_km": sample.get("ideal_battery_range_km"),
        date_key: sample["date"],
    }


# -- TeslaMate Read Tools ------------------------------------------------------

@mcp.tool()
async def tesla_version() -> str:
    """Server version & diagnostic info — call first to confirm the build.

    Returns the running server version, Python/fastmcp versions, timezone,
    tool count, and whether the TeslaMate database is reachable. Useful for
    support, debugging, and confirming you hit the expected deployment.
    """
    _log.info("[TOOL] tesla_version called")
    # Runtime metadata
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    try:
        from importlib.metadata import version as _pkg_ver
        fastmcp_ver = _pkg_ver("fastmcp")
    except importlib.metadata.PackageNotFoundError:
        fastmcp_ver = "unknown"
    try:
        from importlib.metadata import version as _pkg_ver
        psycopg2_ver = _pkg_ver("psycopg2-binary")
    except importlib.metadata.PackageNotFoundError:
        psycopg2_ver = "unknown"

    # Count tools registered on the MCP instance
    try:
        tools = await mcp.list_tools()
        tool_count = len(tools)
    except Exception:
        # Fallback used when mcp.list_tools() raises (e.g. test envs without fastmcp).
        tool_count = 58  # fallback

    # DB health check (1-row query with tight timeout)
    db_status = "not configured"
    db_detail = ""
    if HAS_TESLAMATE:
        try:
            row = await _query_one_async("SELECT 1 AS ok, NOW() AS ts, current_database() AS db", ())
            if row and row.get("ok") == 1:
                db_status = "✅ connected"
                db_detail = f" ({row.get('db')}@{DB_HOST}:{DB_PORT}, server time {row.get('ts')})"
            else:
                db_status = "⚠️ query unexpected result"
        except Exception as e:
            db_status = f"❌ unreachable: {type(e).__name__}"

    lines = [
        f"**teslamate-mcp server**",
        "",
        f"- **Version:** `{VERSION}`",
        f"- **Source:** <https://github.com/6547709/teslamate-mcp>",
        f"- **Tools registered:** {tool_count}",
        f"- **Python:** {py_ver}",
        f"- **fastmcp:** {fastmcp_ver}",
        f"- **psycopg2-binary:** {psycopg2_ver}",
        f"- **User timezone:** {USER_TZ}",
        f"- **Units:** {'metric (km/RMB)' if USE_METRIC_UNITS else 'imperial (mi/USD)'}",
        f"- **TeslaMate DB:** {db_status}{db_detail}",
    ]
    if CAR_ID:
        lines.append(f"- **Default car_id:** {CAR_ID}")
    return "\n".join(lines)


@mcp.tool()
async def tesla_cars() -> str:
    """List all vehicles registered in TeslaMate.

    Returns each car's ID, name, model, VIN, and efficiency.
    Use the car_id with other tools to query a specific vehicle.
    """
    _log.info(f"[TOOL] tesla_cars called")
    rows = await _query_async("SELECT id, name, model, vin, efficiency FROM cars ORDER BY display_priority, id")

    if not rows:
        return "No vehicles registered in TeslaMate."

    lines = [f"**Vehicles** ({len(rows)} registered)\n"]
    for car in rows:
        cid = car.get("id")
        name = car.get("name") or "Unnamed"
        model = car.get("model") or ""
        vin = car.get("vin") or ""
        eff = car.get("efficiency")
        eff_str = f", efficiency {eff:.3f}" if eff else ""
        # Show configured battery params if available
        cfg = _CAR_PARAMS.get(cid)
        cfg_str = f", battery {cfg['kwh']}kWh / {cfg['range_km']}km" if cfg else ""
        default_str = " ⭐ default" if cid == CAR_ID else ""
        lines.append(f"- Car {cid}: {name} ({model}), VIN: ...{vin[-6:]}{eff_str}{cfg_str}{default_str}")

    return "\n".join(lines)


@mcp.tool()
async def tesla_status(car_id: int | None = None) -> str:
    """Current vehicle state -- battery, range, location, climate, odometer.

    Returns the latest position snapshot and vehicle info from TeslaMate.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_status called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # Car info rarely changes — cache for 10 minutes
    car = await _cached_query_one_async(
        _vkey("car", effective_car_id),
        "SELECT id, name, model, efficiency FROM cars WHERE id = %s LIMIT 1",
        (effective_car_id,), ttl=600,
    )

    # Single query: latest position + state + charging + software version
    combined = await _query_one_async("""
        SELECT
            p.battery_level, p.ideal_battery_range_km,
            p.is_climate_on, p.inside_temp, p.outside_temp,
            p.odometer, p.speed, p.latitude, p.longitude, p.date AS pos_date,
            s.state AS vehicle_state,
            cp.charge_energy_added, cp.duration_min AS charge_duration,
            cp.start_battery_level AS charge_start_pct,
            cp.end_battery_level AS charge_end_pct,
            cp.start_date AS charge_start, cp.end_date AS charge_end,
            u.version AS sw_version
        FROM (
            SELECT battery_level, ideal_battery_range_km,
                   is_climate_on, inside_temp, outside_temp,
                   odometer, speed, latitude, longitude, date
            FROM positions WHERE car_id = %s ORDER BY id DESC LIMIT 1
        ) p
        LEFT JOIN LATERAL (
            SELECT state FROM states WHERE car_id = %s ORDER BY id DESC LIMIT 1
        ) s ON true
        LEFT JOIN LATERAL (
            SELECT charge_energy_added, duration_min, start_battery_level,
                   end_battery_level, start_date, end_date
            FROM charging_processes WHERE car_id = %s ORDER BY start_date DESC NULLS LAST LIMIT 1
        ) cp ON true
        LEFT JOIN LATERAL (
            SELECT version FROM updates WHERE car_id = %s ORDER BY id DESC LIMIT 1
        ) u ON true
    """, (effective_car_id, effective_car_id, effective_car_id, effective_car_id))

    if not combined:
        return "No vehicle data found. Is TeslaMate running?"

    charge_sample = (
        await _live_charge_sample(effective_car_id)
        if combined.get("charge_start") and combined.get("charge_end") is None else None
    )
    combined = _overlay_charge_sample(combined, charge_sample, "pos_date")

    # Geofence lookup (lightweight — geofences table is tiny)
    geofence = None
    lat, lon = combined.get("latitude"), combined.get("longitude")
    if lat and lon:
        gf_name = await asyncio.to_thread(_find_nearby_geofence, lat, lon)
        if gf_name:
            geofence = {"name": gf_name}

    lines = []
    if car:
        name = car.get("name") or car.get("model") or "Tesla"
        model = car.get("model") or ""
        lines.append(f"**{name}** ({model})")

    if combined.get("sw_version"):
        lines.append(f"Software: {combined['sw_version']}")

    bat = combined.get("battery_level")
    if bat is not None:
        # 优先用车辆实时续航（反映电池衰减），falls back 到配置值
        ideal_km = combined.get("ideal_battery_range_km")
        if ideal_km and ideal_km > 0:
            range_km = ideal_km
        else:
            car_cfg = _get_car_config(effective_car_id)
            range_km = car_cfg["range_km"] * bat / 100
        lines.append(f"Battery: {bat}% ({_format_distance(range_km)})")

    # is_charging：要求 end_date 为空 AND start_date 在最近 48 小时内。
    # ISSUE-5: 旧的 24h 窗口会把超长目的地慢充（7kW 充满 + 排队可能 > 24h）误判为未充电。
    # 放宽到 48h，并结合最新车辆状态 state == 'charging' 双重确认（任一满足即视为充电中）。
    charge_start_dt = combined.get("charge_start")
    if charge_start_dt and charge_start_dt.tzinfo is None:
        charge_start_dt = charge_start_dt.replace(tzinfo=timezone.utc)
    _CHARGE_WINDOW_SEC = 172800  # 48h
    _recent_open_session = (
        combined.get("charge_end") is None
        and charge_start_dt is not None
        and (_utcnow() - charge_start_dt).total_seconds() < _CHARGE_WINDOW_SEC
    )
    _state_charging = (combined.get("vehicle_state") or "").lower() == "charging"
    is_charging = _recent_open_session or _state_charging
    if is_charging:
        kwh = (charge_sample or combined).get("charge_energy_added") or 0
        lines.append(f"Charging: Yes ({kwh:.1f} kWh added so far)")
    else:
        lines.append("Charging: Not charging")

    if combined.get("is_climate_on"):
        inside_t = _format_temp(combined.get("inside_temp"))
        line = "Climate: ON"
        if inside_t != "N/A":
            line += f", cabin {inside_t}"
        lines.append(line)
    else:
        inside_t = _format_temp(combined.get("inside_temp"))
        outside_t = _format_temp(combined.get("outside_temp"))
        parts = ["Climate: Off"]
        if inside_t != "N/A":
            parts.append(f"cabin {inside_t}")
        if outside_t != "N/A":
            parts.append(f"outside {outside_t}")
        lines.append(", ".join(parts))

    odo_km = combined.get("odometer")
    if odo_km:
        lines.append(f"Odometer: {_format_distance(odo_km)}")

    vehicle_state = combined.get("vehicle_state")
    speed = combined.get("speed")
    if vehicle_state == "online":
        if speed is not None and speed > 0:
            state_display = "Driving"
        else:
            state_display = "Parked"
    elif vehicle_state == "offline":
        state_display = "Offline"
    elif vehicle_state == "asleep":
        state_display = "Asleep"
    else:
        state_display = "Unknown"
    lines.append(f"State: {state_display}")

    if geofence and geofence.get("name"):
        lines.append(f"Location: {geofence['name']}")
    else:
        if lat is not None and lon is not None:
            lines.append(f"Location: {lat:.4f}, {lon:.4f}")
        else:
            lines.append("Location: unknown")

    lines.append(f"Last update: {_format_dt(combined.get('pos_date'))}")

    if combined.get("charge_end"):
        kwh = combined.get("charge_energy_added") or 0
        dur = combined.get("charge_duration") or 0
        start_bat = combined.get("charge_start_pct") or "?"
        end_bat = combined.get("charge_end_pct") or "?"
        lines.append(
            f"Last charge: {kwh:.1f} kWh in {dur} min ({start_bat}% -> {end_bat}%)"
        )

    return "\n".join(lines) if lines else "No vehicle data found. Is TeslaMate running?"


@mcp.tool()
async def tesla_charging_history(days: int = 30, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Charging sessions over the last N days.

    Shows energy added, duration, battery range, and location for each session.

    Args:
        days: Number of days to look back (default: 30, max: ~10 years)
        start_date: Filter charging from this date (YYYY-MM-DD), overrides days param
        end_date: Filter charging until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_charging_history called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    cutoff = date_from_dt.isoformat() if date_from_dt else _cutoff_from_days(days).isoformat()
    end_boundary = date_to_dt.isoformat() if date_to_dt else None
    # #15: 用 cp.address_id 直接 JOIN（TeslaMate 自动填充），替代原来的 LATERAL 坐标近邻扫描
    rows = await _query_async(
        f"""
        SELECT cp.start_date, cp.end_date,
               cp.charge_energy_added, cp.duration_min,
               cp.start_battery_level, cp.end_battery_level,
               cp.cost,
               COALESCE(gf.name, a.display_name) AS location
        FROM charging_processes cp
        LEFT JOIN geofences gf ON cp.geofence_id = gf.id
        LEFT JOIN addresses a ON cp.address_id = a.id
        WHERE cp.car_id = %s AND cp.start_date >= %s AND (cp.start_date < %s OR %s IS NULL) AND cp.end_date IS NOT NULL
        ORDER BY cp.start_date DESC
        {_limit_sql(LIMIT_CHARGING)}
    """,
        (effective_car_id, cutoff, end_boundary, end_boundary),
    )

    date_range = f"{start_date or 'last ' + str(days) + ' days'} to {end_date or 'today'}"
    if not rows:
        return f"No charging sessions ({date_range})."

    lines = [f"**Charging History** ({date_range}, {len(rows)} sessions)\n"]
    total_kwh = 0.0
    total_cost = 0.0
    for r in rows:
        kwh = r.get("charge_energy_added") or 0
        total_kwh += kwh
        cost = r.get("cost") or 0
        total_cost += cost
        dur = r.get("duration_min") or 0
        start_pct = r.get("start_battery_level", "?")
        end_pct = r.get("end_battery_level", "?")
        loc = r.get("location") or "Unknown"
        date_str = _format_dt(r.get("start_date"))
        cost_str = f" (RMB{cost:.2f})" if cost else ""
        lines.append(
            f"- {date_str}: {kwh:.1f} kWh, {dur} min, {start_pct}% -> {end_pct}%, {loc}{cost_str}"
        )

    cost_note = f", total RMB{total_cost:.2f}" if total_cost > 0 else ""
    lines.append(f"\n**Total:** {total_kwh:.1f} kWh across {len(rows)} sessions{cost_note}")
    if LIMIT_CHARGING > 0 and len(rows) >= LIMIT_CHARGING:
        lines.append(f"\n⚠ Results capped at {LIMIT_CHARGING} rows. Increase TESLA_LIMIT_CHARGING or set to -1 for all data.")
    return "\n".join(lines)


@mcp.tool()
async def tesla_charges(
    days: int = 30,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 50,
    car_id: int | None = None,
) -> str:
    """Detailed charging sessions with location, energy, cost breakdown.

    Unlike tesla_charging_history which summarizes by process, this returns
    granular charging session data.

    Args:
        days: Number of days to look back (default: 30)
        start_date: Filter from date (YYYY-MM-DD)
        end_date: Filter until date (YYYY-MM-DD)
        limit: Maximum sessions to return (default: 50, -1 for all)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_charges called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    if days <= 0 or days > MAX_LOOKBACK_DAYS:
        return f"❌ days must be between 1 and {MAX_LOOKBACK_DAYS}"
    # #12: 避免超大 limit 拖死数据库；-1 表示"所有"保留
    if limit != -1 and (limit <= 0 or limit > 1000):
        return "❌ limit must be between 1 and 1000 (use -1 for all)"

    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    cutoff = date_from_dt.isoformat() if date_from_dt else _cutoff_from_days(days).isoformat()
    end_boundary = date_to_dt.isoformat() if date_to_dt else None
    limit_sql = "" if limit < 0 else f"LIMIT {limit}"

    rows = await _query_async(
        f"""
        SELECT
            cp.id AS session_id,
            cp.start_date, cp.end_date,
            cp.charge_energy_added, cp.charge_energy_used,
            cp.duration_min,
            cp.start_battery_level, cp.end_battery_level,
            cp.cost,
            COALESCE(gf.name, addr.display_name) AS location,
            addr.city, addr.country
        FROM charging_processes cp
        LEFT JOIN geofences gf ON cp.geofence_id = gf.id
        LEFT JOIN addresses addr ON cp.address_id = addr.id
        WHERE cp.car_id = %s
          AND cp.start_date >= %s
          AND (cp.start_date < %s OR %s IS NULL)
          AND cp.end_date IS NOT NULL
        ORDER BY cp.start_date DESC
        {limit_sql}
    """,
        (effective_car_id, cutoff, end_boundary, end_boundary),
    )

    if not rows:
        return f"No charging sessions found."

    lines = [f"**Charging Sessions** ({len(rows)} sessions)\n"]
    for r in rows:
        date_str = _format_dt(r.get("start_date"))
        end_str = _format_dt(r.get("end_date")) if r.get("end_date") else "In progress"
        kwh_added = r.get("charge_energy_added") or 0
        kwh_used = r.get("charge_energy_used") or 0
        dur = r.get("duration_min") or 0
        start_pct = r.get("start_battery_level") or "?"
        end_pct = r.get("end_battery_level") or "?"
        loc = r.get("location") or "Unknown"
        city = r.get("city") or ""
        cost = r.get("cost")
        cost_str = f", RMB{cost:.2f}" if cost else ""

        lines.append(
            f"- #{r.get('session_id', '?')} {date_str} -> {end_str}\n"
            f"  {kwh_added:.1f} kWh added ({start_pct}% -> {end_pct}%), "
            f"{dur} min{cost_str}\n"
            f"  Location: {loc}{f' ({city})' if city else ''}"
        )

    return "\n".join(lines)


@mcp.tool()
async def tesla_drives(days: int = 30, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Recent drives -- distance, duration, efficiency, start/end locations.

    Shows driving activity with energy consumption.

    Args:
        days: Number of days to look back from today (default: 30, max: 3650/10years)
        start_date: Filter drives from this date (YYYY-MM-DD), overrides days param
        end_date: Filter drives until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_drives called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    # Validate date parameters
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    rows = await _query_async(
        f"""
        SELECT d.id AS drive_id, d.start_date, d.end_date,
               d.distance, d.duration_min,
               d.start_ideal_range_km, d.end_ideal_range_km,
               d.outside_temp_avg,
               sa.display_name AS start_location,
               ea.display_name AS end_location
        FROM drives d
        LEFT JOIN addresses sa ON d.start_address_id = sa.id
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        WHERE d.car_id = %s AND d.start_date >= %s AND d.start_date < %s
        ORDER BY d.start_date DESC
        {_limit_sql(LIMIT_DRIVES)}
    """,
        (effective_car_id, date_from_dt.isoformat() if date_from_dt else None, date_to_dt.isoformat() if date_to_dt else None,),
    )

    date_range = f"{start_date}" if start_date else f"last {days} days"
    if end_date:
        date_range = f"{start_date or 'start'} to {end_date}"
    if not rows:
        return f"No drives recorded ({date_range})."

    # Issue-3: when user passes an oversized days (e.g. 10000) and we hit the
    # row cap, "last 10000 days" is misleading. Show the ACTUAL window covered
    # by the returned rows instead. Only activate when the gap is meaningful.
    if not start_date and not end_date and rows:
        first_date = rows[-1].get("start_date")  # ORDER BY start_date DESC → last is oldest
        last_date  = rows[0].get("start_date")
        if first_date and last_date and hasattr(last_date, "day"):
            actual_days = (last_date - first_date).days + 1
            # Only rewrite header when requested window is significantly larger
            # than actual data (avoids noise for typical 30-day calls).
            # REGRESSION-v1.2.4: skip this rewrite entirely when days=None
            # ("all time") — there's no requested window to compare against.
            if days is not None and actual_days < days * 0.9:
                actual_first = _format_dt(first_date)[:10]
                actual_last  = _format_dt(last_date)[:10]
                date_range = f"{actual_first} → {actual_last}, {actual_days} days of data"

    lines = [f"**Drives** ({date_range}, {len(rows)} trips)\n"]
    total_km = 0.0
    total_kwh = 0.0     # 净能耗（允许为负，反映回收大于消耗）
    total_min = 0
    excluded_energy = 0  # BUG-B: count drives without complete range telemetry
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    for r in rows:
        dist_km = r.get("distance") or 0
        total_km += dist_km
        dur = r.get("duration_min") or 0
        total_min += dur
        start = r.get("start_location") or "?"
        end = r.get("end_location") or "?"
        date_str = _format_dt(r.get("start_date"))
        range_start = r.get("start_ideal_range_km")
        range_end = r.get("end_ideal_range_km")
        # BUG-B fix: do not coerce NULL to 0 — that produced huge false energy
        # when one endpoint was missing (e.g., start=400, end=NULL).
        # Skip energy calc but still count distance/time/duration.
        if range_start is None or range_end is None:
            excluded_energy += 1
            kwh = 0.0
            eff_str = ""
            lines.append(f"- #{r.get('drive_id', '?')} {date_str}: {_format_distance(dist_km)}, {dur} min, {start} -> {end}{eff_str}")
            continue
        # 允许为负：下坡/制动能量回收会让 range_end > range_start
        kwh = (range_start - range_end) * kwh_per_km
        total_kwh += kwh

        # 单次能耗显示
        if dist_km > 0 and kwh > 0:
            eff_str = ", " + _format_efficiency(kwh, dist_km) + f" ({kwh:.1f} kWh)"
        elif dist_km > 0 and kwh < 0:
            eff_str = f", ↻{abs(kwh):.1f} kWh 回收"
        else:
            eff_str = ""

        lines.append(f"- #{r.get('drive_id', '?')} {date_str}: {_format_distance(dist_km)}, {dur} min, {start} -> {end}{eff_str}")

    avg_eff = ""
    if total_km > 0 and total_kwh > 0:
        avg_eff = f", avg {_format_efficiency(total_kwh, total_km)}"
    elif total_km > 0 and total_kwh < 0:
        avg_eff = f"（净回收 {abs(total_kwh):.1f} kWh）"
    lines.append(
        f"\n**Total:** {_format_distance(total_km)}, {total_kwh:.1f} kWh, "
        f"{total_min} min across {len(rows)} trips{avg_eff}"
    )
    if LIMIT_DRIVES > 0 and len(rows) >= LIMIT_DRIVES:
        lines.append(f"\n⚠ Results capped at {LIMIT_DRIVES} rows. Increase TESLA_LIMIT_DRIVES or set to -1 for all data.")
    if excluded_energy > 0:
        lines.append(f"\n⚠ {excluded_energy} trips had incomplete range telemetry and were excluded from energy totals.")
    if total_kwh != 0:
        lines.append("\n*注：单次能耗基于续航差值估算。↻ 表示能量回收大于消耗。*")
    return "\n".join(lines)


def _calculate_driving_score(rows: list) -> tuple[float, int, list]:
    """Calculate driving score from rows of drive data.

    Returns: (safety_score, total_deduct, details)

    阈值调整说明（2026-04-21 更新）：
    - 加速 100 kW：Tesla Model 3P 起步常达 100-200 kW，之前 50 kW 太严
    - 刹车 -50 kW：市区日常 -30 kW 很常见，-50 kW 才算急刹
    - 速度 135 km/h：高速公路合规 120，放宽到 135 留出缓冲
    - 扣分乘数 ×5（之前 ×10）：避免一次违规就掉 20 分
    """
    if not rows:
        return 100.0, 0, []

    POWER_ACCEL_THRESHOLD = 100  # kW (was 50)
    POWER_BRAKE_THRESHOLD = -50  # kW (was -30)
    SPEED_THRESHOLD_KMH = 135    # km/h (was 130)
    DEDUCT_MULTIPLIER = 5        # 评分扣分乘数 (was 10)

    total_deduct = 0
    details = []

    for r in rows:
        power_max = r.get("power_max") or 0
        power_min = r.get("power_min") or 0
        speed_max = r.get("speed_max") or 0

        if power_max > POWER_ACCEL_THRESHOLD:
            deduct = min(5, round((power_max - POWER_ACCEL_THRESHOLD) / 10))
            total_deduct += deduct
            details.append(f"hard accel ({power_max:.0f} kW)")

        if power_min < POWER_BRAKE_THRESHOLD:
            deduct = min(5, round((abs(power_min) - abs(POWER_BRAKE_THRESHOLD)) / 10))
            total_deduct += deduct
            details.append(f"hard brake ({power_min:.0f} kW)")

        if speed_max > SPEED_THRESHOLD_KMH:
            deduct = min(3, round((speed_max - SPEED_THRESHOLD_KMH) / 20))
            total_deduct += deduct
            details.append(f"high speed ({speed_max:.0f} km/h)")

    num_drives = len(rows)
    avg_deduct = total_deduct / (num_drives or 1)
    safety_score = max(0, 100 - avg_deduct * DEDUCT_MULTIPLIER)

    return safety_score, total_deduct, details


def _query_drives(start_utc: datetime, end_utc: datetime, car_id: int | None = None) -> list:
    """Query drives within date range (UTC)."""
    effective_car_id = car_id if car_id is not None else CAR_ID
    return _query(
        """
        SELECT d.distance, d.duration_min, d.power_max, d.power_min,
               d.speed_max, d.start_date
        FROM drives d
        WHERE d.car_id = %s AND d.distance > 0
          AND d.start_date >= %s AND d.start_date < %s
        ORDER BY d.start_date DESC
        """,
        (effective_car_id, start_utc.isoformat(), end_utc.isoformat()),
    )


def _format_driving_score_output(label: str, safety_score: float, avg_deduct: float, total_deduct: int, num_drives: int, details: list) -> str:
    """Format driving score output in Chinese."""
    lines = [f"**Driving Score -- {label}**\n"]
    lines.append(f"驾驶安全评分: {safety_score:.1f}/100（平均每次驾驶扣{avg_deduct:.1f}分）")
    lines.append(f"总违章积分: {total_deduct}分（{num_drives}次驾驶）")
    if details:
        lines.append(f"违规事件: {', '.join(details[:5])}")
    lines.append(f"驾驶次数: {num_drives}")
    return "\n".join(lines)


@mcp.tool()
async def tesla_driving_score(
    period: str = "recent_n",
    n: int | None = None,
    days: int | None = None,
    year: int | None = None,
    start_month: int | None = None,
    end_month: int | None = None,
    month: int | None = None,
    car_id: int | None = None,
) -> str:
    """Driving score based on acceleration, braking, and speed habits.

    Args:
        period: "recent_n" | "days" | "monthly" | "months"
        n: Number of recent drives (period="recent_n")
        days: Number of recent days (period="days")
        year: Year for monthly/months period (e.g. 2024)
        start_month: Start month (period="months", 1-12)
        end_month: End month (period="months", 1-12)
        month: Month (period="monthly", 1-12)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_driving_score called with period={period}")
    effective_car_id = car_id if car_id is not None else CAR_ID

    # ISSUE-1: validate numeric inputs up front (negative / zero / oversized).
    try:
        if days is not None:
            days = _validate_days(days)
        if n is not None and (not isinstance(n, int) or n <= 0 or n > 100000):
            raise ValueError(f"n must be a positive integer <= 100000, got {n!r}.")
        if month is not None and (month < 1 or month > 12):
            raise ValueError(f"month must be between 1 and 12, got {month}.")
        if start_month is not None and (start_month < 1 or start_month > 12):
            raise ValueError(f"start_month must be between 1 and 12, got {start_month}.")
        if end_month is not None and (end_month < 1 or end_month > 12):
            raise ValueError(f"end_month must be between 1 and 12, got {end_month}.")
    except ValueError as e:
        return f"❌ {e}"

    # OPT-3: cache 5min — per-period key includes all params that affect the result.
    return await _cached_result(
        _vkey("driving_score", effective_car_id, period, days, n, year, month, start_month, end_month),
        ttl=300,
        fn=lambda: _driving_score_compute(
            effective_car_id, period, days, n, year, month, start_month, end_month),
    )


async def _driving_score_compute(effective_car_id, period, days, n, year, month,
                                 start_month, end_month):

    if period == "recent_n":
        n = n or 10
        rows = await _query_async(
            """
            SELECT d.distance, d.duration_min, d.power_max, d.power_min,
                   d.speed_max, d.start_date
            FROM drives d
            WHERE d.car_id = %s AND d.distance > 0
            ORDER BY d.start_date DESC LIMIT %s
            """,
            (effective_car_id, n),
        )
        if not rows:
            return f"No drives found for last {n} drives."
        safety_score, total_deduct, details = _calculate_driving_score(rows)
        num_drives = len(rows)
        avg_deduct = total_deduct / (num_drives or 1)
        label = f"last {num_drives} drives"
        return _format_driving_score_output(label, safety_score, avg_deduct, total_deduct, num_drives, details)

    elif period == "days":
        days_val = days or 1
        # Calculate date range in USER_TZ, then convert to UTC
        today_local = _utcnow().astimezone(USER_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        end_local = today_local + timedelta(days=1)
        start_local = today_local - timedelta(days=days_val - 1)

        end_utc = end_local.astimezone(timezone.utc)
        start_utc = start_local.astimezone(timezone.utc)

        rows = await asyncio.to_thread(
            _query_drives,
            start_utc,
            end_utc,
            effective_car_id
        )
        if not rows:
            return f"No drives found for last {days_val} days."

        safety_score, total_deduct, details = _calculate_driving_score(rows)
        num_drives = len(rows)
        avg_deduct = total_deduct / (num_drives or 1)
        label = f"last {days_val} days"
        return _format_driving_score_output(label, safety_score, avg_deduct, total_deduct, num_drives, details)

    elif period == "monthly":
        if not year or not month:
            return "year and month are required for monthly period"
        if month < 1 or month > 12:
            return "month must be between 1 and 12"

        # Calculate date range in USER_TZ, then convert to UTC
        start_local = datetime(year, month, 1, tzinfo=USER_TZ)
        if month == 12:
            end_local = datetime(year + 1, 1, 1, tzinfo=USER_TZ)
        else:
            end_local = datetime(year, month + 1, 1, tzinfo=USER_TZ)

        rows = await asyncio.to_thread(
            _query_drives,
            start_local.astimezone(timezone.utc),
            end_local.astimezone(timezone.utc),
            effective_car_id
        )
        if not rows:
            return f"No drives found for {year}-{month:02d}."

        safety_score, total_deduct, details = _calculate_driving_score(rows)
        num_drives = len(rows)
        avg_deduct = total_deduct / (num_drives or 1)
        label = f"{year}-{month:02d}"
        return _format_driving_score_output(label, safety_score, avg_deduct, total_deduct, num_drives, details)

    elif period == "months":
        if not year or start_month is None or end_month is None:
            return "year, start_month, and end_month are required for months period"
        if start_month < 1 or start_month > 12 or end_month < 1 or end_month > 12:
            return "month must be between 1 and 12"
        if start_month > end_month:
            return "start_month must be <= end_month"

        # Single query for the entire range, then split by month in Python
        range_start_local = datetime(year, start_month, 1, tzinfo=USER_TZ)
        if end_month == 12:
            range_end_local = datetime(year + 1, 1, 1, tzinfo=USER_TZ)
        else:
            range_end_local = datetime(year, end_month + 1, 1, tzinfo=USER_TZ)

        all_rows = await asyncio.to_thread(
            _query_drives,
            range_start_local.astimezone(timezone.utc),
            range_end_local.astimezone(timezone.utc),
            effective_car_id
        )

        # Group rows by month (using start_date in user timezone)
        monthly_rows = defaultdict(list)
        for r in all_rows:
            sd = r.get("start_date")
            if sd:
                # DB timestamps are naive UTC; astimezone() on a naive value would
                # read them in the host's timezone instead.
                local_dt = _coerce_dt(sd).astimezone(USER_TZ)
                monthly_rows[local_dt.month].append(r)

        outputs = []
        for m in range(start_month, end_month + 1):
            rows = monthly_rows.get(m, [])
            if rows:
                safety_score, total_deduct, details = _calculate_driving_score(rows)
                num_drives = len(rows)
                avg_deduct = total_deduct / (num_drives or 1)
                label = f"{year}-{m:02d}"
                outputs.append(_format_driving_score_output(label, safety_score, avg_deduct, total_deduct, num_drives, details))
            else:
                outputs.append(f"**Driving Score -- {year}-{m:02d}**\n无驾驶数据")

        return "\n\n".join(outputs)

    else:
        return "❌ period must be 'recent_n', 'days', 'monthly', or 'months'"


# -- Trip Classification Logic -----------------------------------------------

TRIP_THRESHOLD_KM = 100  # drives longer than this = "long_trip"
COMMUTE_MIN_DIST_KM = 1.0  # minimal distance to be considered a commute
COMMUTE_PAIRS = [
    ("home", "work"),
    ("work", "home"),
]

# PERF-1: keyword lists hoisted to module scope and pre-lowercased once, instead
# of rebuilding + re-lowercasing on every _classify_trip call (called 1000s of
# times inside tesla_trip_categories). Stored as tuples (immutable, slightly
# faster iteration). Also reused by PERF-4 to push filtering down into SQL.
_SHOPPING_KEYWORDS = tuple(k.lower() for k in [
    # 英文
    "mall", "store", "shop", "market", "supermarket", "grocery",
    # 中文通用
    "商场", "购物", "超市", "百货", "奥特莱斯", "菜市场", "便利店", "购物中心",
    # 常见品牌
    "万达", "银泰", "龙湖", "天街", "华润万家", "家乐福", "沃尔玛", "盒马",
    "永辉", "万象城", "SKP", "印象城", "爱琴海", "环宇城",
])
_LEISURE_KEYWORDS = tuple(k.lower() for k in [
    # 英文
    "park", "beach", "restaurant", "cafe", "movie", "gym", "playground",
    # 中文通用
    "公园", "景区", "体育", "健身", "运动",
    # 餐饮
    "餐厅", "饭店", "火锅", "烧烤", "咖啡", "茶馆", "酒吧", "夜市",
    # 娱乐
    "电影院", "影城", "KTV", "游乐", "博物馆", "图书馆", "游泳",
    # 旅游住宿
    "温泉", "民宿", "酒店",
])

# Simple in-memory cache for routine locations
# Key: car_id, Value: (dict of ids, timestamp)
ROUTINE_CACHE = {}
ROUTINE_CACHE_TTL = 3600  # 1 hour — previously 24h was too stale when user's routine changes
ROUTINE_CACHE_MAX = int(os.environ.get("TESLA_ROUTINE_CACHE_MAX", "256"))  # REGRESSION-v1.2.4 (B10): bound the dict
_routine_cache_lock = threading.Lock()


def _routine_cache_prune(now: float) -> None:
    """REGRESSION-v1.2.4 (B10): evict expired entries and cap the dict size.

    Previously, ROUTINE_CACHE grew unbounded: every distinct car_id ever queried
    stayed in memory forever (its TTL only gated READS, not eviction). Over weeks
    of operation in a multi-tenant deployment this leaked linearly. Now we drop
    expired entries on every write and FIFO-evict the oldest if still over cap.
    Caller must hold `_routine_cache_lock`.
    """
    expired = [cid for cid, (_, ts) in ROUTINE_CACHE.items()
               if now - ts >= ROUTINE_CACHE_TTL]
    for cid in expired:
        ROUTINE_CACHE.pop(cid, None)
    if len(ROUTINE_CACHE) > ROUTINE_CACHE_MAX:
        for cid in list(ROUTINE_CACHE.keys())[: len(ROUTINE_CACHE) - ROUTINE_CACHE_MAX]:
            ROUTINE_CACHE.pop(cid, None)


def _get_routine_locations(car_id: int) -> dict:
    """Identify top 2 most frequent address IDs for a car as routine locations (Home/Work).

    Thread-safe: ROUTINE_CACHE access is protected by _routine_cache_lock.
    The DB query runs outside the lock to avoid blocking concurrent readers.
    """
    now = time.time()
    with _routine_cache_lock:
        entry = ROUTINE_CACHE.get(car_id)
        if entry is not None:
            ids, ts = entry
            if now - ts < ROUTINE_CACHE_TTL:
                return ids
        # Opportunistic prune while we hold the lock — REGRESSION-v1.2.4 (B10).
        _routine_cache_prune(now)

    # Find Top 3 most frequent start and end address IDs combined
    rows = _query(
        """
        SELECT addr_id, COUNT(*) as frequency
        FROM (
            SELECT start_address_id as addr_id FROM drives WHERE car_id = %s
            UNION ALL
            SELECT end_address_id as addr_id FROM drives WHERE car_id = %s
        ) sub
        WHERE addr_id IS NOT NULL
        GROUP BY addr_id
        ORDER BY frequency DESC
        LIMIT 3
        """,
        (car_id, car_id),
    )

    ids = {"home_id": None, "work_id": None}
    if len(rows) >= 1:
        ids["home_id"] = rows[0]["addr_id"]
    if len(rows) >= 2:
        ids["work_id"] = rows[1]["addr_id"]

    with _routine_cache_lock:
        ROUTINE_CACHE[car_id] = (ids, now)
        _routine_cache_prune(now)
    return ids


def _classify_trip(
    start_geofence: str | None,
    end_geofence: str | None,
    distance_km: float,
    start_addr_id: int | None = None,
    end_addr_id: int | None = None,
    routine_ids: dict | None = None,
) -> str:
    """Classify a trip based on geofence names, distance, or frequent address IDs."""
    start = (start_geofence or "").lower()
    end = (end_geofence or "").lower()

    # Long trip check first
    if distance_km > TRIP_THRESHOLD_KM:
        return "long_trip"

    # 1. Explicit keyword-based commute detection (Priority 1: User defined)
    for home_key, work_key in COMMUTE_PAIRS:
        if (home_key in start and work_key in end) or (home_key in end and work_key in start):
            return "commute"

    # 2. Heuristic ID-based commute detection (Priority 2: Frequency learned)
    if routine_ids and start_addr_id and end_addr_id and distance_km >= COMMUTE_MIN_DIST_KM:
        h_id = routine_ids.get("home_id")
        w_id = routine_ids.get("work_id")
        if (start_addr_id == h_id and end_addr_id == w_id) or (start_addr_id == w_id and end_addr_id == h_id):
            return "commute"

    # Shopping keywords（含中文及常见品牌）— PERF-1: pre-lowered module constant
    if any(kw in start or kw in end for kw in _SHOPPING_KEYWORDS):
        return "shopping"

    # Leisure keywords（含中文：休闲 / 餐饮 / 运动 / 旅游 / 娱乐）— PERF-1
    if any(kw in start or kw in end for kw in _LEISURE_KEYWORDS):
        return "leisure"

    return "other"


@mcp.tool()
async def tesla_trips_by_category(category: str = "commute", limit: int = 20, days: int | None = None, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Get trips filtered by category.

    Args:
        category: "commute", "shopping", "leisure", "long_trip", or "other"
        limit: Max trips to return (default: 20)
        days: Number of days to look back from today (default: all time if days/start_date not set)
        start_date: Filter drives from this date (YYYY-MM-DD), overrides days param
        end_date: Filter drives until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_trips_by_category called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # Validate date parameters
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days (None = all time, allowed)
        if start_date:
            start_dt = _parse_date(start_date)
        elif days:
            start_dt = _cutoff_from_days(days)
        else:
            start_dt = datetime(2000, 1, 1, tzinfo=timezone.utc)  # All time by default

        end_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    date_range = f"{start_date or ('last ' + str(days) + ' days' if days else 'all time')} to {end_date or 'today'}"
    start_iso = start_dt.isoformat() if start_dt else None
    end_iso = end_dt.isoformat() if end_dt else None

    routine_ids = await asyncio.to_thread(
        _get_routine_locations,
        effective_car_id
    )
    classified: list[dict] = []

    # #17: 对可以 SQL 直接过滤的类别走快路径（long_trip / commute），避免 Python 端漏捡数据
    if category == "long_trip":
        # long_trip 定义：distance > TRIP_THRESHOLD_KM (100)
        rows = await _query_async(
            """
            SELECT d.start_date, d.distance, d.duration_min,
                   d.start_address_id, d.end_address_id,
                   sa.display_name AS start_location,
                   ea.display_name AS end_location
            FROM drives d
            LEFT JOIN addresses sa ON d.start_address_id = sa.id
            LEFT JOIN addresses ea ON d.end_address_id = ea.id
            WHERE d.car_id = %s AND d.distance > %s
              AND d.start_date >= %s AND d.start_date < %s
            ORDER BY d.start_date DESC LIMIT %s
            """,
            (effective_car_id, TRIP_THRESHOLD_KM, start_iso, end_iso, limit),
        )
        classified = list(rows)
    elif category == "commute" and routine_ids.get("home_id") and routine_ids.get("work_id"):
        # commute 定义：home_id ↔ work_id 往返 AND distance >= COMMUTE_MIN_DIST_KM AND distance <= TRIP_THRESHOLD_KM
        h_id = routine_ids["home_id"]
        w_id = routine_ids["work_id"]
        rows = await _query_async(
            """
            SELECT d.start_date, d.distance, d.duration_min,
                   d.start_address_id, d.end_address_id,
                   sa.display_name AS start_location,
                   ea.display_name AS end_location
            FROM drives d
            LEFT JOIN addresses sa ON d.start_address_id = sa.id
            LEFT JOIN addresses ea ON d.end_address_id = ea.id
            WHERE d.car_id = %s AND d.distance >= %s AND d.distance <= %s
              AND d.start_date >= %s AND d.start_date < %s
              AND (
                  (d.start_address_id = %s AND d.end_address_id = %s)
                  OR (d.start_address_id = %s AND d.end_address_id = %s)
              )
            ORDER BY d.start_date DESC LIMIT %s
            """,
            (effective_car_id, COMMUTE_MIN_DIST_KM, TRIP_THRESHOLD_KM,
             start_iso, end_iso,
             h_id, w_id, w_id, h_id,
             limit),
        )
        classified = list(rows)
    elif category in ("shopping", "leisure"):
        # PERF-4: push keyword filtering down into SQL using ILIKE ANY(ARRAY[...]).
        # We pre-filter drives whose start/end address contains a category keyword,
        # then still run _classify_trip to honour precedence (long_trip/commute win).
        # This shrinks the candidate set from potentially the whole table to just
        # keyword-matching rows, eliminating the multi-batch Python scan.
        kw_list = _SHOPPING_KEYWORDS if category == "shopping" else _LEISURE_KEYWORDS
        like_patterns = [f"%{kw}%" for kw in kw_list]
        rows = await _query_async(
            """
            SELECT d.start_date, d.distance, d.duration_min,
                   d.start_address_id, d.end_address_id,
                   sa.display_name AS start_location,
                   ea.display_name AS end_location
            FROM drives d
            LEFT JOIN addresses sa ON d.start_address_id = sa.id
            LEFT JOIN addresses ea ON d.end_address_id = ea.id
            WHERE d.car_id = %s AND d.distance > 0
              AND d.start_date >= %s AND d.start_date < %s
              AND (
                  sa.display_name ILIKE ANY(%s)
                  OR ea.display_name ILIKE ANY(%s)
              )
            ORDER BY d.start_date DESC
            LIMIT %s
            """,
            (effective_car_id, start_iso, end_iso, like_patterns, like_patterns,
             max(limit * 5, 100)),
        )
        for r in rows:
            cat = _classify_trip(
                r.get("start_location"),
                r.get("end_location"),
                r.get("distance") or 0,
                start_addr_id=r.get("start_address_id"),
                end_addr_id=r.get("end_address_id"),
                routine_ids=routine_ids,
            )
            if cat == category:
                classified.append(r)
                if len(classified) >= limit:
                    break
    else:
        # 其他类别（other / commute 但没识别出 routine）：循环拉取
        # 避免 limit*5 预拉时类别分布不均导致漏数据
        MAX_SCAN = min(max(limit * 50, 500), 2000)
        BATCH = max(limit * 5, 100)
        offset = 0
        while len(classified) < limit and offset < MAX_SCAN:
            batch = await _query_async(
                """
                SELECT d.start_date, d.distance, d.duration_min,
                       d.start_address_id, d.end_address_id,
                       sa.display_name AS start_location,
                       ea.display_name AS end_location
                FROM drives d
                LEFT JOIN addresses sa ON d.start_address_id = sa.id
                LEFT JOIN addresses ea ON d.end_address_id = ea.id
                WHERE d.car_id = %s AND d.distance > 0
                  AND d.start_date >= %s AND d.start_date < %s
                ORDER BY d.start_date DESC LIMIT %s OFFSET %s
                """,
                (effective_car_id, start_iso, end_iso, BATCH, offset),
            )
            if not batch:
                break
            for r in batch:
                cat = _classify_trip(
                    r.get("start_location"),
                    r.get("end_location"),
                    r.get("distance") or 0,
                    start_addr_id=r.get("start_address_id"),
                    end_addr_id=r.get("end_address_id"),
                    routine_ids=routine_ids,
                )
                if cat == category:
                    classified.append(r)
                    if len(classified) >= limit:
                        break
            offset += BATCH

    if not classified:
        return f"No {category} trips found ({date_range})."

    lines = [f"**{category.upper()} Trips** ({len(classified)} results, {date_range})\n"]
    for r in classified:
        date = _format_dt(r.get("start_date"))
        dist_km = r.get("distance") or 0
        dur = r.get("duration_min") or 0
        start = r.get("start_location") or "?"
        end = r.get("end_location") or "?"
        lines.append(f"- {date}: {_format_distance(dist_km)}, {dur} min, {start} -> {end}")
    return "\n".join(lines)


@mcp.tool()
async def tesla_trip_categories(car_id: int | None = None) -> str:
    """Show count of trips by category for recent drives.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_trip_categories called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    rows = await _query_async(
        f"""
        SELECT d.distance,
               d.start_address_id, d.end_address_id,
               sa.display_name AS start_location,
               ea.display_name AS end_location
        FROM drives d
        LEFT JOIN addresses sa ON d.start_address_id = sa.id
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        WHERE d.car_id = %s AND d.distance > 0
        ORDER BY d.start_date DESC
        {_limit_sql(LIMIT_TRIP_CATEGORIES)}
        """,
        (effective_car_id,),
    )

    routine_ids = await asyncio.to_thread(
        _get_routine_locations,
        effective_car_id
    )
    counts = {"commute": 0, "shopping": 0, "leisure": 0, "long_trip": 0, "other": 0}
    for r in rows:
        cat = _classify_trip(
            r.get("start_location"),
            r.get("end_location"),
            r.get("distance") or 0,
            start_addr_id=r.get("start_address_id"),
            end_addr_id=r.get("end_address_id"),
            routine_ids=routine_ids,
        )
        counts[cat] += 1

    total = sum(counts.values())
    cap_note = f" (last {len(rows)} drives)" if LIMIT_TRIP_CATEGORIES > 0 and len(rows) >= LIMIT_TRIP_CATEGORIES else f" ({len(rows)} drives)"
    lines = [f"**Trip Categories**{cap_note}\n"]
    for cat, cnt in sorted(counts.items(), key=lambda x: -x[1]):
        pct = round(cnt / total * 100) if total > 0 else 0
        lines.append(f"- {cat}: {cnt} ({pct}%)")
    return "\n".join(lines)


@mcp.tool()
async def tesla_battery_health(car_id: int | None = None) -> str:
    """Battery degradation trend -- range at 100% charge over time.

    Shows monthly snapshots of ideal range when battery is at 100%.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_battery_health called")
    effective_car_id = car_id if car_id is not None else CAR_ID

    # PERF: cache 1h — degradation moves at month-granularity, no need to recompute often.
    return await _cached_result(
        _vkey("bh", effective_car_id),
        ttl=3600,
        fn=lambda: _battery_health_compute(effective_car_id),
    )


async def _battery_health_compute(effective_car_id: int) -> str:
    # NOTE: tried two-stage CTE (day → month) but PG optimizer treats it as
    # equivalent plan when no covering index exists; same ~1.5s. Keeping the
    # simple form. The 1h result-cache above takes care of repeated calls.
    rows = await _query_async(f"""
        SELECT date_trunc('month', date) AS month,
               AVG(ideal_battery_range_km) AS avg_ideal_km,
               COUNT(*) AS samples
        FROM positions
        WHERE car_id = %s
          AND battery_level = 100
          AND ideal_battery_range_km IS NOT NULL
        GROUP BY date_trunc('month', date)
        ORDER BY month DESC
        {_limit_sql(LIMIT_BATTERY_HEALTH)}
    """, (effective_car_id,))

    if not rows:
        rows = await _query_async(f"""
            SELECT date, ideal_battery_range_km
            FROM positions
            WHERE car_id = %s
              AND battery_level >= 99
              AND ideal_battery_range_km IS NOT NULL
            ORDER BY date DESC
            {_limit_sql(LIMIT_BATTERY_SAMPLES)}
        """, (effective_car_id,))
        if not rows:
            return "Not enough data for battery health. Need positions at 100% charge."

        lines = ["**Battery Health** (snapshots at ~100% charge)\n"]
        for r in rows:
            range_km = r.get("ideal_battery_range_km")
            date_str = _format_dt(r.get("date"))[:10]
            lines.append(f"- {date_str}: {_format_distance(range_km)} ideal range at 100%")
        return "\n".join(lines)

    lines = ["**Battery Health** (monthly averages at 100% charge)\n"]
    for r in rows:
        range_km = r.get("avg_ideal_km")
        month = str(r.get("month", ""))[:7]
        samples = r.get("samples", 0)
        lines.append(f"- {month}: {_format_distance(range_km)} ideal range ({samples} samples)")

    if len(rows) >= 2:
        newest = rows[0].get("avg_ideal_km") or 0
        oldest = rows[-1].get("avg_ideal_km") or 0
        if oldest > 0:
            deg_pct = round((1 - newest / oldest) * 100, 1)
            lines.append(f"\n**Degradation:** {deg_pct}% over {len(rows)} months")

    return "\n".join(lines)


@mcp.tool()
async def tesla_efficiency(days: int = 90, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Energy consumption trends -- Wh/mi over time.

    Shows weekly average efficiency from driving data.

    Args:
        days: Number of days to look back (default: 90)
        start_date: Filter drives from this date (YYYY-MM-DD), overrides days param
        end_date: Filter drives until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_efficiency called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    cutoff = date_from_dt.isoformat() if date_from_dt else _cutoff_from_days(days).isoformat()
    end_boundary = date_to_dt.isoformat() if date_to_dt else None
    rows = await _query_async(
        """
        SELECT d.week, d.total_km, d.total_kwh AS estimated_kwh, d.total_min, d.trips, d.avg_temp,
               COALESCE(c.charged_kwh, 0) AS charged_kwh
        FROM (
            SELECT date_trunc('week', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s) AS week,
                   SUM(distance) AS total_km,
                   SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0)
                       * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL) AS total_kwh,
                   SUM(duration_min) AS total_min,
                   COUNT(*) AS trips,
                   AVG(outside_temp_avg) AS avg_temp
            FROM drives
            WHERE car_id = %s AND start_date >= %s AND (start_date < %s OR %s IS NULL) AND distance > 0
            GROUP BY 1
        ) d
        LEFT JOIN (
            SELECT date_trunc('week', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s) AS week,
                   SUM(charge_energy_added) AS charged_kwh
            FROM charging_processes
            WHERE car_id = %s AND end_date IS NOT NULL
              AND start_date >= %s AND (start_date < %s OR %s IS NULL)
            GROUP BY 1
        ) c ON d.week = c.week
        ORDER BY d.week DESC
    """,
        (TIMEZONE, _get_car_config(effective_car_id)["kwh_per_km"], effective_car_id, cutoff, end_boundary, end_boundary,
         TIMEZONE, effective_car_id, cutoff, end_boundary, end_boundary),
    )

    date_range = f"{start_date or 'last ' + str(days) + ' days'} to {end_date or 'today'}"
    if not rows:
        return f"No driving data ({date_range})."

    lines = [
        f"**Efficiency** ({date_range}, weekly)",
        "*Two independent metrics per week — never mixed:*\n",
    ]
    for r in rows:
        km = r.get("total_km") or 0
        kwh = r.get("estimated_kwh") or 0
        charged = r.get("charged_kwh") or 0
        trips = r.get("trips", 0)
        week = str(r.get("week", ""))[:10]
        temp = r.get("avg_temp")
        temp_str = f", avg {_format_temp(temp)}" if temp is not None else ""

        eff_str = ", " + _format_efficiency(kwh, km) if km > 0 and kwh > 0 else ""
        charged_note = f" | 充电 {charged:.1f} kWh" if charged > 0 else ""

        lines.append(
            f"- {week}: {_format_distance(km)}, 行驶 {kwh:.1f} kWh, {trips} trips{eff_str}{temp_str}{charged_note}"
        )

    lines.append(
        "\n*注：行驶能耗基于续航差值估算；充电能耗来自 charging_processes 表。两类独立计算、互不混用；"
        "时间边界未严格对齐（充电可能跨周）。*"
    )
    return "\n".join(lines)


@mcp.tool()
async def tesla_location_history(days: int = 7, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Where the car has been -- top locations by time parked.

    A stay runs from the end of one drive to the start of the next, so time
    asleep counts. Nearby parking spots are merged.

    Args:
        days: Number of days to look back (default: 7)
        start_date: Filter positions from this date (YYYY-MM-DD), overrides days param
        end_date: Filter positions until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_location_history called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    # OPT-3: cache 30min — stays change only when the car moves.
    return await _cached_result(
        # Key on the caller's arguments: the resolved bounds contain "now" and
        # would make every key unique.
        _vkey("loc_hist", effective_car_id, days, start_date, end_date),
        ttl=1800,
        fn=lambda: _location_history_compute(
            effective_car_id, days, date_from_dt, date_to_dt,
            start_date, end_date),
    )


async def _location_history_compute(effective_car_id, days, date_from_dt, date_to_dt,
                                    start_date, end_date):
    now = _utcnow()
    window_start = date_from_dt or _cutoff_from_days(days)
    window_end = min(date_to_dt or now, now)
    start_iso, end_iso = window_start.isoformat(), window_end.isoformat()

    # BUG-F: report time parked, not the span between first and last visit.
    # TeslaMate logs no positions while the car sleeps, so summing gaps between
    # positions misses most parked time. Derive stays from drives instead; this
    # also avoids scanning the huge positions table.
    rows = await _query_async(
        """
        /* v15:location_stays */
        WITH ordered AS (
            SELECT d.end_date AS arrived,
                   LEAD(d.start_date) OVER (ORDER BY d.start_date) AS departed,
                   d.end_position_id,
                   COALESCE(gf.name, a.display_name) AS name
            FROM drives d
            LEFT JOIN geofences gf ON gf.id = d.end_geofence_id
            LEFT JOIN addresses a ON a.id = d.end_address_id
            WHERE d.car_id = %s AND d.start_date < %s
              -- a drive in progress ends the last stay; old unclosed ones are noise
              AND (d.end_date IS NOT NULL OR d.start_date >= %s)
        ),
        stays AS (
            SELECT o.name, p.latitude, p.longitude,
                   GREATEST(o.arrived, %s::timestamp) AS stay_start,
                   LEAST(COALESCE(o.departed, %s::timestamp), %s::timestamp) AS stay_end
            FROM ordered o
            LEFT JOIN positions p ON p.id = o.end_position_id
            WHERE o.arrived IS NOT NULL
        )
        SELECT AVG(latitude) AS lat,
               AVG(longitude) AS lon,
               MODE() WITHIN GROUP (ORDER BY name) AS name,
               COUNT(*) AS stays,
               SUM(EXTRACT(EPOCH FROM (stay_end - stay_start))) / 3600.0 AS stay_hours,
               MAX(stay_end) AS last_seen
        FROM stays
        WHERE stay_end > stay_start
        GROUP BY FLOOR(latitude / 0.002), FLOOR(longitude / 0.002)
        """,
        (effective_car_id, end_iso, (now - timedelta(hours=24)).isoformat(),
         start_iso, end_iso, end_iso),
    )

    date_range = f"{start_date or 'last ' + str(days) + ' days'} to {end_date or 'today'}"
    if not rows:
        return f"No location data ({date_range})."

    # Merge grid cells that resolve to the same place (GPS drift across a cell edge).
    places: dict[str, dict] = {}
    for r in rows:
        lat, lon = r.get("lat"), r.get("lon")
        name = None
        if lat is not None and lon is not None:
            name = await asyncio.to_thread(_find_nearby_geofence, float(lat), float(lon))
        name = name or r.get("name")
        if not name:
            name = f"{lat:.4f}, {lon:.4f}" if lat is not None and lon is not None else "Unknown"
        place = places.setdefault(name, {"hours": 0.0, "stays": 0, "last_seen": None})
        place["hours"] += float(r.get("stay_hours") or 0)
        place["stays"] += int(r.get("stays") or 0)
        seen = _coerce_dt(r.get("last_seen"))
        if seen and (place["last_seen"] is None or seen > place["last_seen"]):
            place["last_seen"] = seen

    ranked = sorted(places.items(), key=lambda kv: -kv[1]["hours"])
    if LIMIT_LOCATION_HISTORY >= 0:
        ranked = ranked[:LIMIT_LOCATION_HISTORY]
    lines = [f"**Location History** ({date_range})\n"]
    for name, place in ranked:
        lines.append(
            f"- {name}: 累计停留 {place['hours']:.1f} 小时 "
            f"({place['stays']} 次停留, last seen {_format_dt(place['last_seen'])})"
        )

    return "\n".join(lines)


@mcp.tool()
async def tesla_state_history(days: int = 7, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Vehicle state transitions -- online, asleep, offline.

    Shows when the car was awake vs sleeping, useful for vampire drain analysis.

    Args:
        days: Number of days to look back (default: 7)
        start_date: Filter states from this date (YYYY-MM-DD), overrides days param
        end_date: Filter states until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_state_history called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    # OPT-3: cache 10min — state history is slow-moving, callers may re-ask.
    return await _cached_result(
        # Key on the caller's arguments: the resolved bounds contain "now" and
        # would make every key unique.
        _vkey("state_hist", effective_car_id, days, start_date, end_date),
        ttl=600,
        fn=lambda: _state_history_compute(
            effective_car_id, days, date_from_dt, date_to_dt,
            start_date, end_date),
    )


async def _state_history_compute(effective_car_id, days, date_from_dt, date_to_dt,
                                 start_date, end_date):
    cutoff = date_from_dt.isoformat() if date_from_dt else _cutoff_from_days(days).isoformat()
    end_boundary = date_to_dt.isoformat() if date_to_dt else None
    rows = await _query_async(
        f"""
        SELECT state, start_date, end_date
        FROM states
        WHERE car_id = %s AND (end_date > %s OR end_date IS NULL)
          AND (start_date < %s OR %s IS NULL)
        ORDER BY start_date DESC
        {_limit_sql(LIMIT_STATE_HISTORY)}
    """,
        (effective_car_id, cutoff, end_boundary, end_boundary),
    )

    date_range = f"{start_date or 'last ' + str(days) + ' days'} to {end_date or 'today'}"
    if not rows:
        return f"No state data ({date_range})."

    lines = [f"**State History** ({date_range}, {len(rows)} transitions)\n"]

    # Clip each state to the window; states that began before it still count.
    window_start = date_from_dt or _cutoff_from_days(days)
    window_end = min(date_to_dt or _utcnow(), _utcnow())
    totals: dict[str, float] = {}
    newer_start = None
    for r in rows:  # newest first
        st = r.get("state", "unknown")
        start = _coerce_dt(r.get("start_date"))
        if start is None:
            continue
        # An unclosed record is over once a newer state has begun.
        end = _coerce_dt(r.get("end_date")) or newer_start or window_end
        newer_start = start
        dur_s = (min(end, window_end) - max(start, window_start)).total_seconds()
        if dur_s > 0:
            totals[st] = totals.get(st, 0) + dur_s / 3600

    for st, hours in sorted(totals.items(), key=lambda x: -x[1]):
        lines.append(f"- {st}: {hours:.1f} hours")

    lines.append("\nRecent transitions:")
    for r in rows[:20]:
        st = r.get("state", "?")
        start = _format_dt(r.get("start_date"))
        end = r.get("end_date")
        dur = ""
        if end and r.get("start_date"):
            start_dt = r["start_date"]
            if start_dt and start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=timezone.utc)
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            dur_min = round((end - start_dt).total_seconds() / 60)
            dur = f" ({dur_min} min)"
        lines.append(f"- {start}: {st}{dur}")

    return "\n".join(lines)


@mcp.tool()
async def tesla_software_updates(car_id: int | None = None) -> str:
    """Firmware version history -- all recorded software versions and install dates.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_software_updates called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    rows = await _query_async(f"""
        SELECT version, start_date, end_date
        FROM updates
        WHERE car_id = %s
        ORDER BY start_date DESC
        {_limit_sql(LIMIT_SOFTWARE_UPDATES)}
    """, (effective_car_id,))

    if not rows:
        return "No software update history found."

    lines = ["**Software Updates**\n"]
    for r in rows:
        ver = r.get("version", "unknown")
        start = _format_dt(r.get("start_date"))
        end = r.get("end_date")
        dur = ""
        if end and r.get("start_date"):
            start_dt = r["start_date"]
            if start_dt and start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=timezone.utc)
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            dur_min = round((end - start_dt).total_seconds() / 60)
            dur = f" ({dur_min} min)"
        lines.append(f"- {start}: {ver}{dur}")

    return "\n".join(lines)


# -- Live Data (from positions table) -------------------------------------------


@mcp.tool()
async def tesla_live(car_id: int | None = None) -> str:
    """Latest polled vehicle state from TeslaMate -- battery, climate, location.

    Data comes from TeslaMate's positions table (polled periodically, not
    real-time). Fields like sentry mode, lock status, and media are not
    available in TeslaMate and are omitted.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_live called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # Car info — cached (same SQL as tesla_status to share cache key)
    car = await _cached_query_one_async(
        _vkey("car", effective_car_id),
        "SELECT id, name, model, efficiency FROM cars WHERE id = %s LIMIT 1",
        (effective_car_id,), ttl=600,
    )

    # Single combined query: position + charging + software + state.
    # REGRESSION-v1.2.4 (B15): the latest `states.state` row used to be a
    # separate round-trip; fold it into the LATERAL chain so the whole live
    # view is one DB hit instead of two.
    combined = await _query_one_async("""
        SELECT
            p.battery_level, p.ideal_battery_range_km,
            p.is_climate_on, p.inside_temp, p.outside_temp,
            p.driver_temp_setting,
            p.odometer, p.speed, p.power,
            p.latitude, p.longitude, p.date,
            p.tpms_pressure_fl, p.tpms_pressure_fr,
            p.tpms_pressure_rl, p.tpms_pressure_rr,
            cp.start_date AS charge_start, cp.end_date AS charge_end,
            cp.charge_energy_added,
            u.version AS sw_version,
            st.state AS vehicle_state
        FROM (
            SELECT battery_level, ideal_battery_range_km,
                   is_climate_on, inside_temp, outside_temp, driver_temp_setting,
                   odometer, speed, power, latitude, longitude, date,
                   tpms_pressure_fl, tpms_pressure_fr,
                   tpms_pressure_rl, tpms_pressure_rr
            FROM positions WHERE car_id = %s ORDER BY id DESC LIMIT 1
        ) p
        LEFT JOIN LATERAL (
            SELECT start_date, end_date, charge_energy_added
            FROM charging_processes WHERE car_id = %s ORDER BY start_date DESC NULLS LAST LIMIT 1
        ) cp ON true
        LEFT JOIN LATERAL (
            SELECT version FROM updates WHERE car_id = %s ORDER BY id DESC LIMIT 1
        ) u ON true
        LEFT JOIN LATERAL (
            SELECT state FROM states WHERE car_id = %s ORDER BY id DESC LIMIT 1
        ) st ON true
    """, (effective_car_id, effective_car_id, effective_car_id, effective_car_id))

    if not combined:
        return "No position data found. Is TeslaMate running?"

    charge_sample = (
        await _live_charge_sample(effective_car_id)
        if combined.get("charge_start") and combined.get("charge_end") is None else None
    )
    combined = _overlay_charge_sample(combined, charge_sample)

    vehicle_name = (car.get("name") or car.get("model") or "Tesla") if car else "Tesla"
    lines = [f"**{vehicle_name}** (TeslaMate polled)\n"]

    # Battery
    bat = combined.get("battery_level")
    if bat is not None:
        # 优先用车辆实时续航（反映电池衰减），falls back 到配置值
        ideal_km = combined.get("ideal_battery_range_km")
        if ideal_km and ideal_km > 0:
            range_km = ideal_km
        else:
            range_km = _get_car_config(effective_car_id)["range_km"] * bat / 100
        if USE_METRIC_UNITS:
            lines.append(f"Battery: {bat}% ({_format_distance(range_km)})")
        else:
            range_mi = _km_to_mi(range_km)
            lines.append(f"Battery: {bat}% ({range_mi} mi)")
    else:
        lines.append("Battery: N/A")

    # Charging state (要求 end_date 空 AND start_date 在 48h 内，与 tesla_status 一致)
    charge_start_dt = combined.get("charge_start")
    if charge_start_dt and charge_start_dt.tzinfo is None:
        charge_start_dt = charge_start_dt.replace(tzinfo=timezone.utc)
    is_charging = (
        combined.get("charge_end") is None
        and charge_start_dt is not None
        and (_utcnow() - charge_start_dt).total_seconds() < 172800
    )
    if is_charging:
        added = (charge_sample or combined).get("charge_energy_added") or 0
        lines.append(f"Charging: Yes (added {added:.1f} kWh)")
    else:
        lines.append("Charging: Not charging")

    # Climate
    inside_t = _format_temp(combined.get("inside_temp"))
    outside_t = _format_temp(combined.get("outside_temp"))
    lines.append(
        f"Climate: {'ON' if combined.get('is_climate_on') else 'Off'}"
        f", inside {inside_t}, outside {outside_t}"
    )

    # Odometer
    odo_km = combined.get("odometer")
    if odo_km:
        lines.append(f"Odometer: {_format_distance(odo_km)}")

    # Speed (BUG-A fix: positions.speed is already km/h in TeslaMate, not m/s.
    # Previous code multiplied by 3.6 again, producing 360 km/h for a 100 km/h drive.)
    speed = combined.get("speed")
    if speed is not None and speed > 0:
        if USE_METRIC_UNITS:
            lines.append(f"Driving: {round(speed)} km/h")
        else:
            lines.append(f"Driving: {round(speed * 0.621371)} mph")
    else:
        lines.append("Driving: Parked")

    # State from states table — REGRESSION-v1.2.4 (B15): now read from the
# combined query above (LEFT JOIN LATERAL states), so this is a no-DB lookup.
    state_label = "Unknown"
    s = (combined or {}).get("vehicle_state")
    if s == "online":
        state_label = "Online"
    elif s == "offline":
        state_label = "Offline"
    elif s == "asleep":
        state_label = "Asleep"
    lines.append(f"State: {state_label}")

    # Location
    lat = combined.get("latitude")
    lon = combined.get("longitude")
    if lat and lon:
        lines.append(f"Location: {lat:.5f}, {lon:.5f}")
        try:
            gf_name = await asyncio.to_thread(_find_nearby_geofence, lat, lon)
            if gf_name:
                lines.append(f"  Near: {gf_name}")
        except (psycopg2.Error, ValueError, KeyError, AttributeError):
            # DB lookup failed OR schema changed (KeyError on renamed column).
            # The geofence name is display-only; don't crash the live snapshot.
            _log.debug(f"[TOOL] geofence lookup failed for tesla_live", exc_info=True)
    else:
        lines.append("Location: unavailable")

    # TPMS
    tires = []
    for pos_key, label in [
        ("tpms_pressure_fl", "FL"),
        ("tpms_pressure_fr", "FR"),
        ("tpms_pressure_rl", "RL"),
        ("tpms_pressure_rr", "RR"),
    ]:
        bar = combined.get(pos_key)
        if bar is not None:
            if USE_METRIC_UNITS:
                tires.append(f"{label}:{bar:.2f} bar")
            else:
                tires.append(f"{label}:{round(bar * 14.5038, 1)} psi")
    if tires:
        lines.append(f"Tires: {', '.join(tires)}")

    # Software version
    if combined.get("sw_version"):
        lines.append(f"Software: {combined['sw_version']}")

    lines.append(f"Last poll: {_format_dt(combined.get('date'))}")
    return "\n".join(lines)


# -- Analytics Tools -----------------------------------------------------------


@mcp.tool()
async def tesla_savings(
    gas_price: float | None = None,
    mpg_equivalent: int | None = None,
    car_id: int | None = None,
) -> str:
    """Gas savings scorecard -- how much you've saved vs a gas car.

    Args:
        gas_price: Gas price per gallon (default from TESLA_GAS_PRICE env, or $3.50)
        mpg_equivalent: Comparable gas vehicle MPG (default from TESLA_GAS_MPG env, or 28)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_savings called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    _gas = gas_price or GAS_PRICE
    _mpg = mpg_equivalent or GAS_MPG

    # PERF: cache 10min — savings are aggregated across lifetime/month, slow-changing.
    return await _cached_result(
        _vkey("sv", effective_car_id, gas_price, mpg_equivalent),
        ttl=600,
        fn=lambda: _savings_compute(effective_car_id, _gas, _mpg, gas_price, mpg_equivalent),
    )


async def _savings_compute(effective_car_id: int, _gas: float, _mpg: int,
                            gas_price: float | None, mpg_equivalent: int | None) -> str:
    # REGRESSION-v1.3.4: scope "this month" to USER_TZ local calendar month
    # (half-open UTC interval), not the PostgreSQL session timezone.
    month_start_local = datetime.now(USER_TZ).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month_local = (month_start_local.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_start_utc = month_start_local.astimezone(timezone.utc).isoformat()
    next_month_utc = next_month_local.astimezone(timezone.utc).isoformat()

    # PERF: 4 queries → 2 queries via FILTER (WHERE) aggregate condition.
    # Lifetime + this-month from drives in one scan; same for charging_processes.
    drive_row = await _query_one_async("""
        SELECT
            COALESCE(SUM(distance), 0)                                                                  AS lifetime_km,
            COALESCE(SUM(distance) FILTER (WHERE start_date >= %s AND start_date < %s), 0)              AS monthly_km
        FROM drives
        WHERE car_id = %s AND distance > 0
    """, (month_start_utc, next_month_utc, effective_car_id))
    charge_row = await _query_one_async("""
        SELECT
            COALESCE(SUM(charge_energy_added), 0)                                                                          AS lifetime_kwh,
            COALESCE(SUM(charge_energy_added) FILTER (WHERE start_date >= %s AND start_date < %s), 0)                      AS monthly_kwh
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NOT NULL
    """, (month_start_utc, next_month_utc, effective_car_id))

    drive_row = drive_row or {}
    charge_row = charge_row or {}
    lifetime_drive  = {"total_km":  drive_row.get("lifetime_km")  or 0}
    monthly_drive   = {"total_km":  drive_row.get("monthly_km")   or 0}
    lifetime_charge = {"total_kwh": charge_row.get("lifetime_kwh") or 0}
    monthly_charge  = {"total_kwh": charge_row.get("monthly_kwh")  or 0}

    # OPT-1: _merge is now async — uses _query_one_async so the fallback
    # SQL does NOT block the event loop on the rare path where a car has
    # drives but no charging sessions (e.g. new install).
    async def _merge(drive_row: dict | None, charge_row: dict | None, start_filter: str | None) -> tuple[dict, bool]:
        """Merge drive and charge rows. Returns (merged, is_estimated).

        Falls back to ideal-range energy estimation only when no charging data exists.
        `start_filter` (ISO datetime) scopes the fallback SQL to drives at-or-after
        that timestamp; pass None for lifetime.
        """
        total_km = (drive_row or {}).get("total_km") or 0
        total_kwh = (charge_row or {}).get("total_kwh") or 0
        is_estimated = False
        if total_km > 0 and total_kwh == 0:
            # Fallback: estimate from ideal range (only when no charge data available).
            # Lifetime scope (start_filter=None) → no extra predicate.
            # Monthly scope → AND start_date >= month_start_utc.
            if start_filter is None:
                est = await _query_one_async("""
                    SELECT COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0)
                        * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS total_kwh
                    FROM drives WHERE car_id = %s AND distance > 0
                """, (_get_car_config(effective_car_id)["kwh_per_km"], effective_car_id))
            else:
                est = await _query_one_async("""
                    SELECT COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0)
                        * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS total_kwh
                    FROM drives
                    WHERE car_id = %s AND distance > 0 AND start_date >= %s
                """, (_get_car_config(effective_car_id)["kwh_per_km"], effective_car_id, start_filter))
            total_kwh = (est or {}).get("total_kwh") or 0
            is_estimated = True
        return {"total_km": total_km, "total_kwh": total_kwh}, is_estimated

    lifetime, lifetime_estimated = await _merge(lifetime_drive, lifetime_charge, None)
    monthly, monthly_estimated = await _merge(monthly_drive, monthly_charge, month_start_utc)

    if not lifetime["total_km"]:
        return "No driving data yet."

    lines = ["**Gas Savings Scorecard**\n"]

    for label, data, estimated in [
        ("This Month", monthly, monthly_estimated),
        ("Lifetime", lifetime, lifetime_estimated),
    ]:
        if not data or not data.get("total_km"):
            continue
        km = data["total_km"]
        kwh = data["total_kwh"] or 0
        est_note = " *(估算)*" if estimated else ""

        if USE_METRIC_UNITS:
            elec_cost = round(kwh * ELECTRICITY_RATE_RMB, 2)
            # Gas equivalent: L/100km baseline of 8 L/100km unless gas_price/mpg_equivalent given
            # mpg_equivalent repurposed as L/100km in metric mode when provided
            gas_l_per_100km = mpg_equivalent if mpg_equivalent else 8.0
            fuel_liters = km / 100.0 * gas_l_per_100km
            gas_cost = round(fuel_liters * (gas_price if gas_price else 8.0), 2)
            saved = round(gas_cost - elec_cost, 2)
            cost_per_km = round(elec_cost / km, 3) if km > 0 else 0

            lines.append(f"**{label}:** {km:,.1f} km{est_note}")
            lines.append(f"  Electricity: {kwh:,.1f} kWh x RMB{ELECTRICITY_RATE_RMB} = RMB{elec_cost:,.2f}")
            lines.append(
                f"  Gas equivalent: {fuel_liters:,.1f} L x RMB{gas_price if gas_price else 8.0}/L = RMB{gas_cost:,.2f}"
            )
            lines.append(
                f"  **Saved: RMB{saved:,.2f}** ({cost_per_km} RMB/km electric)"
            )
            lines.append("")
        else:
            mi = round(km * 0.621371, 1)
            elec_cost = round(kwh * ELECTRICITY_RATE, 2)
            gas_cost = round(mi / _mpg * _gas, 2)
            saved = round(gas_cost - elec_cost, 2)
            cost_per_mi = round(elec_cost / mi * 100, 1) if mi > 0 else 0

            lines.append(f"**{label}:** {mi:,.1f} mi{est_note}")
            lines.append(
                f"  Electricity: {kwh:,.1f} kWh x ${ELECTRICITY_RATE} = ${elec_cost:,.2f}"
            )
            lines.append(
                f"  Gas equivalent: {mi:,.1f} mi / {_mpg} MPG x "
                f"${_gas}/gal = ${gas_cost:,.2f}"
            )
            lines.append(
                f"  **Saved: ${saved:,.2f}** ({cost_per_mi}c/mi electric vs "
                f"{round(_gas / _mpg * 100, 1)}c/mi gas)"
            )
            lines.append("")

    if lifetime_estimated or monthly_estimated:
        lines.append("*注：标记「估算」的数据基于续航差值估算，实际充电能耗可能更高。*")

    return "\n".join(lines)


@mcp.tool()
async def tesla_trip_cost(
    destination: str,
    gas_price: float | None = None,
    mpg_equivalent: int | None = None,
    car_id: int | None = None,
) -> str:
    """Estimate trip cost to a destination -- kWh, cost, range check.

    Uses your personal 30-day average efficiency and current battery level.
    If QWeather is configured, the current weather at the origin and the
    destination is shown for reference only — it does NOT change the energy or
    cost estimate.

    Args:
        destination: City, address, or place name (e.g. "Atlanta, GA")
        gas_price: Gas price per gallon (default from TESLA_GAS_PRICE env)
        mpg_equivalent: Comparable gas vehicle MPG (default from TESLA_GAS_MPG env)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_trip_cost called with destination={destination[:30]}...")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    # Bug-1: empty/whitespace destination must NOT fall through to ILIKE '%%' which
    # matches any address in the table. Validate before any geocoding logic runs.
    if not destination or not destination.strip():
        return "❌ destination cannot be empty. Please provide a city, address, or place name (e.g. '万达·天樾' or 'Atlanta, GA')."
    destination = destination.strip()
    # ISSUE-3: queries shorter than TRIP_COST_MIN_QUERY_LEN are too ambiguous —
    # a single character like "店" or "x" fuzzy-matches huge numbers of addresses
    # and the result is essentially random. Ask for a more specific name instead.
    if len(destination) < TRIP_COST_MIN_QUERY_LEN:
        return (
            f"❌ destination '{destination}' is too short/ambiguous. "
            f"Please provide a more specific name (at least {TRIP_COST_MIN_QUERY_LEN} characters), "
            f"e.g. '万达广场' or 'Atlanta, GA'."
        )
    effective_car_id = car_id if car_id is not None else CAR_ID
    _gas = gas_price or GAS_PRICE
    _mpg = mpg_equivalent or GAS_MPG

    # PERF #1: try local TeslaMate addresses table first (1700+ visited places, FREE).
    # Falls back to Nominatim only if no local match.
    # ISSUE-3: rank candidates by how often the car actually went there (visit
    # frequency from drives.end_address_id) so the most-relevant place wins,
    # instead of an arbitrary id DESC ordering. Match-quality (name > display_name)
    # remains the primary sort key; visit frequency breaks ties.
    dest_lat: float | None = None
    dest_lon: float | None = None
    dest_name: str | None = None
    local_hit = await _query_one_async(
        """
        SELECT a.latitude, a.longitude,
               COALESCE(a.name, a.display_name) AS label
        FROM addresses a
        LEFT JOIN (
            SELECT end_address_id AS addr_id, COUNT(*) AS visits
            FROM drives
            WHERE car_id = %s AND end_address_id IS NOT NULL
            GROUP BY end_address_id
        ) v ON v.addr_id = a.id
        WHERE a.name        ILIKE %s
           OR a.display_name ILIKE %s
           OR a.city         ILIKE %s
        ORDER BY
          (CASE WHEN a.name ILIKE %s THEN 0
                WHEN a.display_name ILIKE %s THEN 1
                ELSE 2 END),
          COALESCE(v.visits, 0) DESC,
          a.id DESC
        LIMIT 1
        """,
        (
            effective_car_id,
            f"%{destination}%", f"%{destination}%", f"%{destination}%",
            f"%{destination}%", f"%{destination}%",
        ),
    )
    if local_hit and local_hit.get("latitude") is not None and local_hit.get("longitude") is not None:
        dest_lat = float(local_hit["latitude"])
        dest_lon = float(local_hit["longitude"])
        full_label = local_hit.get("label") or destination
        dest_name = full_label.split(",")[0].strip()
        _log.info(f"[PERF] trip_cost: addresses cache hit for '{destination}' → ({dest_lat:.4f}, {dest_lon:.4f})")
    else:
        # PERF #2: persistent geocode cache (cross-process, ~/.cache/teslamate-mcp/geocode.json).
        cached = _geocode_cache_get(destination)
        if cached is not None:
            dest_lat, dest_lon, dest_name = cached
            _log.info(f"[PERF] trip_cost: geocode file-cache hit for '{destination}'")
        else:
            # v1.2.0: geocoding fallback chain after cache miss:
            #   3) AMAP (高德) — high accuracy for Chinese addresses, skipped if no key
            #   4) Nominatim   — international fallback (always available)
            amap_hit = await _amap_geocode(destination)
            if amap_hit is not None:
                dest_lat, dest_lon, dest_name = amap_hit
                _geocode_cache_put(destination, dest_lat, dest_lon, dest_name)
            else:
                # #7: Nominatim requires a valid User-Agent with contact info (https://operations.osmfoundation.org/policies/nominatim/)
                # Wrap the request in try/except so network/service failures don't crash the tool.
                try:
                    client = _get_http_client(timeout=10.0)
                    resp = await client.get(
                        "https://nominatim.openstreetmap.org/search",
                        params={"q": destination, "format": "json", "limit": "1"},
                        headers={
                            "User-Agent": "teslamate-mcp/1.0 (https://github.com/6547709/teslamate-mcp)"
                        },
                    )
                    resp.raise_for_status()
                    results = resp.json()
                except httpx.TimeoutException:
                    return f"❌ Geocoding timeout for '{destination}'. Try again later."
                except httpx.HTTPError as e:
                    # P1-1: log the raw error, but return a generic message so we
                    # never echo internal request details back to the caller
                    # (keeps parity with the AMAP/QWeather helpers).
                    _log.warning(f"[GEOCODE] Nominatim request failed for '{destination}': {e}")
                    return f"❌ Geocoding service error for '{destination}'. Try again later."
                except (ValueError, KeyError):
                    return f"❌ Geocoding service returned invalid response for '{destination}'."

                if not results:
                    return f"Could not geocode '{destination}'."

                dest_lat = float(results[0]["lat"])
                dest_lon = float(results[0]["lon"])
                dest_name = results[0].get("display_name", destination).split(",")[0]
                # Persist for next time (cross-process cache).
                _geocode_cache_put(destination, dest_lat, dest_lon, dest_name)

    pos = await _query_one_async("""
        SELECT date, latitude, longitude, battery_level
        FROM positions WHERE car_id = %s
        ORDER BY id DESC LIMIT 1
    """, (effective_car_id,))
    if not pos:
        return "No current position data."
    pos = _overlay_charge_sample(pos, await _live_charge_sample(effective_car_id))
    # #8: lat/lon can be NULL when the vehicle is asleep — guard against math.radians(None)
    if pos.get("latitude") is None or pos.get("longitude") is None:
        return "Current position has no GPS coordinates (vehicle may be asleep)."

    lat1, lon1 = math.radians(pos["latitude"]), math.radians(pos["longitude"])
    lat2, lon2 = math.radians(dest_lat), math.radians(dest_lon)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    straight_mi = 3959 * 2 * math.asin(math.sqrt(a))
    road_mi = round(straight_mi * 1.3, 1)
    round_trip = round(road_mi * 2, 1)

    eff = await _query_one_async("""
        SELECT COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0)
                   * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS kwh,
               COALESCE(SUM(distance) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS km
        FROM drives WHERE car_id = %s
          AND start_date >= NOW() - INTERVAL '30 days' AND distance > 0
    """, (_get_car_config(effective_car_id)["kwh_per_km"], effective_car_id))

    # v1.2.3: weather is INFORMATIONAL ONLY — it no longer alters the energy or
    # cost estimate. When QWeather is configured, show the current weather at
    # both the origin (current vehicle position) and the destination, purely for
    # the driver's awareness. Skipped entirely (no note) when weather is disabled
    # or unavailable — zero impact on the estimate either way.
    weather_note = None
    if _weather_provider():
        origin_w, dest_w = await asyncio.gather(
            _weather_now(pos["latitude"], pos["longitude"]),
            _weather_now(dest_lat, dest_lon),
        )
        w_lines = []
        if origin_w is not None:
            w_lines.append(
                f"  • Origin: {_format_current_weather(origin_w)}"
            )
        if dest_w is not None:
            w_lines.append(
                f"  • {dest_name}: {_format_current_weather(dest_w)}"
            )
        if w_lines:
            weather_note = "🌦️ Current weather (for reference only):\n" + "\n".join(w_lines)
            if _weather_provider() == "open-meteo":
                weather_note += "\n  (Weather data by Open-Meteo.com)"

    if USE_METRIC_UNITS:
        wh_per_km = 180  # default Wh/km
        if eff and eff["km"] > 0:
            wh_per_km = round(eff["kwh"] * 1000 / eff["km"])
        road_km = round(straight_mi * 1.60934 * 1.3, 1)
        round_trip_km = round(road_km * 2, 1)
        kwh_round = round(round_trip_km * wh_per_km / 1000, 1)
        cost_round = round(kwh_round * ELECTRICITY_RATE_RMB, 2)

        bat = pos.get("battery_level", 0) or 0
        car_cfg = _get_car_config(effective_car_id)
        range_km = round(car_cfg["range_km"] * bat / 100)

        lines = [
            f"**Trip to {dest_name}** ({road_km} km each way, {round_trip_km} km round trip)\n"
        ]
        lines.append(f"Estimated: {kwh_round} kWh @ {wh_per_km} Wh/km (your 30-day avg)")
        lines.append(f"Cost: RMB{cost_round}")
        lines.append(f"Current battery: {bat}% ({_format_distance(range_km)})")

        if range_km >= round_trip_km:
            lines.append("Range: Sufficient for round trip")
        elif range_km >= road_km:
            lines.append("Range: Sufficient one-way, charge at destination for return")
        else:
            # #9: 按满电续航算需要充到多少百分比
            full_range_km = car_cfg["range_km"]
            if round_trip_km > full_range_km:
                lines.append(
                    f"Range: NOT sufficient even at 100% ({full_range_km:.0f} km) -- 途中必须补电"
                )
            else:
                pct_needed = min(95, round(round_trip_km / full_range_km * 100))
                lines.append(
                    f"Range: NOT sufficient -- charge to {pct_needed}%+ before departure"
                )
    else:
        wh_per_mi = 300  # default
        if eff and eff["km"] > 0:
            wh_per_mi = round(eff["kwh"] * 1000 / (eff["km"] * 0.621371))

        kwh_round = round(round_trip * wh_per_mi / 1000, 1)
        cost_round = round(kwh_round * ELECTRICITY_RATE, 2)
        gas_equiv = round(round_trip / _mpg * _gas, 2)

        bat = pos.get("battery_level", 0) or 0
        car_cfg = _get_car_config(effective_car_id)
        range_mi = round(_km_to_mi(car_cfg["range_km"] * bat / 100))

        lines = [
            f"**Trip to {dest_name}** ({road_mi} mi each way, {round_trip} mi round trip)\n"
        ]
        lines.append(f"Estimated: {kwh_round} kWh @ {wh_per_mi} Wh/mi (your 30-day avg)")
        lines.append(f"Cost: ${cost_round} (gas equivalent: ${gas_equiv})")
        lines.append(f"Current battery: {bat}% ({range_mi} mi)")

        if range_mi >= round_trip:
            lines.append("Range: Sufficient for round trip")
        elif range_mi >= road_mi:
            lines.append("Range: Sufficient one-way, charge at destination for return")
        else:
            # #9: 按满电续航算需要充到多少百分比
            full_range_mi = round(_km_to_mi(car_cfg["range_km"]) or 0)
            if round_trip > full_range_mi:
                lines.append(
                    f"Range: NOT sufficient even at 100% ({full_range_mi} mi) -- 途中必须补电"
                )
            else:
                pct_needed = min(95, round(round_trip / full_range_mi * 100)) if full_range_mi > 0 else 95
                lines.append(
                    f"Range: NOT sufficient -- charge to {pct_needed}%+ before departure"
                )

    if weather_note:
        lines.append(f"\n{weather_note}")

    return "\n".join(lines)


@mcp.tool()
async def tesla_weather(car_id: int | None = None) -> str:
    """Current weather at the car's location (Open-Meteo by default, or QWeather).

    Uses the vehicle's latest GPS position to fetch real-time weather —
    temperature, feels-like, humidity, wind, precipitation, visibility,
    conditions. Complements TeslaMate's single `outside_temp` sensor.

    Open-Meteo works out of the box with no API key. Set QWEATHER_API_KEY +
    QWEATHER_API_HOST to use QWeather in auto mode, or set
    WEATHER_PROVIDER=off to disable weather lookups entirely.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_weather called")
    provider = _weather_provider()
    if provider is None:
        return (
            "❌ Weather is disabled (WEATHER_PROVIDER=off, or QWeather selected "
            "without QWEATHER_API_KEY/QWEATHER_API_HOST). Unset WEATHER_PROVIDER "
            "to use free Open-Meteo, or set WEATHER_PROVIDER=open-meteo. "
            "TeslaMate's outside_temp sensor is unaffected."
        )
    effective_car_id = car_id if car_id is not None else CAR_ID
    pos = await _query_one_async(
        """
        SELECT latitude, longitude, battery_level
        FROM positions WHERE car_id = %s
        ORDER BY id DESC LIMIT 1
        """,
        (effective_car_id,),
    )
    if not pos or pos.get("latitude") is None or pos.get("longitude") is None:
        return "No current GPS position (vehicle may be asleep). Cannot fetch weather."

    lat = float(pos["latitude"])
    lon = float(pos["longitude"])
    w = await _weather_now(lat, lon)
    if w is None:
        return "❌ Weather service unavailable right now. Try again later."

    # Units: providers return metric (°C, km/h, mm). Convert for imperial display.
    temp_c = w.get("temp")
    feels_c = w.get("feelsLike")
    bucket_emoji = {
        "clear": "☀️", "cloudy": "⛅", "rain": "🌧️",
        "snow": "❄️", "fog": "🌫️", "wind": "💨", "other": "🌡️",
    }.get(w.get("bucket"), "🌡️")

    lines = [f"**Current Weather** {bucket_emoji} {w.get('text') or ''}\n"]
    if USE_METRIC_UNITS:
        if temp_c is not None:
            feels_str = f" (feels {feels_c}°C)" if feels_c is not None else ""
            lines.append(f"Temperature: {temp_c}°C{feels_str}")
        if w.get("windSpeed") is not None:
            lines.append(f"Wind: {w.get('windDir') or ''} {w.get('windSpeed')} km/h (force {w.get('windScale')})")
        if w.get("vis") is not None:
            lines.append(f"Visibility: {w.get('vis')} km")
    else:
        def _c2f(c):
            try:
                return round(float(c) * 9 / 5 + 32)
            except (TypeError, ValueError):
                return c
        if temp_c is not None:
            temp_f = _c2f(temp_c)
            feels_str = f" (feels {_c2f(feels_c)}°F)" if feels_c is not None else ""
            lines.append(f"Temperature: {temp_f}°F{feels_str}")
        if w.get("windSpeed") is not None:
            try:
                mph = round(float(w["windSpeed"]) * 0.621371)
            except (TypeError, ValueError):
                mph = w.get("windSpeed")
            lines.append(f"Wind: {w.get('windDir') or ''} {mph} mph (force {w.get('windScale')})")
        if w.get("vis") is not None:
            try:
                vis_mi = round(float(w["vis"]) * 0.621371, 1)
            except (TypeError, ValueError):
                vis_mi = w.get("vis")
            lines.append(f"Visibility: {vis_mi} mi")
    if w.get("humidity") is not None:
        lines.append(f"Humidity: {w.get('humidity')}%")
    if w.get("precip") is not None:
        lines.append(f"Precipitation: {w.get('precip')} mm")
    if w.get("pressure") is not None:
        lines.append(f"Pressure: {w.get('pressure')} hPa")
    if provider == "open-meteo":
        lines.append("\n*Weather data by Open-Meteo.com*")

    # v1.2.3: weather is informational only — no energy-impact estimate here.
    return "\n".join(lines)


@mcp.tool()
async def tesla_efficiency_by_temp(car_id: int | None = None) -> str:
    """Efficiency curve by temperature -- Wh/mi at different temps.

    Shows how outside temperature affects energy consumption.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_efficiency_by_temp called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    # PERF: cache 30min — temperature efficiency curve is a slowly-evolving aggregate.
    return await _cached_result(
        _vkey("eft", effective_car_id),
        ttl=1800,
        fn=lambda: _efficiency_by_temp_compute(effective_car_id),
    )


async def _efficiency_by_temp_compute(effective_car_id: int) -> str:
    rows = await _query_async("""
        SELECT
            CASE
                WHEN outside_temp_avg < 0 THEN 'Below 32degF'
                WHEN outside_temp_avg < 4.4 THEN '32-40degF'
                WHEN outside_temp_avg < 10 THEN '40-50degF'
                WHEN outside_temp_avg < 15.6 THEN '50-60degF'
                WHEN outside_temp_avg < 21.1 THEN '60-70degF'
                WHEN outside_temp_avg < 26.7 THEN '70-80degF'
                WHEN outside_temp_avg < 32.2 THEN '80-90degF'
                ELSE 'Above 90degF'
            END AS temp_range,
            COUNT(*) AS trips,
            SUM(distance) AS total_km,
            SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0)
                * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL) AS total_kwh
        FROM drives
        WHERE car_id = %s AND distance > 1
          AND (start_ideal_range_km - end_ideal_range_km) > 0
          AND outside_temp_avg IS NOT NULL
        GROUP BY temp_range
        ORDER BY MIN(outside_temp_avg)
    """, (_get_car_config(effective_car_id)["kwh_per_km"], effective_car_id))

    if not rows:
        return "Not enough driving data with temperature readings."

    if USE_METRIC_UNITS:
        # Temperature bins in Celsius
        temp_bins = {
            'Below 32degF': 'Below 0degC',
            '32-40degF': '0-4degC',
            '40-50degF': '4-10degC',
            '50-60degF': '10-16degC',
            '60-70degF': '16-21degC',
            '70-80degF': '21-27degC',
            '80-90degF': '27-32degC',
            'Above 90degF': 'Above 32degC',
        }
        lines = ["**Efficiency by Temperature**\n"]
        lines.append(f"{'Temp Range':<15} {'Trips':>6} {'Wh/km':>8} {'km':>10}")
        lines.append("-" * 45)
        for r in rows:
            km = r.get("total_km") or 0
            kwh = r.get("total_kwh") or 0
            wh_per_km = round(kwh * 1000 / km) if km > 0 else 0
            temp_range = temp_bins.get(r['temp_range'], r['temp_range'])
            lines.append(
                f"{temp_range:<15} {r['trips']:>6} {wh_per_km:>7} {round(km):>9,}"
            )
    else:
        lines = ["**Efficiency by Temperature**\n"]
        lines.append(f"{'Temp Range':<15} {'Trips':>6} {'Wh/mi':>8} {'Miles':>10}")
        lines.append("-" * 45)
        for r in rows:
            km = r.get("total_km") or 0
            kwh = r.get("total_kwh") or 0
            mi = km * 0.621371
            wh_mi = round(kwh * 1000 / mi) if mi > 0 else 0
            lines.append(
                f"{r['temp_range']:<15} {r['trips']:>6} {wh_mi:>7} {round(mi):>9,}"
            )

    lines.append("\n*注：能耗基于续航差值估算，实际充电量可能更高。*")
    return "\n".join(lines)


@mcp.tool()
async def tesla_efficiency_by_weather(days: int = 90, car_id: int | None = None) -> str:
    """Efficiency grouped by weather condition (Open-Meteo or QWeather historical).

    Unlike tesla_efficiency_by_temp (which only buckets by outside_temp), this
    back-fills each drive's *actual weather* (clear/rain/snow/fog/wind) from
    historical weather data and shows how conditions — not just temperature —
    affect consumption. Same 5°C day can differ hugely: dry-clear vs rain/snow.

    Method (no database writes):
      1. Pull recent drives with start/end coords, time, and ideal-range delta.
      2. For each drive use its midpoint coordinate + date to fetch daily
         historical weather (Open-Meteo archive by default; QWeather optional).
      3. Bucket the drive by weather and aggregate kWh / distance per bucket.

    To stay within API limits only the most recent drives are sampled
    (TESLA_WEATHER_SAMPLE_MAX, default 60). Open-Meteo needs no API key;
    QWeather requires QWEATHER_API_KEY + QWEATHER_API_HOST.

    Args:
        days: Look-back window in days (default: 90)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_efficiency_by_weather called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    provider = _weather_provider()
    if provider is None:
        return (
            "❌ Weather analysis is disabled (WEATHER_PROVIDER=off, or QWeather "
            "selected without QWEATHER_API_KEY/QWEATHER_API_HOST). Unset "
            "WEATHER_PROVIDER to use free Open-Meteo, or use "
            "tesla_efficiency_by_temp for the temperature-only curve."
        )
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    effective_car_id = car_id if car_id is not None else CAR_ID
    # Cache the whole computed result 6h — historical weather never changes and
    # the API calls are the expensive part.
    return await _cached_result(
        _vkey("efw", effective_car_id, days, provider),
        ttl=21600,
        fn=lambda: _efficiency_by_weather_compute(effective_car_id, days),
    )


async def _efficiency_by_weather_compute(effective_car_id: int, days: int) -> str:
    sample_max = int(os.environ.get("TESLA_WEATHER_SAMPLE_MAX", "60"))
    cutoff = _cutoff_from_days(days).isoformat()
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    rows = await _query_async(
        """
        SELECT d.start_date,
               GREATEST(d.start_ideal_range_km - d.end_ideal_range_km, 0) * %s AS kwh,
               d.distance AS km,
               sp.latitude  AS slat, sp.longitude AS slon,
               ep.latitude  AS elat, ep.longitude AS elon
        FROM drives d
        LEFT JOIN positions sp ON sp.id = d.start_position_id
        LEFT JOIN positions ep ON ep.id = d.end_position_id
        WHERE d.car_id = %s AND d.distance > 1
          AND (d.start_ideal_range_km - d.end_ideal_range_km) > 0
          AND d.start_date >= %s
        ORDER BY d.start_date DESC
        LIMIT %s
        """,
        (kwh_per_km, effective_car_id, cutoff, sample_max),
    )
    if not rows:
        return "Not enough driving data in this period for weather analysis."

    # Aggregate per weather bucket.
    provider = _weather_provider() or "qweather"
    buckets: dict[str, dict] = {}
    sampled = 0
    geocoded = 0
    # Per-(grid,date) historical cache for this run (avoid repeat API calls).
    hist_cache: dict[str, dict | None] = {}
    # OPT-12: pre-compute (mlat, mlon, date_str) per row, dedupe by grid key
    # and (grid, date) so we can fire historical lookups in parallel via
    # asyncio.gather instead of N sequential awaits.
    prepped: list[dict] = []
    for r in rows:
        slat, slon = r.get("slat"), r.get("slon")
        elat, elon = r.get("elat"), r.get("elon")
        pts = [(a, b) for a, b in ((slat, slon), (elat, elon)) if a is not None and b is not None]
        if not pts:
            continue
        if len(pts) == 2:
            mlat = (float(pts[0][0]) + float(pts[1][0])) / 2
            mlon = (float(pts[0][1]) + float(pts[1][1])) / 2
        else:
            mlat, mlon = float(pts[0][0]), float(pts[0][1])
        sd = r.get("start_date")
        if sd is None:
            continue
        if isinstance(sd, str):
            try:
                sd = datetime.fromisoformat(sd)
            except ValueError:
                continue
        # Weather APIs take the local calendar date; a UTC date puts every
        # drive before 08:00 in UTC+8 on the previous day.
        date_str = _coerce_dt(sd).astimezone(USER_TZ).strftime("%Y%m%d")
        prepped.append({"r": r, "mlat": mlat, "mlon": mlon, "date_str": date_str})

    # Dedupe historical calls by (grid, date) and fire in parallel.
    hist_keys: dict[str, tuple[float, float, str]] = {}
    for p in prepped:
        gk = f"{round(p['mlat'], 2)},{round(p['mlon'], 2)}"
        hk = f"{gk}:{p['date_str']}"
        if hk not in hist_keys:
            hist_keys[hk] = (p["mlat"], p["mlon"], p["date_str"])
    if hist_keys:
        hk_list = list(hist_keys.keys())
        hist_results = await asyncio.gather(
            *[_weather_historical(lat, lon, dt)
              for lat, lon, dt in (hist_keys[k] for k in hk_list)],
            return_exceptions=True,
        )
        for k, v in zip(hk_list, hist_results):
            hist_cache[k] = None if isinstance(v, Exception) else v

    # Now iterate prepped rows using cached results
    for p in prepped:
        gk = f"{round(p['mlat'], 2)},{round(p['mlon'], 2)}"
        hkey = f"{gk}:{p['date_str']}"
        hist = hist_cache.get(hkey)
        if hist is None:
            continue
        geocoded += 1
        bucket = hist.get("bucket") or "other"
        sampled += 1
        agg = buckets.setdefault(bucket, {"trips": 0, "km": 0.0, "kwh": 0.0})
        agg["trips"] += 1
        agg["km"] += float(p["r"].get("km") or 0)
        agg["kwh"] += float(p["r"].get("kwh") or 0)

    if not buckets:
        return _UncachedResult(
            "Could not back-fill weather for the sampled drives "
            "(no historical match or API limit). Try a shorter period."
        )

    label = {
        "clear": "☀️ Clear", "cloudy": "⛅ Cloudy", "rain": "🌧️ Rain",
        "snow": "❄️ Snow", "fog": "🌫️ Fog/Haze", "wind": "💨 Windy", "other": "🌡️ Other",
    }
    # Order by severity (most impactful first), then by trips.
    order = ["snow", "rain", "fog", "wind", "cloudy", "clear", "other"]
    sorted_buckets = sorted(
        buckets.items(),
        key=lambda kv: (order.index(kv[0]) if kv[0] in order else 99),
    )

    unit_e = "Wh/km" if USE_METRIC_UNITS else "Wh/mi"
    unit_d = "km" if USE_METRIC_UNITS else "Miles"
    provider_label = "Open-Meteo historical" if provider == "open-meteo" else "QWeather historical"
    lines = [f"**Efficiency by Weather** ({provider_label})\n"]
    lines.append(f"{'Condition':<14} {'Trips':>6} {unit_e:>8} {unit_d:>10}")
    lines.append("-" * 42)
    # Compute a clear-weather baseline for relative comparison.
    baseline = None
    rows_out = []
    for bkt, agg in sorted_buckets:
        km = agg["km"]
        kwh = agg["kwh"]
        if USE_METRIC_UNITS:
            dist = km
            wh = round(kwh * 1000 / km) if km > 0 else 0
        else:
            dist = km * 0.621371
            wh = round(kwh * 1000 / dist) if dist > 0 else 0
        rows_out.append((bkt, agg["trips"], wh, dist))
        if bkt == "clear" and wh > 0:
            baseline = wh
    for bkt, trips, wh, dist in rows_out:
        lines.append(f"{label.get(bkt, bkt):<14} {trips:>6} {wh:>7} {round(dist):>9,}")

    if baseline:
        deltas = []
        for bkt, trips, wh, dist in rows_out:
            if bkt != "clear" and wh > 0:
                pct = round((wh - baseline) / baseline * 100)
                if pct != 0:
                    deltas.append(f"{label.get(bkt, bkt).split()[0]} {'+' if pct > 0 else ''}{pct}%")
        if deltas:
            lines.append("\nvs clear: " + ", ".join(deltas))

    if provider == "open-meteo":
        source_note = "天气来自 Open-Meteo 历史数据 (Weather data by Open-Meteo.com)"
    else:
        source_note = "天气来自和风历史数据"
    lines.append(
        f"\n*采样 {sampled} 段行程（最多 {sample_max}）；能耗基于续航差值估算。"
        f"{source_note}，按行程中点坐标+日期回填。*"
    )
    return "\n".join(lines)


@mcp.tool()
async def tesla_charging_by_location(days: int = 0, car_id: int | None = None) -> str:
    """Charging sessions grouped by location.

    Args:
        days: Number of days to look back (default: 0 = all time)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_charging_by_location called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # R-M4 fix: reject negative days instead of silently falling back to
    # all-time (which used to scan the whole charging_processes table on
    # a typo like days=-30). days=0 stays as the documented "all time".
    if days is None or days < 0:
        return f"❌ days must be >= 0 (0 = all time), got {days!r}."
    # PERF: cache 30min — charging sessions don't appear that often.
    return await _cached_result(
        _vkey("cbl", effective_car_id, days),
        ttl=1800,
        fn=lambda: _charging_by_location_compute(effective_car_id, days),
    )


async def _charging_by_location_compute(effective_car_id: int, days: int) -> str:
    # Guard: only days > 0 enables the date filter. days == 0 → all time.
    # Negative or other values fall back to all-time silently so old callers
    # don't crash; explicit >= 1 would be stricter but breaks the documented
    # default (`days: int = 0` = all time).
    date_filter = ""
    params = [effective_car_id]
    if days and days > 0:
        cutoff = _cutoff_from_days(days).isoformat()
        date_filter = "AND cp.start_date >= %s"
        params.append(cutoff)

    rows = await _query_async(f"""
        SELECT COALESCE(gf.name, a.display_name) AS location,
               COUNT(*) AS sessions,
               COALESCE(SUM(cp.charge_energy_added), 0) AS total_kwh,
               COALESCE(AVG(cp.charge_energy_added), 0) AS avg_kwh,
               COALESCE(MIN(cp.start_battery_level), 0) AS min_start_battery,
               COALESCE(MAX(cp.end_battery_level), 0) AS max_end_battery,
               COALESCE(SUM(cp.duration_min), 0) AS total_min,
               COALESCE(SUM(cp.cost), 0) AS total_cost
        FROM charging_processes cp
        LEFT JOIN geofences gf ON cp.geofence_id = gf.id
        LEFT JOIN addresses a ON cp.address_id = a.id
        WHERE cp.car_id = %s AND cp.end_date IS NOT NULL {date_filter}
        GROUP BY COALESCE(gf.name, a.display_name)
        ORDER BY total_kwh DESC
        {_limit_sql(LIMIT_CHARGING_BY_LOC)}
    """, tuple(params))

    if not rows:
        return "No charging data yet."

    period = f"last {days} days" if days > 0 else "all time"
    lines = [f"**Charging by Location** ({period})\n"]
    for r in rows:
        loc = r.get("location") or "Unknown"
        sessions = r.get("sessions", 0)
        kwh = r.get("total_kwh", 0)
        total_cost = r.get("total_cost", 0)
        min_bat = r.get("min_start_battery", 0)
        max_bat = r.get("max_end_battery", 0)
        bat_range = f"{min_bat:.0f}%→{max_bat:.0f}%" if min_bat and max_bat else "N/A"
        cost_str = f"RMB{total_cost:.2f}" if total_cost else "N/A"
        lines.append(
            f"- **{loc}**: {sessions} sessions, {kwh:.1f} kWh, "
            f"battery {bat_range} (~{cost_str})"
        )

    return "\n".join(lines)


@mcp.tool()
async def tesla_top_destinations(limit: int = 15, car_id: int | None = None) -> str:
    """Most visited locations ranked by number of visits.

    Args:
        limit: Number of destinations to show (default: 15, max: 100)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_top_destinations called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    if limit <= 0 or limit > 100:
        return "❌ limit must be between 1 and 100"
    # PERF: cache 30min — visited destinations evolve slowly.
    return await _cached_result(
        _vkey("td", effective_car_id, limit),
        ttl=1800,
        fn=lambda: _top_destinations_compute(effective_car_id, limit),
    )


async def _top_destinations_compute(effective_car_id: int, limit: int) -> str:
    # 按坐标聚合（精度 0.002 度 ≈ 220m），避免 GPS 漂移导致同一地点被分成多个 address_id
    rows = await _query_async(
        """
        SELECT
            -- 代表地址：该坐标簇里出现次数最多的 display_name（优先 geofence）
            MODE() WITHIN GROUP (ORDER BY COALESCE(gf.name, ea.display_name)) AS destination,
            COUNT(*) AS visits,
            COALESCE(SUM(d.distance), 0) AS total_km
        FROM drives d
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        LEFT JOIN geofences gf ON d.end_geofence_id = gf.id
        JOIN positions p ON d.end_position_id = p.id
        WHERE d.car_id = %s AND d.distance > 1
          AND p.latitude IS NOT NULL AND p.longitude IS NOT NULL
        GROUP BY FLOOR(p.latitude / 0.002), FLOOR(p.longitude / 0.002)
        HAVING MODE() WITHIN GROUP (ORDER BY COALESCE(gf.name, ea.display_name)) IS NOT NULL
        ORDER BY visits DESC
        LIMIT %s
    """,
        (effective_car_id, limit,),
    )

    if not rows:
        return "No driving data yet."

    lines = ["**Top Destinations**\n"]
    for i, r in enumerate(rows, 1):
        dest = r.get("destination") or "Unknown"
        visits = r.get("visits", 0)
        km = r.get("total_km") or 0
        lines.append(f"{i}. {dest} -- {visits} visits ({_format_distance(km)} total)")

    return "\n".join(lines)


@mcp.tool()
async def tesla_longest_trips(limit: int = 10, car_id: int | None = None) -> str:
    """Top drives ranked by distance -- your epic road trips.

    Args:
        limit: Number of trips to show (default: 10, max: 100)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_longest_trips called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    if limit <= 0 or limit > 100:
        return "❌ limit must be between 1 and 100"
    rows = await _query_async(
        """
        SELECT d.start_date, d.distance, d.duration_min,
               GREATEST(d.start_ideal_range_km - d.end_ideal_range_km, 0)
                   * %s AS consumption_kwh,
               sa.display_name AS start_loc,
               ea.display_name AS end_loc
        FROM drives d
        LEFT JOIN addresses sa ON d.start_address_id = sa.id
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        WHERE d.car_id = %s AND d.distance > 0
        ORDER BY d.distance DESC
        LIMIT %s
    """,
        (_get_car_config(effective_car_id)["kwh_per_km"], effective_car_id, limit,),
    )

    if not rows:
        return "No driving data yet."

    lines = ["**Longest Trips**\n"]
    for i, r in enumerate(rows, 1):
        dist_km = r.get("distance") or 0
        dur = r.get("duration_min") or 0
        start = r.get("start_loc") or "?"
        end = r.get("end_loc") or "?"
        date = _format_dt(r.get("start_date"))[:10]
        kwh = r.get("consumption_kwh") or 0
        lines.append(f"{i}. {_format_distance(dist_km)} -- {start} -> {end} ({date}, {dur}min, {kwh:.1f}kWh)")

    lines.append("\n*注：单次能耗基于续航差值估算，实际充电量可能更高。*")
    return "\n".join(lines)


@mcp.tool()
async def tesla_monthly_report(year: int, month: int, car_id: int | None = None) -> str:
    """Monthly driving report with stats and comparison to previous month.

    Args:
        year: Year (e.g., 2026)
        month: Month (1-12)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_monthly_report called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    # Validate parameters
    if month < 1 or month > 12:
        return "❌ month must be between 1 and 12"
    if year < 2000 or year > 2100:
        return "❌ year must be between 2000 and 2100"

    # PERF: cache only HISTORICAL months (immutable). Current month is skipped
    # because data is still being appended.
    today = datetime.now(USER_TZ)
    is_current_month = (year == today.year and month == today.month)
    if not is_current_month:
        return await _cached_result(
            _vkey("mr", effective_car_id, year, month),
            ttl=86400,  # 1 day; historical data doesn't change
            fn=lambda: _monthly_report_compute(effective_car_id, year, month),
        )
    return await _monthly_report_compute(effective_car_id, year, month)


async def _monthly_report_compute(effective_car_id: int, year: int, month: int) -> str:
    # TZ: half-open boundaries in user-local TZ then converted to UTC for SQL.
    # Sibling tools (generate_monthly_driving_report, get_vehicle_persona_status,
    # tesla_driving_score) use the same conversion; naive datetimes would
    # silently shift the queried window by up to ±14h for non-UTC users.
    start_local = datetime(year, month, 1, tzinfo=USER_TZ)
    if month == 12:
        next_local = datetime(year + 1, 1, 1, tzinfo=USER_TZ)
    else:
        next_local = datetime(year, month + 1, 1, tzinfo=USER_TZ)
    if month == 1:
        prev_local = datetime(year - 1, 12, 1, tzinfo=USER_TZ)
    else:
        prev_local = datetime(year, month - 1, 1, tzinfo=USER_TZ)
    start = start_local.astimezone(timezone.utc)
    next_start = next_local.astimezone(timezone.utc)
    prev_start = prev_local.astimezone(timezone.utc)

    car_cfg = _get_car_config(effective_car_id)
    kwh_per_km = car_cfg["kwh_per_km"]
    pct_to_kwh = car_cfg["kwh"] / 100.0  # 1% battery -> kWh (vampire column)

    # PERF: 4 queries -> 2 queries via FILTER (WHERE).
    # Drives: trips/km/min/drive_kwh for current month + km/drive_kwh for prev
    # month, single scan.
    drive_row = await _query_one_async(
        """
        SELECT
            COUNT(*) FILTER (WHERE start_date >= %s AND start_date < %s)               AS cur_trips,
            COALESCE(SUM(distance) FILTER (WHERE start_date >= %s AND start_date < %s), 0)     AS cur_km,
            COALESCE(SUM(duration_min) FILTER (WHERE start_date >= %s AND start_date < %s), 0) AS cur_min,
            COALESCE(SUM(distance) FILTER (WHERE start_date >= %s AND start_date < %s), 0)     AS prev_km,
            COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0) * %s) FILTER (WHERE start_date >= %s AND start_date < %s AND start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS cur_drive_kwh,
            COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0) * %s) FILTER (WHERE start_date >= %s AND start_date < %s AND start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS prev_drive_kwh
        FROM drives
        WHERE car_id = %s AND distance > 0
          AND start_date >= %s AND start_date < %s
        """,
        (
            start.isoformat(), next_start.isoformat(),       # cur_trips
            start.isoformat(), next_start.isoformat(),       # cur_km
            start.isoformat(), next_start.isoformat(),       # cur_min
            prev_start.isoformat(), start.isoformat(),       # prev_km
            kwh_per_km, start.isoformat(), next_start.isoformat(),  # cur_drive_kwh
            kwh_per_km, prev_start.isoformat(), start.isoformat(),  # prev_drive_kwh
            effective_car_id,
            prev_start.isoformat(), next_start.isoformat(),  # window guard
        ),
    )
    drive_row = drive_row or {}
    trips         = drive_row.get("cur_trips") or 0
    km            = drive_row.get("cur_km") or 0
    minutes       = drive_row.get("cur_min") or 0
    prev_km       = drive_row.get("prev_km") or 0
    drive_kwh     = drive_row.get("cur_drive_kwh") or 0
    prev_drive_kwh = drive_row.get("prev_drive_kwh") or 0

    # Charging: cost + actual kWh for current month + prev kWh, single scan.
    charge_row = await _query_one_async(
        """
        SELECT
            COALESCE(SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)) FILTER (WHERE start_date >= %s AND start_date < %s), 0) AS cur_cost,
            COUNT(*) FILTER (WHERE cost IS NULL AND charge_energy_added > 0 AND start_date >= %s AND start_date < %s)               AS cur_cost_missing,
            COALESCE(SUM(charge_energy_added) FILTER (WHERE start_date >= %s AND start_date < %s), 0)   AS cur_charge_kwh,
            COALESCE(SUM(charge_energy_added) FILTER (WHERE start_date >= %s AND start_date < %s), 0)   AS prev_charge_kwh
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NOT NULL
          AND start_date >= %s AND start_date < %s
        """,
        (
            _default_electricity_rate(),
            start.isoformat(), next_start.isoformat(),       # cur_cost
            start.isoformat(), next_start.isoformat(),       # cur_cost_missing
            start.isoformat(), next_start.isoformat(),       # cur_charge_kwh
            prev_start.isoformat(), start.isoformat(),       # prev_charge_kwh
            effective_car_id,
            prev_start.isoformat(), next_start.isoformat(),  # window guard
        ),
    )
    charge_row = charge_row or {}
    total_cost    = charge_row.get("cur_cost") or 0
    cost_note     = " (含估算)" if charge_row.get("cur_cost_missing") else ""
    charge_kwh    = charge_row.get("cur_charge_kwh") or 0
    prev_charge_kwh = charge_row.get("prev_charge_kwh") or 0

    # Vampire drain: parked battery% drop (drive_end -> next event) per month.
    # Returns pct sums for current and prev month; multiplied by pct_to_kwh.
    # BUG-D fix: classify events with `kind` so a long drive_end -> drive_start
    # pair is NOT counted as vampire (it was, because the kind filter was missing).
    # Also uses VAMPIRE_MIN_HOURS/MAX_HOURS parameters instead of hardcoded 8/168
    # so this stays in sync with the standalone tesla_vampire_drain tool.
    vampire_row = await _query_one_async(
        f"""
        WITH events AS ({_VAMPIRE_EVENTS_CTE}),
        ordered AS ({_VAMPIRE_ORDERED_CTE}),
        matches AS (
            SELECT ts, battery_level, next_battery_level, next_ts
            FROM ordered
            {_VAMPIRE_MATCH_FILTER}
        )
        SELECT
            COALESCE(SUM(GREATEST(battery_level - next_battery_level, 0)) FILTER (WHERE ts >= %s AND ts < %s), 0) AS cur_vampire_pct,
            COALESCE(SUM(GREATEST(battery_level - next_battery_level, 0)) FILTER (WHERE ts >= %s AND ts < %s), 0) AS prev_vampire_pct
        FROM matches
        """,
        (effective_car_id, effective_car_id, effective_car_id,
         VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS,
         start.isoformat(), next_start.isoformat(),
         prev_start.isoformat(), start.isoformat()),
    )
    vampire_row = vampire_row or {}
    vampire_kwh     = (vampire_row.get("cur_vampire_pct") or 0) * pct_to_kwh
    prev_vampire_kwh = (vampire_row.get("prev_vampire_pct") or 0) * pct_to_kwh

    # Backwards-compat: legacy "kwh" used in vs-prev comparison. Prefer
    # charge_kwh (what you actually paid for) when available; otherwise fall
    # back to drive_kwh so the line still makes sense.
    kwh = charge_kwh if charge_kwh > 0 else drive_kwh
    prev_kwh = prev_charge_kwh if prev_charge_kwh > 0 else prev_drive_kwh

    if USE_METRIC_UNITS:
        lines = [
            f"**Monthly Report -- {year}-{month:02d}**",
            "*Energy split into three independent categories — never mixed:*\n",
        ]
        lines.append(f"Trips: {trips}")
        lines.append(f"Distance: {km:.1f} km")
        lines.append(f"Driving energy (行驶能耗, range-drop est.): {drive_kwh:.1f} kWh")
        lines.append(f"Charging energy (充电能耗, sessions): {charge_kwh:.1f} kWh")
        lines.append(f"Vampire drain (停车耗电, parked): {vampire_kwh:.1f} kWh")
        # Wh/km uses ONLY driving kWh — charging losses & vampire drain excluded
        lines.append(f"Avg efficiency (driving): {_format_efficiency(drive_kwh, km)}")
        lines.append(f"Charging cost: RMB{total_cost:.2f}{cost_note}" if total_cost else "Charging cost: N/A")
        lines.append(f"Time driving: {minutes} min")
    else:
        mi = round(km * 0.621371)
        wh_mi = round(drive_kwh * 1000 / mi) if mi > 0 else 0
        lines = [
            f"**Monthly Report -- {year}-{month:02d}**",
            "*Energy split into three independent categories — never mixed:*\n",
        ]
        lines.append(f"Trips: {trips}")
        lines.append(f"Distance: {mi} mi ({km:.1f} km)")
        lines.append(f"Driving energy (range-drop est.): {drive_kwh:.1f} kWh")
        lines.append(f"Charging energy (sessions): {charge_kwh:.1f} kWh")
        lines.append(f"Vampire drain (parked): {vampire_kwh:.1f} kWh")
        lines.append(f"Avg efficiency (driving): {wh_mi} Wh/mi")
        lines.append(f"Charging cost: ${total_cost:.2f}{cost_note}" if total_cost else "Charging cost: N/A")
        lines.append(f"Time driving: {minutes} min")

    if prev_km > 0:
        dist_delta = round((km - prev_km) / prev_km * 100)
        drive_delta = round((drive_kwh - prev_drive_kwh) / prev_drive_kwh * 100) if prev_drive_kwh > 0 else 0
        charge_delta = round((charge_kwh - prev_charge_kwh) / prev_charge_kwh * 100) if prev_charge_kwh > 0 else 0
        vampire_delta = round((vampire_kwh - prev_vampire_kwh) / prev_vampire_kwh * 100) if prev_vampire_kwh > 0 else 0
        lines.append(
            f"\nvs prev month: distance {dist_delta:+d}%, "
            f"drive {drive_delta:+d}%, charge {charge_delta:+d}%, vampire {vampire_delta:+d}%"
        )

    return "\n".join(lines)


@mcp.tool()
async def tesla_tpms_status(car_id: int | None = None) -> str:
    """Current TPMS pressures with warnings for anomalies.

    Reads from the latest position record in TeslaMate.
    Warns if any tyre is below TESLA_TPMS_MIN_THRESHOLD or above
    TESLA_TPMS_MAX_THRESHOLD, or differs from the average by > 0.15 bar.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_tpms_status called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    pos = await _query_one_async("""
        SELECT date,
               tpms_pressure_fl, tpms_pressure_fr,
               tpms_pressure_rl, tpms_pressure_rr
        FROM positions
        WHERE car_id = %s
          AND (tpms_pressure_fl IS NOT NULL OR tpms_pressure_fr IS NOT NULL
               OR tpms_pressure_rl IS NOT NULL OR tpms_pressure_rr IS NOT NULL)
        ORDER BY id DESC
        LIMIT 1
    """, (effective_car_id,))

    positions = [
        ("tpms_pressure_fl", "Front Left"),
        ("tpms_pressure_fr", "Front Right"),
        ("tpms_pressure_rl", "Rear Left"),
        ("tpms_pressure_rr", "Rear Right"),
    ]
    pressures = {}
    lines = ["**TPMS Status**\n"]

    if not pos:
        return "No TPMS data available."

    for key, label in positions:
        bar = pos.get(key)
        if bar is None:
            lines.append(f"{label}: N/A")
            continue
        if USE_METRIC_UNITS:
            display = f"{bar:.2f} bar"
        else:
            display = f"{round(bar * 14.5038, 1)} psi"
        status = "OK"
        if bar < TPMS_MIN:
            status = f"LOW (< {TPMS_MIN} bar)"
        elif bar > TPMS_MAX:
            status = f"HIGH (> {TPMS_MAX} bar)"
        pressures[key] = bar
        lines.append(f"{label}: {display} -- {status}")

    # Consistency check
    if len(pressures) >= 3:
        vals = list(pressures.values())
        avg = sum(vals) / len(vals)
        for key, bar in pressures.items():
            if abs(bar - avg) > TPMS_WARN_DELTA:
                label = dict(positions).get(key, key)
                if USE_METRIC_UNITS:
                    lines.append(f"  ! {label} deviates {abs(bar-avg):.2f} bar from average")
                else:
                    lines.append(f"  ! {label} deviates {abs(bar-avg)*14.5038:.1f} psi from average")
        if USE_METRIC_UNITS:
            lines.append(f"Average: {round(avg,2)} bar")
        else:
            lines.append(f"Average: {round(avg*14.5038,1)} psi")

    lines.append(f"\nLast reading: {_format_dt(pos.get('date'))}")
    return "\n".join(lines)


@mcp.tool()
async def tesla_tpms_history(days: int = 30, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Recent TPMS pressure history from TeslaMate.

    Shows the average and min/max pressures recorded in positions table.
    Note: TeslaMate only stores positions during drives/charging, not while parked.

    Args:
        days: Number of days to look back (default: 30)
        start_date: Filter TPMS from this date (YYYY-MM-DD), overrides days param
        end_date: Filter TPMS until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_tpms_history called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    # OPT-3: cache 30min — TPMS bucket aggregation is moderate cost.
    return await _cached_result(
        # Key on the caller's arguments: the resolved bounds contain "now" and
        # would make every key unique.
        _vkey("tpms_hist", effective_car_id, days, start_date, end_date),
        ttl=1800,
        fn=lambda: _tpms_history_compute(
            effective_car_id, days, date_from_dt, date_to_dt,
            start_date, end_date),
    )


async def _tpms_history_compute(effective_car_id, days, date_from_dt, date_to_dt,
                                start_date, end_date):
    cutoff = date_from_dt.isoformat() if date_from_dt else _cutoff_from_days(days).isoformat()
    end_boundary = date_to_dt.isoformat() if date_to_dt else None
    # 4 小时桶聚合：每天 6 个数据点，30 天 × 6 = 180 条刚好
    rows = await _query_async(
        f"""
        SELECT
            date_trunc('hour', date)
              - INTERVAL '1 hour' * (EXTRACT(HOUR FROM date)::int %% 4) AS bucket,
            AVG(tpms_pressure_fl) AS fl_avg,
            AVG(tpms_pressure_fr) AS fr_avg,
            AVG(tpms_pressure_rl) AS rl_avg,
            AVG(tpms_pressure_rr) AS rr_avg,
            MIN(tpms_pressure_fl) AS fl_min, MAX(tpms_pressure_fl) AS fl_max,
            MIN(tpms_pressure_fr) AS fr_min, MAX(tpms_pressure_fr) AS fr_max,
            MIN(tpms_pressure_rl) AS rl_min, MAX(tpms_pressure_rl) AS rl_max,
            MIN(tpms_pressure_rr) AS rr_min, MAX(tpms_pressure_rr) AS rr_max
        FROM positions
        WHERE car_id = %s AND date >= %s AND (date < %s OR %s IS NULL)
          AND (tpms_pressure_fl IS NOT NULL OR tpms_pressure_fr IS NOT NULL)
        GROUP BY bucket
        ORDER BY bucket DESC
        {_limit_sql(LIMIT_TPMS_HISTORY)}
        """,
        (effective_car_id, cutoff, end_boundary, end_boundary),
    )

    date_range = f"{start_date or 'last ' + str(days) + ' days'} to {end_date or 'today'}"
    if not rows:
        return f"No TPMS data ({date_range})."

    unit_label = "bar" if USE_METRIC_UNITS else "psi"
    lines = [f"**TPMS History** ({date_range}, {len(rows)} 4-hour buckets, avg values)\n"]

    # 波动阈值：单个桶内 (max-min) 超过 0.2 bar 才显示 min/max 详情
    VOLATILITY_THRESHOLD = 0.2  # bar

    def _fmt(v):
        """格式化单个压力值"""
        if v is None:
            return "--"
        if USE_METRIC_UNITS:
            return f"{v:.2f}"
        return f"{round(v * 14.5038, 1)}"

    for r in rows:
        bucket_str = _format_dt(r.get("bucket"))
        fl_avg = r.get("fl_avg")
        fr_avg = r.get("fr_avg")
        rl_avg = r.get("rl_avg")
        rr_avg = r.get("rr_avg")
        lines.append(
            f"{bucket_str}: FL={_fmt(fl_avg)} FR={_fmt(fr_avg)} "
            f"RL={_fmt(rl_avg)} RR={_fmt(rr_avg)} {unit_label}"
        )

        # 异常波动检测：任一轮 max-min > 0.2 bar 就附详情
        anomalies = []
        for label, vmin, vmax in [
            ("FL", r.get("fl_min"), r.get("fl_max")),
            ("FR", r.get("fr_min"), r.get("fr_max")),
            ("RL", r.get("rl_min"), r.get("rl_max")),
            ("RR", r.get("rr_min"), r.get("rr_max")),
        ]:
            if vmin is not None and vmax is not None and (vmax - vmin) > VOLATILITY_THRESHOLD:
                anomalies.append(f"{label}:{_fmt(vmin)}→{_fmt(vmax)}")
        if anomalies:
            lines.append(f"  ⚠ 波动 > {VOLATILITY_THRESHOLD} bar: {', '.join(anomalies)}")

    return "\n".join(lines)


@mcp.tool()
async def tesla_monthly_summary(months: int = 6, car_id: int | None = None) -> str:
    """Monthly driving summary -- splits energy into three independent categories:

      * Drive kWh   -- estimated from drive range-drop (行驶能耗)
      * Charge kWh  -- energy added during charging sessions (充电能耗)
      * Vampire kWh -- parked drain between drive_end and next event (停车耗电)

    Wh/km uses ONLY driving kWh so efficiency is not contaminated by charging
    losses or vampire drain. The three categories are summed independently
    from their respective primary sources and never mixed in calculations.

    Args:
        months: Number of months to show (default: 6, max: 120)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_monthly_summary called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    cfg_err = _check_car_config(effective_car_id)
    if cfg_err:
        return cfg_err
    if months <= 0 or months > 120:
        return "❌ months must be between 1 and 120"
    car_cfg = _get_car_config(effective_car_id)
    kwh_per_km = car_cfg["kwh_per_km"]
    pct_to_kwh = car_cfg["kwh"] / 100.0  # 1% battery -> kWh (vampire column)
    rows = await _query_async(
        f"""
        WITH drives_m AS (
            SELECT date_trunc('month', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s) AS month,
                   COUNT(id) AS trips,
                   COALESCE(SUM(distance), 0) AS total_km,
                   COALESCE(SUM(duration_min), 0) AS total_min,
                   COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0) * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS drive_kwh
            FROM drives
            WHERE car_id = %s AND distance > 0
            GROUP BY date_trunc('month', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s)
        ),
        charging_m AS (
            SELECT date_trunc('month', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s) AS month,
                   SUM(charge_energy_added) AS charge_kwh,
                   SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)) AS total_cost,
                   COUNT(*) FILTER (WHERE cost IS NULL AND charge_energy_added > 0) AS cost_missing
            FROM charging_processes
            WHERE car_id = %s AND end_date IS NOT NULL
            GROUP BY date_trunc('month', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s)
        ),
        events AS ({_VAMPIRE_EVENTS_CTE}),
        ordered AS ({_VAMPIRE_ORDERED_CTE}),
        vampire_m AS (
            SELECT date_trunc('month', ts AT TIME ZONE 'UTC' AT TIME ZONE %s) AS month,
                   SUM(GREATEST(battery_level - next_battery_level, 0)) AS vampire_pct_sum
            FROM ordered
            {_VAMPIRE_MATCH_FILTER}
            GROUP BY date_trunc('month', ts AT TIME ZONE 'UTC' AT TIME ZONE %s)
        )
        SELECT d.month, d.trips, d.total_km, d.total_min,
               d.drive_kwh,
               COALESCE(c.charge_kwh, 0) AS charge_kwh,
               COALESCE(v.vampire_pct_sum, 0) * %s AS vampire_kwh,
               COALESCE(c.total_cost, 0) AS total_cost,
               COALESCE(c.cost_missing, 0) AS cost_missing
        FROM drives_m d
        LEFT JOIN charging_m c ON d.month = c.month
        LEFT JOIN vampire_m v ON d.month = v.month
        ORDER BY d.month DESC
        LIMIT %s
        """,
        # REGRESSION-v1.2.4 (B12): USER_TZ is now bound to every date_trunc so
        # month-bucketing respects the user's timezone rather than the Postgres
        # session timezone. Sibling tools (_monthly_report_compute,
        # generate_monthly_driving_report, etc.) already do this in Python via
        # `datetime(..., tzinfo=USER_TZ).astimezone(timezone.utc)`; tesla_monthly_summary
        # was the odd one out because it groups server-side.
        (str(USER_TZ), kwh_per_km, effective_car_id, str(USER_TZ),
         str(USER_TZ), _default_electricity_rate(), effective_car_id, str(USER_TZ),
         effective_car_id, effective_car_id, effective_car_id,
         str(USER_TZ), VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS, str(USER_TZ),
         pct_to_kwh,
         months),
    )

    if not rows:
        return "No driving data yet."

    if USE_METRIC_UNITS:
        lines = [
            "**Monthly Summary**",
            "*kWh split into three independent categories: "
            "Drive (range-drop estimate) | Charge (kWh added) | Vampire (parked drain). "
            "Wh/km uses driving kWh only -- never mixed.*\n",
        ]
        lines.append(
            f"{'Month':<10} {'Trips':>5} {'km':>9} "
            f"{'Drive kWh':>10} {'Charge kWh':>11} {'Vampire kWh':>12} "
            f"{'Wh/km':>7} {'Cost':>10}"
        )
        lines.append("-" * 84)

        for r in rows:
            month = str(r.get("month", ""))[:7]
            trips = r.get("trips", 0)
            km = r.get("total_km") or 0
            drive_kwh = r.get("drive_kwh") or 0
            charge_kwh = r.get("charge_kwh") or 0
            vampire_kwh = r.get("vampire_kwh") or 0
            total_cost = r.get("total_cost") or 0
            # Wh/km uses ONLY driving kWh -- keeps the metric free of charging
            # losses and vampire drain contamination.
            eff_str = _format_efficiency(drive_kwh, km) if km > 0 else "N/A"
            cost_str = f"RMB{total_cost:.2f}" if total_cost else "N/A"
            if total_cost and r.get("cost_missing"):
                cost_str += "*"
            lines.append(
                f"{month:<10} {trips:>5} {km:>9,.0f} "
                f"{drive_kwh:>10.1f} {charge_kwh:>11.1f} {vampire_kwh:>12.1f} "
                f"{eff_str:>7} {cost_str:>10}"
            )
    else:
        lines = [
            "**Monthly Summary**",
            "*kWh split into three independent categories: "
            "Drive (range-drop estimate) | Charge (kWh added) | Vampire (parked drain). "
            "Wh/mi uses driving kWh only -- never mixed.*\n",
        ]
        lines.append(
            f"{'Month':<10} {'Trips':>5} {'Miles':>9} "
            f"{'Drive kWh':>10} {'Charge kWh':>11} {'Vampire kWh':>12} "
            f"{'Wh/mi':>7} {'Cost':>10}"
        )
        lines.append("-" * 84)

        for r in rows:
            month = str(r.get("month", ""))[:7]
            trips = r.get("trips", 0)
            km = r.get("total_km") or 0
            mi = round(km * 0.621371)
            drive_kwh = r.get("drive_kwh") or 0
            charge_kwh = r.get("charge_kwh") or 0
            vampire_kwh = r.get("vampire_kwh") or 0
            total_cost = r.get("total_cost") or 0
            wh_mi = round(drive_kwh * 1000 / mi) if mi > 0 else 0
            cost_str = f"${total_cost:.2f}" if total_cost else "N/A"
            if total_cost and r.get("cost_missing"):
                cost_str += "*"
            lines.append(
                f"{month:<10} {trips:>5} {mi:>9,} "
                f"{drive_kwh:>10.1f} {charge_kwh:>11.1f} {vampire_kwh:>12.1f} "
                f"{wh_mi:>7} {cost_str:>10}"
            )

    if any(r.get("cost_missing") for r in rows):
        lines.append("\n*费用带 * 的月份含估算：缺少费用的充电按默认电价计算。")

    return "\n".join(lines)


@mcp.tool()
async def tesla_vampire_drain(days: int = 14, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str:
    """Vampire drain analysis -- battery loss while parked overnight.

    Checks for periods where the car was parked (no drives) for 8+ hours
    and measures battery drop. A parked period is tagged "露营模式" when the
    AVERAGE drain rate over the parked period is ≥
    `TESLA_CAMPING_KWH_PER_HOUR` (default **0.8 kWh/h**). The kWh conversion
    uses a **fixed 75 kWh reference battery** — so the threshold does NOT
    change whether the car is 75 / 82 / 100 kWh. Sentry and third-party-app
    activity are NOT distinguished from camping use: any aggregate drain rate
    at or above the threshold is flagged. If QWeather is configured, the
    current weather at the parking location is shown for the worst few events
    AND every camping-mode event (display-only).

    Args:
        days: Number of days to analyze (default: 14)
        start_date: Filter drain from this date (YYYY-MM-DD), overrides days param
        end_date: Filter drain until this date (YYYY-MM-DD), defaults to today
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_vampire_drain called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    try:
        days = _validate_days(days)  # ISSUE-1: reject negative / zero / oversized days
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = _parse_date(_next_local_day(end_date)) if end_date else _parse_date(end_date, _utcnow())
    except ValueError as e:
        return f"❌ {e}"

    # OPT-3: cache 10min — vampire drain is heavy (LEAD/CTE across drives×positions×charges)
    # + optional QWeather fan-out. Result is immutable once the period closes.
    return await _cached_result(
        # Key on the caller's arguments: the resolved bounds contain "now" and
        # would make every key unique.
        _vkey("vampire", effective_car_id, days, start_date, end_date),
        ttl=600,
        fn=lambda: _vampire_drain_compute(
            effective_car_id, days, date_from_dt, date_to_dt,
            start_date, end_date),
    )


async def _vampire_drain_compute(effective_car_id, days, date_from_dt, date_to_dt,
                                 start_date, end_date):
    cutoff = date_from_dt.isoformat() if date_from_dt else _cutoff_from_days(days).isoformat()
    end_boundary = date_to_dt.isoformat() if date_to_dt else None
    # TeslaMate 在车辆休眠时不上报 positions，因此"两条 positions 间隔 >= 8h"的条件极少命中。
    # 改用事件表（drives/charging_processes）推算：每次驾驶结束后，到下一次驾驶或充电开始之前，
    # 就是停放期间。停放期间的电量损失即为 vampire drain。
    # 注意：drives 表没有 battery_level 字段，需要 JOIN positions（通过 start/end_position_id）拿。
    rows = await _query_async(
        f"""
        WITH events AS ({_VAMPIRE_EVENTS_CTE_WITH_COORDS}),
        ordered AS (
            SELECT ts, battery_level, lat, lon, kind,
                   LEAD(ts) OVER (ORDER BY ts) AS next_ts,
                   LEAD(battery_level) OVER (ORDER BY ts) AS next_battery_level,
                   LEAD(kind) OVER (ORDER BY ts) AS next_kind
            FROM events
        )
        SELECT ts AS prev_date,
               next_ts AS date,
               battery_level AS prev_level,
               next_battery_level AS battery_level,
               lat AS park_lat,
               lon AS park_lon,
               (battery_level - next_battery_level) AS drain,
               EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 AS hours_parked
        FROM ordered
        WHERE kind = 'drive_end'
          AND next_kind IN ('drive_start', 'charge_start')
          AND next_ts IS NOT NULL
          AND ts >= %s
          AND (ts < %s OR %s IS NULL)
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 >= %s
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 <= %s
          AND (battery_level - next_battery_level) > 0
        ORDER BY drain DESC
        {_limit_sql(LIMIT_VAMPIRE_DRAIN)}
    """,
        (effective_car_id, effective_car_id, effective_car_id,
         cutoff, end_boundary, end_boundary,
         VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS),
    )

    date_range = f"{start_date or 'last ' + str(days) + ' days'} to {end_date or 'today'}"
    if not rows:
        return f"No significant vampire drain detected ({date_range})."

    # v1.2.3: flag "camping mode" — parked periods whose AVERAGE drain rate
    # >= CAMPING_KWH_PER_HOUR (default 0.8 kWh/h) are tagged. The parking-time
    # lower bound (> 8h) is already enforced by the SQL filter
    # (VAMPIRE_MIN_HOURS). The kWh conversion uses a FIXED 75 kWh reference
    # battery so the threshold is battery-size-independent — whether the car
    # is 75 / 82 / 100 kWh doesn't change the comparison. Strict ≥ at the
    # threshold (equal counts as camping).
    camping_ids: set[int] = set()
    if CAMPING_KWH_PER_HOUR > 0:
        for r in rows:
            drain_pct = r.get("drain", 0) or 0
            hours = r.get("hours_parked", 0) or 0
            # SQL guarantees drain_pct > 0 and hours >= 8, so we skip the
            # zero-division guard for clarity.
            kwh_per_hour = (drain_pct * CAMPING_REFERENCE_BATTERY_KWH / 100.0) / hours
            if kwh_per_hour >= CAMPING_KWH_PER_HOUR:
                camping_ids.add(id(r))

    # v1.2.3: attach current weather at the parking location for the top drain
    # events AND every camping-mode event (display-only). Grid-dedup so the same
    # spot isn't looked up twice. Silently skipped when weather is disabled or
    # the row has no coordinates.
    park_weather: dict[int, str] = {}
    if _weather_provider():
        seen: dict[str, str] = {}
        # Combine criteria, preserving order: top-N first (visual priority),
        # then any camping-mode event not already covered. Manual id-based
        # dedupe — `dict.fromkeys` would hash the dict VALUES (unhashable),
        # so we must key off `id(r)` to dedupe by row identity.
        targets: list = []
        seen_ids: set[int] = set()
        for r in list(rows[:VAMPIRE_WEATHER_MAX]) + [r for r in rows if id(r) in camping_ids]:
            if id(r) not in seen_ids:
                seen_ids.add(id(r))
                targets.append(r)
        # OPT-12: collect unique (gkey, lat, lon) targets first, then fetch in
        # parallel via asyncio.gather. Sequential awaits on QWeather could be
        # 40s worst-case (5 unique spots × 8s timeout); parallel cuts to ~8s.
        unique_geo: dict[str, tuple[float, float]] = {}
        for r in targets:
            plat, plon = r.get("park_lat"), r.get("park_lon")
            if plat is None or plon is None:
                continue
            gkey = f"{round(float(plat), 2)},{round(float(plon), 2)}"
            if gkey not in unique_geo:
                unique_geo[gkey] = (float(plat), float(plon))
        if unique_geo:
            keys = list(unique_geo.keys())
            weather_results = await asyncio.gather(
                *[_weather_now(lat, lon) for lat, lon in (unique_geo[k] for k in keys)],
                return_exceptions=True,
            )
            for k, w in zip(keys, weather_results):
                # Skip exceptions (treat as no weather) but log
                if isinstance(w, Exception):
                    _log.debug(f"[Weather] {k} failed: {w}")
                    seen[k] = ""
                else:
                    seen[k] = _format_current_weather(w) if w is not None else ""
        for r in targets:
            plat, plon = r.get("park_lat"), r.get("park_lon")
            if plat is None or plon is None:
                continue
            gkey = f"{round(float(plat), 2)},{round(float(plon), 2)}"
            if seen.get(gkey):
                park_weather[id(r)] = seen[gkey]

    lines = [f"**Vampire Drain** ({date_range})\n"]
    total_drain = 0
    total_hours = 0
    for r in rows:
        drain = r.get("drain", 0)
        total_drain += drain
        hours = r.get("hours_parked", 0)
        total_hours += hours
        rate = round(drain / hours, 2) if hours > 0 else 0
        date = _format_dt(r.get("prev_date"))[:10]
        line = f"- {date}: -{drain}% over {hours:.0f}h ({rate}%/hr)"
        if id(r) in camping_ids:
            line += "  🏕️ 露营模式"
        wx = park_weather.get(id(r))
        if wx:
            line += f"  🌦️ {wx}"
        lines.append(line)

    avg_rate = round(total_drain / total_hours, 2) if total_hours > 0 else 0
    lines.append(f"\nAverage drain rate: {avg_rate}%/hr")
    if avg_rate > 1.0:
        lines.append(
            "! Above normal -- check sentry mode camera activity "
            "or third-party app polling"
        )
    elif avg_rate > 0.5:
        lines.append("Slightly elevated -- sentry mode active?")
    else:
        lines.append("Normal range for a parked Tesla")
    if park_weather and _weather_provider() == "open-meteo":
        lines.append("\nWeather data by Open-Meteo.com")

    return "\n".join(lines)


# -- Eco & Persona Tools --------------------------------------------------------


@mcp.tool()
async def calculate_eco_savings_vs_icev(
    days: int = 30,
    icev_mpg: float = 8.0,
    gas_price: float = 8.0,
    electricity_price: float = 0.5,
    car_id: int | None = None,
) -> str:
    """Calculate eco savings and carbon reduction compared to an ICEV (燃油汽车).

    Compares Tesla's actual electricity costs against a hypothetical ICEV
    consuming the same distance in fuel, plus CO2 savings and tree equivalents.

    Args:
        days: Number of days to look back (default: 30)
        icev_mpg: ICEV fuel consumption in L/100km (default: 8.0)
        gas_price: Gas price per litre in RMB (default: 8.0)
        electricity_price: Electricity cost per kWh in RMB (default: 0.5)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] calculate_eco_savings_vs_icev called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    # OPT-3: cache 5min — eco savings aggregates change slowly.
    return await _cached_result(
        _vkey("eco_savings", effective_car_id, days, icev_mpg, gas_price, electricity_price),
        ttl=300,
        fn=lambda: _eco_savings_compute(
            effective_car_id, days, icev_mpg, gas_price, electricity_price
        ),
    )


async def _eco_savings_compute(effective_car_id, days, icev_mpg, gas_price, electricity_price):
    cutoff = _cutoff_from_days(days).isoformat()

    # Total driving distance from drives table
    drive_row = await _query_one_async(
        """
        SELECT COALESCE(SUM(distance), 0) AS total_km
        FROM drives
        WHERE car_id = %s AND start_date >= %s
        """,
        (effective_car_id, cutoff,),
    )
    total_km = drive_row["total_km"] if drive_row else 0.0

    # Charging: prefer cost from charging_processes.cost, fallback to energy * price
    charge_rows = await _query_async(
        """
        SELECT COALESCE(SUM(charge_energy_added), 0) AS total_kwh,
               COALESCE(SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)), 0) AS total_cost,
               COUNT(*) FILTER (WHERE cost IS NULL AND charge_energy_added > 0) AS cost_missing
        FROM charging_processes
        WHERE car_id = %s AND start_date >= %s AND end_date IS NOT NULL
        """,
        (electricity_price, effective_car_id, cutoff,),
    )
    charge_row = charge_rows[0] if charge_rows else {}
    total_kwh = charge_row.get("total_kwh", 0.0) or 0.0
    total_cost = charge_row.get("total_cost", 0.0) or 0.0
    kwh_estimated = False

    # Fallback: if no charging sessions recorded, estimate kWh from ideal-range deltas
    if total_kwh == 0 and total_km > 0:
        est = await _query_one_async(
            """
            SELECT COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0)
                * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS total_kwh
            FROM drives
            WHERE car_id = %s AND distance > 0 AND start_date >= %s
            """,
            (_get_car_config(effective_car_id)["kwh_per_km"], effective_car_id, cutoff),
        )
        total_kwh = (est or {}).get("total_kwh") or 0.0
        kwh_estimated = True

    # Sessions without a recorded cost are priced in SQL; here only the case of
    # no charging sessions at all is left. A recorded cost of 0 (free) stays 0.
    cost_estimated = bool(charge_row.get("cost_missing"))
    if kwh_estimated:
        actual_electricity_cost = round(total_kwh * electricity_price, 2)
        cost_estimated = True
    else:
        actual_electricity_cost = round(total_cost, 2)

    # ICEV baseline
    fuel_liters = (total_km / 100.0) * icev_mpg          # L
    icev_cost = round(fuel_liters * gas_price, 2)         # RMB
    icev_co2_kg = round(fuel_liters * 2.3, 2)              # kg CO2

    # EV actual
    ev_co2_kg = round(total_kwh * 0.58, 2)                # kg CO2

    # Savings
    money_saved = round(icev_cost - actual_electricity_cost, 2)
    co2_reduced_kg = round(icev_co2_kg - ev_co2_kg, 2)
    tree_equivalents = round(co2_reduced_kg / 18.0, 1)

    result = {
        "period_days": days,
        "total_distance_km": round(total_km, 1),
        "total_charged_kwh": round(total_kwh, 1),
        "kwh_source": "estimated_from_ideal_range" if kwh_estimated else "charging_processes",
        "electricity_cost_actual": actual_electricity_cost,
        "cost_estimated": cost_estimated,
        "icev": {
            "icev_mpg_L_per_100km": icev_mpg,
            "gas_price_RMB_per_liter": gas_price,
            "fuel_consumed_liters": round(fuel_liters, 1),
            "fuel_cost_RMB": icev_cost,
            "co2_emissions_kg": icev_co2_kg,
        },
        "ev_actual": {
            "co2_emissions_kg": ev_co2_kg,
        },
        "savings": {
            "money_saved_RMB": money_saved,
            "co2_reduced_kg": co2_reduced_kg,
            "tree_equivalents": tree_equivalents,
        },
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def generate_travel_narrative_context(
    start_time: str,
    end_time: str,
    car_id: int | None = None,
) -> str:
    """Generate a travel narrative timeline for LLM-powered travel blogging.

    Extracts structured drive and stop data within a time window for
    generating travel narratives or Vlog scripts.

    Args:
        start_time: ISO8601 start time (e.g. "2026-03-01T00:00:00" or "2026-03-01")
        end_time: ISO8601 end time (e.g. "2026-03-03T23:59:59" or "2026-03-03")
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] generate_travel_narrative_context called")
    effective_car_id = car_id if car_id is not None else CAR_ID

    # OPT-3: cache 30min — historical drives don't change; LLM may iterate.
    return await _cached_result(
        _vkey("narrative", effective_car_id, start_time, end_time),
        ttl=1800,
        fn=lambda: _narrative_compute(effective_car_id, start_time, end_time),
    )


async def _narrative_compute(effective_car_id, start_time, end_time):
    # Parse input times. Naive datetimes are interpreted in USER_TZ (user's timezone),
    # then converted to UTC for the DB query — consistent with other tools in this file.
    # For date-only end_time (e.g. "2026-03-03"), expand to the next day's 00:00 so the
    # full end date is included (half-open interval [start, end)).
    def _parse_narrative_time(s: str, is_end: bool) -> datetime:
        if "T" in s:
            dt = datetime.fromisoformat(s)
        else:
            dt = datetime.strptime(s, "%Y-%m-%d")
            if is_end:
                dt = dt + timedelta(days=1)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=USER_TZ)
        return dt.astimezone(timezone.utc)

    try:
        start_utc = _parse_narrative_time(start_time, is_end=False)
    except ValueError:
        return f"❌ Invalid start_time format: '{start_time}'. Use ISO8601 like '2026-03-01T00:00:00' or '2026-03-01'"

    try:
        end_utc = _parse_narrative_time(end_time, is_end=True)
    except ValueError:
        return f"❌ Invalid end_time format: '{end_time}'. Use ISO8601 like '2026-03-03T23:59:59' or '2026-03-03'"

    # REGRESSION-v1.2.4 (B11): bound the requested window. Without this, a
    # caller asking for a multi-year span pulls the entire drives history and
    # the MCP payload / memory blows up. Cap at MAX_LOOKBACK_DAYS (10y by
    # default), aligned with the rest of the codebase.
    if (end_utc - start_utc).days > MAX_LOOKBACK_DAYS:
        return (
            f"❌ time window too large ({(end_utc - start_utc).days} days); "
            f"max is {MAX_LOOKBACK_DAYS} days. Narrow start_time / end_time or "
            f"raise TESLA_MAX_LOOKBACK_DAYS."
        )

    rows = await _query_async(
        f"""
        SELECT d.start_date, d.end_date,
               d.distance, d.duration_min, d.outside_temp_avg,
               sa.display_name AS start_name,
               ea.display_name AS end_name,
               d.start_address_id, d.end_address_id
        FROM drives d
        LEFT JOIN addresses sa ON d.start_address_id = sa.id
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        WHERE d.car_id = %s
          AND d.start_date >= %s AND d.start_date < %s
        ORDER BY d.start_date ASC
        {_limit_sql(LIMIT_NARRATIVE)}
        """,
        (effective_car_id, start_utc.isoformat(), end_utc.isoformat()),
    )

    # REGRESSION-v1.2.4 (B11): warn when the SQL hit the LIMIT cap so the
    # caller knows the timeline is truncated, not actually empty.
    capped = (LIMIT_NARRATIVE > 0 and len(rows) >= LIMIT_NARRATIVE)

    if not rows:
        return json.dumps({"timeline": [], "message": "No drives found in this time window."}, ensure_ascii=False, indent=2)

    timeline = []
    for i, r in enumerate(rows):
        start_date = r.get("start_date")
        end_date = r.get("end_date")
        next_start = rows[i + 1].get("start_date") if i + 1 < len(rows) else None

        # Stay duration: gap between this drive's end and next drive's start
        stay_minutes = 0
        if next_start and end_date:
            delta = (next_start - end_date).total_seconds() / 60.0
            stay_minutes = max(0, round(delta))
        stay_label = "important_stop" if stay_minutes > 60 else ("short_stop" if stay_minutes > 0 else "none")

        timeline.append({
            "time_window": f"{_format_dt(start_date)} → {_format_dt(end_date)}",
            "from": r.get("start_name") or "Unknown",
            "to": r.get("end_name") or "Unknown",
            "distance_km": round(r.get("distance") or 0, 1),
            "duration_min": r.get("duration_min") or 0,
            "temperature_c": round(r.get("outside_temp_avg"), 1) if r.get("outside_temp_avg") is not None else None,
            "stay_after_arrival_min": stay_minutes,
            "stay_type": stay_label,
        })

    result = {
        "period": {"start": start_time, "end": end_time},
        "total_drives": len(timeline),
        "timeline": timeline,
    }
    if capped:
        # REGRESSION-v1.2.4 (B11): surface the cap so the LLM caller knows the
        # timeline is truncated, not actually complete.
        result["warning"] = (
            f"Timeline truncated at {LIMIT_NARRATIVE} drives. "
            f"Increase TESLA_LIMIT_NARRATIVE or narrow the time window."
        )
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def get_vehicle_persona_status(
    days_lookback: int = 7,
    year: int | None = None,
    month: int | None = None,
    car_id: int | None = None,
) -> str:
    """Get vehicle persona status -- activity, fatigue, extremes, and health metrics.

    Provides structured metrics for an LLM to roleplay a "vehicle with personality",
    including idle ratio, longest continuous drive, max speed, and vampire drain.

    Args:
        days_lookback: Number of days to analyze (default: 7, used when year/month not set)
        year: Specific year to analyze (e.g. 2025). Use with month for single month.
        month: Specific month to analyze (1-12). Requires year to be set.
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] get_vehicle_persona_status called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # Validate parameters
    if month is not None and (month < 1 or month > 12):
        return "❌ month must be between 1 and 12"
    if year is not None and (year < 2000 or year > 2100):
        return "❌ year must be between 2000 and 2100"
    # REGRESSION-v1.2.4: guard None — `None <= 0` would TypeError before
    # the validation message, and downstream `days_lookback * 24.0` would too.
    if days_lookback is not None and (days_lookback <= 0 or days_lookback > MAX_LOOKBACK_DAYS):
        return f"❌ days_lookback must be between 1 and {MAX_LOOKBACK_DAYS}"

    if days_lookback is None:
        days_lookback = 7

    # Determine query period
    period_str = None
    if year is not None and month is not None:
        # Specific month — #14: 用 USER_TZ 界定边界，再转 UTC 查询
        start = datetime(year, month, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
        if month == 12:
            end = datetime(year + 1, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
        else:
            end = datetime(year, month + 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
        period_str = f"{year}-{month:02d}"
        total_period_hours = (end - start).total_seconds() / 3600
    elif year is not None:
        # Full year — 同样按 USER_TZ 界定
        start = datetime(year, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
        end = datetime(year + 1, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
        period_str = str(year)
        total_period_hours = (end - start).total_seconds() / 3600
    else:
        # Fallback to days_lookback
        start = _utcnow() - timedelta(days=days_lookback)
        end = _utcnow()  # BUG-E fix: persona must also scope to "now" in days_lookback mode
        period_str = None  # use days in result
        total_period_hours = days_lookback * 24.0

    # A month/year still in progress only has data up to now; counting future
    # hours would push idle_percentage towards 0.
    if year is not None:
        if start >= _utcnow():
            return f"❌ {period_str} is in the future"
        end = min(end, _utcnow())
        total_period_hours = (end - start).total_seconds() / 3600

    cutoff = start.isoformat()
    end_boundary = end.isoformat()  # BUG-E fix: end used as right-open bound for all SQL

    # -- Active: total distance + longest drive (single query)
    # BUG-E fix: every aggregate / window respects the right-open end boundary.
    drive_r = await _query_one_async(
        """
        SELECT COALESCE(SUM(distance) FILTER (WHERE start_date >= %s AND start_date < %s), 0) AS total_km,
               COALESCE(SUM(duration_min) FILTER (WHERE start_date >= %s AND start_date < %s), 0) AS total_driving_min,
               MAX(duration_min) FILTER (WHERE start_date >= %s AND start_date < %s) AS max_single_drive_min,
               MAX(speed_max) FILTER (WHERE start_date >= %s AND start_date < %s) AS max_speed_kmh,
               COUNT(*) FILTER (WHERE start_date >= %s AND start_date < %s) AS trip_count,
               (SELECT distance FROM drives
                WHERE car_id = %s AND start_date >= %s AND start_date < %s
                ORDER BY duration_min DESC LIMIT 1) AS longest_drive_km
        FROM drives
        WHERE car_id = %s
          AND start_date >= %s AND start_date < %s
        """,
        (cutoff, end_boundary,
         cutoff, end_boundary,
         cutoff, end_boundary,
         cutoff, end_boundary,
         cutoff, end_boundary,
         effective_car_id, cutoff, end_boundary,
         effective_car_id, cutoff, end_boundary),
    )
    drive_r = drive_r or {}
    total_km = drive_r.get("total_km") or 0.0
    total_driving_min = drive_r.get("total_driving_min") or 0
    max_single_drive_min = drive_r.get("max_single_drive_min") or 0
    max_speed_kmh = drive_r.get("max_speed_kmh") or 0.0
    trip_count = drive_r.get("trip_count") or 0
    longest_drive_km = drive_r.get("longest_drive_km") or 0

    # -- Driving hours from drives table (TeslaMate's states table doesn't have a 'driving'
    # state — drives are a sub-state of 'online'. Use drives.duration_min as source of truth.)
    driving_hours = total_driving_min / 60.0

    # -- Idle time: use states table for asleep/offline + non-driving online time
    # BUG-E fix: states that OVERLAP [start, end] are kept (start < end OR end IS NULL),
    # then each interval is clipped to [start, end] before contributing to totals.
    state_rows = await _query_async(
        """
        SELECT state, start_date, end_date
        FROM states
        WHERE car_id = %s
          AND (end_date > %s OR end_date IS NULL)
          AND start_date < %s
        ORDER BY start_date ASC
        """,
        (effective_car_id, cutoff, end_boundary),
    )

    asleep_offline_hours = 0.0
    online_hours = 0.0
    for s in state_rows:
        st = s.get("start_date")
        en = s.get("end_date")
        if en is None:
            en = _utcnow()
        # Ensure both datetimes are timezone-aware before subtraction
        if st and st.tzinfo is None:
            st = st.replace(tzinfo=timezone.utc)
        if en and en.tzinfo is None:
            en = en.replace(tzinfo=timezone.utc)
        if st:
            # BUG-E fix: clip interval to [start, end] instead of including whole interval
            clipped_st = max(st, start) if st < start else st
            clipped_en = min(en, end) if en > end else en
            if clipped_st >= clipped_en:
                continue
            hours = (clipped_en - clipped_st).total_seconds() / 3600.0
            state = s.get("state")
            if state in ("asleep", "offline"):
                asleep_offline_hours += hours
            elif state == "online":
                online_hours += hours

    # idle = 休眠/离线 + (online - driving)；防止计算出负值
    idle_hours = asleep_offline_hours + max(0.0, online_hours - driving_hours)

    # Clamp: if computed hours exceed total period, cap idle percentage at 100
    if idle_hours + driving_hours > total_period_hours:
        idle_hours = max(0.0, total_period_hours - driving_hours)
    idle_percentage = round(idle_hours / total_period_hours * 100, 1) if total_period_hours > 0 else 0.0

    # -- Vampire drain: battery drop between drive_end and next drive/charge (see tesla_vampire_drain for rationale)
    # BUG-4: use the shared VAMPIRE_MIN_HOURS/MAX_HOURS so this agrees with tesla_vampire_drain.
    vampire_rows = await _query_async(
        f"""
        WITH events AS ({_VAMPIRE_EVENTS_CTE}),
        ordered AS ({_VAMPIRE_ORDERED_CTE})
        SELECT (battery_level - next_battery_level) AS drain,
               EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 AS hours_gap
        FROM ordered
        WHERE kind = 'drive_end'
          AND next_kind IN ('drive_start', 'charge_start')
          AND next_ts IS NOT NULL
          AND ts >= %s
          AND ts < %s
          AND (battery_level - next_battery_level) > 0
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 >= %s
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 <= %s
        """,
        (effective_car_id, effective_car_id, effective_car_id, cutoff, end_boundary,
         VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS),
    )
    vampire_drain_pct = 0.0
    if vampire_rows:
        total_drain = sum(r.get("drain", 0) for r in vampire_rows)
        total_hours = sum(r.get("hours_gap", 1) for r in vampire_rows)
        vampire_drain_pct = round(total_drain / len(vampire_rows), 2)

    # -- Persona assessment
    if idle_percentage > 85:
        persona = "闲得发慌 (Bored to death)"
    elif idle_percentage > 60:
        persona = "悠闲自得 (Relaxed)"
    elif driving_hours > 0 and (driving_hours / total_period_hours) > 0.3:
        persona = "疲惫不堪 (Exhausted)"
    else:
        persona = "元气满满 (Full of energy)"

    result = {
        "period": period_str if period_str else f"last_{days_lookback}_days",
        "activity": {
            "total_distance_km": round(total_km, 1),
            "total_trips": trip_count,
            "idle_percentage": idle_percentage,
            "driving_hours": round(driving_hours, 1),
        },
        "fatigue": {
            "max_continuous_drive_min": max_single_drive_min,
            "max_continuous_drive_km": round(longest_drive_km, 1),
        },
        "extremes": {
            "max_speed_kmh": round(max_speed_kmh, 1),
        },
        "health": {
            "vampire_drain_estimate_pct": vampire_drain_pct,
        },
        "persona": persona,
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- Achievements & Reports ------------------------------------------------------


@mcp.tool()
async def check_driving_achievements(days: int = 30, car_id: int | None = None) -> str:
    """Scan recent drives and charging sessions to check for driving achievements.

    Detects three achievements:
      1. [极限续航幸存者] -- started a charge with <= 5% battery
      2. [午夜幽灵] -- drove at least 3 times between 00:00 and 05:00
      3. [冰雪勇士] -- drove > 20 km when outside temp was below 0 degC

    Args:
        days: Number of days to look back (default: 30)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    _log.info(f"[TOOL] check_driving_achievements called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # OPT-3: cache 5min — achievement thresholds are static once computed.
    return await _cached_result(
        _vkey("achievements", effective_car_id, days),
        ttl=300,
        fn=lambda: _achievements_compute(effective_car_id, days),
    )


async def _achievements_compute(effective_car_id, days):
    cutoff = _cutoff_from_days(days).isoformat()
    unlocked = []

    # Achievement 1:极限续航幸存者 -- start_battery_level <= 5
    low_battery_rows = await _query_async(
        """
        SELECT start_date, start_battery_level, charge_energy_added,
               end_battery_level, duration_min
        FROM charging_processes
        WHERE car_id = %s AND start_date >= %s
          AND start_battery_level IS NOT NULL
          AND start_battery_level <= 5
        ORDER BY start_date DESC
        """,
        (effective_car_id, cutoff,),
    )
    for r in low_battery_rows:
        unlocked.append({
            "achievement": "极限续航幸存者",
            "triggered_at": _format_dt(r["start_date"]),
            "start_battery_pct": r["start_battery_level"],
            "charge_energy_kwh": round(r["charge_energy_added"] or 0, 1),
            "end_battery_pct": r["end_battery_level"],
            "duration_min": r["duration_min"] or 0,
            "evidence": (
                f"在电量仅剩 {r['start_battery_level']}% 时开始充电，"
                f"充入 {r['charge_energy_added'] or 0:.1f} kWh"
            ),
        })

    # Achievement 2:午夜幽灵 -- 3+ drives between 00:00 and 05:00 (in user's timezone)
    # AT TIME ZONE 'UTC' AT TIME ZONE %s ensures consistent behavior: first 'UTC' normalizes
    # to naive UTC, then converts to target timezone (works for both tz-aware and naive inputs)
    midnight_drives = await _query_async(
        """
        SELECT start_date, distance
        FROM drives
        WHERE car_id = %s AND start_date >= %s
          AND EXTRACT(HOUR FROM (start_date AT TIME ZONE 'UTC') AT TIME ZONE %s) < 5
        ORDER BY start_date DESC
        """,
        (effective_car_id, cutoff, TIMEZONE),
    )
    # DEBUG: log ALL matched rows to diagnose false positives
    _log.debug(f"[MIDNIGHT GHOST] {len(midnight_drives)} drives matched, timezone={TIMEZONE}")
    for i, r in enumerate(midnight_drives):
        _log.debug(f"[MIDNIGHT GHOST] [{i}] start_date={r['start_date']} | distance={r['distance']}")
    if len(midnight_drives) >= 3:
        earliest = midnight_drives[-1]
        unlocked.append({
            "achievement": "午夜幽灵",
            "triggered_at": f"过去 {days} 天内共 {len(midnight_drives)} 次",
            "first_midnight_drive": _format_dt(earliest["start_date"]),
            "total_midnight_drives": len(midnight_drives),
            "evidence": (
                f"在凌晨 00:00~05:00 时段内共出行 {len(midnight_drives)} 次，"
                "是昼伏夜出的神秘驾驶员"
            ),
        })

    # Achievement 3:冰雪勇士 -- outside_temp_avg < 0 AND distance > 20
    cold_drives = await _query_async(
        """
        SELECT start_date, distance, outside_temp_avg,
               duration_min, start_ideal_range_km, end_ideal_range_km
        FROM drives
        WHERE car_id = %s AND start_date >= %s
          AND outside_temp_avg IS NOT NULL
          AND outside_temp_avg < 0
          AND distance > 20
        ORDER BY start_date DESC
        """,
        (effective_car_id, cutoff,),
    )
    for r in cold_drives:
        unlocked.append({
            "achievement": "冰雪勇士",
            "triggered_at": _format_dt(r["start_date"]),
            "temperature_c": round(r["outside_temp_avg"], 1),
            "distance_km": round(r["distance"], 1),
            "duration_min": r["duration_min"] or 0,
            "evidence": (
                f"在气温仅 {r['outside_temp_avg']}°C 的严寒中行驶了 "
                f"{r['distance']:.1f} km，堪称勇士"
            ),
        })

    result = {
        "period_days": days,
        "total_achievements_checked": 3,
        "unlocked": unlocked,
        "unlocked_count": len(unlocked),
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def get_charging_vintage_data(charge_id: int | None = None, car_id: int | None = None) -> str:
    """Get detailed physical parameters for a single charging session.

    Intended for LLM to roleplay a 'vintage data sommelier'.

    Args:
        charge_id: Specific charging session ID. If None, returns the latest.
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] get_charging_vintage_data called")
    effective_car_id = car_id if car_id is not None else CAR_ID

    # OPT-3: cache 10min — historical charge details are immutable.
    return await _cached_result(
        _vkey("vintage", effective_car_id, charge_id),
        ttl=600,
        fn=lambda: _charging_vintage_compute(effective_car_id, charge_id),
    )


async def _charging_vintage_compute(effective_car_id, charge_id):
    if charge_id is not None:
        where = "cp.car_id = %s AND cp.id = %s"
        params = (effective_car_id, charge_id)
        order = ""
    else:
        where = "cp.car_id = %s AND cp.end_date IS NOT NULL"
        params = (effective_car_id,)
        order = "ORDER BY cp.start_date DESC LIMIT 1"
    row = await _query_one_async(
        f"""
        SELECT cp.id, cp.start_date, cp.end_date, cp.duration_min,
               cp.start_battery_level, cp.end_battery_level,
               cp.charge_energy_added,
               cp.cost,
               COALESCE(gf.name, sa.display_name) AS location,
               COALESCE(p.outside_temp, pos.outside_temp) AS outside_temp_avg
        FROM charging_processes cp
        LEFT JOIN geofences gf ON cp.geofence_id = gf.id
        LEFT JOIN addresses sa ON cp.address_id = sa.id
        LEFT JOIN positions p ON p.id = cp.position_id
        LEFT JOIN LATERAL (
            SELECT outside_temp FROM positions
            WHERE (cp.position_id IS NULL OR p.outside_temp IS NULL)
              AND car_id = cp.car_id
              AND date <= cp.start_date
              AND outside_temp IS NOT NULL
            ORDER BY date DESC LIMIT 1
        ) pos ON true
        WHERE {where}
        {order}
        """,
        params,
    )

    if not row:
        return json.dumps({"error": "未找到对应的充电记录"}, ensure_ascii=False)

    # Temperature condition label
    temp = row.get("outside_temp_avg")
    if temp is not None:
        if temp < 0:
            temp_label = "冰点以下 (freezing)"
        elif temp < 10:
            temp_label = "偏凉 (cool)"
        elif temp < 25:
            temp_label = "舒适 (comfortable)"
        else:
            temp_label = "高温 (hot)"
    else:
        temp_label = "未知 (unknown)"

    # Start/end SOC labels
    start_soc = row.get("start_battery_level")
    end_soc = row.get("end_battery_level")
    start_soc_label = f"{start_soc}% (严重不足)" if start_soc is not None and start_soc <= 10 else (
        f"{start_soc}%" if start_soc is not None else "未知"
    )
    end_soc_label = f"{end_soc}%" if end_soc is not None else "未知"

    result = {
        "charge_id": row.get("id"),
        "time_window": f"{_format_dt(row.get('start_date'))} → {_format_dt(row.get('end_date'))}",
        "temperature_condition": temp_label,
        "outside_temp_c": round(temp, 1) if temp is not None else None,
        "starting_soc": start_soc_label,
        "ending_soc": end_soc_label,
        "charge_energy_added_kwh": round(row.get("charge_energy_added") or 0, 1),
        "duration_min": row.get("duration_min") or 0,
        "location": row.get("location") or "未知地点",
        "cost_RMB": round(row.get("cost") or 0, 2),
        "metadata": "精准充电数据，供 LLM 品鉴师品鉴使用",
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def generate_weekend_blindbox(
    months_lookback: int = 12,
    min_stay_hours: float = 2.0,
    car_id: int | None = None,
) -> str:
    """Discover rare one-time destinations as a weekend 'memory blindbox'.

    Finds places visited only once in the lookback period, where the car
    stayed for at least min_stay_hours -- good candidates for a surprise
    'where was I?' weekend trip recommendation.

    Args:
        months_lookback: How many months to search back (default: 12)
        min_stay_hours: Minimum stay duration in hours (default: 2.0)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] generate_weekend_blindbox called")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # REGRESSION-v1.2.4: bound months_lookback; was unbounded, e.g. user passing
    # months_lookback=999 would scan lifetime. months_lookback is in months, not
    # days, so multiply after validation.
    if not isinstance(months_lookback, int) or months_lookback <= 0:
        return "❌ months_lookback must be a positive integer"
    if months_lookback * 30 > MAX_LOOKBACK_DAYS:
        return f"❌ months_lookback too large ({months_lookback}); max ≈ {MAX_LOOKBACK_DAYS // 30}"

    # OPT-3: cache 1h — rare destination pool is slow-moving.
    return await _cached_result(
        _vkey("weekend_blindbox", effective_car_id, months_lookback, min_stay_hours),
        ttl=3600,
        fn=lambda: _weekend_blindbox_compute(effective_car_id, months_lookback, min_stay_hours),
    )


async def _weekend_blindbox_compute(effective_car_id, months_lookback, min_stay_hours):
    import random
    cutoff = (_utcnow() - timedelta(days=months_lookback * 30)).isoformat()
    min_stay_min = int(min_stay_hours * 60)

    # Window-function query: LEAD to compute stay gap, COUNT to compute visit frequency
    rows = await _query_async(
        """
        WITH ranked AS (
            SELECT
                d.id,
                d.start_date,
                d.end_date,
                d.distance,
                d.outside_temp_avg,
                d.end_address_id,
                ea.display_name AS address,
                ea.name AS address_name,
                LEAD(d.start_date) OVER (ORDER BY d.start_date) AS next_start,
                COUNT(*) OVER (PARTITION BY d.end_address_id) AS visit_count
            FROM drives d
            LEFT JOIN addresses ea ON d.end_address_id = ea.id
            WHERE d.car_id = %s
              AND d.start_date >= %s
              AND d.end_date IS NOT NULL
        )
        SELECT
            id, start_date, end_date, distance, outside_temp_avg,
            address, address_name,
            EXTRACT(EPOCH FROM (next_start - end_date)) / 60 AS stay_min,
            visit_count
        FROM ranked
        WHERE visit_count = 1
          AND next_start IS NOT NULL
          AND EXTRACT(EPOCH FROM (next_start - end_date)) / 60 >= %s
        ORDER BY start_date DESC
        """,
        (effective_car_id, cutoff, min_stay_min),
    )

    # Exclude common place names
    exclude_keywords = ["家", "home", "公司", "office", "公司地址"]
    filtered = [
        r for r in rows
        if r.get("address")
        and not any(kw.lower() in (r.get("address") or "").lower()
                    or kw.lower() in (r.get("address_name") or "").lower()
                    for kw in exclude_keywords)
    ]

    if not filtered:
        return json.dumps({
            "blindbox": None,
            "message": f"在近 {months_lookback} 个月内没有找到符合条件的'记忆盲盒'目的地",
        }, ensure_ascii=False, indent=2)

    chosen = random.choice(filtered)

    stay_min = chosen.get("stay_min") or 0
    stay_h = int(stay_min // 60)
    stay_m = int(stay_min % 60)
    stay_label = f"{stay_h}h {stay_m}m" if stay_h > 0 else f"{stay_m}m"

    result = {
        "date": _format_dt(chosen["start_date"])[:10],
        "location": chosen["address"] or chosen["address_name"] or "未知地点",
        "stay_duration": stay_label,
        "stay_duration_min": round(stay_min),
        "distance_that_day_km": round(chosen["distance"] or 0, 1),
        "weather_temp_c": round(chosen["outside_temp_avg"], 1) if chosen.get("outside_temp_avg") is not None else None,
        "metadata": "Found a rare memory for your blindbox! 这是一段尘封的独特记忆，等你周末去重新发现。",
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def generate_monthly_driving_report(
    target_month: str | None = None,
    electricity_price: float = 0.5,
    car_id: int | None = None,
) -> str:
    """Generate a polished Markdown monthly driving report with Emoji.

    Args:
        target_month: Month in 'YYYY-MM' format. Defaults to previous month.
                     Example: "2026-03" for March 2026.
        electricity_price: RMB/kWh fallback when cost is not recorded (default: 0.5)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] generate_monthly_driving_report called with target_month={target_month}")
    effective_car_id = car_id if car_id is not None else CAR_ID
    # Month boundaries follow USER_TZ: in UTC+8 the UTC month lags until 08:00.
    now_local = _utcnow().astimezone(USER_TZ)
    if target_month is None:
        target_month = (now_local.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    else:
        try:
            _y, _m = (int(x) for x in target_month.split("-"))
            target_month = f"{_y}-{_m:02d}"  # "2026-3" and "2026-03" share a cache key
        except ValueError:
            pass  # _monthly_driving_report_compute returns the format error

    # OPT-3: cache 24h for past months, 5min for the current month
    cache_ttl = 300 if target_month >= now_local.strftime("%Y-%m") else 86400
    return await _cached_result(
        _vkey("monthly_report", effective_car_id, target_month, electricity_price),
        ttl=cache_ttl,
        fn=lambda: _monthly_driving_report_compute(effective_car_id, target_month, electricity_price),
    )


async def _monthly_driving_report_compute(effective_car_id, target_month, electricity_price):
    # Validate target_month format
    if target_month is not None:
        try:
            parts = target_month.split("-")
            if len(parts) != 2:
                raise ValueError()
            year, month = int(parts[0]), int(parts[1])
            if month < 1 or month > 12:
                return "❌ month must be between 1 and 12"
            if year < 2000 or year > 2100:
                return "❌ year must be between 2000 and 2100"
        except (ValueError, IndexError):
            return f"❌ Invalid target_month format: '{target_month}'. Use 'YYYY-MM' (e.g., '2026-03')"

    year, month = map(int, target_month.split("-"))
    # #14: 按用户时区界定月份边界，再转 UTC 查询，避免跨时区错位 8 小时
    start = datetime(year, month, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
    else:
        end = datetime(year, month + 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)

    start_iso = start.isoformat()
    end_iso = end.isoformat()

    # -- Drive stats
    drive_rows = await _query_async(
        """
        SELECT
            COUNT(id) AS trip_count,
            COALESCE(SUM(distance), 0) AS total_km,
            COALESCE(SUM(duration_min), 0) AS total_min,
            COALESCE(MAX(distance), 0) AS max_single_km,
            COALESCE(MAX(speed_max), 0) AS max_speed_kmh,
            COALESCE(SUM(CASE WHEN start_ideal_range_km IS NOT NULL
                               AND end_ideal_range_km IS NOT NULL
                              THEN start_ideal_range_km - end_ideal_range_km
                              ELSE 0 END), 0) AS range_delta,
            COALESCE(SUM(distance) FILTER (WHERE start_ideal_range_km IS NOT NULL
                                             AND end_ideal_range_km IS NOT NULL), 0) AS valid_km
        FROM drives
        WHERE car_id = %s AND start_date >= %s AND start_date < %s
        """,
        (effective_car_id, start_iso, end_iso),
    )
    drive_r = drive_rows[0] if drive_rows else {}
    trip_count = drive_r.get("trip_count") or 0
    total_km = drive_r.get("total_km") or 0.0
    total_min = drive_r.get("total_min") or 0
    max_single_km = drive_r.get("max_single_km") or 0.0
    max_speed_kmh = drive_r.get("max_speed_kmh") or 0.0
    range_delta = float(drive_r.get("range_delta") or 0)
    valid_km = float(drive_r.get("valid_km") if drive_r.get("valid_km") is not None else total_km)

    # -- Charge stats
    charge_rows = await _query_async(
        """
        SELECT
            COUNT(id) AS charge_count,
            COALESCE(SUM(charge_energy_added), 0) AS total_kwh,
            COALESCE(SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)), 0) AS total_cost,
            COUNT(*) FILTER (WHERE cost IS NULL AND charge_energy_added > 0) AS cost_missing
        FROM charging_processes
        WHERE car_id = %s AND start_date >= %s AND start_date < %s
          AND end_date IS NOT NULL
        """,
        (electricity_price, effective_car_id, start_iso, end_iso),
    )
    charge_r = charge_rows[0] if charge_rows else {}
    charge_count = charge_r.get("charge_count") or 0
    total_kwh = charge_r.get("total_kwh") or 0.0
    total_cost = charge_r.get("total_cost") or 0.0
    cost_estimated = bool(charge_r.get("cost_missing"))
    kwh_estimated = False

    # Fallback: if no charge sessions recorded in month, estimate from ideal-range deltas
    if total_kwh == 0 and total_km > 0:
        est = await _query_one_async(
            """
            SELECT COALESCE(SUM(GREATEST(start_ideal_range_km - end_ideal_range_km, 0)
                * %s) FILTER (WHERE start_ideal_range_km IS NOT NULL AND end_ideal_range_km IS NOT NULL), 0) AS total_kwh
            FROM drives
            WHERE car_id = %s AND distance > 0
              AND start_date >= %s AND start_date < %s
            """,
            (_get_car_config(effective_car_id)["kwh_per_km"], effective_car_id, start_iso, end_iso),
        )
        total_kwh = (est or {}).get("total_kwh") or 0.0
        kwh_estimated = True

    if total_cost == 0 and total_kwh > 0:
        total_cost = round(total_kwh * electricity_price, 2)
        cost_estimated = True

    # -- Vampire drain in the month (for penalty). See tesla_vampire_drain for rationale.
    # BUG-4: use the shared VAMPIRE_MIN_HOURS/MAX_HOURS so the monthly report's
    # vampire penalty agrees with the standalone tesla_vampire_drain tool
    # (previously this used 3h while the tool used 8h, giving contradictory results).
    vampire_rows = await _query_async(
        f"""
        WITH events AS ({_VAMPIRE_EVENTS_CTE}),
        ordered AS ({_VAMPIRE_ORDERED_CTE})
        SELECT (battery_level - next_battery_level) AS drain,
               EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 AS hours_gap
        FROM ordered
        WHERE kind = 'drive_end'
          AND next_kind IN ('drive_start', 'charge_start')
          AND next_ts IS NOT NULL
          AND ts >= %s AND ts < %s
          AND (battery_level - next_battery_level) > 0
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 >= %s
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 <= %s
        """,
        (effective_car_id, effective_car_id, effective_car_id,
         start_iso, end_iso,
         VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS),
    )
    vampire_penalty = 0
    if vampire_rows:
        total_drain = sum(r.get("drain", 0) for r in vampire_rows)
        if total_drain > 15:
            vampire_penalty = 2

    # -- Efficiency and score
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    drive_kwh = max(range_delta, 0.0) * kwh_per_km if kwh_per_km > 0 else 0.0
    if drive_kwh > 0 and valid_km > 0:
        avg_eff_wh_km = round(drive_kwh * 1000 / valid_km, 1)
    else:
        avg_eff_wh_km = round(total_kwh * 1000 / total_km, 1) if total_km > 0 else 0
    cost_per_km = round(total_cost / total_km, 3) if total_km > 0 else 0
    eff_penalty = max(0, int((avg_eff_wh_km - 150) / 10))
    speed_penalty = 2 if max_speed_kmh > 130 else 0
    score = max(0, min(100, 100 - eff_penalty - speed_penalty - vampire_penalty))

    # -- Fun comments
    if score >= 95:
        comment = "温柔如水的黄金右脚，堪称完美司机"
    elif score >= 85:
        comment = "省电小能手，继续保持哦"
    elif score >= 70:
        comment = "日常通勤表现良好，偶尔小飙一下"
    elif score >= 50:
        comment = "驾驶习惯偏激烈，建议佛系一点"
    else:
        comment = "随时准备起飞的火箭领航员，已脱离地球引力"

    total_hours = round(total_min / 60, 1)

    lines = [
        f"# 📊 特斯拉月度运行报告 | {target_month}",
        "",
        "**🚗 行驶轨迹**",
        f"- 累计行驶：[{total_km:.0f}] km",
        f"- 驾驶时长：[{total_hours:.1f}] 小时",
        f"- 单次最远：[{max_single_km:.0f}] km",
        "",
        "**⚡ 补能与消耗**",
        f"- 充电次数：[{charge_count}] 次",
        f"- 累计充入：[{total_kwh:.1f}] kWh" + ("（估算）" if kwh_estimated else ""),
        f"- 预估电费：¥[{total_cost:.2f}]" + ("（含估算）" if cost_estimated else "")
        + f" (每公里仅需 ¥[{cost_per_km:.3f}])",
        f"- 平均能耗：[{avg_eff_wh_km:.0f}] Wh/km",
        "",
        "**🏆 驾驶档案**",
        f"- 综合评分：[{score}]/100",
        f"- 极客点评：{comment}",
    ]
    if kwh_estimated:
        lines.append("> *注：当月无充电记录，能耗基于续航差值估算，实际值可能更高。*")
    lines.extend([
        "---",
        "*Generated by TeslaMate MCP*",
    ])

    return "\n".join(lines)


@mcp.tool()
async def get_driver_profile(car_id: int | None = None) -> str:
    """Get driver gamification profile -- rank, milestones, and Easter eggs.

    Returns the user's current driving rank, total stats, unlocked milestones,
    and hints for the next milestone. Easter egg triggers at 160,000 km.

    Returns JSON with: current_rank, total_distance_km, total_charges,
    milestones_unlocked (list), next_milestone_hint, and special_160k Easter egg.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] get_driver_profile called")
    effective_car_id = car_id if car_id is not None else CAR_ID

    # OPT-3: cache 10min — rank progression is slow-changing.
    return await _cached_result(
        _vkey("driver_profile", effective_car_id),
        ttl=600,
        fn=lambda: _driver_profile_compute(effective_car_id),
    )


async def _driver_profile_compute(effective_car_id):
    # -- Query 1: total distance --
    drive_row = await _query_one_async(
        "SELECT COALESCE(SUM(distance), 0) AS total_distance_km FROM drives WHERE car_id = %s",
        (effective_car_id,),
    )
    total_km = float(drive_row["total_distance_km"]) if drive_row else 0.0

    # -- Query 2: total charge count --
    charge_row = await _query_one_async(
        "SELECT COUNT(*) AS total_charge_count FROM charging_processes WHERE car_id = %s AND end_date IS NOT NULL",
        (effective_car_id,),
    )
    total_charges = int(charge_row["total_charge_count"]) if charge_row else 0

    # -- Rank system --
    RANK_BRONZE  = ("🥉 青铜试飞员",      0)
    RANK_SILVER  = ("🥈 白银巡航者",  10_000)
    RANK_GOLD    = ("🥇 黄金领航员", 50_000)
    RANK_KING    = ("👑 王者星舰长",  100_000)
    RANK_DIAMOND = ("💎 钻石捍卫者",  160_000)
    RANK_STAR    = ("✨ 星耀传世神",  300_000)

    ranks = [RANK_STAR, RANK_DIAMOND, RANK_KING, RANK_GOLD, RANK_SILVER, RANK_BRONZE]
    current_rank = RANK_BRONZE[0]
    for rank_name, threshold in ranks:
        if total_km >= threshold:
            current_rank = rank_name
            break

    # -- Milestone system --
    milestones_unlocked = []

    # Distance milestones (thresholds are in km)
    DISTANCE_NODES = [1_000, 5_000, 10_000, 80_000, 120_000, 160_000]
    DISTANCE_LABELS = {
        1_000:  "累计里程突破 1 千公里！",
        5_000:  "累计里程突破 5 千公里！",
        10_000: "累计里程突破 1 万公里大关！",
        80_000: "累计里程突破 8 万公里！整车质保已满，继续精彩旅程！",
        120_000: "累计里程突破 12 万公里！传奇级别！",
        160_000: "累计里程突破 16 万公里！电池电机质保已满，真正的硬核模式开启！",
    }
    for node in DISTANCE_NODES:
        if total_km >= node:
            label = DISTANCE_LABELS.get(node)
            if label and label not in milestones_unlocked:
                milestones_unlocked.append(label)

    # Charge milestones
    CHARGE_NODES = [50, 100, 500]
    CHARGE_LABELS = {
        50:  "您已成为五十氪充电达人！",
        100: "您已成为百氪充电达人！",
        500: "您已成为五百氪充电王者！",
    }
    for node in CHARGE_NODES:
        if total_charges >= node:
            label = CHARGE_LABELS.get(node)
            if label and label not in milestones_unlocked:
                milestones_unlocked.append(label)

    # -- Easter egg: 160,000 km --
    special_160k = None
    if 160_000 <= total_km < 160_000 * 1.05:
        special_160k = "🎉 恭喜达成 16 万公里！电池电机质保已过，从此每一公里都是额外的奖励！"

    # -- Next milestone hint --
    next_milestone_hint = None
    all_distance_nodes = [1_000, 5_000, 10_000, 80_000, 120_000, 160_000]
    all_rank_nodes = [10_000, 50_000, 100_000, 160_000, 300_000]
    all_nodes = sorted(set(all_distance_nodes + all_rank_nodes))
    for n in all_nodes:
        if n > total_km:
            diff = n - total_km
            next_milestone_hint = f"距离【{n:,}公里】还差 {diff:,.0f} km，继续加油！"
            break

    # -- Build result --
    result = {
        "current_rank": current_rank,
        "total_distance_km": round(total_km, 1),
        "total_charges": total_charges,
        "milestones_unlocked": milestones_unlocked,
        "next_milestone_hint": next_milestone_hint,
    }
    if special_160k:
        result["special_160k"] = special_160k

    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def check_daily_quest(car_id: int | None = None) -> str:
    """Check today's daily driving quest and progress.

    Uses a deterministic hash of the current Beijing date to select one quest
    from the pool each day. Returns status: 未开始/进行中/已完成.

    Quest pool:
      - eco_driver (黄金右脚): avg energy < 150 Wh/km today
      - explorer (探索者): max single trip > 50 km today
      - commuter (勤劳小蜜蜂): trip count >= 2 today

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)

    Returns JSON with: date, quest_name, quest_description, status,
    current_progress, target.
    """
    _log.info(f"[TOOL] check_daily_quest called")
    effective_car_id = car_id if car_id is not None else CAR_ID

    # OPT-3: cache 10min per calendar day — quest is selected by date hash.
    today_str = _utcnow().astimezone(USER_TZ).strftime("%Y-%m-%d")
    return await _cached_result(
        _vkey("daily_quest", effective_car_id, today_str),
        ttl=600,
        fn=lambda: _daily_quest_compute(effective_car_id, today_str),
    )


async def _daily_quest_compute(effective_car_id, today_str):
    QUEST_POOL = {
        "eco_driver": ("黄金右脚", "今日所有行程平均能耗低于 150 Wh/km", "avg_wh_per_km"),
        "explorer":   ("探索者",   "今日单次行程超过 50 km",               "max_trip_km"),
        "commuter":   ("勤劳小蜜蜂", "今日行程次数 >= 2 次",                "trip_count"),
    }

    # Select quest using date hash (Beijing timezone)
    quest_id = list(QUEST_POOL.keys())[
        int(hashlib.md5(today_str.encode()).hexdigest(), 16) % len(QUEST_POOL)
    ]
    quest_name, quest_desc, quest_key = QUEST_POOL[quest_id]

    # Build UTC datetime range for today in Beijing
    today_local = datetime.fromisoformat(today_str).replace(tzinfo=USER_TZ)
    tomorrow_local = today_local + timedelta(days=1)
    today_utc = today_local.astimezone(timezone.utc)
    tomorrow_utc = tomorrow_local.astimezone(timezone.utc)

    # Query today's drives
    rows = await _query_async(
        """
        SELECT distance,
               start_ideal_range_km, end_ideal_range_km
        FROM drives
        WHERE car_id = %s
          AND start_date >= %s
          AND start_date < %s
          AND end_date IS NOT NULL
        """,
        (effective_car_id, today_utc.isoformat(), tomorrow_utc.isoformat()),
    )

    trip_count = len(rows)
    # Energy comes from the ideal-range delta; drives missing either end are
    # left out of both energy and distance.
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    energy_rows = [
        (float(r["distance"] or 0), kwh) for r in rows
        if (kwh := _drive_kwh(r, kwh_per_km)) is not None
    ]
    energy_km = sum(km for km, _ in energy_rows)
    total_energy = sum(max(0.0, kwh) for _, kwh in energy_rows)

    # Compute metrics
    avg_wh_per_km = (total_energy / energy_km * 1000) if energy_km > 0 else None
    max_trip_km = max((float(r["distance"] or 0) for r in rows), default=0.0)

    # Evaluate quest
    if trip_count == 0:
        status = "未开始"
        progress = "今日暂无行程记录"
    elif quest_key == "avg_wh_per_km":
        if avg_wh_per_km is None:
            status = "未开始"
            progress = "今日暂无有效能耗数据"
        elif avg_wh_per_km < 150:
            status = "已完成"
            progress = f"目前平均能耗 {avg_wh_per_km:.0f} Wh/km ✅"
        else:
            status = "进行中"
            progress = f"目前平均能耗 {avg_wh_per_km:.0f} Wh/km（目标 < 150）"
    elif quest_key == "max_trip_km":
        if max_trip_km > 50:
            status = "已完成"
            progress = f"今日最长单次 {max_trip_km:.1f} km ✅"
        else:
            status = "进行中"
            progress = f"今日最长单次 {max_trip_km:.1f} km（目标 > 50 km）"
    else:  # commuter
        if trip_count >= 2:
            status = "已完成"
            progress = f"今日已完成 {trip_count} 次行程 ✅"
        else:
            status = "进行中"
            progress = f"今日已完成 {trip_count} 次行程（目标 >= 2）"

    result = {
        "date": today_str,
        "quest_name": quest_name,
        "quest_description": quest_desc,
        "status": status,
        "current_progress": progress,
        "target": "150 Wh/km" if quest_key == "avg_wh_per_km" else ("50 km" if quest_key == "max_trip_km" else "2 次行程"),
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def get_longest_trip_on_single_charge(car_id: int | None = None) -> str:
    """Find the longest distance driven between two consecutive charges.

    Uses window functions on charging_processes to define charge windows,
    then sums drives within each window to find the record.

    Returns JSON with: record_distance_km, start_time, end_time,
    start_battery_pct, arrival_battery_pct, battery_consumed_pct,
    efficiency_comment.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] get_longest_trip_on_single_charge called")
    effective_car_id = car_id if car_id is not None else CAR_ID

    # OPT-3: cache 1h — lifetime record is essentially immutable.
    return await _cached_result(
        _vkey("longest_single_charge", effective_car_id),
        ttl=3600,
        fn=lambda: _longest_single_charge_compute(effective_car_id),
    )


async def _longest_single_charge_data(
    effective_car_id: int,
    start_iso: str | None = None,
    end_iso: str | None = None,
) -> dict | None:
    date_filter = ""
    params: list = [effective_car_id]
    if start_iso and end_iso:
        date_filter = " AND cp.start_date >= %s AND cp.start_date < %s"
        params.extend([start_iso, end_iso])
    params.append(effective_car_id)
    row = await _query_one_async(
        f"""
        WITH charge_windows AS (
            SELECT
                cp.id AS charge_id,
                cp.end_date AS charge_end,
                cp.end_battery_level AS start_battery,
                LEAD(cp.start_date) OVER (ORDER BY cp.start_date) AS next_charge_start,
                LEAD(cp.start_battery_level) OVER (ORDER BY cp.start_date) AS arrival_battery
            FROM charging_processes cp
            WHERE cp.car_id = %s AND cp.end_date IS NOT NULL {date_filter}
        ),
        window_drives AS (
            SELECT
                cw.charge_id,
                cw.charge_end,
                cw.next_charge_start,
                cw.start_battery,
                cw.arrival_battery,
                d.distance,
                d.start_date
            FROM charge_windows cw
            JOIN drives d
                ON d.car_id = %s
                AND d.start_date >= cw.charge_end
                AND d.start_date < cw.next_charge_start
            -- #18: 只看闭环窗口（有下一次充电）。排除“当前正在进行”的窗口，避免其数据不完整。
            WHERE cw.next_charge_start IS NOT NULL
        )
        SELECT
            charge_id,
            charge_end,
            next_charge_start,
            start_battery,
            arrival_battery,
            SUM(distance) AS total_distance_km,
            MIN(start_date) AS trip_start
        FROM window_drives
        GROUP BY charge_id, charge_end, next_charge_start, start_battery, arrival_battery
        ORDER BY total_distance_km DESC
        LIMIT 1
        """,
        tuple(params),
    )

    if not row or not row["total_distance_km"]:
        return None

    distance = float(row["total_distance_km"])
    start_time = _format_dt(row["charge_end"])
    end_time = _format_dt(row["next_charge_start"])
    start_battery = row["start_battery"]
    arrival_battery = row["arrival_battery"]
    battery_consumed = (start_battery or 0) - (arrival_battery or 0) if start_battery and arrival_battery else None

    if distance > 400:
        comment = f"一次充电狂飙 {distance:.1f}km，简直是续航榨汁机！"
    elif distance > 300:
        comment = f"单次 {distance:.1f} km，稳稳的第一梯队！"
    elif distance > 200:
        comment = f"跑了 {distance:.1f} km，中上表现，继续保持！"
    else:
        comment = f"单次 {distance:.1f} km，还有提升空间哦~"

    return {
        "record_distance_km": round(distance, 1),
        "start_time": start_time,
        "end_time": end_time,
        "start_battery_pct": start_battery,
        "arrival_battery_pct": arrival_battery,
        "battery_consumed_pct": round(battery_consumed, 1) if battery_consumed else None,
        "efficiency_comment": comment,
    }


async def _longest_single_charge_compute(effective_car_id):
    data = await _longest_single_charge_data(effective_car_id)
    if data is None:
        return json.dumps({"error": "No complete charge cycles found"}, ensure_ascii=False)
    return json.dumps(data, ensure_ascii=False, indent=2)


# -- v1.3 Insight Tools ---------------------------------------------------------


def _pct_change(current: float, previous: float | None) -> float | None:
    """Percentage change from previous to current; None when previous is 0/None."""
    if previous is None or previous == 0:
        return None
    return round((current - previous) / previous * 100.0, 1)


@mcp.tool()
async def tesla_annual_review(year: int | None = None, car_id: int | None = None) -> str:
    """Annual driving wrap-up with totals, monthly trend, records and comparison.

    JSON numeric fields are canonical metric (km, kWh, Wh/km, °C, RMB).
    share_card_markdown honors USE_METRIC_UNITS.

    Args:
        year: Calendar year in USER_TZ (default: current year, marked in_progress)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_annual_review called with year={year}")
    effective_car_id = _effective_car_id(car_id)
    now_year = _utcnow().astimezone(USER_TZ).year
    target_year = now_year if year is None else year
    if not isinstance(target_year, int) or target_year < 2000 or target_year > 2100:
        return "❌ year must be between 2000 and 2100"
    ttl = 300 if target_year == now_year else 86400
    return await _cached_result(
        _vkey("annual_review", effective_car_id, target_year),
        ttl=ttl,
        fn=lambda: _annual_review_compute(effective_car_id, target_year),
    )


async def _annual_review_data(effective_car_id: int, year: int) -> dict:
    start, end = _year_bounds_tz(year)
    start_iso, end_iso = start.isoformat(), end.isoformat()
    now_year = _utcnow().astimezone(USER_TZ).year
    in_progress = year == now_year
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]

    drive_rows = await _query_async(
        """
        /* v13:annual_drives */
        SELECT date_trunc('month', (d.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s) AS month,
               COUNT(*) AS trips,
               COALESCE(SUM(d.distance), 0) AS km,
               COALESCE(SUM(d.distance) FILTER (WHERE d.start_ideal_range_km IS NOT NULL
                                                  AND d.end_ideal_range_km IS NOT NULL), 0) AS valid_km,
               COALESCE(SUM(d.duration_min), 0) AS duration_min,
               COUNT(DISTINCT ((d.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s)::date) AS active_days,
               COALESCE(SUM(CASE WHEN d.start_ideal_range_km IS NOT NULL
                                  AND d.end_ideal_range_km IS NOT NULL
                                 THEN d.start_ideal_range_km - d.end_ideal_range_km
                                 ELSE 0 END), 0) AS range_delta,
               COUNT(*) FILTER (WHERE d.start_ideal_range_km IS NULL
                                   OR d.end_ideal_range_km IS NULL) AS excluded_drives
        FROM drives d
        WHERE d.car_id = %s AND d.start_date >= %s AND d.start_date < %s
        GROUP BY 1
        ORDER BY 1
        """,
        (TIMEZONE, TIMEZONE, effective_car_id, start_iso, end_iso),
    )
    charge_rows = await _query_async(
        """
        /* v13:annual_charging */
        SELECT date_trunc('month', (cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s) AS month,
               COUNT(*) AS sessions,
               COALESCE(SUM(cp.charge_energy_added), 0) AS kwh,
               COALESCE(SUM(COALESCE(cp.cost, COALESCE(cp.charge_energy_added, 0) * %s)), 0) AS cost,
               COUNT(*) FILTER (WHERE cp.cost IS NULL) AS cost_missing,
               COALESCE(AVG(cp.start_battery_level), 0) AS avg_start_soc,
               COALESCE(AVG(cp.end_battery_level), 0) AS avg_end_soc
        FROM charging_processes cp
        WHERE cp.car_id = %s AND cp.end_date IS NOT NULL
          AND cp.start_date >= %s AND cp.start_date < %s
        GROUP BY 1
        ORDER BY 1
        """,
        (TIMEZONE, ELECTRICITY_RATE_RMB, effective_car_id, start_iso, end_iso),
    )
    top_dest_rows = await _query_async(
        """
        /* v13:annual_top_dest */
        SELECT COALESCE(a.display_name, 'Unknown') AS name,
               COUNT(*) AS visits,
               COALESCE(SUM(d.distance), 0) AS km
        FROM drives d
        JOIN addresses a ON a.id = d.end_address_id
        WHERE d.car_id = %s AND d.start_date >= %s AND d.start_date < %s
        GROUP BY 1
        ORDER BY visits DESC
        LIMIT 5
        """,
        (effective_car_id, start_iso, end_iso),
    )
    extremes = await _query_one_async(
        """
        /* v13:annual_extremes */
        WITH y AS (
            SELECT d.distance, d.speed_max, d.outside_temp_avg,
                   EXTRACT(HOUR FROM (d.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s)::int * 60
                 + EXTRACT(MINUTE FROM (d.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s)::int AS dep_min
            FROM drives d
            WHERE d.car_id = %s AND d.start_date >= %s AND d.start_date < %s
        )
        SELECT MAX(distance) AS longest_drive_km,
               MAX(speed_max) AS fastest_kmh,
               MIN(outside_temp_avg) FILTER (WHERE distance > 0) AS coldest_drive_c,
               MAX(outside_temp_avg) FILTER (WHERE distance > 0) AS hottest_drive_c,
               MIN(dep_min) AS earliest_dep_min,
               MAX(dep_min) AS latest_dep_min
        FROM y
        """,
        (TIMEZONE, TIMEZONE, effective_car_id, start_iso, end_iso),
    )
    prev_start = datetime(year - 1, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc).isoformat()
    if in_progress:
        # Compare year-to-date with the same span of last year, not all of it.
        now_local = _utcnow().astimezone(USER_TZ)
        day = 28 if (now_local.month, now_local.day) == (2, 29) else now_local.day
        prev_end_local = now_local.replace(year=year - 1, day=day)
    else:
        prev_end_local = datetime(year, 1, 1, tzinfo=USER_TZ)
    prev_end = prev_end_local.astimezone(timezone.utc).isoformat()
    prev = await _query_one_async(
        """
        /* v13:annual_prev */
        SELECT
            (SELECT COALESCE(SUM(distance), 0) FROM drives
             WHERE car_id = %s AND start_date >= %s AND start_date < %s) AS km,
            (SELECT COUNT(*) FROM drives
             WHERE car_id = %s AND start_date >= %s AND start_date < %s) AS trips,
            (SELECT COALESCE(SUM(charge_energy_added), 0) FROM charging_processes
             WHERE car_id = %s AND end_date IS NOT NULL AND start_date >= %s AND start_date < %s) AS charge_kwh,
            (SELECT COALESCE(SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)), 0)
             FROM charging_processes
             WHERE car_id = %s AND end_date IS NOT NULL AND start_date >= %s AND start_date < %s) AS charge_cost
        """,
        (effective_car_id, prev_start, prev_end,
         effective_car_id, prev_start, prev_end,
         effective_car_id, prev_start, prev_end,
         ELECTRICITY_RATE_RMB, effective_car_id, prev_start, prev_end),
    )

    monthly = {
        m: {"month": m, "km": 0.0, "trips": 0, "drive_kwh": 0.0,
            "charge_kwh": 0.0, "cost": 0.0, "cost_estimated": False,
            "duration_min": 0, "active_days": 0}
        for m in range(1, 13)
    }

    def _month_num(raw) -> int:
        return int(str(raw)[5:7])

    total_km = 0.0
    total_valid_km = 0.0
    total_min = 0
    total_trips = 0
    total_active_days = 0
    total_drive_kwh = 0.0
    excluded_drives = 0
    for r in drive_rows:
        m = _month_num(r.get("month"))
        km = float(r.get("km") or 0)
        valid_km = float(r.get("valid_km") if r.get("valid_km") is not None else km)
        range_delta = float(r.get("range_delta") or 0)
        kwh = range_delta * kwh_per_km if kwh_per_km > 0 else 0.0
        monthly[m]["km"] += km
        monthly[m]["trips"] += int(r.get("trips") or 0)
        monthly[m]["drive_kwh"] += kwh
        monthly[m]["duration_min"] += int(r.get("duration_min") or 0)
        monthly[m]["active_days"] += int(r.get("active_days") or 0)
        total_km += km
        total_valid_km += valid_km
        total_min += int(r.get("duration_min") or 0)
        total_trips += int(r.get("trips") or 0)
        total_active_days += int(r.get("active_days") or 0)
        total_drive_kwh += kwh
        excluded_drives += int(r.get("excluded_drives") or 0)

    charge_sessions = 0
    charge_kwh = 0.0
    charge_cost = 0.0
    cost_estimated = False
    soc_weighted_start = 0.0
    soc_weighted_end = 0.0
    for r in charge_rows:
        m = _month_num(r.get("month"))
        sessions = int(r.get("sessions") or 0)
        kwh = float(r.get("kwh") or 0)
        cost = float(r.get("cost") or 0)
        if int(r.get("cost_missing") or 0) > 0:
            monthly[m]["cost_estimated"] = True
            cost_estimated = True
        monthly[m]["charge_kwh"] += kwh
        monthly[m]["cost"] += cost
        charge_sessions += sessions
        charge_kwh += kwh
        charge_cost += cost
        soc_weighted_start += float(r.get("avg_start_soc") or 0) * sessions
        soc_weighted_end += float(r.get("avg_end_soc") or 0) * sessions

    if total_km == 0 and charge_sessions == 0:
        return {
            "year": year,
            "in_progress": in_progress,
            "note": f"No driving or charging data recorded in {year}.",
        }

    monthly_out = []
    for m in range(1, 13):
        entry = monthly[m]
        monthly_out.append({
            "month": m,
            "km": round(entry["km"], 1),
            "trips": entry["trips"],
            "drive_kwh": round(entry["drive_kwh"], 1) if kwh_per_km > 0 else None,
            "charge_kwh": round(entry["charge_kwh"], 1),
            "cost": round(entry["cost"], 2),
            "cost_estimated": bool(entry["cost_estimated"]),
            "duration_min": entry["duration_min"],
            "active_days": entry["active_days"],
        })

    ex = extremes or {}

    def _fmt_hhmm(minutes):
        if minutes is None:
            return None
        m = int(minutes) % 1440
        return f"{m // 60:02d}:{m % 60:02d}"

    avg_wh = (
        round(total_drive_kwh * 1000.0 / total_valid_km, 1)
        if kwh_per_km > 0 and total_valid_km > 0 and total_drive_kwh > 0 else None
    )
    cost_per_km = round(charge_cost / total_km, 3) if total_km > 0 else None

    summary = {
        "total_km": round(total_km, 1),
        "trips": total_trips,
        "driving_hours": round(total_min / 60.0, 1),
        "active_days": total_active_days,
        "avg_wh_per_km": avg_wh,
        "drive_kwh": round(total_drive_kwh, 1) if kwh_per_km > 0 else None,
        "excluded_drives": excluded_drives,
        "charge_sessions": charge_sessions,
        "charge_kwh": round(charge_kwh, 1),
        "charge_cost": round(charge_cost, 2),
        "cost_estimated": cost_estimated,
        "cost_per_km": cost_per_km,
        "avg_charge_start_soc": round(soc_weighted_start / charge_sessions, 1) if charge_sessions else None,
        "avg_charge_end_soc": round(soc_weighted_end / charge_sessions, 1) if charge_sessions else None,
    }
    extremes_out = {
        "longest_drive_km": round(ex["longest_drive_km"], 1) if ex.get("longest_drive_km") is not None else None,
        "fastest_kmh": round(ex["fastest_kmh"], 1) if ex.get("fastest_kmh") is not None else None,
        "coldest_drive_c": round(ex["coldest_drive_c"], 1) if ex.get("coldest_drive_c") is not None else None,
        "hottest_drive_c": round(ex["hottest_drive_c"], 1) if ex.get("hottest_drive_c") is not None else None,
        "earliest_departure": _fmt_hhmm(ex.get("earliest_dep_min")),
        "latest_departure": _fmt_hhmm(ex.get("latest_dep_min")),
    }
    prev = prev or {}
    comparison = {
        "basis": "year_to_date" if in_progress else "full_year",
        "km_change_pct": _pct_change(total_km, prev.get("km")),
        "trips_change_pct": _pct_change(total_trips, prev.get("trips")),
        "charge_kwh_change_pct": _pct_change(charge_kwh, prev.get("charge_kwh")),
        "charge_cost_change_pct": _pct_change(charge_cost, prev.get("charge_cost")),
        "previous_km": round(float(prev.get("km") or 0), 1),
        "previous_charge_cost": round(float(prev.get("charge_cost") or 0), 2),
    }
    top_destinations = [
        {"name": r.get("name") or "Unknown", "visits": int(r.get("visits") or 0),
         "km": round(float(r.get("km") or 0), 1)}
        for r in top_dest_rows
    ]

    distance_str = _format_distance(total_km)
    eff_str = (
        _format_efficiency(total_drive_kwh, total_valid_km)
        if kwh_per_km > 0 and total_valid_km > 0 and total_drive_kwh > 0 else "N/A"
    )
    cost_str = f"¥{charge_cost:.2f}" if USE_METRIC_UNITS else f"${charge_cost:.2f}"
    longest_str = _format_distance(ex["longest_drive_km"]) if ex.get("longest_drive_km") is not None else "N/A"
    cold_str = _card_temp(ex["coldest_drive_c"]) if ex.get("coldest_drive_c") is not None else "N/A"
    hot_str = _card_temp(ex["hottest_drive_c"]) if ex.get("hottest_drive_c") is not None else "N/A"
    share_card = "\n".join([
        f"# 🚗 我的 {year} 年度回顾",
        "",
        f"- 总行驶：{distance_str} · {total_trips} 次行程 · {total_active_days} 个活跃日",
        f"- 平均能耗：{eff_str}",
        f"- 充电：{charge_sessions} 次 · {charge_kwh:.1f} kWh · {cost_str}",
        f"- 单次最远：{longest_str}",
        f"- 最冷 / 最热出行：{cold_str} / {hot_str}",
        "",
        "*Generated by TeslaMate MCP*",
    ])

    result = {
        "year": year,
        "in_progress": in_progress,
        "summary": summary,
        "monthly": monthly_out,
        "top_destinations": top_destinations,
        "extremes": extremes_out,
        "comparison_prev_year": comparison,
        "share_card_markdown": share_card,
    }
    return result


async def _annual_review_compute(effective_car_id: int, year: int) -> str:
    data = await _annual_review_data(effective_car_id, year)
    return json.dumps(data, ensure_ascii=False, indent=2)


def _coerce_date(raw) -> date:
    """Coerce a DB date/datetime/string value into a python date."""
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    return date.fromisoformat(str(raw)[:10])


def _calc_streaks(active_dates: list[date], today: date) -> dict:
    """Longest and current consecutive-day streaks from a set of active dates."""
    dates = sorted(set(active_dates))
    best_start = best_end = None
    best_len = 0
    run_start = prev = None
    run_len = 0
    for d in dates:
        if prev is not None and d == prev + timedelta(days=1):
            run_len += 1
        else:
            run_start = d
            run_len = 1
        if run_len > best_len:
            best_len = run_len
            best_start = run_start
            best_end = d
        prev = d

    current = 0
    date_set = set(dates)
    if today in date_set:
        anchor = today
    elif (today - timedelta(days=1)) in date_set:
        anchor = today - timedelta(days=1)
    else:
        anchor = None
    if anchor is not None:
        cur = anchor
        while cur in date_set:
            current += 1
            cur -= timedelta(days=1)

    return {
        "longest": {
            "start": best_start.isoformat() if best_start else None,
            "end": best_end.isoformat() if best_end else None,
            "days": best_len,
        },
        "current": current,
    }


def _heatmap_level(value: float, thresholds: tuple[float, ...]) -> int:
    """Map a non-negative value to heat level 0..4 using ascending thresholds."""
    if value is None or value <= 0:
        return 0
    return min(4, 1 + sum(1 for t in thresholds if value > t))


@mcp.tool(app=_VIEWER_APP)
async def tesla_driving_heatmap(
    year: int | None = None,
    metric: str = "distance",
    car_id: int | None = None,
) -> str:
    """GitHub-style driving calendar heatmap for a year, plus streaks.

    JSON numeric fields are canonical metric (km, kWh, minutes, trip count).
    Args:
        year: Calendar year in USER_TZ (default: current year)
        metric: One of "distance", "trips", "energy", "duration"
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_driving_heatmap called: year={year}, metric={metric}")
    allowed = ("distance", "trips", "energy", "duration")
    if metric not in allowed:
        return f"❌ metric must be one of: {', '.join(allowed)}"
    effective_car_id = _effective_car_id(car_id)
    now_year = _utcnow().astimezone(USER_TZ).year
    target_year = now_year if year is None else year
    if not isinstance(target_year, int) or target_year < 2000 or target_year > 2100:
        return "❌ year must be between 2000 and 2100"
    ttl = 300 if target_year == now_year else 86400
    return await _cached_result(
        _vkey("heatmap", effective_car_id, target_year, metric),
        ttl=ttl,
        fn=lambda: _driving_heatmap_compute(effective_car_id, target_year, metric),
    )


async def _driving_heatmap_compute(effective_car_id: int, year: int, metric: str) -> str:
    start, end = _year_bounds_tz(year)
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    if metric == "energy" and kwh_per_km <= 0:
        return json.dumps({
            "year": year, "metric": metric, "unit": "kWh",
            "total_value": None,
            "note": "Energy metric unavailable: car energy config "
                    "(TESLA_CAR_PARAMS / TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM) is not set.",
        }, ensure_ascii=False, indent=2)
    rows = await _query_async(
        """
        /* v13:heatmap_daily */
        SELECT ((d.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s)::date AS local_date,
               COALESCE(SUM(d.distance), 0) AS distance,
               COUNT(*) AS trips,
               COALESCE(SUM(d.duration_min), 0) AS duration_min,
               COALESCE(SUM(CASE WHEN d.start_ideal_range_km IS NOT NULL
                                  AND d.end_ideal_range_km IS NOT NULL
                                 THEN d.start_ideal_range_km - d.end_ideal_range_km
                                 ELSE 0 END), 0) AS range_delta
        FROM drives d
        WHERE d.car_id = %s AND d.start_date >= %s AND d.start_date < %s
        GROUP BY 1
        ORDER BY 1
        """,
        (TIMEZONE, effective_car_id, start.isoformat(), end.isoformat()),
    )
    if not rows:
        return json.dumps({
            "year": year, "metric": metric,
            "note": f"No drives recorded in {year}.",
        }, ensure_ascii=False, indent=2)

    unit = {"distance": "km", "trips": "trips", "energy": "kWh", "duration": "min"}[metric]
    daily: dict[date, float] = {}
    detail: dict[date, dict] = {}
    for r in rows:
        d = _coerce_date(r.get("local_date"))
        if d.year != year:
            continue
        km = float(r.get("distance") or 0)
        trips = int(r.get("trips") or 0)
        dur = int(r.get("duration_min") or 0)
        kwh = float(r.get("range_delta") or 0) * kwh_per_km
        detail[d] = {"km": km, "trips": trips, "duration_min": dur, "kwh": kwh}
        daily[d] = {"distance": km, "trips": float(trips),
                    "energy": kwh, "duration": float(dur)}[metric]

    active_dates = sorted(d for d in detail if detail[d]["trips"] > 0)
    today = _utcnow().astimezone(USER_TZ).date()
    streaks = _calc_streaks(active_dates, today)

    nonzero = sorted(v for v in daily.values() if v > 0)
    if nonzero:
        thresholds = tuple(nonzero[int((len(nonzero) - 1) * q)] for q in (0.5, 0.75, 0.9, 0.99))
        thresholds = tuple(sorted(thresholds))
    else:
        thresholds = (0.0, 0.0, 0.0, 0.0)

    legend_chars = "·▁▃▅▇"
    first = date(year, 1, 1)
    last = date(year, 12, 31)
    cursor = first - timedelta(days=first.weekday())
    grid_lines: list[str] = []
    while cursor <= last:
        chars = []
        for offset in range(7):
            d = cursor + timedelta(days=offset)
            if d.year != year:
                chars.append(" ")
            else:
                chars.append(legend_chars[_heatmap_level(daily.get(d, 0.0), thresholds)])
        grid_lines.append("".join(chars))
        cursor += timedelta(days=7)

    monthly = [{"month": m, "value": 0.0} for m in range(1, 13)]
    for d, v in daily.items():
        monthly[d.month - 1]["value"] += v
    for entry in monthly:
        entry["value"] = round(entry["value"], 1)

    weekday_totals = [0.0] * 7
    for d, v in daily.items():
        weekday_totals[d.weekday()] += v
    weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    best_wd = max(range(7), key=lambda i: weekday_totals[i])
    best_day_date = max(daily, key=lambda d: daily[d]) if daily else None
    best_month = max(monthly, key=lambda e: e["value"])

    result = {
        "year": year,
        "metric": metric,
        "unit": unit,
        "total_value": round(sum(daily.values()), 1),
        "active_days": len(active_dates),
        "longest_streak": streaks["longest"],
        "current_streak": streaks["current"],
        "best_day": {
            "date": best_day_date.isoformat() if best_day_date else None,
            "value": round(daily[best_day_date], 1) if best_day_date else 0.0,
        },
        "best_weekday": {"weekday": best_wd, "name": weekday_names[best_wd],
                         "value": round(weekday_totals[best_wd], 1)},
        "best_month": {"month": best_month["month"], "value": best_month["value"]},
        "monthly": monthly,
        "grid_lines": grid_lines,
        "levels_legend": {"0": legend_chars[0], "1": legend_chars[1],
                          "2": legend_chars[2], "3": legend_chars[3], "4": legend_chars[4]},
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


def _coerce_dt(raw) -> datetime | None:
    """Coerce DB/string timestamps into timezone-aware UTC datetimes."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, tzinfo=timezone.utc)
    s = str(raw).strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _analyze_charging_curve(rows: list[dict], meta: dict) -> dict:
    """Summarize per-sample charging telemetry into a SOC-bucketed curve."""
    parsed = []
    for r in rows or []:
        dt = _coerce_dt(r.get("date"))
        parsed.append((dt, r))
    parsed.sort(key=lambda x: (x[0] is None, x[0] or datetime.min.replace(tzinfo=timezone.utc)))

    powers = [float(r.get("charger_power")) for _, r in parsed
              if r.get("charger_power") is not None]
    peak_power = max(powers) if powers else None
    available = len(parsed) >= 2

    dur = meta.get("duration_min")
    kwh_added = meta.get("charge_energy_added")
    if kwh_added is not None and dur and float(dur) > 0:
        avg_power = round(float(kwh_added) * 60.0 / float(dur), 1)
    elif powers:
        avg_power = round(sum(powers) / len(powers), 1)
    else:
        avg_power = None

    is_dc = any(bool(r.get("fast_charger_present")) for _, r in parsed) or (
        peak_power is not None and peak_power >= 20
    )

    start_dt = _coerce_dt(meta.get("start_date")) or (parsed[0][0] if parsed else None)

    buckets: dict[int, list[tuple[datetime | None, dict]]] = {}
    for dt, r in parsed:
        soc = r.get("battery_level")
        if soc is None:
            continue
        b = int(float(soc) // 5) * 5
        buckets.setdefault(b, []).append((dt, r))

    curve = []
    for b in sorted(buckets):
        grp = buckets[b]
        grp_power = [float(r.get("charger_power")) for _, r in grp
                     if r.get("charger_power") is not None]
        grp_v = []
        grp_i = []
        for _, r in grp:
            v = r.get("charger_voltage")
            if v is not None and 50 <= float(v) <= 1000:
                grp_v.append(float(v))
            c = r.get("charger_current")
            if c is not None and float(c) > 0:
                grp_i.append(float(c))
        grp_soc = [float(r.get("battery_level")) for _, r in grp
                   if r.get("battery_level") is not None]
        last_dt, last_r = grp[-1]
        time_min = None
        if last_dt is not None and start_dt is not None:
            time_min = round((last_dt - start_dt).total_seconds() / 60.0, 1)
        energy = last_r.get("charge_energy_added")
        curve.append({
            "soc": round(sum(grp_soc) / len(grp_soc), 1) if grp_soc else float(b),
            "power_kw": round(sum(grp_power) / len(grp_power), 1) if grp_power else None,
            "max_power_kw": round(max(grp_power), 1) if grp_power else None,
            "voltage_v": round(sum(grp_v) / len(grp_v), 1) if grp_v else None,
            "current_a": round(sum(grp_i) / len(grp_i), 1) if grp_i else None,
            "energy_kwh": round(float(energy), 1) if energy is not None else None,
            "time_min": time_min,
        })

    taper_soc = None
    if peak_power is not None and peak_power > 0:
        peak_idx = next((i for i, (_, r) in enumerate(parsed)
                         if r.get("charger_power") is not None
                         and float(r["charger_power"]) == peak_power), None)
        if peak_idx is not None:
            for _, r in parsed[peak_idx + 1:]:
                p = r.get("charger_power")
                s = r.get("battery_level")
                if p is not None and s is not None and float(p) < peak_power * 0.5:
                    taper_soc = s
                    break

    time_10_80 = None
    start_soc = meta.get("start_battery_level")
    end_soc = meta.get("end_battery_level")
    if (start_soc is not None and end_soc is not None
            and float(start_soc) <= 10 and float(end_soc) >= 80):
        t80 = None
        for dt, r in parsed:
            s = r.get("battery_level")
            if s is not None and float(s) >= 80 and dt is not None and start_dt is not None:
                t80 = (dt - start_dt).total_seconds() / 60.0
                break
        if t80 is None and dur is not None:
            t80 = float(dur)
        if t80 is not None:
            time_10_80 = round(t80, 1)

    return {
        "per_sample_telemetry_available": available,
        "is_dc": is_dc,
        "peak_power_kw": round(peak_power, 1) if peak_power is not None else None,
        "avg_power_kw": avg_power,
        "taper_soc": taper_soc,
        "time_10_80_min": time_10_80,
        "curve": curve,
    }


@mcp.tool(app=_VIEWER_APP)
async def tesla_charging_curve(
    charge_id: int | None = None,
    compare_count: int = 0,
    car_id: int | None = None,
) -> str:
    """Charging power curve by SOC with optional DC session comparison.

    Reads per-sample telemetry from TeslaMate's `charges` table. JSON numeric
    fields are canonical metric (kW, V, A, kWh, %).

    Args:
        charge_id: Charging session ID (default: latest completed session)
        compare_count: 0-5 recent DC sessions to compare against the target
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_charging_curve called: charge_id={charge_id}, compare={compare_count}")
    if not isinstance(compare_count, int) or compare_count < 0 or compare_count > 5:
        return "❌ compare_count must be between 0 and 5"
    effective_car_id = _effective_car_id(car_id)
    ttl = 300 if charge_id is None else 86400
    return await _cached_result(
        _vkey("chg_curve", effective_car_id, charge_id, compare_count),
        ttl=ttl,
        fn=lambda: _charging_curve_compute(effective_car_id, charge_id, compare_count),
    )


def _charge_summary(m: dict | None) -> dict | None:
    if not m:
        return None
    start_dt = _coerce_dt(m.get("start_date"))
    return {
        "charge_id": m.get("id"),
        "date": _format_dt(start_dt) if start_dt else None,
        "start_soc": m.get("start_battery_level"),
        "end_soc": m.get("end_battery_level"),
        "kwh_added": round(float(m.get("charge_energy_added") or 0), 1),
        "duration_min": m.get("duration_min"),
        "cost": m.get("cost"),
        "location": m.get("location") or "Unknown",
    }


async def _charging_curve_data(effective_car_id: int, charge_id: int | None,
                               compare_count: int) -> dict | None:
    meta = await _query_one_async(
        """
        /* v13:curve_meta */
        SELECT cp.id, cp.start_date, cp.end_date, cp.duration_min,
               cp.start_battery_level, cp.end_battery_level,
               cp.charge_energy_added, cp.cost,
               COALESCE(gf.name, a.display_name) AS location
        FROM charging_processes cp
        LEFT JOIN geofences gf ON gf.id = cp.geofence_id
        LEFT JOIN addresses a ON a.id = cp.address_id
        WHERE cp.car_id = %s AND cp.end_date IS NOT NULL
          AND (%s IS NULL OR cp.id = %s)
        ORDER BY cp.start_date DESC
        LIMIT 1
        """,
        (effective_car_id, charge_id, charge_id),
    )
    if not meta:
        return None

    async def _fetch_samples(cid: int) -> list[dict] | None:
        try:
            return await _query_async(
                f"""
                /* v13:curve_samples */
                SELECT date, battery_level, charger_power, charger_voltage,
                       charger_actual_current AS charger_current,
                       fast_charger_present, charge_energy_added
                FROM charges
                WHERE charging_process_id = %s
                ORDER BY date ASC
                {_limit_sql(LIMIT_CURVE_ROWS)}
                """,
                (cid,),
            )
        except psycopg2.Error as exc:
            if getattr(exc, "pgcode", None) in ("42P01", "42703"):
                return None
            raise

    samples = await _fetch_samples(meta["id"])
    summary = _charge_summary(meta)
    if samples is None:
        return {
            "charge": summary,
            "per_sample_telemetry_available": False,
            "peak_power_kw": None, "avg_power_kw": None, "taper_soc": None,
            "time_10_80_min": None, "is_dc": None, "curve": [], "comparison": [],
            "note": "TeslaMate per-sample charges telemetry is unavailable in this database.",
        }

    analysis = _analyze_charging_curve(samples, meta)
    result = {
        "charge": summary,
        **{k: analysis[k] for k in (
            "per_sample_telemetry_available", "is_dc", "peak_power_kw",
            "avg_power_kw", "taper_soc", "time_10_80_min", "curve",
        )},
        "comparison": [],
    }
    if not analysis["per_sample_telemetry_available"]:
        result["note"] = "No per-sample charge telemetry found for this session (too few samples or not recorded)."

    if compare_count > 0:
        compare_metas = await _query_async(
            """
            /* v13:curve_dc_ids */
            SELECT cp.id, cp.start_date, cp.end_date, cp.duration_min,
                   cp.start_battery_level, cp.end_battery_level,
                   cp.charge_energy_added, cp.cost,
                   COALESCE(gf.name, a.display_name) AS location
            FROM charging_processes cp
            JOIN charges c ON c.charging_process_id = cp.id
            LEFT JOIN geofences gf ON gf.id = cp.geofence_id
            LEFT JOIN addresses a ON a.id = cp.address_id
            WHERE cp.car_id = %s AND cp.end_date IS NOT NULL AND cp.id <> %s
              AND (c.fast_charger_present IS TRUE OR c.charger_power >= 20)
            GROUP BY cp.id, gf.name, a.display_name
            ORDER BY cp.start_date DESC
            LIMIT %s
            """,
            (effective_car_id, meta["id"], compare_count),
        )
        for cm in compare_metas:
            csamples = await _fetch_samples(cm["id"])
            can = _analyze_charging_curve(csamples or [], cm)
            csum = _charge_summary(cm)
            delta_peak = None
            if can.get("peak_power_kw") is not None and analysis.get("peak_power_kw") is not None:
                delta_peak = round(can["peak_power_kw"] - analysis["peak_power_kw"], 1)
            result["comparison"].append({
                "charge_id": csum["charge_id"],
                "date": csum["date"],
                "start_soc": csum["start_soc"],
                "end_soc": csum["end_soc"],
                "kwh_added": csum["kwh_added"],
                "duration_min": csum["duration_min"],
                "location": csum["location"],
                "per_sample_telemetry_available": can["per_sample_telemetry_available"],
                "peak_power_kw": can["peak_power_kw"],
                "avg_power_kw": can["avg_power_kw"],
                "taper_soc": can["taper_soc"],
                "delta_peak_kw": delta_peak,
            })
    return result


async def _charging_curve_compute(effective_car_id: int, charge_id: int | None,
                                   compare_count: int) -> str:
    data = await _charging_curve_data(effective_car_id, charge_id, compare_count)
    if data is None:
        return f"❌ Charging session {charge_id} not found for this car."
    return json.dumps(data, ensure_ascii=False, indent=2)


def _calc_real_range(rows: list[dict], car_cfg: dict) -> dict:
    """Estimate real-world full-charge range from recent drive consumption."""
    kwh_per_km = float(car_cfg.get("kwh_per_km") or 0.0)
    kwh_cap = float(car_cfg.get("kwh") or 0.0)
    rated = float(car_cfg.get("range_km") or 0.0)

    bucket_labels = ["<0C", "0-10C", "10-20C", "20-30C", ">30C", "unknown"]
    buckets = {b: {"trips": 0, "km": 0.0, "kwh": 0.0} for b in bucket_labels}

    def _bucket(temp):
        if temp is None:
            return "unknown"
        if temp < 0:
            return "<0C"
        if temp < 10:
            return "0-10C"
        if temp < 20:
            return "10-20C"
        if temp <= 30:
            return "20-30C"
        return ">30C"

    valid = 0
    excluded = 0
    total_km = 0.0
    total_kwh = 0.0
    for r in rows or []:
        dist = float(r.get("distance") or 0)
        if dist <= 0:
            continue
        kwh = _drive_kwh(r, kwh_per_km)
        if kwh is None:
            excluded += 1
            continue
        valid += 1
        total_km += dist
        total_kwh += kwh
        b = buckets[_bucket(r.get("outside_temp_avg"))]
        b["trips"] += 1
        b["km"] += dist
        b["kwh"] += kwh

    avg_wh = round(total_kwh * 1000.0 / total_km, 1) if total_km > 0 and total_kwh > 0 else None
    estimated = round(kwh_cap * 1000.0 / avg_wh, 1) if (avg_wh and kwh_cap > 0) else None
    achievement = round(estimated / rated * 100.0, 1) if (estimated and rated > 0) else None
    energy_configured = kwh_per_km > 0 and kwh_cap > 0

    by_temperature = {}
    for label, b in buckets.items():
        b_avg = round(b["kwh"] * 1000.0 / b["km"], 1) if b["km"] > 0 and b["kwh"] > 0 else None
        b_est = round(kwh_cap * 1000.0 / b_avg, 1) if (b_avg and kwh_cap > 0) else None
        by_temperature[label] = {
            "trips": b["trips"],
            "km": round(b["km"], 1),
            "avg_wh_per_km": b_avg,
            "estimated_range_km": b_est,
        }

    return {
        "sample_trips": valid,
        "sample_km": round(total_km, 1),
        "excluded_drives": excluded,
        "avg_wh_per_km": avg_wh,
        "rated_range_km": rated if energy_configured and rated > 0 else None,
        "estimated_full_range_km": estimated,
        "achievement_rate_pct": achievement,
        "by_temperature": by_temperature,
        "insufficient_data": valid == 0 or total_km < 20.0,
    }


@mcp.tool()
async def tesla_real_range(days: int = 30, car_id: int | None = None) -> str:
    """Real-world range estimate and achievement rate vs rated range.

    Uses recent drives' energy consumption (estimated from ideal-range delta)
    and car config to estimate full-charge range, broken down by temperature.

    Args:
        days: Look-back window in days (default: 30)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_real_range called: days={days}")
    effective_car_id = _effective_car_id(car_id)
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    return await _cached_result(
        _vkey("real_range", effective_car_id, days),
        ttl=600,
        fn=lambda: _real_range_compute(effective_car_id, days),
    )


async def _real_range_compute(effective_car_id: int, days: int | None) -> str:
    cutoff = _cutoff_from_days(days).isoformat()
    end = _utcnow().isoformat()
    rows = await _query_async(
        f"""
        /* v13:real_range_drives */
        SELECT d.distance, d.start_ideal_range_km, d.end_ideal_range_km,
               d.outside_temp_avg
        FROM drives d
        WHERE d.car_id = %s AND d.end_date IS NOT NULL
          AND d.start_date >= %s AND d.start_date < %s
        ORDER BY d.start_date DESC
        {_limit_sql(LIMIT_DRIVES)}
        """,
        (effective_car_id, cutoff, end),
    )
    cfg = _get_car_config(effective_car_id)
    stats = _calc_real_range(rows, cfg)
    configured = float(cfg.get("kwh") or 0) > 0 and float(cfg.get("kwh_per_km") or 0) > 0
    result = {
        "period_days": days,
        **stats,
        "note": (
            "能耗基于理想续航差值估算，非充电桩实测；样本不足时请扩大 days。"
            if configured else
            "未配置车辆能耗参数（TESLA_CAR_PARAMS 或 TESLA_BATTERY_KWH + "
            "TESLA_BATTERY_RANGE_KM），无法估算能耗与真实续航。"
        ),
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


def _next_local_midnight_utc(local_day: date) -> datetime:
    nd = local_day + timedelta(days=1)
    return datetime(nd.year, nd.month, nd.day, tzinfo=USER_TZ).astimezone(timezone.utc)


def _sleep_score(asleep_h: float, online_h: float, offline_h: float,
                 wake_events: int, day_len: float) -> tuple[int | None, str]:
    total = asleep_h + online_h + offline_h
    if total <= 0:
        return None, "未知"
    ratio = asleep_h / total * 100.0
    wake_per_day = wake_events / max(day_len, 1e-9)
    wake_component = max(0.0, 100.0 - wake_per_day * 10.0)
    score = round(min(100.0, max(0.0, ratio * 0.7 + wake_component * 0.3)))
    if score >= 85:
        grade = "优秀"
    elif score >= SLEEP_GOOD_RATIO:
        grade = "良好"
    elif score >= 50:
        grade = "一般"
    else:
        grade = "差"
    return score, grade


def _calc_sleep_quality(state_rows: list[dict], start: datetime, end: datetime) -> dict:
    """Compute asleep/online/offline durations, wake events and a sleep score."""
    parsed = []
    for r in state_rows or []:
        st = _coerce_dt(r.get("start_date"))
        if st is None:
            continue
        en = _coerce_dt(r.get("end_date")) or end
        parsed.append((st, en, r.get("state") or "unknown"))
    parsed.sort(key=lambda x: x[0])

    totals = {"asleep": 0.0, "online": 0.0, "offline": 0.0}
    per_day: dict[date, dict] = {}

    def _empty_day():
        return {"asleep": 0.0, "online": 0.0, "offline": 0.0, "wake_events": 0}

    wake_events = 0
    prev_state = None
    longest_asleep = 0.0
    run_asleep = 0.0

    for st, en, state in parsed:
        if st >= end or en <= start:
            # still count transitions between rows if both start in window? skip clipped rows
            prev_state = state
            continue
        cst = max(st, start)
        cen = min(en, end)
        if cst >= cen:
            prev_state = state
            continue
        dur_h = (cen - cst).total_seconds() / 3600.0
        if state in totals:
            totals[state] += dur_h
        cur = cst
        while cur < cen:
            local_date = cur.astimezone(USER_TZ).date()
            day_map = per_day.setdefault(local_date, _empty_day())
            seg_end = min(cen, _next_local_midnight_utc(local_date))
            seg_h = (seg_end - cur).total_seconds() / 3600.0
            if state in ("asleep", "online", "offline"):
                day_map[state] += seg_h
            cur = seg_end

        if state == "asleep":
            run_asleep = (run_asleep + dur_h) if prev_state == "asleep" else dur_h
            longest_asleep = max(longest_asleep, run_asleep)
        else:
            run_asleep = 0.0

        if prev_state == "asleep" and state == "online":
            wake_events += 1
            wake_day = st.astimezone(USER_TZ).date()
            per_day.setdefault(wake_day, _empty_day())["wake_events"] += 1
        prev_state = state

    total_hours = sum(totals.values())
    ratio = round(totals["asleep"] / total_hours * 100.0, 1) if total_hours > 0 else None
    day_len = max((end - start).total_seconds() / 86400.0, 1e-9)
    score, grade = _sleep_score(totals["asleep"], totals["online"], totals["offline"],
                                wake_events, day_len)

    per_day_out = []
    for d in sorted(per_day):
        m = per_day[d]
        d_score, d_grade = _sleep_score(
            m["asleep"], m["online"], m["offline"], m["wake_events"], 1.0)
        per_day_out.append({
            "date": d.isoformat(),
            "asleep_hours": round(m["asleep"], 1),
            "online_hours": round(m["online"], 1),
            "offline_hours": round(m["offline"], 1),
            "wake_events": m["wake_events"],
            "score": d_score,
            "grade": d_grade,
        })

    tips = []
    if ratio is None:
        tips.append("暂无足够的车辆状态数据。")
    else:
        if ratio < SLEEP_GOOD_RATIO:
            tips.append(f"睡眠率 {ratio}% 低于 {SLEEP_GOOD_RATIO}%：车辆频繁保持在线，检查哨兵/第三方轮询。")
        wake_per_day = wake_events / day_len
        if wake_per_day > 3:
            tips.append(f"平均每天唤醒 {wake_per_day:.1f} 次，偏高；减少不必要的远程查询。")
        if not tips:
            tips.append("车辆休眠表现良好，继续保持。")

    return {
        "summary": {
            "asleep_hours": round(totals["asleep"], 1),
            "online_hours": round(totals["online"], 1),
            "offline_hours": round(totals["offline"], 1),
            "sleep_ratio_pct": ratio,
            "wake_events": wake_events,
            "longest_asleep_hours": round(longest_asleep, 1),
            "score": score,
            "grade": grade,
        },
        "per_day": per_day_out,
        "tips": tips,
    }


@mcp.tool()
async def tesla_sleep_quality(
    days: int = 7,
    start_date: str | None = None,
    end_date: str | None = None,
    car_id: int | None = None,
) -> str:
    """Vehicle sleep quality review: asleep ratio, wake events and score.

    Args:
        days: Days to look back (default: 7)
        start_date: Filter from date YYYY-MM-DD (overrides days)
        end_date: Filter until date YYYY-MM-DD (inclusive)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_sleep_quality called: days={days}")
    effective_car_id = _effective_car_id(car_id)
    try:
        days = _validate_days(days)
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = (_parse_date(_next_local_day(end_date))
                      if end_date else _parse_date(end_date, _utcnow()))
    except ValueError as e:
        return f"❌ {e}"
    if date_from_dt >= date_to_dt:
        return "❌ start_date must be before end_date"
    return await _cached_result(
        _vkey("sleep_quality", effective_car_id, days, start_date, end_date),
        ttl=300,
        fn=lambda: _sleep_quality_compute(effective_car_id, date_from_dt, date_to_dt),
    )


async def _sleep_quality_compute(effective_car_id: int, start: datetime, end: datetime) -> str:
    rows = await _query_async(
        f"""
        /* v13:sleep_states */
        SELECT state, start_date, end_date
        FROM states
        WHERE car_id = %s
          AND (end_date > %s OR end_date IS NULL)
          AND start_date < %s
        ORDER BY start_date DESC
        {_limit_sql(LIMIT_SLEEP_STATES)}
        """,
        (effective_car_id, start.isoformat(), end.isoformat()),
    )
    if not rows:
        return json.dumps({
            "period": {"start": start.isoformat(), "end": end.isoformat()},
            "summary": {
                "asleep_hours": 0.0, "online_hours": 0.0, "offline_hours": 0.0,
                "sleep_ratio_pct": None, "wake_events": 0,
                "longest_asleep_hours": 0.0, "score": None, "grade": "未知",
            },
            "per_day": [], "tips": ["暂无足够的车辆状态数据。"],
            "note": "No state records found in this window.",
        }, ensure_ascii=False, indent=2)

    capped = LIMIT_SLEEP_STATES > 0 and len(rows) >= LIMIT_SLEEP_STATES
    if capped:
        # Only the newest states were read: score just the span they cover.
        start = max(start, min(
            dt for dt in (_coerce_dt(r.get("start_date")) for r in rows) if dt is not None))
    stats = _calc_sleep_quality(rows, start, end)
    result = {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        **stats,
    }
    if capped:
        result["capped"] = True
        result["note"] = (
            f"Only the newest {LIMIT_SLEEP_STATES} state records were analyzed; "
            "raise TESLA_LIMIT_SLEEP_STATES to cover the whole window."
        )
    return json.dumps(result, ensure_ascii=False, indent=2)


_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _sort_alerts(alerts: list[dict]) -> list[dict]:
    """Sort alerts by severity (critical -> warning -> info), stable within a level."""
    return sorted(alerts, key=lambda a: _SEVERITY_ORDER.get(a.get("severity"), 3))


def _calc_tpms_alerts(tpms: dict) -> list[dict]:
    """Evaluate tire pressures against TPMS_MIN/MAX and mismatch threshold."""
    tires = [
        ("FL", "tpms_pressure_fl"), ("FR", "tpms_pressure_fr"),
        ("RL", "tpms_pressure_rl"), ("RR", "tpms_pressure_rr"),
    ]
    vals = []
    for label, key in tires:
        raw = (tpms or {}).get(key)
        if raw is not None:
            vals.append((label, float(raw)))
    if not vals:
        return []
    alerts = []
    for label, val in vals:
        if val < TPMS_MIN:
            alerts.append({
                "severity": "warning", "code": "tpms_low",
                "title": "胎压偏低",
                "message": f"{label} 胎压 {val:.2f} bar 低于 {TPMS_MIN} bar",
                "data": {"tire": label, "pressure_bar": val},
            })
        elif val > TPMS_MAX:
            alerts.append({
                "severity": "warning", "code": "tpms_high",
                "title": "胎压偏高",
                "message": f"{label} 胎压 {val:.2f} bar 高于 {TPMS_MAX} bar",
                "data": {"tire": label, "pressure_bar": val},
            })
    if len(vals) >= 2:
        avg = sum(v for _, v in vals) / len(vals)
        for label, val in vals:
            if abs(val - avg) > TPMS_WARN_DELTA:
                alerts.append({
                    "severity": "warning", "code": "tpms_mismatch",
                    "title": "胎压不均",
                    "message": f"{label} 胎压 {val:.2f} bar 与四轮均值 {avg:.2f} bar 相差超过 {TPMS_WARN_DELTA} bar",
                    "data": {"tire": label, "pressure_bar": val, "average_bar": round(avg, 2)},
                })
    return alerts


@mcp.tool()
async def tesla_alerts(car_id: int | None = None) -> str:
    """One-shot vehicle health check: TPMS, low battery, stuck charging, vampire drain, long parking.

    JSON output has severity-sorted alerts (critical / warning / info) and counts.
    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_alerts called")
    effective_car_id = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("alerts", effective_car_id),
        ttl=300,
        fn=lambda: _alerts_compute(effective_car_id),
    )


async def _alerts_compute(effective_car_id: int) -> str:
    now = _utcnow()
    pos = await _query_one_async(
        """
        /* v13:alerts_latest */
        SELECT battery_level, ideal_battery_range_km, date, speed,
               latitude, longitude, is_climate_on,
               tpms_pressure_fl, tpms_pressure_fr,
               tpms_pressure_rl, tpms_pressure_rr
        FROM positions
        WHERE car_id = %s
        ORDER BY id DESC
        LIMIT 1
        """,
        (effective_car_id,),
    )
    if not pos:
        return json.dumps({
            "car_id": effective_car_id,
            "checked_at": now.isoformat(),
            "ok": True,
            "counts": {"critical": 0, "warning": 0, "info": 0},
            "alerts": [],
            "status_text": "No recent position data.",
        }, ensure_ascii=False, indent=2)

    alerts: list[dict] = []
    alerts.extend(_calc_tpms_alerts(pos))
    pos = _overlay_charge_sample(pos, await _live_charge_sample(effective_car_id))

    battery = pos.get("battery_level")
    if battery is not None:
        battery = float(battery)
        if battery < 5:
            alerts.append({
                "severity": "critical", "code": "battery_critical",
                "title": "电量极低",
                "message": f"当前电量仅 {battery:.0f}%，请尽快充电。",
                "data": {"battery_pct": battery},
            })
        elif battery < ALERT_LOW_BATTERY_PCT:
            alerts.append({
                "severity": "warning", "code": "battery_low",
                "title": "电量偏低",
                "message": f"当前电量 {battery:.0f}%，低于阈值 {ALERT_LOW_BATTERY_PCT}%。",
                "data": {"battery_pct": battery},
            })

    stale_cutoff = (now - timedelta(hours=ALERT_CHARGE_STUCK_HOURS)).isoformat()
    active_charge = await _query_one_async(
        """
        /* v13:alerts_active_charge */
        SELECT COUNT(*) AS unclosed_count,
               COUNT(*) FILTER (WHERE start_date < %s) AS stale_count,
               MIN(start_date) AS oldest_start,
               MAX(start_date) AS latest_start,
               (ARRAY_AGG(id ORDER BY start_date ASC))[1] AS oldest_id,
               ARRAY_AGG(id ORDER BY start_date ASC) FILTER (WHERE start_date < %s) AS stale_charge_ids
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NULL
        """,
        (stale_cutoff, stale_cutoff, effective_car_id),
    )
    unclosed_charge_count = int(active_charge.get("unclosed_count") or 0) if active_charge else 0
    if unclosed_charge_count > 0:
        stale_count = int(active_charge.get("stale_count") or 0)
        oldest_st = _coerce_dt(active_charge.get("oldest_start"))
        if stale_count > 0 and oldest_st is not None:
            age_h = (now - oldest_st).total_seconds() / 3600.0
            stale_ids = [
                int(x) for x in (active_charge.get("stale_charge_ids") or [])
                if x is not None
            ]
            ids_text = "、".join(f"#{i}" for i in stale_ids[:5])
            if len(stale_ids) > 5:
                ids_text += f" 等 {len(stale_ids)} 条"
            alerts.append({
                "severity": "warning", "code": "charge_stuck",
                "title": "充电记录异常持续",
                "message": (
                    f"检测到 {stale_count} 条未结束充电记录（共 {int(active_charge.get('unclosed_count') or 0)} 条未结束），"
                    f"最早 #{active_charge.get('oldest_id')} 已持续 {age_h:.1f} 小时：{ids_text}。"
                ),
                "data": {
                    "charge_id": active_charge.get("oldest_id"),
                    "age_hours": round(age_h, 1),
                    "stale_count": stale_count,
                    "unclosed_count": int(active_charge.get("unclosed_count") or 0),
                    "stale_charge_ids": stale_ids,
                },
            })

    vampire_rows = await _query_async(
        f"""
        /* v13:alerts_vampire */
        WITH events AS ({_VAMPIRE_EVENTS_CTE}),
        ordered AS ({_VAMPIRE_ORDERED_CTE})
        SELECT ts,
               (battery_level - next_battery_level) AS drain,
               EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 AS hours_gap
        FROM ordered
        WHERE kind = 'drive_end'
          AND next_kind IN ('drive_start', 'charge_start')
          AND next_ts IS NOT NULL
          AND ts >= NOW() - INTERVAL '14 days'
          AND (battery_level - next_battery_level) > 0
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 >= %s
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 <= %s
        ORDER BY drain DESC
        LIMIT 20
        """,
        (effective_car_id, effective_car_id, effective_car_id,
         VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS),
    )
    reported = 0
    for r in vampire_rows or []:
        if reported >= 3:
            break
        drain = float(r.get("drain") or 0)
        if drain > ALERT_VAMPIRE_PCT:
            ts = _coerce_dt(r.get("ts"))
            alerts.append({
                "severity": "warning", "code": "vampire_drain",
                "title": "异常驻车掉电",
                "message": f"单次驻车掉电 {drain:.1f}%（约 {float(r.get('hours_gap') or 0):.1f} 小时）。",
                "data": {"drain_pct": drain, "hours_parked": r.get("hours_gap"),
                         "occurred_at": _format_dt(ts) if ts else None},
            })
            reported += 1

    last_drive = await _query_one_async(
        """
        /* v13:alerts_last_drive */
        SELECT end_date
        FROM drives
        WHERE car_id = %s AND end_date IS NOT NULL
        ORDER BY end_date DESC
        LIMIT 1
        """,
        (effective_car_id,),
    )
    if last_drive and unclosed_charge_count == 0:
        end_dt = _coerce_dt(last_drive.get("end_date"))
        if end_dt is not None:
            parked_days = (now - end_dt).total_seconds() / 86400.0
            if parked_days >= ALERT_PARKED_DAYS:
                alerts.append({
                    "severity": "info", "code": "parked_long",
                    "title": "长期未行驶",
                    "message": f"车辆已约 {parked_days:.1f} 天没有新的行程记录。",
                    "data": {"parked_days": round(parked_days, 1)},
                })

    alerts = _sort_alerts(alerts)
    counts = {
        "critical": sum(1 for a in alerts if a["severity"] == "critical"),
        "warning": sum(1 for a in alerts if a["severity"] == "warning"),
        "info": sum(1 for a in alerts if a["severity"] == "info"),
    }
    ok = counts["critical"] == 0 and counts["warning"] == 0
    status_text = (
        "All checks passed." if ok
        else f"{counts['critical']} critical, {counts['warning']} warning, {counts['info']} info"
    )
    result = {
        "car_id": effective_car_id,
        "checked_at": now.isoformat(),
        "ok": ok,
        "counts": counts,
        "alerts": alerts,
        "status_text": status_text,
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def tesla_data_quality(car_id: int | None = None) -> str:
    """Audit TeslaMate data quality: unclosed records, missing costs/samples, incomplete drives, freshness.

    Read-only diagnostic. JSON output includes issue counts, sample IDs and freshness timestamps.
    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_data_quality called")
    effective_car_id = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("data_quality", effective_car_id),
        ttl=300,
        fn=lambda: _data_quality_compute(effective_car_id),
    )


async def _data_quality_compute(effective_car_id: int) -> str:
    now = _utcnow()
    stale_cutoff = (now - timedelta(hours=ALERT_CHARGE_STUCK_HOURS)).isoformat()

    def _fmt_ts(raw):
        dt = _coerce_dt(raw)
        return _format_dt(dt) if dt else None

    charging, sample_summary, drives, freshness = await _gather_queries([
        _query_one_async(
            """
            /* v13:dq_charging */
            SELECT COUNT(*) FILTER (WHERE cp.end_date IS NULL) AS unclosed_charges,
                   COUNT(*) FILTER (WHERE cp.end_date IS NULL AND cp.start_date < %s) AS stale_unclosed_charges,
                   MIN(cp.start_date) FILTER (WHERE cp.end_date IS NULL) AS oldest_unclosed_start,
                   COUNT(*) FILTER (WHERE cp.end_date IS NOT NULL AND cp.cost IS NULL) AS missing_charge_cost,
                   COALESCE(SUM(cp.charge_energy_added) FILTER (
                       WHERE cp.end_date IS NOT NULL AND cp.cost IS NULL), 0) AS missing_cost_kwh,
                   COUNT(*) FILTER (WHERE cp.end_date IS NOT NULL
                                      AND cp.charge_energy_added IS NULL) AS missing_charge_energy,
                   COUNT(*) FILTER (WHERE cp.end_date IS NOT NULL
                                      AND (cp.start_battery_level IS NULL OR cp.end_battery_level IS NULL)) AS missing_charge_soc
            FROM charging_processes cp
            WHERE cp.car_id = %s
            """,
            (stale_cutoff, effective_car_id),
        ),
        _query_one_async(
            """
            /* v13:dq_charge_samples */
            SELECT COUNT(*) AS charges_without_samples
            FROM charging_processes cp
            WHERE cp.car_id = %s AND cp.end_date IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM charges c WHERE c.charging_process_id = cp.id
              )
            """,
            (effective_car_id,),
        ),
        _query_one_async(
            """
            /* v13:dq_drives */
            SELECT COUNT(*) FILTER (WHERE d.end_date IS NULL) AS unclosed_drives,
                   COUNT(*) FILTER (WHERE d.end_date IS NULL
                                      AND COALESCE(d.distance, 0) <= 0) AS empty_unclosed_drives,
                   COUNT(*) FILTER (WHERE d.end_date IS NOT NULL
                                      AND d.distance IS NOT NULL AND d.distance <= 0) AS zero_distance_drives,
                   COUNT(*) FILTER (WHERE d.end_date IS NOT NULL AND d.distance > 0
                                      AND (d.start_ideal_range_km IS NULL OR d.end_ideal_range_km IS NULL)) AS missing_range_drives,
                   COUNT(*) FILTER (WHERE d.end_date IS NOT NULL AND d.distance > 0
                                      AND (d.start_address_id IS NULL OR d.end_address_id IS NULL)) AS missing_address_drives,
                   COUNT(*) FILTER (WHERE d.end_date IS NOT NULL AND d.duration_min < 0) AS negative_duration_drives
            FROM drives d
            WHERE d.car_id = %s
            """,
            (effective_car_id,),
        ),
        _query_one_async(
            """
            /* v13:dq_freshness */
            SELECT
                (SELECT MAX(date) FROM positions WHERE car_id = %s) AS last_position_at,
                (SELECT MAX(start_date) FROM drives WHERE car_id = %s) AS last_drive_at,
                (SELECT MAX(start_date) FROM charging_processes WHERE car_id = %s) AS last_charge_at
            """,
            (effective_car_id, effective_car_id, effective_car_id),
        ),
    ])
    unclosed_samples, missing_cost_samples, drive_samples = await _gather_queries([
        _query_async(
            """
            /* v13:dq_unclosed_samples */
            SELECT id, start_date
            FROM charging_processes
            WHERE car_id = %s AND end_date IS NULL
            ORDER BY start_date ASC
            LIMIT 10
            """,
            (effective_car_id,),
        ),
        _query_async(
            """
            /* v13:dq_missing_cost_samples */
            SELECT id, start_date
            FROM charging_processes
            WHERE car_id = %s AND end_date IS NOT NULL AND cost IS NULL
            ORDER BY start_date DESC
            LIMIT 10
            """,
            (effective_car_id,),
        ),
        _query_async(
            """
            /* v13:dq_drive_samples */
            SELECT id, start_date, distance, start_ideal_range_km, end_ideal_range_km,
                   start_address_id, end_address_id, end_date, duration_min
            FROM drives
            WHERE car_id = %s
              AND (end_date IS NULL
                   OR start_ideal_range_km IS NULL OR end_ideal_range_km IS NULL
                   OR start_address_id IS NULL OR end_address_id IS NULL
                   OR duration_min < 0
                   OR (distance IS NOT NULL AND distance <= 0))
            ORDER BY start_date DESC
            LIMIT 10
            """,
            (effective_car_id,),
        ),
    ])
    charging = charging or {}
    sample_summary = sample_summary or {}
    drives = drives or {}
    freshness = freshness or {}
    unclosed_samples = unclosed_samples or []
    missing_cost_samples = missing_cost_samples or []
    drive_samples = drive_samples or []

    missing_cost_kwh = round(float(charging.get("missing_cost_kwh") or 0), 1)
    metrics = {
        "unclosed_charges": int(charging.get("unclosed_charges") or 0),
        "stale_unclosed_charges": int(charging.get("stale_unclosed_charges") or 0),
        "oldest_unclosed_charge_at": _fmt_ts(charging.get("oldest_unclosed_start")),
        "missing_charge_cost": int(charging.get("missing_charge_cost") or 0),
        "missing_cost_kwh": missing_cost_kwh,
        "missing_charge_energy": int(charging.get("missing_charge_energy") or 0),
        "missing_charge_soc": int(charging.get("missing_charge_soc") or 0),
        "charges_without_samples": int(sample_summary.get("charges_without_samples") or 0),
        "unclosed_drives": int(drives.get("unclosed_drives") or 0),
        "empty_unclosed_drives": int(drives.get("empty_unclosed_drives") or 0),
        "zero_distance_drives": int(drives.get("zero_distance_drives") or 0),
        "missing_range_drives": int(drives.get("missing_range_drives") or 0),
        "missing_address_drives": int(drives.get("missing_address_drives") or 0),
        "negative_duration_drives": int(drives.get("negative_duration_drives") or 0),
        "last_position_at": _fmt_ts(freshness.get("last_position_at")),
        "last_drive_at": _fmt_ts(freshness.get("last_drive_at")),
        "last_charge_at": _fmt_ts(freshness.get("last_charge_at")),
    }

    unclosed_ids = [r.get("id") for r in unclosed_samples if r.get("id") is not None]
    missing_cost_ids = [r.get("id") for r in missing_cost_samples if r.get("id") is not None]
    missing_range_ids = [
        r.get("id") for r in drive_samples
        if r.get("id") is not None and r.get("end_date") is not None
        and float(r.get("distance") or 0) > 0 and (
            r.get("start_ideal_range_km") is None or r.get("end_ideal_range_km") is None)
    ]
    missing_address_ids = [
        r.get("id") for r in drive_samples
        if r.get("id") is not None and r.get("end_date") is not None
        and float(r.get("distance") or 0) > 0 and (
            r.get("start_address_id") is None or r.get("end_address_id") is None)
    ]
    zero_distance_ids = [
        r.get("id") for r in drive_samples
        if r.get("id") is not None and r.get("end_date") is not None
        and r.get("distance") is not None and float(r.get("distance")) <= 0
    ]
    unclosed_drive_ids = [
        r.get("id") for r in drive_samples
        if r.get("id") is not None and r.get("end_date") is None
    ]
    negative_duration_ids = [
        r.get("id") for r in drive_samples
        if r.get("id") is not None and r.get("end_date") is not None
        and r.get("duration_min") is not None
        and float(r.get("duration_min")) < 0
    ]

    issues: list[dict] = []
    if metrics["unclosed_charges"] > 0:
        stale = metrics["stale_unclosed_charges"]
        issues.append({
            "severity": "critical" if stale > 0 else "warning",
            "code": "unclosed_charges",
            "title": "存在未结束的充电记录",
            "message": (
                f"发现 {metrics['unclosed_charges']} 条未结束充电记录，其中 {stale} 条已超过 "
                f"{ALERT_CHARGE_STUCK_HOURS} 小时；最早开始于 {metrics['oldest_unclosed_charge_at'] or '未知'}。"
            ),
            "data": {
                "count": metrics["unclosed_charges"],
                "stale_count": stale,
                "sample_ids": unclosed_ids,
            },
        })
    if metrics["missing_charge_cost"] > 0:
        est = round(missing_cost_kwh * ELECTRICITY_RATE_RMB, 2)
        issues.append({
            "severity": "warning",
            "code": "missing_charge_cost",
            "title": "充电费用缺失",
            "message": (
                f"发现 {metrics['missing_charge_cost']} 条已结束充电记录缺少费用，"
                f"涉及 {missing_cost_kwh:.1f} kWh（按默认电价估算约 ¥{est:.2f}）。"
            ),
            "data": {
                "count": metrics["missing_charge_cost"],
                "missing_cost_kwh": missing_cost_kwh,
                "estimated_cost_rmb": est,
                "sample_ids": missing_cost_ids,
            },
        })
    if metrics["missing_charge_energy"] > 0 or metrics["missing_charge_soc"] > 0:
        issues.append({
            "severity": "info",
            "code": "missing_charge_fields",
            "title": "充电记录字段不完整",
            "message": (
                f"缺少充入电量 {metrics['missing_charge_energy']} 条，"
                f"缺少起止电量 {metrics['missing_charge_soc']} 条。"
            ),
            "data": {
                "missing_charge_energy": metrics["missing_charge_energy"],
                "missing_charge_soc": metrics["missing_charge_soc"],
            },
        })
    if metrics["charges_without_samples"] > 0:
        issues.append({
            "severity": "info",
            "code": "charges_without_samples",
            "title": "充电记录缺少采样曲线",
            "message": f"发现 {metrics['charges_without_samples']} 条充电记录没有任何 charges 采样点。",
            "data": {"count": metrics["charges_without_samples"]},
        })
    if metrics["unclosed_drives"] > 0:
        empty_unclosed = metrics["empty_unclosed_drives"]
        non_empty_unclosed = metrics["unclosed_drives"] - empty_unclosed
        detail = (f"，其中 {empty_unclosed} 条为空行程残留（无里程）"
                  if empty_unclosed else "")
        issues.append({
            "severity": "warning" if non_empty_unclosed > 0 else "info",
            "code": "unclosed_drives",
            "title": "存在未结束的行程记录",
            "message": f"发现 {metrics['unclosed_drives']} 条未结束的行程记录{detail}。",
            "data": {"count": metrics["unclosed_drives"],
                     "empty_count": empty_unclosed,
                     "sample_ids": unclosed_drive_ids},
        })
    if metrics["missing_range_drives"] > 0:
        issues.append({
            "severity": "info",
            "code": "missing_range_drives",
            "title": "行程缺少续航数据",
            "message": f"发现 {metrics['missing_range_drives']} 条行程缺少起止续航，能耗统计会排除这些行程。",
            "data": {"count": metrics["missing_range_drives"], "sample_ids": missing_range_ids},
        })
    if metrics["missing_address_drives"] > 0:
        issues.append({
            "severity": "info",
            "code": "missing_address_drives",
            "title": "行程缺少地址关联",
            "message": f"发现 {metrics['missing_address_drives']} 条行程缺少起点或终点地址。",
            "data": {"count": metrics["missing_address_drives"], "sample_ids": missing_address_ids},
        })
    if metrics["zero_distance_drives"] > 0:
        issues.append({
            "severity": "info",
            "code": "zero_distance_drives",
            "title": "存在零里程行程",
            "message": f"发现 {metrics['zero_distance_drives']} 条距离为 0 的行程记录。",
            "data": {"count": metrics["zero_distance_drives"], "sample_ids": zero_distance_ids},
        })
    if metrics["negative_duration_drives"] > 0:
        issues.append({
            "severity": "warning",
            "code": "negative_duration_drives",
            "title": "行程时长为负",
            "message": f"发现 {metrics['negative_duration_drives']} 条时长为负的异常行程。",
            "data": {"count": metrics["negative_duration_drives"], "sample_ids": negative_duration_ids},
        })
    if not freshness.get("last_position_at"):
        issues.append({
            "severity": "warning",
            "code": "no_telemetry_data",
            "title": "缺少位置遥测数据",
            "message": "未找到该车辆的任何 positions 遥测记录。",
            "data": {},
        })

    issues = _sort_alerts(issues)
    counts = {
        "critical": sum(1 for i in issues if i["severity"] == "critical"),
        "warning": sum(1 for i in issues if i["severity"] == "warning"),
        "info": sum(1 for i in issues if i["severity"] == "info"),
    }
    ok = counts["critical"] == 0 and counts["warning"] == 0
    status_text = (
        "All data quality checks passed." if ok
        else f"{counts['critical']} critical, {counts['warning']} warning, {counts['info']} info"
    )
    result = {
        "car_id": effective_car_id,
        "checked_at": now.isoformat(),
        "ok": ok,
        "counts": counts,
        "metrics": metrics,
        "issues": issues,
        "status_text": status_text,
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


def _fmt_record_date(raw) -> str | None:
    dt = _coerce_dt(raw)
    return _format_dt(dt) if dt else None


def _fmt_local_date(raw) -> str | None:
    if raw is None:
        return None
    try:
        return _coerce_date(raw).isoformat()
    except (ValueError, TypeError):
        return str(raw)[:10]


@mcp.tool()
async def tesla_records_book(year: int | None = None, car_id: int | None = None) -> str:
    """Hall of fame: lifetime (or per-year) driving and charging records.

    Args:
        year: Optional calendar year in USER_TZ; None = all-time records
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_records_book called: year={year}")
    effective_car_id = _effective_car_id(car_id)
    if year is not None and (not isinstance(year, int) or year < 2000 or year > 2100):
        return "❌ year must be between 2000 and 2100"
    return await _cached_result(
        _vkey("records_book", effective_car_id, year),
        ttl=3600,
        fn=lambda: _records_book_compute(effective_car_id, year),
    )


async def _records_book_data(effective_car_id: int, year: int | None) -> dict:
    if year is not None:
        start, end = _year_bounds_tz(year)
        start_iso, end_iso = start.isoformat(), end.isoformat()
        d_cond = "AND d.start_date >= %s AND d.start_date < %s"
        c_cond = "AND cp.start_date >= %s AND cp.start_date < %s"
        extra = (start_iso, end_iso)
    else:
        start_iso = end_iso = None
        d_cond = c_cond = ""
        extra = ()

    elev_cond = "AND date >= %s AND date < %s" if year is not None else ""
    (
        drive_ext, top_speed, daily_max, elev, temp_ext,
        charge_ext, daily_charges, single_charge,
    ) = await _gather_queries([
        _query_one_async(
            f"""
            /* v13:records_drive_extremes */
            SELECT d.id, d.distance, d.speed_max, d.start_date,
                   (SELECT display_name FROM addresses WHERE id = d.start_address_id) AS from_name,
                   (SELECT display_name FROM addresses WHERE id = d.end_address_id) AS to_name
            FROM drives d
            WHERE d.car_id = %s {d_cond}
            ORDER BY d.distance DESC NULLS LAST
            LIMIT 1
            """,
            (effective_car_id,) + extra,
        ),
        _query_one_async(
            f"""
            /* v13:records_top_speed */
            SELECT d.speed_max, d.start_date
            FROM drives d
            WHERE d.car_id = %s {d_cond} AND d.speed_max IS NOT NULL
            ORDER BY d.speed_max DESC
            LIMIT 1
            """,
            (effective_car_id,) + extra,
        ),
        _query_one_async(
            f"""
            /* v13:records_daily_max */
            SELECT ((d.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s)::date AS local_date,
                   SUM(d.distance) AS km,
                   SUM(d.duration_min) AS duration_min,
                   COUNT(*) AS trips
            FROM drives d
            WHERE d.car_id = %s {d_cond}
            GROUP BY 1
            ORDER BY km DESC NULLS LAST
            LIMIT 1
            """,
            (TIMEZONE, effective_car_id) + extra,
        ),
        _query_one_async(
            f"""
            /* v13:records_elevation */
            SELECT hi.elevation AS max_elevation_m, hi.date AS max_elevation_date,
                   lo.elevation AS min_elevation_m, lo.date AS min_elevation_date
            FROM (SELECT 1) x
            LEFT JOIN LATERAL (
                SELECT elevation, date FROM positions
                WHERE car_id = %s {elev_cond}
                  AND elevation BETWEEN -500 AND 6000
                ORDER BY elevation DESC
                LIMIT 1
            ) hi ON true
            LEFT JOIN LATERAL (
                SELECT elevation, date FROM positions
                WHERE car_id = %s {elev_cond}
                  AND elevation BETWEEN -500 AND 6000
                ORDER BY elevation ASC
                LIMIT 1
            ) lo ON true
            """,
            (effective_car_id,) + extra + (effective_car_id,) + extra,
        ),
        _query_one_async(
            f"""
            /* v13:records_temp_extremes */
            SELECT MIN(d.outside_temp_avg) AS coldest_c,
                   MAX(d.outside_temp_avg) AS hottest_c,
                   (ARRAY_AGG(d.start_date ORDER BY d.outside_temp_avg ASC))[1] AS coldest_date,
                   (ARRAY_AGG(d.start_date ORDER BY d.outside_temp_avg DESC))[1] AS hottest_date
            FROM drives d
            WHERE d.car_id = %s {d_cond}
              AND d.outside_temp_avg IS NOT NULL AND d.distance > 0
            """,
            (effective_car_id,) + extra,
        ),
        _query_one_async(
            f"""
            /* v13:records_charge_extremes */
            SELECT mc.charge_energy_added AS max_charge_kwh,
                   mc.start_date AS max_charge_date,
                   mc.id AS max_charge_id,
                   hi.cost AS max_cost,
                   hi.start_date AS max_cost_date,
                   hi.id AS max_cost_id,
                   lo.cost AS min_cost,
                   lo.start_date AS min_cost_date,
                   lo.id AS min_cost_id
            FROM (SELECT 1) x
            LEFT JOIN LATERAL (
                SELECT cp.id, cp.charge_energy_added, cp.start_date
                FROM charging_processes cp
                WHERE cp.car_id = %s AND cp.end_date IS NOT NULL {c_cond}
                ORDER BY cp.charge_energy_added DESC NULLS LAST
                LIMIT 1
            ) mc ON true
            LEFT JOIN LATERAL (
                SELECT cp.id, cp.cost, cp.start_date
                FROM charging_processes cp
                WHERE cp.car_id = %s AND cp.end_date IS NOT NULL {c_cond}
                  AND cp.cost IS NOT NULL
                ORDER BY cp.cost DESC
                LIMIT 1
            ) hi ON true
            LEFT JOIN LATERAL (
                SELECT cp.id, cp.cost, cp.start_date
                FROM charging_processes cp
                WHERE cp.car_id = %s AND cp.end_date IS NOT NULL {c_cond}
                  AND cp.cost IS NOT NULL AND cp.cost > 0
                ORDER BY cp.cost ASC
                LIMIT 1
            ) lo ON true
            """,
            (effective_car_id,) + extra + (effective_car_id,) + extra + (effective_car_id,) + extra,
        ),
        _query_one_async(
            f"""
            /* v13:records_daily_charges */
            SELECT ((cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE %s)::date AS local_date,
                   COUNT(*) AS charges
            FROM charging_processes cp
            WHERE cp.car_id = %s AND cp.end_date IS NOT NULL {c_cond}
            GROUP BY 1
            ORDER BY charges DESC
            LIMIT 1
            """,
            (TIMEZONE, effective_car_id) + extra,
        ),
        _longest_single_charge_data(effective_car_id, start_iso, end_iso),
    ])
    drive_ext = drive_ext or {}
    top_speed = top_speed or {}
    daily_max = daily_max or {}
    elev = elev or {}
    temp_ext = temp_ext or {}
    charge_ext = charge_ext or {}
    daily_charges = daily_charges or {}

    def _num(raw, ndigits=1):
        return round(float(raw), ndigits) if raw is not None else None

    weakest_detail = None
    if drive_ext.get("from_name") or drive_ext.get("to_name"):
        weakest_detail = f"{drive_ext.get('from_name') or '?'} → {drive_ext.get('to_name') or '?'}"

    records = [
        {"id": "longest_drive", "title": "最长单次行程",
         "value": _num(drive_ext.get("distance")), "unit": "km",
         "date": _fmt_record_date(drive_ext.get("start_date")), "detail": weakest_detail},
        {"id": "daily_max_distance", "title": "单日最远里程",
         "value": _num(daily_max.get("km")), "unit": "km",
         "date": _fmt_local_date(daily_max.get("local_date")),
         "detail": (f"{daily_max.get('trips', 0)} 次行程 / {daily_max.get('duration_min') or 0} 分钟"
                    if daily_max else None)},
        {"id": "top_speed", "title": "最高时速",
         "value": _num(top_speed.get("speed_max")), "unit": "km/h",
         "date": _fmt_record_date(top_speed.get("start_date")), "detail": None},
        {"id": "max_elevation", "title": "最高海拔",
         "value": _num(elev.get("max_elevation_m")), "unit": "m",
         "date": _fmt_record_date(elev.get("max_elevation_date")), "detail": None},
        {"id": "min_elevation", "title": "最低海拔",
         "value": _num(elev.get("min_elevation_m")), "unit": "m",
         "date": _fmt_record_date(elev.get("min_elevation_date")), "detail": None},
        {"id": "coldest_drive", "title": "最冷行程",
         "value": _num(temp_ext.get("coldest_c")), "unit": "°C",
         "date": _fmt_record_date(temp_ext.get("coldest_date")), "detail": None},
        {"id": "hottest_drive", "title": "最热行程",
         "value": _num(temp_ext.get("hottest_c")), "unit": "°C",
         "date": _fmt_record_date(temp_ext.get("hottest_date")), "detail": None},
        {"id": "longest_single_charge", "title": "单次充电最远",
         "value": _num(single_charge.get("record_distance_km")) if single_charge else None,
         "unit": "km",
         "date": single_charge.get("start_time") if single_charge else None,
         "detail": single_charge.get("efficiency_comment") if single_charge else None},
        {"id": "max_charge_kwh", "title": "单次充入最多",
         "value": _num(charge_ext.get("max_charge_kwh")), "unit": "kWh",
         "date": _fmt_record_date(charge_ext.get("max_charge_date")),
         "detail": (f"充电记录 #{charge_ext.get('max_charge_id')}"
                    if charge_ext.get("max_charge_id") is not None else None)},
        {"id": "most_expensive_charge", "title": "最贵一次充电",
         "value": _num(charge_ext.get("max_cost"), 2), "unit": "RMB",
         "date": _fmt_record_date(charge_ext.get("max_cost_date")),
         "detail": (f"充电记录 #{charge_ext.get('max_cost_id')}"
                    if charge_ext.get("max_cost_id") is not None else None)},
        {"id": "cheapest_charge", "title": "最便宜一次充电",
         "value": _num(charge_ext.get("min_cost"), 2), "unit": "RMB",
         "date": _fmt_record_date(charge_ext.get("min_cost_date")),
         "detail": (f"充电记录 #{charge_ext.get('min_cost_id')}"
                    if charge_ext.get("min_cost_id") is not None else None)},
        {"id": "most_charges_in_day", "title": "单日最多充电次数",
         "value": int(daily_charges["charges"]) if daily_charges.get("charges") is not None else None,
         "unit": "次", "date": _fmt_local_date(daily_charges.get("local_date")), "detail": None},
    ]
    result = {
        "period": "all_time" if year is None else str(year),
        "car_id": effective_car_id,
        "records": records,
    }
    if all(r["value"] is None for r in records):
        result["note"] = "No records found — no driving or charging data."
    return result


async def _records_book_compute(effective_car_id: int, year: int | None) -> str:
    data = await _records_book_data(effective_car_id, year)
    return json.dumps(data, ensure_ascii=False, indent=2)


HARD_EVENT_KMH_PER_S = 10.8  # 3 m/s^2, roughly 0.3 g
# Samples more than 3 s apart average the peak away, so they need a lower bar.
HARD_EVENT_SPARSE_KMH_PER_S = 5.4  # 1.5 m/s^2


def _hard_speed_events(
    samples: list[tuple[datetime, float | None]], start_dt: datetime,
) -> tuple[list[float], list[float]]:
    """Return (brakes, accels) as minutes since start_dt.

    Judges the rate of change, not the raw difference between neighbours, so the
    result does not depend on the sampling interval: dense samples are compared
    over 1-3 s, sparse ones (up to 10 s apart) with their predecessor. An event
    also needs a change of at least 15 km/h; repeats within 5 s are one event.
    """
    pts = [(dt, v) for dt, v in samples if v is not None]
    brakes: list[float] = []
    accels: list[float] = []
    last_event: dict[str, datetime] = {}
    for i in range(1, len(pts)):
        cur_dt, cur_v = pts[i]
        hit_brake = hit_accel = False
        for j in range(i - 1, -1, -1):
            gap = (cur_dt - pts[j][0]).total_seconds()
            if gap > (10 if j == i - 1 else 3):
                break
            change = cur_v - pts[j][1]
            if gap >= 1 and abs(change) >= 15:
                limit = HARD_EVENT_KMH_PER_S if gap <= 3 else HARD_EVENT_SPARSE_KMH_PER_S
                hit_brake = hit_brake or change / gap <= -limit
                hit_accel = hit_accel or change / gap >= limit
        for kind, out, hit in (
            ("brake", brakes, hit_brake),
            ("accel", accels, hit_accel),
        ):
            if not hit:
                continue
            prev = last_event.get(kind)
            if prev is None or (cur_dt - prev).total_seconds() > 5:
                out.append(round((cur_dt - start_dt).total_seconds() / 60.0, 2))
            last_event[kind] = cur_dt
    return brakes, accels


def _analyze_drive_positions(rows: list[dict], drive: dict, kwh_per_km: float,
                             max_points: int) -> dict:
    """Summarize a drive's position telemetry: profiles, elevation, events."""
    parsed = []
    for r in rows or []:
        dt = _coerce_dt(r.get("date"))
        if dt is not None:
            parsed.append((dt, r))
    parsed.sort(key=lambda x: x[0])

    dist = float(drive.get("distance") or 0)
    energy = _drive_kwh(drive, kwh_per_km) if dist >= 0.1 else None
    wh_per_km = round(energy * 1000.0 / dist, 1) if energy is not None and dist > 0 else None

    if not parsed:
        return {
            "points": [],
            "elevation_gain_m": 0.0,
            "elevation_loss_m": 0.0,
            "hard_brake_events": [],
            "hard_accel_events": [],
            "max_regen_kw": 0.0,
            "regen_sample_count": 0,
            "energy_estimated_kwh": round(energy, 2) if energy is not None else None,
            "wh_per_km": wh_per_km,
            "battery_drop_pct": None,
            "battery_heater_min": None,
            "sampling_note": "no position samples",
        }

    start_dt = _coerce_dt(drive.get("start_date")) or parsed[0][0]

    def _num(v):
        return float(v) if v is not None else None

    gain = loss = 0.0
    prev_e = None
    for _, r in parsed:
        e = _num(r.get("elevation"))
        if e is None:
            continue
        if prev_e is not None:
            delta = e - prev_e
            if delta > 0:
                gain += delta
            else:
                loss += -delta
        prev_e = e

    speeds = [s for s in (_num(r.get("speed")) for _, r in parsed) if s is not None]
    powers = [p for p in (_num(r.get("power")) for _, r in parsed) if p is not None]
    max_regen = abs(min(powers)) if powers and min(powers) < 0 else 0.0
    regen_count = sum(1 for p in powers if p < -10)

    brakes, accels = _hard_speed_events(
        [(dt, _num(r.get("speed"))) for dt, r in parsed], start_dt)

    bat_vals = [_num(r.get("battery_level")) for _, r in parsed
                if r.get("battery_level") is not None]
    battery_drop = round(bat_vals[0] - bat_vals[-1], 1) if len(bat_vals) >= 2 else None

    heater_min = None
    if any("battery_heater" in r and r.get("battery_heater") is not None for _, r in parsed):
        heater_sec = 0.0
        for i in range(len(parsed) - 1):
            dt_i, r_i = parsed[i]
            next_dt, _ = parsed[i + 1]
            if r_i.get("battery_heater") is True:
                heater_sec += min((next_dt - dt_i).total_seconds(), 600.0)
        heater_min = round(heater_sec / 60.0, 1)

    sample_rows = [r for _, r in parsed]
    sampled = _sample_points(sample_rows, "date", max_points)
    points = []
    for r in sampled:
        dt = _coerce_dt(r.get("date"))
        points.append({
            "t_min": round((dt - start_dt).total_seconds() / 60.0, 2) if dt else None,
            "speed_kmh": _num(r.get("speed")),
            "power_kw": _num(r.get("power")),
            "elevation_m": _num(r.get("elevation")),
            "battery_pct": _num(r.get("battery_level")),
            "outside_temp_c": _num(r.get("outside_temp")),
        })

    return {
        "points": points,
        "elevation_gain_m": round(gain, 1),
        "elevation_loss_m": round(loss, 1),
        "hard_brake_events": brakes[:10],
        "hard_accel_events": accels[:10],
        "max_regen_kw": round(max_regen, 1),
        "regen_sample_count": regen_count,
        "energy_estimated_kwh": round(energy, 2) if energy is not None else None,
        "wh_per_km": wh_per_km,
        "battery_drop_pct": battery_drop,
        "battery_heater_min": heater_min,
        "sampling_note": f"sampled {len(sampled)} of {len(parsed)} positions",
        "speed_max_sample_kmh": round(max(speeds), 1) if speeds else None,
    }


@mcp.tool()
async def tesla_drive_detail(drive_id: int | None = None, car_id: int | None = None) -> str:
    """Deep-dive into one drive: speed/power/elevation/battery profile and events.

    JSON numeric fields are canonical metric (km/h, kW, m, %). Points are
    evenly downsampled to TESLA_LIMIT_DRIVE_DETAIL_POINTS (default 200).
    Args:
        drive_id: Drive ID from tesla_drives (default: latest completed drive)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_drive_detail called: drive_id={drive_id}")
    effective_car_id = _effective_car_id(car_id)
    ttl = 300 if drive_id is None else 3600
    return await _cached_result(
        _vkey("drive_detail", effective_car_id, drive_id),
        ttl=ttl,
        fn=lambda: _drive_detail_compute(effective_car_id, drive_id),
    )


async def _drive_detail_data(effective_car_id: int, drive_id: int | None) -> dict | None:
    meta = await _query_one_async(
        """
        /* v13:drive_meta */
        SELECT d.id, d.start_date, d.end_date, d.distance, d.duration_min,
               d.speed_max, d.power_max, d.power_min,
               d.start_ideal_range_km, d.end_ideal_range_km, d.outside_temp_avg,
               sa.display_name AS start_location,
               ea.display_name AS end_location
        FROM drives d
        LEFT JOIN addresses sa ON sa.id = d.start_address_id
        LEFT JOIN addresses ea ON ea.id = d.end_address_id
        WHERE d.car_id = %s AND d.end_date IS NOT NULL
          AND (%s IS NULL OR d.id = %s)
        ORDER BY d.start_date DESC
        LIMIT 1
        """,
        (effective_car_id, drive_id, drive_id),
    )
    if not meta:
        return None

    start_dt = _coerce_dt(meta.get("start_date"))
    end_dt = _coerce_dt(meta.get("end_date"))
    start_iso = start_dt.isoformat() if start_dt else None
    end_iso = end_dt.isoformat() if end_dt else None

    async def _fetch_positions(extra_col: str) -> list[dict]:
        return await _query_async(
            f"""
            /* v13:drive_positions */
            SELECT date, speed, power, elevation, battery_level, inside_temp,
                   outside_temp{extra_col}
            FROM positions
            WHERE car_id = %s AND date >= %s AND date <= %s
            ORDER BY date ASC
            """,
            (effective_car_id, start_iso, end_iso),
        )

    try:
        rows = await _fetch_positions(", battery_heater")
    except psycopg2.Error as exc:
        if getattr(exc, "pgcode", None) != "42703":
            raise
        rows = await _fetch_positions("")  # schema without battery_heater

    stats = _analyze_drive_positions(
        rows, meta, _get_car_config(effective_car_id)["kwh_per_km"],
        LIMIT_DRIVE_DETAIL_POINTS,
    )
    drive_info = {
        "drive_id": meta.get("id"),
        "start": _format_dt(start_dt) if start_dt else None,
        "end": _format_dt(end_dt) if end_dt else None,
        "distance_km": round(float(meta.get("distance") or 0), 1),
        "duration_min": meta.get("duration_min"),
        "start_location": meta.get("start_location") or "?",
        "end_location": meta.get("end_location") or "?",
        "speed_max_kmh": meta.get("speed_max"),
        "power_max_kw": meta.get("power_max"),
        "power_min_kw": meta.get("power_min"),
        "outside_temp_avg_c": meta.get("outside_temp_avg"),
    }
    result = {"drive": drive_info, **stats}
    if stats.get("battery_heater_min") is None:
        result["battery_heater_note"] = "battery_heater telemetry unavailable or no heater activity"
    return result


async def _drive_detail_compute(effective_car_id: int, drive_id: int | None) -> str:
    data = await _drive_detail_data(effective_car_id, drive_id)
    if data is None:
        return f"❌ Drive {drive_id} not found for this car."
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
async def tesla_city_footprint(car_id: int | None = None, limit: int = 100) -> str:
    """Cities/provinces/countries the car has visited ("lit up" footprint).

    City names come from TeslaMate's reverse-geocoded addresses table.
    Args:
        limit: Max cities to return (1-1000, default 100)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_city_footprint called: limit={limit}")
    if not isinstance(limit, int) or limit < 1 or limit > 1000:
        return "❌ limit must be between 1 and 1000"
    effective_car_id = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("city_footprint", effective_car_id, limit),
        ttl=3600,
        fn=lambda: _city_footprint_compute(effective_car_id, limit),
    )


async def _city_footprint_data(effective_car_id: int, limit: int) -> dict:
    rows = await _query_async(
        """
        /* v13:city_footprint */
        SELECT a.city, a.state, a.country,
               COUNT(*) AS visits,
               MIN(v.ts) AS first_visit,
               MAX(v.ts) AS last_visit
        FROM (
            SELECT d.start_address_id AS addr_id, d.start_date AS ts
            FROM drives d
            WHERE d.car_id = %s AND d.start_address_id IS NOT NULL
            UNION ALL
            SELECT d.end_address_id, COALESCE(d.end_date, d.start_date)
            FROM drives d
            WHERE d.car_id = %s AND d.end_address_id IS NOT NULL
            UNION ALL
            SELECT cp.address_id, cp.start_date
            FROM charging_processes cp
            WHERE cp.car_id = %s AND cp.address_id IS NOT NULL
        ) v
        JOIN addresses a ON a.id = v.addr_id
        WHERE a.city IS NOT NULL AND a.city <> ''
        GROUP BY a.city, a.state, a.country
        ORDER BY visits DESC
        """,
        (effective_car_id, effective_car_id, effective_car_id),
    )
    city_set, state_set, country_set = set(), set(), set()
    cities = []
    for r in rows:
        city = str(r.get("city") or "").strip()
        if not city:
            continue
        state = str(r.get("state") or "").strip()
        country = str(r.get("country") or "").strip()
        city_set.add(city.casefold())
        if state:
            state_set.add(state.casefold())
        if country:
            country_set.add(country.casefold())
        cities.append({
            "city": city,
            "state": state or None,
            "country": country or None,
            "visits": int(r.get("visits") or 0),
            "first_visit": _fmt_record_date(r.get("first_visit")),
            "last_visit": _fmt_record_date(r.get("last_visit")),
        })
    result = {
        "car_id": effective_car_id,
        "totals": {
            "cities": len(city_set),
            "states": len(state_set),
            "countries": len(country_set),
        },
        "cities": cities[:limit],
        "capped": len(cities) > limit,
    }
    if not cities:
        result["note"] = (
            "No city data found. Enable reverse geocoding in TeslaMate so "
            "addresses.city is populated."
        )
    return result


async def _city_footprint_compute(effective_car_id: int, limit: int) -> str:
    data = await _city_footprint_data(effective_car_id, limit)
    return json.dumps(data, ensure_ascii=False, indent=2)


def _calc_charging_habits(hourly_rows: list[dict], sessions: list[dict],
                          dc_map: dict, days: int) -> dict:
    """Score battery-charging habits from hourly SOC samples and sessions."""
    parsed = []
    for r in hourly_rows or []:
        dt = _coerce_dt(r.get("hr"))
        lvl = r.get("level")
        if dt is not None and lvl is not None:
            parsed.append((dt, float(lvl)))
    parsed.sort(key=lambda x: x[0])

    band_labels = ["0-20", "20-40", "40-60", "60-80", "80-100"]
    band_hours = [0.0] * 5
    total_hours = 0.0
    prev_dt = None
    for dt, lvl in parsed:
        if prev_dt is not None:
            gap = (dt - prev_dt).total_seconds() / 3600.0
            if gap > 2.0:
                prev_dt = dt
                continue
        lvl = max(0.0, min(100.0, lvl))
        idx = min(4, int(lvl // 20))
        band_hours[idx] += 1.0
        total_hours += 1.0
        prev_dt = dt

    if total_hours > 0:
        pcts = [round(h / total_hours * 100.0, 1) for h in band_hours]
        low_pct = pcts[0]
        healthy_pct = round(sum(band_hours[1:4]) / total_hours * 100.0, 1)
        high_pct = pcts[4]
    else:
        pcts = [None] * 5
        low_pct = healthy_pct = high_pct = None

    sessions = sessions or []
    n_sessions = len(sessions)
    starts = [float(s["start_battery_level"]) for s in sessions
              if s.get("start_battery_level") is not None]
    ends = [float(s["end_battery_level"]) for s in sessions
            if s.get("end_battery_level") is not None]
    avg_start = round(sum(starts) / len(starts), 1) if starts else None
    avg_end = round(sum(ends) / len(ends), 1) if ends else None
    full_count = sum(1 for e in ends if e >= 98)
    low_count = sum(1 for s in starts if s <= 10)
    full_ratio = full_count / n_sessions * 100.0 if n_sessions else 0.0
    low_ratio = low_count / n_sessions * 100.0 if n_sessions else 0.0

    fast_ratio = None
    if dc_map:
        dc_total = len(dc_map)
        dc_count = sum(
            1 for v in dc_map.values()
            if v.get("fast") or (v.get("max_kw") is not None and float(v["max_kw"]) >= 20)
        )
        fast_ratio = round(dc_count / dc_total * 100.0, 1) if dc_total else None

    high_pct_v = high_pct or 0.0
    factors = []
    deduction = 0
    if high_pct_v > 40:
        d = min(20, round((high_pct_v - 40) / 2))
        deduction += d
        factors.append({"factor": "high_soc_dwell", "deduction": d,
                        "detail": f"80-100% 电量停留占比 {high_pct_v}%"})
    if low_ratio > 10:
        d = min(15, round((low_ratio - 10) * 1.5))
        deduction += d
        factors.append({"factor": "low_soc_start", "deduction": d,
                        "detail": f"≤10% 电量开始充电占 {low_ratio:.1f}%"})
    if full_ratio > 30:
        d = min(10, round((full_ratio - 30) / 5))
        deduction += d
        factors.append({"factor": "full_charge_frequency", "deduction": d,
                        "detail": f"充到 ≥98% 占 {full_ratio:.1f}%"})
    if fast_ratio is not None and fast_ratio > 50:
        d = min(10, round((fast_ratio - 50) / 5))
        deduction += d
        factors.append({"factor": "fast_charge_ratio", "deduction": d,
                        "detail": f"快充占比 {fast_ratio}%"})

    has_data = total_hours > 0 or n_sessions > 0
    if not has_data:
        score = None
        grade = "数据不足"
    else:
        score = max(0, 100 - deduction)
        if score >= 85:
            grade = "优秀"
        elif score >= 70:
            grade = "良好"
        elif score >= 50:
            grade = "一般"
        else:
            grade = "待改善"

    tips = []
    if not has_data:
        tips.append("充电与电量数据不足，继续积累记录后再评估。")
    else:
        if high_pct_v > 40:
            tips.append("高电量停留占比较高，日常建议保持 20-80% 区间（LFP 车型请按手册定期充满校准）。")
        if low_ratio > 10:
            tips.append("低电量（≤10%）开始充电次数偏多，尽量提前补能。")
        if full_ratio > 30:
            tips.append("经常充到接近 100%，非 LFP 车型日常可设置 80% 上限。")
        if fast_ratio is not None and fast_ratio > 50:
            tips.append("快充占比较高，条件允许时优先慢充。")
        if not tips:
            tips.append("充电习惯良好，继续保持。")

    return {
        "days": days,
        "soc_distribution": {
            "buckets": [
                {"band": band_labels[i], "hours": round(band_hours[i], 1), "pct": pcts[i]}
                for i in range(5)
            ],
            "low_pct": low_pct,
            "healthy_pct": healthy_pct,
            "high_pct": high_pct,
        },
        "charging_stats": {
            "sessions": n_sessions,
            "avg_start_soc": avg_start,
            "avg_end_soc": avg_end,
            "full_charge_count": full_count,
            "full_charge_ratio_pct": round(full_ratio, 1) if n_sessions else None,
            "low_soc_start_count": low_count,
            "low_soc_start_ratio_pct": round(low_ratio, 1) if n_sessions else None,
        },
        "fast_charge_ratio_pct": fast_ratio,
        "score": score,
        "grade": grade,
        "factors": factors,
        "tips": tips,
    }


@mcp.tool()
async def tesla_charging_habits(days: int = 90, car_id: int | None = None) -> str:
    """Battery-care charging habit score: SOC dwell bands, full/low charges, DC ratio.

    Args:
        days: Look-back window in days (default: 90)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_charging_habits called: days={days}")
    effective_car_id = _effective_car_id(car_id)
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    return await _cached_result(
        _vkey("charging_habits", effective_car_id, days),
        ttl=1800,
        fn=lambda: _charging_habits_compute(effective_car_id, days),
    )


async def _charging_habits_compute(effective_car_id: int, days: int | None) -> str:
    cutoff = _cutoff_from_days(days).isoformat()
    end = _utcnow().isoformat()
    hourly = await _query_async(
        """
        /* v13:habits_hourly_soc */
        SELECT date_trunc('hour', date) AS hr, AVG(battery_level) AS level
        FROM positions
        WHERE car_id = %s AND date >= %s AND date < %s
          AND battery_level IS NOT NULL
        GROUP BY 1
        ORDER BY 1
        """,
        (effective_car_id, cutoff, end),
    )
    sessions = await _query_async(
        f"""
        /* v13:habits_sessions */
        SELECT id, start_date, end_date, start_battery_level, end_battery_level,
               charge_energy_added, duration_min, cost
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NOT NULL
          AND start_date >= %s AND start_date < %s
        ORDER BY start_date DESC
        {_limit_sql(LIMIT_CHARGING)}
        """,
        (effective_car_id, cutoff, end),
    )
    dc_map: dict = {}
    if sessions:
        ids = [s.get("id") for s in sessions if s.get("id") is not None]
        if ids:
            try:
                dc_rows = await _query_async(
                    """
                    /* v13:habits_dc */
                    SELECT charging_process_id AS session_id,
                           MAX(charger_power) AS max_kw,
                           BOOL_OR(fast_charger_present) AS fast
                    FROM charges
                    WHERE charging_process_id = ANY(%s)
                    GROUP BY charging_process_id
                    """,
                    (ids,),
                )
                dc_map = {
                    r.get("session_id"): {
                        "max_kw": r.get("max_kw"),
                        "fast": bool(r.get("fast") or r.get("fast_charger_present")),
                    }
                    for r in dc_rows
                }
            except psycopg2.Error as exc:
                if getattr(exc, "pgcode", None) not in ("42P01", "42703"):
                    raise

    stats = _calc_charging_habits(hourly, sessions, dc_map, days)
    if not dc_map:
        stats["note"] = "Per-sample charges telemetry unavailable; DC ratio omitted."
    return json.dumps(stats, ensure_ascii=False, indent=2)


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _analyze_ac_stability(session_meta: dict, rows: list[dict]) -> dict:
    """Analyze one AC charging session's voltage/current stability."""
    parsed = []
    for r in rows or []:
        dt = _coerce_dt(r.get("date"))
        if dt is not None:
            parsed.append((dt, r))
    parsed.sort(key=lambda x: x[0])

    powers = [float(r["charger_power"]) for _, r in parsed if r.get("charger_power") is not None]
    max_kw = round(max(powers), 2) if powers else None
    avg_kw = round(sum(powers) / len(powers), 2) if powers else None

    raw_volts = [float(r["charger_voltage"]) for _, r in parsed
                 if r.get("charger_voltage") is not None]
    volts = [v for v in raw_volts if v >= 100] or raw_volts
    voltage_avg = round(sum(volts) / len(volts), 1) if volts else None
    voltage_min = round(min(volts), 1) if volts else None
    voltage_drop = None
    if volts:
        baseline = _median(volts)
        if baseline > 0:
            voltage_drop = max(0.0, round((baseline - min(volts)) / baseline * 100.0, 2))

    if len(parsed) < 2:
        return {
            "max_kw": max_kw,
            "avg_kw": avg_kw,
            "voltage_avg_v": voltage_avg,
            "voltage_min_v": voltage_min,
            "voltage_drop_pct": None,
            "current_derate_events": 0,
            "gaps": [],
            "stability_score": None,
            "issues": ["样本不足（少于 2 条采样）"] if parsed else ["无采样数据"],
        }

    cur_vals = [float(r["charger_current"]) if r.get("charger_current") is not None else None
                for _, r in parsed]
    derate = 0
    i = 1
    while i < len(parsed):
        prev_c = cur_vals[i - 1]
        cur_c = cur_vals[i]
        if prev_c is not None and cur_c is not None and prev_c > 0 and cur_c <= prev_c * 0.8:
            recovered = any(
                cur_vals[j] is not None and cur_vals[j] >= prev_c * 0.9
                for j in range(i + 1, min(len(parsed), i + 4))
            )
            if not recovered:
                derate += 1
                i += 3
                continue
        i += 1

    diffs = [(parsed[j][0] - parsed[j - 1][0]).total_seconds() / 60.0
             for j in range(1, len(parsed))]
    median_interval = _median(diffs)
    threshold = max(10.0, 3.0 * median_interval)
    gaps = []
    for j in range(1, len(parsed)):
        gap_min = diffs[j - 1]
        if gap_min > threshold:
            gaps.append({
                "start": parsed[j - 1][0].isoformat(),
                "end": parsed[j][0].isoformat(),
                "minutes": round(gap_min, 1),
            })

    score = 100.0
    if voltage_drop is not None:
        score -= voltage_drop * 2.0
    score -= derate * 10.0
    score -= len(gaps) * 10.0
    score_int = int(round(max(0.0, min(100.0, score))))

    issues = []
    if voltage_drop is not None and voltage_drop > 3.0:
        issues.append(f"电压跌落 {voltage_drop}%")
    if derate:
        issues.append(f"检测到 {derate} 次电流降档")
    if gaps:
        issues.append(f"采样中断 {len(gaps)} 次")

    return {
        "max_kw": max_kw,
        "avg_kw": avg_kw,
        "voltage_avg_v": voltage_avg,
        "voltage_min_v": voltage_min,
        "voltage_drop_pct": voltage_drop,
        "current_derate_events": derate,
        "gaps": gaps,
        "stability_score": score_int,
        "issues": issues,
    }


@mcp.tool()
async def tesla_charging_stability(days: int = 90, car_id: int | None = None) -> str:
    """AC charging stability: voltage drops, current derating, sample gaps.

    Reads per-sample telemetry from TeslaMate's `charges` table (AC sessions only).
    Args:
        days: Look-back window in days (default: 90)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_charging_stability called: days={days}")
    effective_car_id = _effective_car_id(car_id)
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    return await _cached_result(
        _vkey("charging_stability", effective_car_id, days),
        ttl=3600,
        fn=lambda: _charging_stability_compute(effective_car_id, days),
    )


async def _charging_stability_compute(effective_car_id: int, days: int | None) -> str:
    cutoff = _cutoff_from_days(days).isoformat()
    end = _utcnow().isoformat()
    sessions = await _query_async(
        f"""
        /* v13:stability_sessions */
        SELECT cp.id, cp.start_date, cp.end_date, cp.duration_min,
               cp.start_battery_level, cp.end_battery_level, cp.charge_energy_added,
               COALESCE(gf.name, a.display_name) AS location
        FROM charging_processes cp
        LEFT JOIN geofences gf ON gf.id = cp.geofence_id
        LEFT JOIN addresses a ON a.id = cp.address_id
        WHERE cp.car_id = %s AND cp.end_date IS NOT NULL
          AND cp.start_date >= %s AND cp.start_date < %s
        ORDER BY cp.start_date DESC
        {_limit_sql(LIMIT_CHARGING)}
        """,
        (effective_car_id, cutoff, end),
    )
    ids = [s.get("id") for s in sessions if s.get("id") is not None]
    sample_rows: list[dict] = []
    if ids:
        try:
            sample_rows = await _query_async(
                f"""
                /* v13:stability_samples */
                SELECT c.charging_process_id, c.date, c.charger_power,
                       c.charger_voltage,
                       c.charger_actual_current AS charger_current,
                       c.fast_charger_present
                FROM charges c
                WHERE c.charging_process_id = ANY(%s)
                  AND c.fast_charger_present IS NOT TRUE
                ORDER BY c.charging_process_id DESC, c.date ASC
                {_limit_sql(LIMIT_CHARGING_STABILITY_ROWS)}
                """,
                (ids,),
            )
        except psycopg2.Error as exc:
            if getattr(exc, "pgcode", None) not in ("42P01", "42703"):
                raise
            sample_rows = []
    if not sample_rows:
        return json.dumps({
            "days": days,
            "per_sample_telemetry_available": False,
            "sessions_analyzed": 0,
            "anomalies_count": 0,
            "summary": {"avg_score": None, "median_score": None},
            "sessions": [],
            "note": "No per-sample AC charging telemetry found (charges table missing/empty or no AC sessions).",
        }, ensure_ascii=False, indent=2)

    meta_map = {s.get("id"): s for s in sessions}
    grouped: dict = {}
    for r in sample_rows:
        grouped.setdefault(r.get("charging_process_id"), []).append(r)
    rows_capped = (LIMIT_CHARGING_STABILITY_ROWS > 0
                   and len(sample_rows) >= LIMIT_CHARGING_STABILITY_ROWS)
    if rows_capped and len(grouped) > 1:
        # Newest sessions come first; the last one was probably cut short.
        grouped.pop(sample_rows[-1].get("charging_process_id"))

    analyzed = []
    for cid, rows in grouped.items():
        meta = meta_map.get(cid, {"id": cid})
        stats = _analyze_ac_stability(meta, rows)
        if stats["stability_score"] is None:
            continue
        anomaly = (bool(stats["gaps"]) or stats["current_derate_events"] > 0
                   or (stats["voltage_drop_pct"] or 0) > 3.0)
        analyzed.append({
            "charge_id": cid,
            "date": _fmt_record_date(meta.get("start_date")),
            "location": meta.get("location") or "Unknown",
            **stats,
            "anomaly": anomaly,
        })

    analyzed.sort(key=lambda s: s["stability_score"])
    scores = [s["stability_score"] for s in analyzed]
    result = {
        "days": days,
        "per_sample_telemetry_available": True,
        "sessions_analyzed": len(analyzed),
        "anomalies_count": sum(1 for s in analyzed if s["anomaly"]),
        "summary": {
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "median_score": round(_median(scores), 1) if scores else None,
        },
        "sessions": analyzed[:20],
    }
    if len(analyzed) > 20:
        result["capped"] = True
    if rows_capped:
        result["capped"] = True
        result["note"] = (
            f"Sample limit reached: only the newest {len(analyzed)} sessions were "
            "analyzed; raise TESLA_LIMIT_CHARGING_STABILITY_ROWS to cover more."
        )
    if not analyzed:
        result["note"] = (
            "No AC charging sessions with enough per-sample telemetry "
            "were found in this period."
        )
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 Route Compare --------------------------------------------------------


def _season_of_month(month: int) -> str:
    if month in (12, 1, 2):
        return "winter"
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    return "autumn"


def _calc_route_compare(
    rows: list[dict],
    kwh_per_km: float,
    min_trips: int,
    limit: int,
) -> dict:
    """Compare repeated point-to-point routes (efficiency, seasonality, drift)."""
    groups: dict = {}
    for r in rows or []:
        a_id, b_id = r.get("start_address_id"), r.get("end_address_id")
        if a_id is not None or b_id is not None:
            key = (a_id, b_id)
        else:
            key = (r.get("start_location"), r.get("end_location"))
        groups.setdefault(key, []).append(r)

    routes = []
    for group_rows in groups.values():
        if len(group_rows) < min_trips:
            continue
        ordered = sorted(
            group_rows,
            key=lambda x: _coerce_dt(x.get("start_date")) or datetime.min.replace(tzinfo=timezone.utc),
        )
        first = ordered[0]
        from_name = next((x.get("start_location") for x in ordered if x.get("start_location")), None) or "Unknown"
        to_name = next((x.get("end_location") for x in ordered if x.get("end_location")), None) or "Unknown"

        distances = [float(x["distance"]) for x in ordered if x.get("distance") is not None]
        durations = [float(x["duration_min"]) for x in ordered if x.get("duration_min") is not None]

        energy_rows: list[tuple[dict, float]] = []
        excluded_energy = 0
        for x in ordered:
            energy = _drive_kwh(x, kwh_per_km)
            if energy is None:
                excluded_energy += 1
                continue
            energy_rows.append((x, energy))

        wh_per_km_vals: list[float] = []
        latest_wh: float | None = None
        seasons: dict = {s: {"rows": [], "wh": []} for s in ("spring", "summer", "autumn", "winter")}
        for x, energy in energy_rows:
            dist = x.get("distance")
            if not dist or float(dist) <= 0:
                continue
            wh = energy / float(dist) * 1000.0
            wh_per_km_vals.append(wh)
            latest_wh = wh
            dt = _coerce_dt(x.get("start_date"))
            if dt is not None:
                seasons[_season_of_month(dt.astimezone(USER_TZ).month)]["wh"].append(wh)

        for x in ordered:
            dt = _coerce_dt(x.get("start_date"))
            if dt is None:
                continue
            season = _season_of_month(dt.astimezone(USER_TZ).month)
            seasons[season]["rows"].append(x)

        avg_wh = round(sum(wh_per_km_vals) / len(wh_per_km_vals), 1) if wh_per_km_vals else None
        best_wh = round(min(wh_per_km_vals), 1) if wh_per_km_vals else None
        worst_wh = round(max(wh_per_km_vals), 1) if wh_per_km_vals else None
        spread_pct = (
            round((max(wh_per_km_vals) - min(wh_per_km_vals)) / min(wh_per_km_vals) * 100.0, 1)
            if wh_per_km_vals and min(wh_per_km_vals) > 0 else None
        )

        by_season = {}
        for season, data in seasons.items():
            s_rows = data["rows"]
            if not s_rows:
                continue
            s_dist = [float(x["distance"]) for x in s_rows if x.get("distance") is not None]
            s_wh = data["wh"]
            by_season[season] = {
                "trips": len(s_rows),
                "avg_distance_km": round(sum(s_dist) / len(s_dist), 1) if s_dist else None,
                "avg_wh_per_km": round(sum(s_wh) / len(s_wh), 1) if s_wh else None,
            }

        winter_wh = by_season.get("winter", {}).get("avg_wh_per_km")
        summer_wh = by_season.get("summer", {}).get("avg_wh_per_km")
        winter_vs_summer = (
            round((winter_wh - summer_wh) / summer_wh * 100.0, 1)
            if winter_wh is not None and summer_wh else None
        )
        latest_vs_avg = (
            round((latest_wh - avg_wh) / avg_wh * 100.0, 1)
            if latest_wh is not None and avg_wh else None
        )

        routes.append({
            "from": from_name,
            "to": to_name,
            "trips": len(ordered),
            "excluded_energy_trips": excluded_energy,
            "avg_distance_km": round(sum(distances) / len(distances), 1) if distances else None,
            "avg_duration_min": round(sum(durations) / len(durations), 1) if durations else None,
            "avg_wh_per_km": avg_wh,
            "best_wh_per_km": best_wh,
            "worst_wh_per_km": worst_wh,
            "spread_pct": spread_pct,
            "by_season": by_season,
            "winter_vs_summer_pct": winter_vs_summer,
            "latest_vs_avg_pct": latest_vs_avg,
        })

    routes.sort(key=lambda x: (-x["trips"], x["from"], x["to"]))
    total_matching = len(routes)
    return {
        "route_count": min(total_matching, limit),
        "total_matching_routes": total_matching,
        "routes": routes[:limit],
    }


@mcp.tool()
async def tesla_route_compare(
    min_trips: int = 3,
    days: int | None = None,
    limit: int = 10,
    car_id: int | None = None,
) -> str:
    """Compare efficiency across repeated routes (same start/end address).

    Shows seasonal differences (winter vs summer) and drift vs route average.
    Args:
        min_trips: Minimum trips for a route to be included (2-100, default: 3)
        days: Look-back window in days (default: all time)
        limit: Maximum number of routes returned (1-50, default: 10)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_route_compare called: min_trips={min_trips} days={days} limit={limit}")
    effective_car_id = _effective_car_id(car_id)
    if not isinstance(min_trips, int) or min_trips < 2 or min_trips > 100:
        return "❌ min_trips must be between 2 and 100"
    if not isinstance(limit, int) or limit < 1 or limit > 50:
        return "❌ limit must be between 1 and 50"
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    return await _cached_result(
        _vkey("route_compare", effective_car_id, min_trips, days, limit),
        ttl=3600,
        fn=lambda: _route_compare_compute(effective_car_id, min_trips, days, limit),
    )


async def _route_compare_compute(
    effective_car_id: int,
    min_trips: int,
    days: int | None,
    limit: int,
) -> str:
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    cutoff = _cutoff_from_days(days).isoformat()
    end = _utcnow().isoformat()
    rows = await _query_async(
        f"""
        /* v13:route_compare */
        SELECT d.start_address_id, d.end_address_id,
               sa.display_name AS start_location,
               ea.display_name AS end_location,
               d.start_date, d.distance, d.duration_min,
               d.start_ideal_range_km, d.end_ideal_range_km,
               d.outside_temp_avg
        FROM drives d
        LEFT JOIN addresses sa ON d.start_address_id = sa.id
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        WHERE d.car_id = %s
          AND d.start_date >= %s AND d.start_date < %s
          AND d.end_date IS NOT NULL
          AND d.distance > 0
          AND d.start_address_id IS NOT NULL
          AND d.end_address_id IS NOT NULL
          AND d.start_address_id <> d.end_address_id
        ORDER BY d.start_date DESC
        {_limit_sql(LIMIT_ROUTE_DRIVES)}
        """,
        (effective_car_id, cutoff, end),
    )
    result = _calc_route_compare(rows, kwh_per_km, min_trips, limit)
    result["days"] = days
    result["min_trips"] = min_trips
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 Period Insights ------------------------------------------------------


def _period_windows(period: str, now_utc: datetime) -> tuple[datetime, datetime, datetime, datetime]:
    """Return (cur_start, cur_end, prev_start, prev_end) as UTC datetimes.

    current starts at local Monday 00:00 (week) or local month day 1 00:00
    (month) and ends at now. previous starts at the previous natural period
    start and has the same length as current (fair sliding comparison).
    """
    local_now = now_utc.astimezone(USER_TZ)
    if period == "week":
        local_start = (local_now - timedelta(days=local_now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        cur_start = local_start.astimezone(timezone.utc)
        cur_end = now_utc
        length = cur_end - cur_start
        prev_start = cur_start - timedelta(days=7)
        prev_end = prev_start + length
    else:
        local_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        cur_start = local_start.astimezone(timezone.utc)
        cur_end = now_utc
        length = cur_end - cur_start
        if local_start.month == 1:
            prev_local = local_start.replace(year=local_start.year - 1, month=12)
        else:
            prev_local = local_start.replace(month=local_start.month - 1)
        prev_start = prev_local.astimezone(timezone.utc)
        prev_end = prev_start + length
    return cur_start, cur_end, prev_start, prev_end


def _aggregate_insight_window(
    drives: list[dict],
    charging: list[dict],
    vampire: list[dict],
    kwh_per_km: float,
    start: datetime,
    end: datetime,
) -> dict:
    km = 0.0
    valid_km = 0.0
    energy_rows = 0
    trips = 0
    driving_min = 0.0
    drive_kwh = 0.0
    for r in drives:
        dt = _coerce_dt(r.get("start_date"))
        if dt is None or not (start <= dt < end):
            continue
        trips += 1
        dist = float(r.get("distance") or 0)
        km += dist
        driving_min += float(r.get("duration_min") or 0)
        energy = _drive_kwh(r, kwh_per_km)
        if energy is not None:
            drive_kwh += energy
            valid_km += dist
            energy_rows += 1

    sessions = 0
    charge_kwh = 0.0
    cost_total = 0.0
    cost_estimated = False
    for r in charging:
        dt = _coerce_dt(r.get("start_date"))
        if dt is None or not (start <= dt < end):
            continue
        sessions += 1
        kwh = float(r.get("charge_energy_added") or 0)
        charge_kwh += kwh
        if r.get("cost") is not None:
            cost_total += float(r["cost"])
        elif kwh > 0:
            cost_total += kwh * ELECTRICITY_RATE_RMB
            cost_estimated = True
    charge_cost = round(cost_total, 2)

    vampire_events = 0
    drain_total = 0.0
    for r in vampire:
        dt = _coerce_dt(r.get("ts"))
        if dt is None or not (start <= dt < end):
            continue
        vampire_events += 1
        drain_total += float(r.get("drain") or 0)

    drive_kwh_out = round(drive_kwh, 2) if energy_rows > 0 else None
    avg_wh = (
        round(drive_kwh / valid_km * 1000.0, 1)
        if drive_kwh_out is not None and valid_km > 0 else None
    )
    return {
        "km": round(km, 1),
        "trips": trips,
        "driving_min": round(driving_min, 1),
        "drive_kwh": drive_kwh_out,
        "avg_wh_per_km": avg_wh,
        "charge_sessions": sessions,
        "charge_kwh": round(charge_kwh, 2),
        "charge_cost": charge_cost,
        "cost_estimated": cost_estimated,
        "vampire_events": vampire_events,
        "vampire_drain_pct_total": round(drain_total, 1),
    }


def _calc_period_deltas(current: dict, previous: dict) -> tuple[dict, list[str]]:
    """Compare two period summaries; returns (deltas, chinese highlights)."""
    metric_meta = {
        "km": ("行驶里程", "km", 1),
        "trips": ("行程次数", "次", 0),
        "driving_min": ("驾驶时长", "分钟", 1),
        "avg_wh_per_km": ("平均电耗", "Wh/km", 1),
        "charge_kwh": ("充电量", "kWh", 2),
        "charge_cost": ("充电费用", "元", 2),
        "charge_sessions": ("充电次数", "次", 0),
        "vampire_events": ("驻车掉电次数", "次", 0),
        "vampire_drain_pct_total": ("驻车掉电累计", "%", 1),
    }
    nullable_metrics = {"avg_wh_per_km"}
    deltas: dict = {}
    for key in metric_meta:
        if key in nullable_metrics and (
            current.get(key) is None or previous.get(key) is None
        ):
            deltas[key] = {
                "current": current.get(key),
                "previous": previous.get(key),
                "change_pct": None,
                "direction": "n/a",
            }
            continue
        cur = float(current.get(key) or 0)
        prev = float(previous.get(key) or 0)
        change_pct = round((cur - prev) / prev * 100.0, 1) if prev != 0 else None
        if cur > prev:
            direction = "up"
        elif cur < prev:
            direction = "down"
        else:
            direction = "flat"
        deltas[key] = {
            "current": cur,
            "previous": prev,
            "change_pct": change_pct,
            "direction": direction,
        }

    highlights: list[str] = []
    changed = [
        (key, d) for key, d in deltas.items()
        if d["direction"] not in ("flat", "n/a")
        and (d["current"] != 0 or d["previous"] != 0)
    ]

    def _fmt_val(val: float, digits: int) -> str:
        return f"{val:.{digits}f}" if digits else f"{int(round(val))}"

    ranked = sorted(
        changed,
        key=lambda kv: (
            abs(kv[1]["change_pct"]) if kv[1]["change_pct"] is not None else 9999.0
        ),
        reverse=True,
    )
    if ranked:
        key, d = ranked[0]
        label, unit, digits = metric_meta[key]
        if d["change_pct"] is None:
            highlights.append(
                f"{label}由上期 {_fmt_val(d['previous'], digits)}{unit} 变为 "
                f"{_fmt_val(d['current'], digits)}{unit}。"
            )
        else:
            verb = "上升" if d["direction"] == "up" else "下降"
            highlights.append(
                f"{label} {_fmt_val(d['current'], digits)}{unit}，较上期{verb} "
                f"{abs(d['change_pct'])}%。"
            )

    for key in ("km", "charge_cost"):
        if len(highlights) >= 2:
            break
        d = deltas[key]
        if key == "km" and ranked and ranked[0][0] == "km":
            continue
        if d["direction"] == "flat" or (d["current"] == 0 and d["previous"] == 0):
            continue
        label, unit, digits = metric_meta[key]
        if d["change_pct"] is None:
            highlights.append(
                f"{label}为 {_fmt_val(d['current'], digits)}{unit}（上期无数据）。"
            )
        else:
            verb = "上升" if d["direction"] == "up" else "下降"
            highlights.append(
                f"{label} {_fmt_val(d['current'], digits)}{unit}，较上期{verb} "
                f"{abs(d['change_pct'])}%。"
            )

    if len(highlights) < 3 and current.get("cost_estimated") and current.get("charge_kwh", 0) > 0:
        highlights.append("本期部分或全部充电缺少费用记录，已按默认电价估算。")

    if len(highlights) < 3 and deltas["vampire_events"]["current"] > 0:
        highlights.append(
            f"本期发生 {int(deltas['vampire_events']['current'])} 次驻车掉电，"
            f"累计掉电 {deltas['vampire_drain_pct_total']['current']:.1f}%。"
        )

    if not highlights:
        if any(
            (d["current"] or 0) != 0 or (d["previous"] or 0) != 0
            for d in deltas.values()
        ):
            highlights.append("本期与上期数据基本持平。")
        else:
            highlights.append("本期暂无行驶或充电记录。")

    return deltas, highlights[:3]


@mcp.tool()
async def tesla_period_insights(period: str = "week", car_id: int | None = None) -> str:
    """This week/month vs previous equal-length period comparison with insights.

    Args:
        period: "week" (local Monday 00:00 to now) or "month" (local 1st to now)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_period_insights called: period={period}")
    if period not in ("week", "month"):
        return "❌ period must be 'week' or 'month'"
    effective_car_id = _effective_car_id(car_id)
    now_utc = _utcnow()
    cur_start, cur_end, prev_start, prev_end = _period_windows(period, now_utc)
    return await _cached_result(
        _vkey("period_insights", effective_car_id, period, cur_start.isoformat()),
        ttl=300,
        fn=lambda: _period_insights_compute(
            effective_car_id, period, cur_start, cur_end, prev_start, prev_end
        ),
    )


async def _period_insights_compute(
    effective_car_id: int,
    period: str,
    cur_start: datetime,
    cur_end: datetime,
    prev_start: datetime,
    prev_end: datetime,
) -> str:
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    cs, ce = cur_start.isoformat(), cur_end.isoformat()
    ps, pe = prev_start.isoformat(), prev_end.isoformat()

    drive_rows = await _query_async(
        """
        /* v13:insights_drives */
        SELECT start_date, distance, duration_min,
               start_ideal_range_km, end_ideal_range_km
        FROM drives
        WHERE car_id = %s AND end_date IS NOT NULL
          AND ((start_date >= %s AND start_date < %s)
               OR (start_date >= %s AND start_date < %s))
        ORDER BY start_date ASC
        """,
        (effective_car_id, cs, ce, ps, pe),
    )
    charge_rows = await _query_async(
        """
        /* v13:insights_charging */
        SELECT start_date, charge_energy_added, cost
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NOT NULL
          AND ((start_date >= %s AND start_date < %s)
               OR (start_date >= %s AND start_date < %s))
        ORDER BY start_date ASC
        """,
        (effective_car_id, cs, ce, ps, pe),
    )
    vampire_rows = await _query_async(
        f"""
        /* v13:insights_vampire */
        WITH events AS ({_VAMPIRE_EVENTS_CTE}),
        ordered AS ({_VAMPIRE_ORDERED_CTE})
        SELECT ts,
               (battery_level - next_battery_level) AS drain,
               EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 AS hours_gap
        FROM ordered
        WHERE kind = 'drive_end'
          AND next_kind IN ('drive_start', 'charge_start')
          AND next_ts IS NOT NULL
          AND ((ts >= %s AND ts < %s) OR (ts >= %s AND ts < %s))
          AND (battery_level - next_battery_level) > 0
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 >= %s
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 <= %s
        ORDER BY ts ASC
        """,
        (effective_car_id, effective_car_id, effective_car_id,
         cs, ce, ps, pe, VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS),
    )

    current = _aggregate_insight_window(
        list(drive_rows or []), list(charge_rows or []), list(vampire_rows or []),
        kwh_per_km, cur_start, cur_end)
    previous = _aggregate_insight_window(
        list(drive_rows or []), list(charge_rows or []), list(vampire_rows or []),
        kwh_per_km, prev_start, prev_end)
    deltas, highlights = _calc_period_deltas(current, previous)

    result = {
        "period": period,
        "current_window": {"start": cs, "end": ce},
        "previous_window": {"start": ps, "end": pe},
        "comparison_basis": "equal_length",
        "current": current,
        "previous": previous,
        "deltas": deltas,
        "highlights": highlights,
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 Parking Status -------------------------------------------------------


def _classify_parking(
    latest_pos: dict,
    last_drive: dict | None,
    active_charge: dict | None,
    vehicle_state: str | None,
    now: datetime,
    fallback_range_km: float | None = None,
) -> dict:
    """Derive a parking/charging/driving snapshot from polled TeslaMate rows."""
    pos_dt = _coerce_dt(latest_pos.get("date"))
    position_age_sec = (
        int(max(0.0, (now - pos_dt).total_seconds())) if pos_dt is not None else None
    )
    stale = pos_dt is None or position_age_sec > 300
    speed = latest_pos.get("speed") or 0
    is_charging = active_charge is not None

    if is_charging:
        status = "charging"
    elif speed > 0:
        status = "stale" if stale else "driving"
    else:
        status = "parked"

    parked_since_dt = _coerce_dt(last_drive.get("end_date")) if last_drive else None
    parked_minutes = (
        round(max(0.0, (now - parked_since_dt).total_seconds() / 60.0), 1)
        if parked_since_dt is not None else None
    )
    parked_hours = (
        round(parked_minutes / 60.0, 1) if parked_minutes is not None else None
    )

    battery_pct = latest_pos.get("battery_level")
    ideal_km = latest_pos.get("ideal_battery_range_km")
    if ideal_km is not None and ideal_km > 0:
        range_km = round(float(ideal_km), 1)
    elif battery_pct is not None and fallback_range_km:
        range_km = round(fallback_range_km * battery_pct / 100.0, 1)
    else:
        range_km = None

    charging_detail = None
    if active_charge:
        start_dt = _coerce_dt(active_charge.get("start_date"))
        elapsed = (
            round(max(0.0, (now - start_dt).total_seconds() / 60.0), 1)
            if start_dt is not None else None
        )
        charging_detail = {
            "charge_id": active_charge.get("id"),
            "started_at": start_dt.isoformat() if start_dt else None,
            "elapsed_minutes": elapsed,
            "energy_added_kwh": active_charge.get("charge_energy_added"),
            "start_battery_pct": active_charge.get("start_battery_level"),
            "battery_pct": battery_pct,
        }

    return {
        "status": status,
        "parked_since": parked_since_dt.isoformat() if parked_since_dt else None,
        "parked_minutes": parked_minutes,
        "parked_hours": parked_hours,
        "location": last_drive.get("end_location") if last_drive else None,
        "latitude": latest_pos.get("latitude"),
        "longitude": latest_pos.get("longitude"),
        "near_geofence": None,
        "battery_pct": battery_pct,
        "range_km": range_km,
        "climate_on": bool(latest_pos.get("is_climate_on")),
        "vehicle_state": vehicle_state,
        "is_charging": is_charging,
        "charging_detail": charging_detail,
        "position_age_sec": position_age_sec,
        "stale": stale,
    }


@mcp.tool()
async def tesla_parking_status(car_id: int | None = None) -> str:
    """Current parking/charging/driving status, parked duration and location.

    Args:
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_parking_status called")
    effective_car_id = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("parking_status", effective_car_id),
        ttl=60,
        fn=lambda: _parking_status_compute(effective_car_id),
    )


async def _parking_status_compute(effective_car_id: int) -> str:
    note = "数据来自 TeslaMate 轮询，非实时。"
    latest_pos = await _query_one_async(
        """
        /* v13:parking_position */
        SELECT date, latitude, longitude, battery_level, ideal_battery_range_km,
               speed, is_climate_on, outside_temp
        FROM positions
        WHERE car_id = %s
        ORDER BY id DESC LIMIT 1
        """,
        (effective_car_id,),
    )
    if not latest_pos:
        return json.dumps({
            "status": "unknown",
            "message": "No position data found. Is TeslaMate running?",
            "note": note,
        }, ensure_ascii=False, indent=2)

    last_drive = await _query_one_async(
        """
        /* v13:parking_last_drive */
        SELECT d.end_date, d.end_address_id,
               ea.display_name AS end_location, d.distance
        FROM drives d
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        WHERE d.car_id = %s AND d.end_date IS NOT NULL
        ORDER BY d.end_date DESC LIMIT 1
        """,
        (effective_car_id,),
    )
    active_charge = await _query_one_async(
        """
        /* v13:parking_active_charge */
        SELECT id, start_date, charge_energy_added,
               start_battery_level, end_battery_level
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NULL
          AND start_date > NOW() - INTERVAL '48 hours'
        ORDER BY start_date DESC LIMIT 1
        """,
        (effective_car_id,),
    )
    if active_charge:
        sample = await _live_charge_sample(effective_car_id)
        latest_pos = _overlay_charge_sample(latest_pos, sample)
        if sample and sample.get("charge_energy_added") is not None:
            active_charge = {
                **active_charge, "charge_energy_added": sample["charge_energy_added"]}
    state_row = await _query_one_async(
        """
        /* v13:parking_state */
        SELECT state FROM states
        WHERE car_id = %s
        ORDER BY id DESC LIMIT 1
        """,
        (effective_car_id,),
    )
    vehicle_state = state_row.get("state") if state_row else None

    result = _classify_parking(
        latest_pos, last_drive, active_charge, vehicle_state, _utcnow(),
        fallback_range_km=_get_car_config(effective_car_id)["range_km"],
    )

    lat = result.get("latitude")
    lon = result.get("longitude")
    if lat is not None and lon is not None:
        try:
            result["near_geofence"] = await asyncio.to_thread(_find_nearby_geofence, lat, lon)
        except (psycopg2.Error, ValueError, KeyError, AttributeError):
            _log.debug("[TOOL] geofence lookup failed for tesla_parking_status", exc_info=True)

    result["note"] = note
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 Fleet Overview -------------------------------------------------------


async def _fleet_car_stats(car: dict, cutoff: datetime, end: datetime) -> dict:
    """Per-car period/lifetime stats for tesla_fleet_overview."""
    cid = car.get("id")
    kwh_per_km = _get_car_config(cid)["kwh_per_km"]
    cutoff_iso, end_iso = cutoff.isoformat(), end.isoformat()

    pd_rows = await _query_async(
        """
        /* v13:fleet_period_drives */
        SELECT COUNT(*) AS trips,
               COALESCE(SUM(distance), 0) AS km,
               COALESCE(SUM(distance) FILTER (WHERE start_ideal_range_km IS NOT NULL
                                               AND end_ideal_range_km IS NOT NULL), 0) AS valid_km,
               COALESCE(SUM(duration_min), 0) AS driving_min,
               COALESCE(SUM(start_ideal_range_km - end_ideal_range_km)
                        FILTER (WHERE start_ideal_range_km IS NOT NULL
                                  AND end_ideal_range_km IS NOT NULL), 0) AS range_delta_km
        FROM drives
        WHERE car_id = %s AND end_date IS NOT NULL
          AND start_date >= %s AND start_date < %s
        """,
        (cid, cutoff_iso, end_iso),
    )
    pc_rows = await _query_async(
        """
        /* v13:fleet_period_charging */
        SELECT COUNT(*) AS sessions,
               COALESCE(SUM(charge_energy_added), 0) AS charge_kwh,
               COALESCE(SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)), 0) AS charge_cost,
               COUNT(*) FILTER (WHERE cost IS NULL AND charge_energy_added > 0) AS cost_missing
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NOT NULL
          AND start_date >= %s AND start_date < %s
        """,
        (ELECTRICITY_RATE_RMB, cid, cutoff_iso, end_iso),
    )
    lt_rows = await _query_async(
        """
        /* v13:fleet_lifetime */
        SELECT (SELECT COALESCE(SUM(distance), 0) FROM drives
                WHERE car_id = %s AND end_date IS NOT NULL) AS km,
               (SELECT COUNT(*) FROM charging_processes
                WHERE car_id = %s) AS charge_sessions,
               (SELECT COALESCE(SUM(charge_energy_added), 0) FROM charging_processes
                WHERE car_id = %s) AS charge_kwh,
               (SELECT COALESCE(SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)), 0)
                FROM charging_processes
                WHERE car_id = %s) AS charge_cost
        """,
        (cid, cid, cid, ELECTRICITY_RATE_RMB, cid),
    )
    pos_rows = await _query_async(
        """
        /* v13:fleet_latest_pos */
        SELECT date, battery_level, ideal_battery_range_km
        FROM positions
        WHERE car_id = %s
        ORDER BY id DESC LIMIT 1
        """,
        (cid,),
    )

    pd_row = pd_rows[0] if pd_rows else {}
    pc_row = pc_rows[0] if pc_rows else {}
    lt_row = lt_rows[0] if lt_rows else {}
    pos_row = pos_rows[0] if pos_rows else None
    if pos_row:
        pos_row = _overlay_charge_sample(pos_row, await _live_charge_sample(cid))

    km = float(pd_row.get("km") or 0)
    valid_km = float(pd_row.get("valid_km") or 0)
    trips = int(pd_row.get("trips") or 0)
    driving_min = float(pd_row.get("driving_min") or 0)
    if kwh_per_km > 0:
        est_kwh = round(float(pd_row.get("range_delta_km") or 0) * kwh_per_km, 2)
    else:
        est_kwh = None
    wh_per_km = (
        round(est_kwh / valid_km * 1000.0, 1)
        if est_kwh is not None and est_kwh > 0 and valid_km > 0 else None
    )
    charge_cost = float(pc_row.get("charge_cost") or 0)
    cost_per_km = round(charge_cost / km, 2) if km > 0 else None

    battery_pct = pos_row.get("battery_level") if pos_row else None
    ideal_km = pos_row.get("ideal_battery_range_km") if pos_row else None
    if ideal_km is not None and ideal_km > 0:
        current_range_km = round(float(ideal_km), 1)
    elif battery_pct is not None:
        current_range_km = round(
            _get_car_config(cid)["range_km"] * battery_pct / 100.0, 1)
    else:
        current_range_km = None

    return {
        "car_id": cid,
        "name": car.get("name") or car.get("model") or f"Car {cid}",
        "model": car.get("model"),
        "current_battery_pct": battery_pct,
        "current_range_km": current_range_km,
        "period": {
            "km": round(km, 1),
            "trips": trips,
            "driving_min": round(driving_min, 1),
            "est_kwh": est_kwh,
            "wh_per_km": wh_per_km,
            "charge_sessions": int(pc_row.get("sessions") or 0),
            "charge_kwh": round(float(pc_row.get("charge_kwh") or 0), 2),
            "charge_cost": round(charge_cost, 2),
            "cost_estimated": bool(pc_row.get("cost_missing")),
            "cost_per_km": cost_per_km,
        },
        "lifetime": {
            "km": round(float(lt_row.get("km") or 0), 1),
            "charge_sessions": int(lt_row.get("charge_sessions") or 0),
            "charge_kwh": round(float(lt_row.get("charge_kwh") or 0), 2),
            "charge_cost": round(float(lt_row.get("charge_cost") or 0), 2),
        },
    }


@mcp.tool()
async def tesla_fleet_overview(days: int = 30) -> str:
    """Multi-car comparison: period/lifetime stats and rankings for all cars.

    Args:
        days: Look-back window in days (default: 30)
    """
    _log.info(f"[TOOL] tesla_fleet_overview called: days={days}")
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    return await _cached_result(
        _vkey("fleet_overview", days),
        ttl=600,
        fn=lambda: _fleet_overview_compute(days),
    )


async def _fleet_overview_compute(days: int) -> str:
    cars_rows = await _query_async(
        """
        /* v13:fleet_cars */
        SELECT id, name, model, efficiency
        FROM cars
        ORDER BY display_priority NULLS LAST, id
        """,
        (),
    )
    cutoff = _cutoff_from_days(days)
    end = _utcnow()
    cars = []
    for car in cars_rows or []:
        cars.append(await _fleet_car_stats(car, cutoff, end))

    def _best(key: str, field: str, metric: str, pick_max: bool):
        candidates = [
            c for c in cars
            if c[key].get(field) is not None and c[key][field] > 0
        ]
        if not candidates:
            return None
        chosen = (max if pick_max else min)(candidates, key=lambda c: c[key][field])
        return {
            "car_id": chosen["car_id"],
            "name": chosen["name"],
            metric: chosen[key][field],
        }

    result = {
        "period_days": days,
        "car_count": len(cars),
        "cars": cars,
        "rankings": {
            "most_km": _best("period", "km", "km", True),
            "best_efficiency": _best("period", "wh_per_km", "wh_per_km", False),
            "lowest_cost_per_km": _best("period", "cost_per_km", "cost_per_km", False),
        },
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 On This Day ----------------------------------------------------------


def _is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _on_this_day_years(today: date, years_back: int) -> list[int]:
    """Historical years to query for 'on this day', newest first.

    Feb 29 skips non-leap years; the lower bound is 2000.
    """
    min_year = max(2000, today.year - years_back)
    years = []
    for y in range(today.year - 1, min_year - 1, -1):
        if today.month == 2 and today.day == 29 and not _is_leap_year(y):
            continue
        years.append(y)
    return years


@mcp.tool()
async def tesla_on_this_day(years_back: int = 10, car_id: int | None = None) -> str:
    """Memories: what happened on today's month-day in past years.

    Args:
        years_back: How many years back to search (1-50, default: 10)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_on_this_day called: years_back={years_back}")
    if not isinstance(years_back, int) or isinstance(years_back, bool) \
            or years_back < 1 or years_back > 50:
        return "❌ years_back must be between 1 and 50"
    effective_car_id = _effective_car_id(car_id)
    today_local = _utcnow().astimezone(USER_TZ).date()
    mm_dd = today_local.strftime("%m-%d")
    return await _cached_result(
        _vkey("on_this_day", effective_car_id, mm_dd, years_back),
        ttl=3600,
        fn=lambda: _on_this_day_compute(effective_car_id, today_local, years_back),
    )


async def _on_this_day_compute(
    effective_car_id: int,
    today_local: date,
    years_back: int,
) -> str:
    years = _on_this_day_years(today_local, years_back)
    items = []
    for year in years:
        day_start_local = datetime(year, today_local.month, today_local.day, tzinfo=USER_TZ)
        day_end_local = day_start_local + timedelta(days=1)
        start_iso = day_start_local.astimezone(timezone.utc).isoformat()
        end_iso = day_end_local.astimezone(timezone.utc).isoformat()

        drive_rows = await _query_async(
            """
            /* v13:on_this_day_drives */
            SELECT d.start_date, d.end_date, d.distance, d.duration_min,
                   sa.display_name AS start_location,
                   ea.display_name AS end_location
            FROM drives d
            LEFT JOIN addresses sa ON d.start_address_id = sa.id
            LEFT JOIN addresses ea ON d.end_address_id = ea.id
            WHERE d.car_id = %s AND d.end_date IS NOT NULL
              AND d.start_date >= %s AND d.start_date < %s
            ORDER BY d.start_date ASC
            """,
            (effective_car_id, start_iso, end_iso),
        )
        charge_rows = await _query_async(
            """
            /* v13:on_this_day_charges */
            SELECT cp.start_date, cp.charge_energy_added, cp.cost,
                   COALESCE(gf.name, a.display_name) AS location
            FROM charging_processes cp
            LEFT JOIN geofences gf ON gf.id = cp.geofence_id
            LEFT JOIN addresses a ON a.id = cp.address_id
            WHERE cp.car_id = %s
              AND cp.start_date >= %s AND cp.start_date < %s
            ORDER BY cp.start_date ASC
            """,
            (effective_car_id, start_iso, end_iso),
        )
        drive_rows = list(drive_rows or [])
        charge_rows = list(charge_rows or [])
        if not drive_rows and not charge_rows:
            continue

        total_km = round(sum(float(r.get("distance") or 0) for r in drive_rows), 1)
        charge_kwh = round(
            sum(float(r.get("charge_energy_added") or 0) for r in charge_rows), 2)
        charge_cost = round(sum(float(r.get("cost") or 0) for r in charge_rows), 2)

        drive_summaries = []
        for r in drive_rows[:5]:
            drive_summaries.append({
                "start": _format_dt(r.get("start_date")),
                "end": _format_dt(r.get("end_date")),
                "distance_km": round(float(r.get("distance") or 0), 1),
                "from": r.get("start_location") or "Unknown",
                "to": r.get("end_location") or "Unknown",
            })

        highlight = None
        if drive_summaries:
            longest = max(drive_summaries, key=lambda d: d["distance_km"])
            highlight = (
                f"最长行程 {longest['distance_km']} km"
                f"（{longest['from']} → {longest['to']}）"
            )
        elif charge_rows:
            highlight = f"充电 {len(charge_rows)} 次，共 {charge_kwh} kWh"

        items.append({
            "year": year,
            "total_km": total_km,
            "trip_count": len(drive_rows),
            "charge_count": len(charge_rows),
            "charge_kwh": charge_kwh,
            "charge_cost": charge_cost,
            "drives": drive_summaries,
            "highlight": highlight,
        })

    result = {
        "today_local": today_local.strftime("%m-%d"),
        "current_year": today_local.year,
        "years_back": years_back,
        "years_checked": len(years),
        "has_memory": len(items) > 0,
        "items": items,
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 Charging Cost Report -------------------------------------------------


def _parse_location_rates(raw: str | None) -> dict:
    """Parse location_rates_json into {location: float | {peak?: float, off_peak?: float}}."""
    if raw is None:
        return {}
    if not isinstance(raw, str):
        raise ValueError("location_rates_json must be a JSON string")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid location_rates_json: {e}")
    if not isinstance(data, dict):
        raise ValueError("location_rates_json must be a JSON object mapping location to a rate")

    def _positive(value, label: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{label} must be a number")
        f = float(value)
        if not math.isfinite(f) or f <= 0:
            raise ValueError(f"{label} must be > 0")
        return f

    out: dict = {}
    for loc, val in data.items():
        if not isinstance(loc, str) or not loc.strip():
            raise ValueError("location_rates_json location keys must be non-empty strings")
        if isinstance(val, dict):
            unknown = set(val.keys()) - {"peak", "off_peak"}
            if unknown:
                raise ValueError(
                    f"Unsupported rate fields for '{loc}': {sorted(unknown)}")
            if not val:
                raise ValueError(f"Rate object for '{loc}' must contain peak and/or off_peak")
            obj = {}
            for k in ("peak", "off_peak"):
                if k in val:
                    obj[k] = _positive(val[k], f"{loc}.{k}")
            out[loc] = obj
        elif isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"Rate for '{loc}' must be a number or an object")
        else:
            out[loc] = _positive(val, f"rate for '{loc}'")
    return out


def _calc_charging_costs(rows: list[dict], params: dict) -> dict:
    """Estimate charging costs with flat / time-of-use / per-location tariffs."""
    electricity_price = params.get("electricity_price")
    flat_rate = (
        float(electricity_price) if electricity_price is not None else ELECTRICITY_RATE_RMB
    )
    peak_price = params.get("peak_price")
    off_peak_price = params.get("off_peak_price")
    peak_spec = params.get("peak_hours", "08:00-22:00")
    ranges = _parse_peak_hours(peak_spec) if isinstance(peak_spec, str) else peak_spec
    location_rates = params.get("location_rates") or {}
    loc_lower: dict = {}
    for k, v in location_rates.items():
        loc_lower.setdefault(str(k).lower(), v)

    def _resolve_rate(location: str, local_dt: datetime | None) -> float:
        loc_val = location_rates.get(location)
        if loc_val is None and location:
            loc_val = loc_lower.get(location.lower())
        is_peak = _is_peak_time(local_dt, ranges) if local_dt is not None else False
        if loc_val is not None:
            if isinstance(loc_val, dict):
                if is_peak and loc_val.get("peak") is not None:
                    return float(loc_val["peak"])
                if local_dt is not None and not is_peak and loc_val.get("off_peak") is not None:
                    return float(loc_val["off_peak"])
            else:
                return float(loc_val)
        if is_peak and peak_price is not None:
            return float(peak_price)
        if local_dt is not None and not is_peak and off_peak_price is not None:
            return float(off_peak_price)
        return flat_rate

    by_loc: dict = {}
    by_month: dict = {}
    sessions = 0
    with_recorded = 0
    tot_kwh = tot_est = tot_rec = 0.0

    for r in rows or []:
        sessions += 1
        dt = _coerce_dt(r.get("start_date"))
        local_dt = dt.astimezone(USER_TZ) if dt is not None else None
        kwh = float(r.get("charge_energy_added") or 0)
        loc = r.get("location") or "Unknown"
        rate = _resolve_rate(loc, local_dt)
        est = kwh * rate
        cost_raw = r.get("cost")
        rec = float(cost_raw) if cost_raw is not None else 0.0
        if cost_raw is not None and rec > 0:
            with_recorded += 1

        tot_kwh += kwh
        tot_est += est
        tot_rec += rec

        ld = by_loc.setdefault(loc, {
            "sessions": 0, "kwh": 0.0, "recorded_cost_sum": 0.0,
            "estimated_cost_sum": 0.0,
        })
        ld["sessions"] += 1
        ld["kwh"] += kwh
        ld["recorded_cost_sum"] += rec
        ld["estimated_cost_sum"] += est

        month = local_dt.strftime("%Y-%m") if local_dt is not None else "unknown"
        md = by_month.setdefault(month, {
            "sessions": 0, "kwh": 0.0, "estimated_cost": 0.0, "recorded_cost": 0.0,
        })
        md["sessions"] += 1
        md["kwh"] += kwh
        md["estimated_cost"] += est
        md["recorded_cost"] += rec

    by_location = []
    for loc, d in sorted(by_loc.items(), key=lambda kv: (-kv[1]["kwh"], kv[0])):
        by_location.append({
            "location": loc,
            "sessions": d["sessions"],
            "kwh": round(d["kwh"], 2),
            "estimated_cost_sum": round(d["estimated_cost_sum"], 2),
            "recorded_cost_sum": round(d["recorded_cost_sum"], 2),
            "recorded_minus_estimated": round(
                d["recorded_cost_sum"] - d["estimated_cost_sum"], 2),
        })
    by_month_list = []
    for month in sorted(by_month.keys()):
        d = by_month[month]
        by_month_list.append({
            "month": month,
            "sessions": d["sessions"],
            "kwh": round(d["kwh"], 2),
            "estimated_cost": round(d["estimated_cost"], 2),
            "recorded_cost": round(d["recorded_cost"], 2),
        })

    notes = ["分时电价按充电开始时刻近似判定（未按功率曲线细分）。"]
    if peak_price is None and off_peak_price is None:
        notes.append("未提供峰谷电价，全部按统一电价估算。")
    missing_rec = sessions - with_recorded
    if missing_rec > 0:
        notes.append(
            f"{missing_rec} 个会话没有记录成本（cost 为空或 0），已提供估算值。")

    return {
        "summary": {
            "sessions": sessions,
            "total_kwh": round(tot_kwh, 2),
            "total_estimated_cost": round(tot_est, 2),
            "total_recorded_cost": round(tot_rec, 2),
            "sessions_with_recorded_cost": with_recorded,
        },
        "by_location": by_location,
        "by_month": by_month_list,
        "notes": notes,
        "rates_used": {
            "electricity_price": flat_rate,
            "peak_price": peak_price,
            "off_peak_price": off_peak_price,
            "peak_hours": peak_spec if isinstance(peak_spec, str) else "custom",
            "location_rates": location_rates,
        },
    }


def _cost_report_markdown_table(calc: dict) -> str:
    lines = [
        "| Location | Sessions | kWh | Estimated (RMB) | Recorded (RMB) |",
        "|---|---:|---:|---:|---:|",
    ]
    for x in calc.get("by_location", []):
        lines.append(
            f"| {x['location']} | {x['sessions']} | {x['kwh']:.1f} | "
            f"{x['estimated_cost_sum']:.2f} | {x['recorded_cost_sum']:.2f} |"
        )
    return "\n".join(lines)


@mcp.tool()
async def tesla_charging_cost_report(
    days: int = 90,
    start_date: str | None = None,
    end_date: str | None = None,
    electricity_price: float | None = None,
    peak_price: float | None = None,
    off_peak_price: float | None = None,
    peak_hours: str = "08:00-22:00",
    location_rates_json: str | None = None,
    car_id: int | None = None,
) -> str:
    """Estimate charging costs with flat, time-of-use and per-location tariffs.

    Args:
        days: Look-back window in days (default: 90)
        start_date: Filter charging from this date (YYYY-MM-DD), overrides days
        end_date: Filter charging until this date (YYYY-MM-DD), defaults to today
        electricity_price: Flat price per kWh in RMB (default: TESLA_ELECTRICITY_RATE_RMB)
        peak_price: Peak-hours price per kWh in RMB
        off_peak_price: Off-peak price per kWh in RMB
        peak_hours: Peak ranges like "08:00-22:00" or "22:00-08:00"
        location_rates_json: JSON object mapping location to flat rate or {"peak":..,"off_peak":..}
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_charging_cost_report called")
    effective_car_id = _effective_car_id(car_id)
    try:
        days = _validate_days(days)
        date_from_dt = _parse_date(start_date, _cutoff_from_days(days))
        date_to_dt = (
            _parse_date(_next_local_day(end_date)) if end_date
            else _parse_date(end_date, _utcnow())
        )
    except ValueError as e:
        return f"❌ {e}"
    for _name, _val in (
        ("electricity_price", electricity_price),
        ("peak_price", peak_price),
        ("off_peak_price", off_peak_price),
    ):
        if _val is not None:
            if isinstance(_val, bool) or not isinstance(_val, (int, float)) \
                    or not math.isfinite(float(_val)) or float(_val) <= 0:
                return f"❌ {_name} must be a positive number"
    try:
        _parse_peak_hours(peak_hours)
    except ValueError as e:
        return f"❌ {e}"
    try:
        location_rates = _parse_location_rates(location_rates_json)
    except ValueError as e:
        return f"❌ {e}"

    start_iso = date_from_dt.isoformat()
    end_iso = date_to_dt.isoformat()
    return await _cached_result(
        _vkey("charging_cost_report", effective_car_id, days, start_date, end_date,
              electricity_price, peak_price, off_peak_price, peak_hours,
              location_rates_json or ""),
        ttl=900,
        fn=lambda: _charging_cost_report_compute(
            effective_car_id, days, start_iso, end_iso, electricity_price,
            peak_price, off_peak_price, peak_hours, location_rates),
    )


async def _charging_cost_report_compute(
    effective_car_id: int,
    days: int,
    start_iso: str,
    end_iso: str,
    electricity_price: float | None,
    peak_price: float | None,
    off_peak_price: float | None,
    peak_hours: str,
    location_rates: dict,
) -> str:
    rows = await _query_async(
        """
        /* v13:cost_report_sessions */
        SELECT cp.id, cp.start_date, cp.charge_energy_added, cp.cost,
               COALESCE(gf.name, a.display_name, 'Unknown') AS location
        FROM charging_processes cp
        LEFT JOIN geofences gf ON gf.id = cp.geofence_id
        LEFT JOIN addresses a ON a.id = cp.address_id
        WHERE cp.car_id = %s AND cp.end_date IS NOT NULL
          AND cp.start_date >= %s AND cp.start_date < %s
        ORDER BY cp.start_date ASC
        """,
        (effective_car_id, start_iso, end_iso),
    )
    rows = list(rows or [])
    calc = _calc_charging_costs(rows, {
        "electricity_price": electricity_price,
        "peak_price": peak_price,
        "off_peak_price": off_peak_price,
        "peak_hours": peak_hours,
        "location_rates": location_rates,
    })
    result = {
        "period": {"days": days, "start": start_iso, "end": end_iso},
        **calc,
        "markdown_table": _cost_report_markdown_table(calc),
    }
    if not rows:
        result["message"] = "No completed charging sessions in the selected period."
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 Trip Stitch ----------------------------------------------------------


def _stitch_trips(
    drives: list[dict],
    max_stop_min: int,
    min_distance_km: float,
    kwh_per_km: float,
) -> list[dict]:
    """Merge consecutive drives separated by short stops into multi-leg trips."""
    parsed = []
    for r in drives or []:
        st = _coerce_dt(r.get("start_date"))
        en = _coerce_dt(r.get("end_date"))
        if st is None or en is None:
            continue
        parsed.append((st, en, r))
    parsed.sort(key=lambda x: x[0])

    groups: list[list] = []
    for st, en, r in parsed:
        if groups:
            prev_st, prev_en, prev_r = groups[-1][-1]
            gap = (st - prev_en).total_seconds() / 60.0
            if 0 <= gap <= max_stop_min:
                groups[-1].append((st, en, r))
                continue
        groups.append([(st, en, r)])

    trips = []
    for group in groups:
        first_st = group[0][0]
        last_en = group[-1][1]
        total_distance = 0.0
        valid_distance = 0.0
        total_duration = 0.0
        total_kwh = 0.0
        excluded = 0
        temps = []
        waypoints = []
        stops = []
        for idx, (st, en, r) in enumerate(group):
            dist = float(r.get("distance") or 0)
            total_distance += dist
            dur = r.get("duration_min")
            if dur is not None:
                total_duration += float(dur)
            else:
                total_duration += (en - st).total_seconds() / 60.0
            energy = _drive_kwh(r, kwh_per_km)
            if energy is None:
                excluded += 1
            else:
                total_kwh += energy
                valid_distance += dist
            temp = r.get("outside_temp_avg")
            if temp is not None:
                temps.append(float(temp))
            waypoints.append({
                "from": r.get("start_location") or "Unknown",
                "to": r.get("end_location") or "Unknown",
            })
            if idx > 0:
                prev_st, prev_en, prev_r = group[idx - 1]
                stay_min = (st - prev_en).total_seconds() / 60.0
                stops.append({
                    "location": prev_r.get("end_location") or "Unknown",
                    "arrived": _format_dt(prev_en),
                    "departed": _format_dt(st),
                    "stay_min": round(stay_min, 1),
                })

        valid_energy_rows = len(group) - excluded
        estimated_kwh = round(total_kwh, 2) if valid_energy_rows > 0 else None
        avg_wh = (
            round(estimated_kwh / valid_distance * 1000.0, 1)
            if estimated_kwh is not None and valid_distance > 0 else None
        )
        total_distance_km = round(total_distance, 1)
        if total_distance_km < min_distance_km:
            continue
        trips.append((
            first_st,
            {
                "start_time": _format_dt(first_st),
                "end_time": _format_dt(last_en),
                "drive_count": len(group),
                "stop_count": len(group) - 1,
                "total_distance_km": total_distance_km,
                "total_duration_min": round(total_duration, 1),
                "total_elapsed_min": round(
                    (last_en - first_st).total_seconds() / 60.0, 1),
                "estimated_kwh": estimated_kwh,
                "avg_wh_per_km": avg_wh,
                "excluded_drives": excluded,
                "avg_outside_temp_c": (
                    round(sum(temps) / len(temps), 1) if temps else None),
                "waypoints": waypoints,
                "stops": stops,
                "date": first_st.astimezone(USER_TZ).strftime("%Y-%m-%d"),
            },
        ))

    trips.sort(key=lambda x: x[0], reverse=True)
    return [t for _, t in trips]


@mcp.tool()
async def tesla_trip_stitch(
    days: int = 30,
    max_stop_min: int = 120,
    min_distance_km: float = 0.0,
    limit: int = 20,
    car_id: int | None = None,
) -> str:
    """Stitch consecutive drives separated by short stops into multi-leg trips.

    Args:
        days: Look-back window in days (default: 30)
        max_stop_min: Maximum stop duration to merge drives (1-1440, default: 120)
        min_distance_km: Minimum total trip distance filter (default: 0)
        limit: Maximum trips returned (1-100, default: 20)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_trip_stitch called: days={days} max_stop_min={max_stop_min}")
    effective_car_id = _effective_car_id(car_id)
    if isinstance(max_stop_min, bool) or not isinstance(max_stop_min, int) \
            or max_stop_min < 1 or max_stop_min > 1440:
        return "❌ max_stop_min must be between 1 and 1440"
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 100:
        return "❌ limit must be between 1 and 100"
    if isinstance(min_distance_km, bool) \
            or not isinstance(min_distance_km, (int, float)) \
            or not math.isfinite(float(min_distance_km)) \
            or float(min_distance_km) < 0:
        return "❌ min_distance_km must be >= 0"
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    min_distance_km = float(min_distance_km)
    return await _cached_result(
        _vkey("trip_stitch", effective_car_id, days, max_stop_min,
              min_distance_km, limit),
        ttl=600,
        fn=lambda: _trip_stitch_compute(
            effective_car_id, days, max_stop_min, min_distance_km, limit),
    )


async def _trip_stitch_compute(
    effective_car_id: int,
    days: int,
    max_stop_min: int,
    min_distance_km: float,
    limit: int,
) -> str:
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]
    cutoff = _cutoff_from_days(days).isoformat()
    end = _utcnow().isoformat()
    rows = await _query_async(
        f"""
        /* v13:trip_stitch_drives */
        SELECT d.id, d.start_date, d.end_date, d.distance, d.duration_min,
               sa.display_name AS start_location,
               ea.display_name AS end_location,
               d.start_ideal_range_km, d.end_ideal_range_km,
               d.outside_temp_avg
        FROM drives d
        LEFT JOIN addresses sa ON d.start_address_id = sa.id
        LEFT JOIN addresses ea ON d.end_address_id = ea.id
        WHERE d.car_id = %s AND d.end_date IS NOT NULL
          AND d.start_date >= %s AND d.start_date < %s
        ORDER BY d.start_date DESC
        {_limit_sql(LIMIT_TRIP_STITCH)}
        """,
        (effective_car_id, cutoff, end),
    )
    rows = list(rows or [])
    capped = LIMIT_TRIP_STITCH > 0 and len(rows) >= LIMIT_TRIP_STITCH
    if not rows:
        return json.dumps({
            "period_days": days,
            "max_stop_min": max_stop_min,
            "total_trips_found": 0,
            "returned": 0,
            "trips": [],
            "capped": capped,
            "message": "No completed drives in the selected period.",
        }, ensure_ascii=False, indent=2)

    trips = _stitch_trips(rows, max_stop_min, min_distance_km, kwh_per_km)
    total_found = len(trips)
    returned = trips[:limit]
    result = {
        "period_days": days,
        "max_stop_min": max_stop_min,
        "total_trips_found": total_found,
        "returned": len(returned),
        "trips": returned,
        "capped": capped,
    }
    if total_found == 0:
        result["message"] = "No trips matched the filter criteria."
    return json.dumps(result, ensure_ascii=False, indent=2)


# -- v1.3 Share Cards ----------------------------------------------------------


async def _monthly_card_data(effective_car_id: int, year: int, month: int) -> dict:
    """Monthly summary for share cards (same scoring basis as monthly report)."""
    start = datetime(year, month, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
    else:
        end = datetime(year, month + 1, 1, tzinfo=USER_TZ).astimezone(timezone.utc)
    start_iso, end_iso = start.isoformat(), end.isoformat()
    kwh_per_km = _get_car_config(effective_car_id)["kwh_per_km"]

    drive_rows = await _query_async(
        """
        /* v13:monthly_card_drives */
        SELECT COUNT(*) AS trip_count,
               COALESCE(SUM(distance), 0) AS total_km,
               COALESCE(SUM(duration_min), 0) AS total_min,
               COALESCE(MAX(speed_max), 0) AS max_speed_kmh,
               COALESCE(SUM(start_ideal_range_km - end_ideal_range_km)
                        FILTER (WHERE start_ideal_range_km IS NOT NULL
                                  AND end_ideal_range_km IS NOT NULL), 0) AS range_delta,
               COALESCE(SUM(distance)
                        FILTER (WHERE start_ideal_range_km IS NOT NULL
                                  AND end_ideal_range_km IS NOT NULL), 0) AS valid_km
        FROM drives
        WHERE car_id = %s AND start_date >= %s AND start_date < %s
        """,
        (effective_car_id, start_iso, end_iso),
    )
    charge_rows = await _query_async(
        """
        /* v13:monthly_card_charging */
        SELECT COUNT(*) AS charge_count,
               COALESCE(SUM(charge_energy_added), 0) AS total_kwh,
               COALESCE(SUM(COALESCE(cost, COALESCE(charge_energy_added, 0) * %s)), 0) AS total_cost,
               COUNT(*) FILTER (WHERE cost IS NULL AND charge_energy_added > 0) AS cost_missing
        FROM charging_processes
        WHERE car_id = %s AND end_date IS NOT NULL
          AND start_date >= %s AND start_date < %s
        """,
        (ELECTRICITY_RATE_RMB, effective_car_id, start_iso, end_iso),
    )
    vampire_rows = await _query_async(
        f"""
        /* v13:monthly_card_vampire */
        WITH events AS ({_VAMPIRE_EVENTS_CTE}),
        ordered AS ({_VAMPIRE_ORDERED_CTE})
        SELECT (battery_level - next_battery_level) AS drain,
               EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 AS hours_gap
        FROM ordered
        WHERE kind = 'drive_end'
          AND next_kind IN ('drive_start', 'charge_start')
          AND next_ts IS NOT NULL
          AND ts >= %s AND ts < %s
          AND (battery_level - next_battery_level) > 0
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 >= %s
          AND EXTRACT(EPOCH FROM (next_ts - ts)) / 3600 <= %s
        """,
        (effective_car_id, effective_car_id, effective_car_id,
         start_iso, end_iso, VAMPIRE_MIN_HOURS, VAMPIRE_MAX_HOURS),
    )
    drive_r = drive_rows[0] if drive_rows else {}
    charge_r = charge_rows[0] if charge_rows else {}

    trip_count = int(drive_r.get("trip_count") or 0)
    total_km = float(drive_r.get("total_km") or 0)
    total_min = float(drive_r.get("total_min") or 0)
    max_speed = float(drive_r.get("max_speed_kmh") or 0)
    valid_km = float(drive_r.get("valid_km") or 0)
    drive_kwh = max(float(drive_r.get("range_delta") or 0), 0.0) * kwh_per_km
    charge_count = int(charge_r.get("charge_count") or 0)
    total_kwh = float(charge_r.get("total_kwh") or 0)
    total_cost = float(charge_r.get("total_cost") or 0)

    kwh_estimated = False
    if total_kwh == 0 and total_km > 0:
        total_kwh = drive_kwh
        kwh_estimated = True
    cost_estimated = bool(charge_r.get("cost_missing"))
    if kwh_estimated and total_cost == 0 and total_kwh > 0:
        total_cost = round(total_kwh * ELECTRICITY_RATE_RMB, 2)
        cost_estimated = True

    label = f"{year}-{month:02d}"
    if trip_count == 0 and charge_count == 0:
        return {
            "year": year,
            "month": month,
            "label": label,
            "note": f"No driving or charging data recorded in {label}.",
        }

    # Same basis as generate_monthly_driving_report: consumption while driving,
    # falling back to charged energy only when range telemetry is missing.
    if drive_kwh > 0 and valid_km > 0:
        wh_per_km = round(drive_kwh * 1000 / valid_km, 1)
    elif total_km > 0 and total_kwh > 0:
        wh_per_km = round(total_kwh * 1000 / total_km, 1)
    else:
        wh_per_km = None
    vampire_penalty = 0
    if vampire_rows:
        total_drain = sum(float(r.get("drain") or 0) for r in vampire_rows)
        if total_drain > 15:
            vampire_penalty = 2
    if wh_per_km is None:
        score = None
        comment = "数据不足，无法评分"
    else:
        eff_penalty = max(0, int((wh_per_km - 150) / 10))
        speed_penalty = 2 if max_speed > 130 else 0
        score = max(0, min(100, 100 - eff_penalty - speed_penalty - vampire_penalty))
        if score >= 95:
            comment = "温柔如水的黄金右脚，堪称完美司机"
        elif score >= 85:
            comment = "省电小能手，继续保持哦"
        elif score >= 70:
            comment = "日常通勤表现良好，偶尔小飙一下"
        elif score >= 50:
            comment = "驾驶习惯偏激烈，建议佛系一点"
        else:
            comment = "随时准备起飞的火箭领航员，已脱离地球引力"

    return {
        "year": year,
        "month": month,
        "label": label,
        "km": round(total_km, 1),
        "trips": trip_count,
        "kwh": round(total_kwh, 1),
        "cost": round(total_cost, 2),
        "wh_per_km": wh_per_km,
        "score": score,
        "comment": comment,
        "duration_hours": round(total_min / 60.0, 1),
        "charge_count": charge_count,
        "kwh_estimated": kwh_estimated,
        "cost_estimated": cost_estimated,
    }


def _card_distance(km) -> str:
    if km is None:
        return "N/A"
    return _format_distance(float(km))


def _card_temp(c) -> str:
    if c is None:
        return "N/A"
    return f"{round(c)}°C" if USE_METRIC_UNITS else f"{_c_to_f(c)}°F"


def _card_speed(kmh) -> str:
    if kmh is None:
        return "N/A"
    if USE_METRIC_UNITS:
        return f"{round(kmh)} km/h"
    return f"{round(kmh * 0.621371)} mph"


def _card_cost(value) -> str:
    v = float(value or 0)
    return f"¥{v:.2f}" if USE_METRIC_UNITS else f"${v:.2f}"


def _share_card_content(
    card_type: str, data: dict, hide_endpoint: bool
) -> tuple[str, list[str]]:
    """Build (title, lines) for a share card; shared by Markdown and SVG."""
    if card_type == "drive":
        d = data.get("drive") or {}
        start_loc = d.get("start_location") or "?"
        end_loc = "终点已隐藏" if hide_endpoint else (d.get("end_location") or "?")
        lines = [
            f"日期：{d.get('start') or 'N/A'}",
            f"路线：{start_loc} → {end_loc}",
            f"距离：{_card_distance(d.get('distance_km'))}",
            f"时长：{d.get('duration_min') if d.get('duration_min') is not None else 'N/A'} 分钟",
        ]
        energy_kwh = data.get("energy_estimated_kwh")
        dist = d.get("distance_km")
        if dist is not None and float(dist) > 0:
            if energy_kwh is not None:
                lines.append(f"能耗：{_format_efficiency(float(energy_kwh), float(dist))}")
            elif data.get("wh_per_km") is not None:
                lines.append(f"能耗：{data['wh_per_km']} Wh/km")
        lines.append(f"车外温度：{_card_temp(d.get('outside_temp_avg_c'))}")
        if d.get("speed_max_kmh") is not None:
            lines.append(f"最高时速：{_card_speed(d.get('speed_max_kmh'))}")
        if data.get("elevation_gain_m") is not None or data.get("elevation_loss_m") is not None:
            gain = data.get("elevation_gain_m") or 0
            loss = data.get("elevation_loss_m") or 0
            lines.append(f"海拔爬升/下降：{gain} m / {loss} m")
        if data.get("max_regen_kw"):
            lines.append(f"最大动能回收：{data['max_regen_kw']} kW")
        return "🚗 行程分享", lines

    if card_type == "annual":
        if "summary" not in data:
            return "📅 年度回顾", [data.get("note") or "No data."]
        s = data.get("summary") or {}
        ex = data.get("extremes") or {}
        year = data.get("year")
        title = f"📅 我的 {year} 年度回顾"
        drive_kwh = s.get("drive_kwh")
        total_km = s.get("total_km")
        eff_text = (
            _format_efficiency(float(drive_kwh), float(total_km))
            if drive_kwh is not None and total_km and float(total_km) > 0
            else "N/A"
        )
        lines = [
            f"总行驶：{_card_distance(total_km)} · {s.get('trips', 0)} 次行程 · "
            f"{s.get('active_days', 0)} 个活跃日",
            f"平均能耗：{eff_text}",
            f"充电：{s.get('charge_sessions', 0)} 次 · {s.get('charge_kwh', 0)} kWh · "
            f"{_card_cost(s.get('charge_cost'))}",
        ]
        if ex.get("longest_drive_km") is not None:
            lines.append(f"单次最远：{_card_distance(ex['longest_drive_km'])}")
        lines.append(
            f"最冷 / 最热出行：{_card_temp(ex.get('coldest_drive_c'))} / "
            f"{_card_temp(ex.get('hottest_drive_c'))}"
        )
        tops = data.get("top_destinations") or []
        if tops:
            if hide_endpoint:
                lines.append("Top 地点：地点已隐藏")
            else:
                lines.append("Top 地点：" + "、".join(
                    f"{t.get('name')} ({t.get('visits')})" for t in tops[:3]))
        return title, lines

    if card_type == "monthly":
        label = data.get("label") or f"{data.get('year')}-{int(data.get('month') or 1):02d}"
        eff_text = (
            _format_efficiency(float(data["wh_per_km"]) / 1000.0, 1.0)
            if data.get("wh_per_km") is not None else "N/A"
        )
        score_text = f"{data.get('score')}/100" if data.get("score") is not None else "数据不足"
        lines = [
            f"里程：{_card_distance(data.get('km'))} · {data.get('trips', 0)} 次行程",
            f"充电：{data.get('kwh', 0)} kWh · {_card_cost(data.get('cost'))}",
            f"平均能耗：{eff_text}",
            f"综合评分：{score_text}",
        ]
        if data.get("comment"):
            lines.append(f"点评：{data['comment']}")
        return f"📊 {label} 月度报告", lines

    if card_type == "charge":
        c = data.get("charge") or {}
        loc = "位置已隐藏" if hide_endpoint else (c.get("location") or "Unknown")
        lines = [
            f"时间：{c.get('date') or 'N/A'}",
            f"地点：{loc}",
            f"SOC：{c.get('start_soc')}% → {c.get('end_soc')}%",
            f"充入：{c.get('kwh_added', 0)} kWh",
        ]
        if data.get("peak_power_kw") is not None:
            lines.append(f"峰值功率：{data['peak_power_kw']} kW")
        if data.get("time_10_80_min") is not None:
            lines.append(f"10-80% 用时：{data['time_10_80_min']} 分钟")
        if c.get("cost") is not None:
            lines.append(f"费用：{_card_cost(c.get('cost'))}")
        return "⚡ 充电分享", lines

    if card_type == "city":
        totals = data.get("totals") or {}
        lines = [
            f"点亮城市：{totals.get('cities', 0)} · 省份：{totals.get('states', 0)} · "
            f"国家：{totals.get('countries', 0)}"
        ]
        cities = data.get("cities") or []
        if cities:
            if hide_endpoint:
                lines.append("Top 城市：地点已隐藏")
            else:
                lines.append("Top 城市：" + "、".join(
                    f"{c.get('city')} ({c.get('visits')})" for c in cities[:5]))
        return "🌍 城市足迹", lines

    # records
    records = [r for r in (data.get("records") or []) if r.get("value") is not None][:6]
    lines = []
    for r in records:
        unit = r.get("unit") or ""
        val = r.get("value")
        if unit == "km":
            val_str = _card_distance(val)
        elif unit == "°C":
            val_str = _card_temp(val)
        elif unit == "km/h":
            val_str = _card_speed(val)
        elif unit == "m":
            val_str = f"{val} m" if USE_METRIC_UNITS else f"{round(float(val) * 3.28084)} ft"
        else:
            val_str = f"{val} {unit}".strip()
        suffix = f"（{r.get('date')}）" if r.get("date") else ""
        lines.append(f"{r.get('title')}：{val_str}{suffix}")
    if not lines:
        lines.append(data.get("note") or "No records.")
    return f"🏆 名人堂 ({data.get('period') or 'all_time'})", lines


def _render_share_markdown(card_type: str, data: dict, hide_endpoint: bool) -> str:
    title, lines = _share_card_content(card_type, data, hide_endpoint)
    parts = [f"# {title}", ""]
    parts.extend(f"- {ln}" for ln in lines)
    parts.extend(["", "*Generated by TeslaMate MCP*"])
    return "\n".join(parts)


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
               for ch in text)


def _wrap_svg_line(text: str, max_units: int = 44) -> list[str]:
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    width = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if current and width + w > max_units:
            lines.append(current)
            current = ""
            width = 0
        current += ch
        width += w
    if current:
        lines.append(current)
    return lines or [""]


def _render_share_svg(card_type: str, data: dict, hide_endpoint: bool) -> str:
    title, lines = _share_card_content(card_type, data, hide_endpoint)
    body_lines: list[str] = []
    for ln in lines:
        body_lines.extend(_wrap_svg_line(ln, 44))
    max_body_lines = 13
    if len(body_lines) > max_body_lines:
        body_lines = body_lines[:max_body_lines]
        body_lines[-1] = (body_lines[-1][:-1] + "…") if body_lines[-1] else "…"
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800" '
        'viewBox="0 0 600 800">',
        '<rect width="600" height="800" rx="24" fill="#0f172a"/>',
        '<rect x="24" y="24" width="552" height="752" rx="18" fill="#111c33" '
        'stroke="#334155" stroke-width="2"/>',
        f'<text x="48" y="96" font-family="Helvetica, Arial, sans-serif" '
        f'font-size="32" font-weight="700" fill="#f8fafc">{_escape_xml(title)}</text>',
    ]
    y = 160
    for ln in body_lines:
        parts.append(
            f'<text x="48" y="{y}" font-family="Helvetica, Arial, sans-serif" '
            f'font-size="20" fill="#cbd5e1">{_escape_xml(ln)}</text>'
        )
        y += 44
    parts.append(
        '<text x="48" y="744" font-family="Helvetica, Arial, sans-serif" '
        'font-size="14" fill="#64748b">Generated by TeslaMate MCP</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


@mcp.tool()
async def generate_share_card(
    card_type: str = "drive",
    format: str = "markdown",
    year: int | None = None,
    month: str | None = None,
    drive_id: int | None = None,
    charge_id: int | None = None,
    hide_endpoint: bool = False,
    car_id: int | None = None,
) -> str:
    """Render a shareable Markdown or SVG card from existing analytics data.

    Args:
        card_type: One of drive, annual, monthly, charge, city, records
        format: "markdown" or "svg"
        year: Calendar year (annual, records) or fallback year for monthly
        month: "YYYY-MM" for monthly cards
        drive_id: Drive ID for drive card (default: latest drive)
        charge_id: Charging session ID for charge card (default: latest)
        hide_endpoint: Hide destination names/locations in the card
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] generate_share_card called: card_type={card_type} format={format}")
    allowed_types = ("drive", "annual", "monthly", "charge", "city", "records")
    if card_type not in allowed_types:
        return f"❌ card_type must be one of: {', '.join(allowed_types)}"
    if format not in ("markdown", "svg"):
        return "❌ format must be 'markdown' or 'svg'"
    effective_car_id = _effective_car_id(car_id)
    now_local = _utcnow().astimezone(USER_TZ)

    if card_type == "drive":
        data = await _drive_detail_data(effective_car_id, drive_id)
        if data is None:
            return f"❌ Drive {drive_id} not found for this car."
    elif card_type == "charge":
        data = await _charging_curve_data(effective_car_id, charge_id, 0)
        if data is None:
            return f"❌ Charging session {charge_id} not found for this car."
    elif card_type == "annual":
        target_year = now_local.year if year is None else year
        if isinstance(target_year, bool) or not isinstance(target_year, int) \
                or target_year < 2000 or target_year > 2100:
            return "❌ year must be between 2000 and 2100"
        data = await _annual_review_data(effective_car_id, target_year)
        if "summary" not in data:
            return f"❌ {data.get('note') or 'No annual data.'}"
    elif card_type == "monthly":
        if month is not None:
            if (not isinstance(month, str) or len(month) != 7 or month[4] != "-"
                    or not month[:4].isdigit() or not month[5:].isdigit()):
                return (
                    f"❌ Invalid month format: '{month}'. Use 'YYYY-MM' "
                    "(e.g., '2026-03')"
                )
            y_i, m_i = int(month[:4]), int(month[5:])
            if m_i < 1 or m_i > 12:
                return "❌ month must be between 1 and 12"
            if y_i < 2000 or y_i > 2100:
                return "❌ year must be between 2000 and 2100"
        else:
            y_i = now_local.year if year is None else year
            if isinstance(y_i, bool) or not isinstance(y_i, int) \
                    or y_i < 2000 or y_i > 2100:
                return "❌ year must be between 2000 and 2100"
            m_i = now_local.month
        data = await _monthly_card_data(effective_car_id, y_i, m_i)
        if "score" not in data:
            return f"❌ {data.get('note') or 'No monthly data.'}"
    elif card_type == "city":
        data = await _city_footprint_data(effective_car_id, 10)
        if not data.get("cities"):
            return f"❌ {data.get('note') or 'No city data.'}"
    else:
        if year is not None and (
                isinstance(year, bool) or not isinstance(year, int)
                or year < 2000 or year > 2100):
            return "❌ year must be between 2000 and 2100"
        data = await _records_book_data(effective_car_id, year)

    if format == "markdown":
        return _render_share_markdown(card_type, data, hide_endpoint)
    return _render_share_svg(card_type, data, hide_endpoint)


# -- v1.5.1 Owner Tools: shared loaders & personal energy model -------------------
#
# The v1.5.1 tools share one idea: predict consumption from the owner's OWN
# drives. "Ratio" below always means ideal-range km consumed per km driven, so
# range maths works even before TESLA_CAR_PARAMS is configured; kWh figures
# additionally need the configured kwh_per_km.

_VEHICLE_MASS_KG = 2000.0       # car + occupants, only used for climbing energy
_CLIMB_EFFICIENCY = 0.9         # battery -> potential energy
_DESCENT_RECOVERY = 0.7         # potential energy -> battery via regen


async def _query_optional_column(sql: str, column: str, fallback: str, params: tuple) -> list[dict]:
    """Run sql, swapping `column` for `fallback` on databases that lack it."""
    try:
        return await _query_async(sql, params)
    except psycopg2.Error as exc:
        if getattr(exc, "pgcode", None) != "42703":
            raise
        return await _query_async(sql.replace(column, fallback), params)


async def _life_drives(car_id: int, start: datetime | None = None,
                       end: datetime | None = None) -> list[dict]:
    """Completed drives, oldest first, with arrival battery/elevation/address."""
    rows = await _query_optional_column(
        f"""
        /* v16:life_drives */
        SELECT d.id, d.start_date, d.end_date, d.distance, d.duration_min,
               d.start_ideal_range_km, d.end_ideal_range_km,
               d.outside_temp_avg, d.end_address_id, d.ascent,
               ep.battery_level AS end_battery, ep.elevation AS end_elevation,
               COALESCE(gf.name, a.name, SPLIT_PART(a.display_name, ',', 1)) AS end_place,
               a.city AS end_city, a.state AS end_state
        FROM drives d
        LEFT JOIN positions ep ON ep.id = d.end_position_id
        LEFT JOIN addresses a ON a.id = d.end_address_id
        LEFT JOIN geofences gf ON gf.id = d.end_geofence_id
        WHERE d.car_id = %s AND d.end_date IS NOT NULL
          AND d.start_date >= %s AND d.start_date < %s
        ORDER BY d.start_date DESC
        {_limit_sql(LIMIT_LIFE_DRIVES)}
        """,
        "d.ascent", "NULL::int AS ascent",
        (car_id, (start or datetime(2000, 1, 1, tzinfo=timezone.utc)).isoformat(),
         (end or _utcnow()).isoformat()),
    )
    return rows[::-1]


async def _life_charges(car_id: int, start: datetime | None = None,
                        end: datetime | None = None) -> list[dict]:
    """Completed charging sessions, oldest first."""
    return await _query_async(
        """
        /* v16:life_charges */
        SELECT cp.id, cp.start_date, cp.end_date, cp.duration_min,
               cp.start_battery_level, cp.end_battery_level,
               cp.charge_energy_added, cp.cost, cp.address_id,
               COALESCE(gf.name, a.name, SPLIT_PART(a.display_name, ',', 1)) AS place
        FROM charging_processes cp
        LEFT JOIN geofences gf ON gf.id = cp.geofence_id
        LEFT JOIN addresses a ON a.id = cp.address_id
        WHERE cp.car_id = %s AND cp.end_date IS NOT NULL
          AND cp.start_date >= %s AND cp.start_date < %s
        ORDER BY cp.start_date ASC
        """,
        (car_id, (start or datetime(2000, 1, 1, tzinfo=timezone.utc)).isoformat(),
         (end or _utcnow()).isoformat()),
    )


def _local(raw) -> datetime | None:
    """DB timestamp -> aware datetime in USER_TZ."""
    dt = _coerce_dt(raw)
    return dt.astimezone(USER_TZ) if dt else None


def _lift_kwh(dh_m: float) -> float:
    """Battery energy for a net elevation change (negative when descending)."""
    kwh = _VEHICLE_MASS_KG * 9.81 * dh_m / 3.6e6
    return kwh / _CLIMB_EFFICIENCY if dh_m > 0 else kwh * _DESCENT_RECOVERY


async def _energy_sample_rows(car_id: int, start: datetime, end: datetime) -> list[dict]:
    return await _query_async(
        f"""
        /* v16:energy_samples */
        SELECT d.id, d.start_date, d.distance, d.duration_min,
               d.start_ideal_range_km, d.end_ideal_range_km, d.outside_temp_avg,
               d.start_address_id, d.end_address_id,
               sp.elevation AS start_elevation, ep.elevation AS end_elevation
        FROM drives d
        LEFT JOIN positions sp ON sp.id = d.start_position_id
        LEFT JOIN positions ep ON ep.id = d.end_position_id
        WHERE d.car_id = %s AND d.end_date IS NOT NULL
          AND d.start_date >= %s AND d.start_date < %s
          AND d.distance >= 2 AND d.duration_min > 0
          AND d.start_ideal_range_km > d.end_ideal_range_km
        ORDER BY d.start_date DESC
        {_limit_sql(LIMIT_ENERGY_SAMPLES)}
        """,
        (car_id, start.isoformat(), end.isoformat()),
    )


def _prepare_energy_samples(rows: list[dict], kwh_per_km: float) -> list[dict]:
    """Normalise drives into {km, ratio, flat, temp, speed, dh} samples.

    `flat` is the ratio with the net elevation change removed, so a commute up
    a mountain does not distort the temperature/speed model.
    """
    out = []
    for r in rows:
        km = float(r.get("distance") or 0)
        minutes = float(r.get("duration_min") or 0)
        start_r, end_r = r.get("start_ideal_range_km"), r.get("end_ideal_range_km")
        if km <= 0 or minutes <= 0 or start_r is None or end_r is None:
            continue
        ratio = (float(start_r) - float(end_r)) / km
        if not 0.2 <= ratio <= 4.0:
            continue  # BMS recalibration or a broken record
        dh = None
        if r.get("start_elevation") is not None and r.get("end_elevation") is not None:
            dh = float(r["end_elevation"]) - float(r["start_elevation"])
        flat = ratio
        if dh is not None and kwh_per_km > 0:
            flat = max(0.1, ratio - _lift_kwh(dh) / kwh_per_km / km)
        temp = r.get("outside_temp_avg")
        out.append({
            "id": r.get("id"), "start": _coerce_dt(r.get("start_date")),
            "km": km, "ratio": ratio, "flat": flat, "dh": dh,
            "temp": float(temp) if temp is not None else None,
            "speed": km / (minutes / 60.0),
            "route": (r.get("start_address_id"), r.get("end_address_id")),
        })
    return out


def _predict_ratio(samples: list[dict], temp: float | None, speed: float | None) -> dict | None:
    """Kernel-weighted consumption at a given temperature and average speed.

    Starts with a narrow window around the requested conditions and widens it
    until enough similar kilometres are found. Returns mean, spread and a
    confidence label, or None without any samples.
    """
    if not samples:
        return None
    for widen, label in ((1.0, "high"), (2.0, "medium"), (4.0, "low"), (None, "low")):
        weights = []
        for s in samples:
            w = s["km"]
            if widen is not None:
                if temp is not None:
                    w *= (math.exp(-0.5 * ((s["temp"] - temp) / (4.0 * widen)) ** 2)
                          if s["temp"] is not None else 0.1)
                if speed is not None:
                    w *= math.exp(-0.5 * ((s["speed"] - speed) / (10.0 * widen)) ** 2)
            weights.append(w)
        total = sum(weights)
        if widen is None or total >= 150:
            break
    mean = sum(w * s["flat"] for w, s in zip(weights, samples)) / total
    var = sum(w * (s["flat"] - mean) ** 2 for w, s in zip(weights, samples)) / total
    return {"ratio": mean, "std": math.sqrt(var), "similar_km": total, "confidence": label}


# -- v1.5.1 Trip feasibility ------------------------------------------------------


def _wgs84_to_gcj02(lat: float, lon: float) -> tuple[float, float]:
    """Inverse of gcj02_to_wgs84, accurate to a few metres."""
    if _gcj02_out_of_china(lat, lon):
        return lat, lon
    back_lat, back_lon = gcj02_to_wgs84(lat, lon)
    return 2 * lat - back_lat, 2 * lon - back_lon


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


async def _resolve_destination(query: str, car_id: int) -> tuple[float, float, str] | None:
    """Visited addresses -> geocode cache -> AMAP -> Nominatim. None if not found."""
    like = f"%{query}%"
    hit = await _query_one_async(
        """
        /* v16:resolve_destination */
        SELECT a.latitude, a.longitude, COALESCE(a.name, a.display_name) AS label
        FROM addresses a
        LEFT JOIN (
            SELECT end_address_id AS addr_id, COUNT(*) AS visits
            FROM drives WHERE car_id = %s AND end_address_id IS NOT NULL
            GROUP BY end_address_id
        ) v ON v.addr_id = a.id
        WHERE a.name ILIKE %s OR a.display_name ILIKE %s OR a.city ILIKE %s
        ORDER BY (CASE WHEN a.name ILIKE %s THEN 0
                       WHEN a.display_name ILIKE %s THEN 1 ELSE 2 END),
                 COALESCE(v.visits, 0) DESC, a.id DESC
        LIMIT 1
        """,
        (car_id, like, like, like, like, like),
    )
    if hit and hit.get("latitude") is not None and hit.get("longitude") is not None:
        label = str(hit.get("label") or query).split(",")[0].strip()
        return float(hit["latitude"]), float(hit["longitude"]), label
    cached = _geocode_cache_get(query)
    if cached is not None:
        return cached
    found = await _amap_geocode(query)
    if found is None:
        try:
            resp = await _get_http_client(timeout=10.0).get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": query, "format": "json", "limit": "1"},
                headers={"User-Agent": "teslamate-mcp/1.0 (https://github.com/6547709/teslamate-mcp)"},
            )
            resp.raise_for_status()
            results = resp.json()
            if results:
                found = (float(results[0]["lat"]), float(results[0]["lon"]),
                         str(results[0].get("display_name", query)).split(",")[0])
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            _log.warning(f"[GEOCODE] Nominatim failed: {type(e).__name__}")
    if found is not None:
        _geocode_cache_put(query, *found)
    return found


async def _amap_driving_route(lat1: float, lon1: float, lat2: float, lon2: float) -> dict | None:
    """Real driving distance, time and tolls from AMAP; None when unavailable."""
    if not AMAP_GEOCODE_ENABLED:
        return None
    o_lat, o_lon = _wgs84_to_gcj02(lat1, lon1)
    d_lat, d_lon = _wgs84_to_gcj02(lat2, lon2)
    try:
        resp = await _get_http_client(timeout=AMAP_TIMEOUT).get(
            AMAP_DRIVING_URL,
            params={"key": AMAP_API_KEY, "extensions": "base", "output": "json",
                    "origin": f"{o_lon:.6f},{o_lat:.6f}",
                    "destination": f"{d_lon:.6f},{d_lat:.6f}"},
        )
        resp.raise_for_status()
        data = resp.json()
        if str(data.get("status")) != "1":
            _log.warning(f"[ROUTE] AMAP error: {data.get('info')}")
            return None
        path = data["route"]["paths"][0]
        km, minutes = float(path["distance"]) / 1000.0, float(path["duration"]) / 60.0
        if km <= 0 or minutes <= 0:
            return None
        tolls = path.get("tolls")
        return {"km": km, "minutes": minutes,
                "tolls": float(tolls) if tolls not in (None, "", []) else None}
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as e:
        # Never log the exception text: its URL contains the API key.
        _log.warning(f"[ROUTE] AMAP request failed: {type(e).__name__}")
        return None


async def _elevation_pair(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float] | None:
    """Ground elevation of two points via Open-Meteo (only if it is the active provider)."""
    if _weather_provider() != "open-meteo":
        return None
    data = await _openmeteo_get(OPEN_METEO_ELEVATION_URL, {
        "latitude": f"{lat1:.4f},{lat2:.4f}", "longitude": f"{lon1:.4f},{lon2:.4f}",
    })
    try:
        a, b = data["elevation"]
        return float(a), float(b)
    except (TypeError, KeyError, ValueError):
        return None


def _float_or_none(v) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _calc_trip_feasibility(soc: float, km_per_pct: float, distance_km: float, ratio: float,
                           std: float, lift_range_km: float, reserve: float) -> dict:
    """Turn a consumption prediction into arrival charge and a recommendation.

    The cautious case adds one standard deviation of the owner's own spread.
    """
    need = max(0.0, (ratio * distance_km + lift_range_km) / km_per_pct)
    need_cautious = max(need, ((ratio + std) * distance_km + lift_range_km) / km_per_pct)
    arrival, arrival_cautious = soc - need, soc - need_cautious
    depart = math.ceil(need_cautious + reserve)
    stops = 0
    if arrival_cautious >= reserve:
        verdict = "go"
    elif depart > 100:
        verdict = "charge_en_route"
        # Leave at 90%, then hop between the reserve and 80%.
        hop = max(10.0, 80.0 - reserve)
        stops = max(1, math.ceil((need_cautious - (90.0 - reserve)) / hop))
    elif arrival >= reserve:
        verdict = "tight"
    else:
        verdict = "charge_first"
    return {
        "verdict": verdict,
        "battery_needed_pct": round(need, 1),
        "battery_needed_cautious_pct": round(need_cautious, 1),
        "arrival_battery_pct": round(arrival, 1),
        "arrival_battery_cautious_pct": round(arrival_cautious, 1),
        "recommended_departure_pct": min(depart, 100),
        "charging_stops": stops,
    }


@mcp.tool()
async def tesla_trip_feasibility(
    destination: str,
    start_battery_pct: float | None = None,
    reserve_pct: float = 10,
    round_trip: bool = False,
    outside_temp_c: float | None = None,
    car_id: int | None = None,
) -> str:
    """Can I make it? Predict arrival battery for a trip and the charge level to leave with.

    Uses the owner's own consumption at similar temperature and speed, current
    weather, elevation difference and (with AMAP_API_KEY) the real driving
    route with tolls. JSON numeric fields are canonical metric.

    Args:
        destination: City, address or place name (e.g. "杭州西湖")
        start_battery_pct: Battery at departure (default: current level)
        reserve_pct: Battery to keep on arrival, 0-50 (default: 10)
        round_trip: Plan there and back without charging (default: False)
        outside_temp_c: Override the temperature, e.g. for a trip tomorrow
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_trip_feasibility called")
    destination = (destination or "").strip()
    if len(destination) < TRIP_COST_MIN_QUERY_LEN:
        return "❌ 请提供更具体的目的地，例如「杭州西湖」。"
    if not 0 <= reserve_pct <= 50:
        return "❌ reserve_pct must be between 0 and 50"
    if start_battery_pct is not None and not 1 <= start_battery_pct <= 100:
        return "❌ start_battery_pct must be between 1 and 100"
    cid = _effective_car_id(car_id)
    cfg = _get_car_config(cid)
    now = _utcnow()
    pos = await _query_one_async(
        """
        /* v16:latest_position */
        SELECT latitude, longitude, battery_level, ideal_battery_range_km, outside_temp, date
        FROM positions
        WHERE car_id = %s AND latitude IS NOT NULL AND longitude IS NOT NULL
          AND battery_level IS NOT NULL
        ORDER BY date DESC LIMIT 1
        """,
        (cid,),
    )
    if not pos:
        return "❌ 没有可用的车辆位置和电量数据。"
    pos = _overlay_charge_sample(pos, await _live_charge_sample(cid))
    dest = await _resolve_destination(destination, cid)
    if dest is None:
        return f"❌ 找不到目的地「{destination}」，请换一个更完整的地名。"

    lat1, lon1 = float(pos["latitude"]), float(pos["longitude"])
    lat2, lon2, dest_name = dest
    level = float(pos["battery_level"])
    ideal = _float_or_none(pos.get("ideal_battery_range_km"))
    if ideal and level >= 20:
        km_per_pct = ideal / level          # already reflects battery degradation
    elif cfg["kwh_per_km"] > 0:
        km_per_pct = cfg["range_km"] / 100.0
    else:
        return _check_car_config(cid) or "❌ 电量过低，无法推算每 1% 电量对应的续航。"

    wants_weather = outside_temp_c is None and _weather_provider() is not None

    async def _none():
        return None

    route, elevations, w_from, w_to, rows = await asyncio.gather(
        _amap_driving_route(lat1, lon1, lat2, lon2),
        _elevation_pair(lat1, lon1, lat2, lon2),
        _weather_now(lat1, lon1) if wants_weather else _none(),
        _weather_now(lat2, lon2) if wants_weather else _none(),
        _energy_sample_rows(cid, now - timedelta(days=365), now),
    )
    if route:
        one_way_km, minutes, tolls = route["km"], route["minutes"], route["tolls"]
        route_source = "amap"
    else:
        one_way_km = _haversine_km(lat1, lon1, lat2, lon2) * 1.3
        guess = 30.0 if one_way_km < 30 else 55.0 if one_way_km < 100 else 85.0
        minutes, tolls, route_source = one_way_km / guess * 60.0, None, "straight_line_x1.3"
    if one_way_km < 0.5:
        return f"📍 车已经在「{dest_name}」附近，不需要规划。"
    speed = one_way_km / (minutes / 60.0)

    temp, temp_source = outside_temp_c, "user"
    if temp is None:
        temps = [t for t in (_float_or_none((w or {}).get("temp")) for w in (w_from, w_to))
                 if t is not None]
        if temps:
            temp, temp_source = sum(temps) / len(temps), "weather"
        else:
            temp = _float_or_none(pos.get("outside_temp"))
            temp_source = "car_sensor" if temp is not None else None

    samples = _prepare_energy_samples(rows, cfg["kwh_per_km"])
    longer = [s for s in samples if s["km"] >= min(20.0, one_way_km / 3.0)]
    pred = _predict_ratio(longer if len(longer) >= 8 else samples, temp, speed)
    if pred is None:
        return "❌ 近一年没有足够的行程数据来推算能耗。"

    legs = 2 if round_trip else 1
    total_km = one_way_km * legs
    climb_m = elevations[1] - elevations[0] if elevations else None
    lift_kwh = 0.0
    if climb_m is not None:
        lift_kwh = _lift_kwh(climb_m) + (_lift_kwh(-climb_m) if round_trip else 0.0)
    lift_range = lift_kwh / cfg["kwh_per_km"] if cfg["kwh_per_km"] > 0 else 0.0
    soc = float(start_battery_pct) if start_battery_pct is not None else level
    calc = _calc_trip_feasibility(soc, km_per_pct, total_km, pred["ratio"], pred["std"],
                                  lift_range, float(reserve_pct))
    kwh = (calc["battery_needed_pct"] * km_per_pct * cfg["kwh_per_km"]
           if cfg["kwh_per_km"] > 0 else None)

    trip = "往返" if round_trip else "单程"
    head = {
        "go": f"✅ 能到。{trip}到「{dest_name}」约 {_format_distance(total_km)}，到达时约剩 "
              f"{calc['arrival_battery_pct']:.0f}%，保守估计 {calc['arrival_battery_cautious_pct']:.0f}%。",
        "tight": f"⚠️ 大概率能到，但余量偏紧。预计剩 {calc['arrival_battery_pct']:.0f}%，"
                 f"保守估计只有 {calc['arrival_battery_cautious_pct']:.0f}%，"
                 f"建议先充到 {calc['recommended_departure_pct']}%。",
        "charge_first": f"🔌 先充电再走。出发前建议充到 {calc['recommended_departure_pct']}%。",
        "charge_en_route": f"🛣️ 需要途中补电。即使保守地从 90% 出发，也要安排约 "
                           f"{calc['charging_stops']} 次快充。",
    }[calc["verdict"]]
    notes = []
    if route_source != "amap":
        notes.append("里程按直线距离 ×1.3 估算，配置 AMAP_API_KEY 后会使用真实路线。")
    if temp is None:
        notes.append("没有气温数据，能耗未按温度修正。")
    if climb_m is None:
        notes.append("没有海拔数据，未计入爬升。")
    if pred["confidence"] == "low":
        notes.append("你在相似温度和车速下的行程很少，预测误差可能较大。")
    return json.dumps({
        "summary": head,
        "destination": dest_name,
        "round_trip": round_trip,
        "start_battery_pct": soc,
        "reserve_pct": reserve_pct,
        **calc,
        "distance_km": round(total_km, 1),
        "drive_minutes": round(minutes * legs),
        "tolls": round(tolls * legs, 1) if tolls is not None else None,
        "energy_kwh": round(kwh, 1) if kwh is not None else None,
        "energy_cost": _format_cost(kwh) if kwh is not None else None,
        "conditions": {
            "outside_temp_c": round(temp, 1) if temp is not None else None,
            "temp_source": temp_source,
            "avg_speed_kmh": round(speed),
            "net_climb_m": round(climb_m) if climb_m is not None else None,
            "route_source": route_source,
        },
        "prediction": {
            "range_used_per_km": round(pred["ratio"], 2),
            "confidence": pred["confidence"],
            "similar_km": round(pred["similar_km"]),
        },
        "battery_as_of": _format_dt(pos.get("date")),
        "notes": notes,
    }, ensure_ascii=False, indent=2)


# -- v1.5.1 Achievement wall ------------------------------------------------------


def _reach_sum(events: list[tuple[datetime, float]], target: float) -> tuple[float, datetime | None]:
    """Cumulative progress and the moment it crossed target."""
    total, when = 0.0, None
    for dt, v in events:
        total += v
        if when is None and total >= target:
            when = dt
    return total, when


def _reach_max(events: list[tuple[datetime, float]], target: float) -> tuple[float | None, datetime | None]:
    """Best single value and the first moment one reached target."""
    best, when = None, None
    for dt, v in events:
        best = v if best is None else max(best, v)
        if when is None and v >= target:
            when = dt
    return best, when


def _reach_min(events: list[tuple[datetime, float]], target: float) -> tuple[float | None, datetime | None]:
    """Lowest single value and the first moment one dropped to target."""
    best, when = None, None
    for dt, v in events:
        best = v if best is None else min(best, v)
        if when is None and v <= target:
            when = dt
    return best, when


def _first_seen(events: list[tuple[datetime, object]]) -> list[tuple[datetime, float]]:
    """(time, 1) each time a new distinct key appears."""
    seen, out = set(), []
    for dt, key in events:
        if key not in (None, "") and key not in seen:
            seen.add(key)
            out.append((dt, 1.0))
    return out


def _run_lengths(days: list[tuple[date, datetime, bool]], calendar: bool) -> list[tuple[datetime, float]]:
    """Length of the current streak after each day; calendar=True needs adjacent dates."""
    out, run, prev = [], 0, None
    for d, dt, ok in days:
        adjacent = prev is not None and d == prev + timedelta(days=1)
        run = (run + 1 if (adjacent or not calendar) else 1) if ok else 0
        prev = d
        out.append((dt, float(run)))
    return out


def _calc_achievement_wall(drives: list[dict], charges: list[dict],
                           updates: list[dict], kwh_per_km: float) -> list[dict]:
    """Evaluate every achievement from full history. Rows must be oldest first."""
    D = []
    for r in drives:
        start, end = _local(r.get("start_date")), _local(r.get("end_date"))
        if start is None or end is None:
            continue
        km = float(r.get("distance") or 0)
        kwh = _drive_kwh(r, kwh_per_km)
        D.append({**r, "start": start, "end": end, "km": km,
                  "wh": kwh * 1000 / km if kwh is not None and kwh > 0 and km >= 1 else None})
    C = [{**r, "start": _local(r.get("start_date")), "end": _local(r.get("end_date"))}
         for r in charges]
    C = [c for c in C if c["start"] and c["end"]]

    by_day: dict[date, dict] = {}
    for d in D:
        e = by_day.setdefault(d["start"].date(), {"km": 0.0, "trips": 0, "kwh": 0.0, "kwh_km": 0.0, "end": d["end"]})
        e["km"] += d["km"]
        e["trips"] += 1
        e["end"] = d["end"]
        if d["wh"] is not None:
            e["kwh"] += d["wh"] * d["km"] / 1000
            e["kwh_km"] += d["km"]
    days = sorted(by_day.items())

    visits: dict = defaultdict(int)
    for d in D:
        if d.get("end_address_id") is not None:
            visits[d["end_address_id"]] += 1
    home = max(visits, key=visits.get) if visits else None

    # Distance covered between two consecutive charges.
    legs, run_km, ci = [], 0.0, 0
    for d in D:
        while ci < len(C) and C[ci]["start"] <= d["start"]:
            run_km, ci = 0.0, ci + 1
        run_km += d["km"]
        legs.append((d["end"], run_km))

    km_ev = [(d["end"], d["km"]) for d in D]
    temps = [(d["end"], float(d["outside_temp_avg"])) for d in D
             if d.get("outside_temp_avg") is not None and d["km"] >= 10]
    span, lo, hi = [], None, None
    for dt, t in temps:
        lo, hi = (t if lo is None else min(lo, t)), (t if hi is None else max(hi, t))
        span.append((dt, hi - lo))
    ascents = [(d["end"], float(d["ascent"])) for d in D if d.get("ascent") is not None]
    elevations = [(d["end"], float(d["end_elevation"])) for d in D
                  if d.get("end_elevation") is not None and -500 <= float(d["end_elevation"]) <= 6000]
    arrivals = [(d["end"], float(d["end_battery"])) for d in D if d.get("end_battery") is not None]
    home_arrivals = [(d["end"], float(d["end_battery"])) for d in D
                     if d.get("end_battery") is not None and home is not None
                     and d.get("end_address_id") == home]
    eco_days = _run_lengths(
        [(day, e["end"], e["kwh"] * 1000 / e["kwh_km"] < 150) for day, e in days if e["kwh_km"] >= 5],
        calendar=False)
    frugal = [(d["end"], d["wh"]) for d in D if d["wh"] is not None and d["km"] >= 50]
    kwh_ev = [(c["end"], float(c.get("charge_energy_added") or 0)) for c in C]

    def count(pred) -> list[tuple[datetime, float]]:
        return [(d["end"], 1.0) for d in D if pred(d)]

    def crosses_new_year(d) -> bool:
        return d["end"].year > d["start"].year

    day_km = [(e["end"], e["km"]) for _, e in days]
    day_trips = [(e["end"], float(e["trips"])) for _, e in days]
    S, M, L = _reach_sum, _reach_max, _reach_min
    # (id, title, description, category, rarity, method, events, target, unit)
    spec = [
        ("km_1k", "初出茅庐", "累计行驶 1,000 公里", "里程", "common", S, km_ev, 1000, "km"),
        ("km_10k", "万里起步", "累计行驶 10,000 公里", "里程", "common", S, km_ev, 10000, "km"),
        ("km_equator", "绕地球一圈", "累计行驶 40,075 公里", "里程", "rare", S, km_ev, 40075, "km"),
        ("km_100k", "十万公里俱乐部", "累计行驶 100,000 公里", "里程", "epic", S, km_ev, 100000, "km"),
        ("km_moon", "开到月球", "累计行驶 384,400 公里", "里程", "legendary", S, km_ev, 384400, "km"),
        ("drive_200", "说走就走", "单次行程达到 200 公里", "里程", "common", M, km_ev, 200, "km"),
        ("day_500", "千里走单骑", "一天开满 500 公里", "里程", "rare", M, day_km, 500, "km"),
        ("one_charge_400", "一口气", "两次充电之间跑了 400 公里", "里程", "rare", M, legs, 400, "km"),
        ("climb_everest", "登顶珠峰", "累计爬升 8,849 米", "山川", "common", S, ascents, 8849, "m"),
        ("climb_everest_10", "喜马拉雅常客", "累计爬升 10 座珠峰", "山川", "epic", S, ascents, 88490, "m"),
        ("altitude_3000", "高原来客", "把车停在海拔 3,000 米以上", "山川", "epic", M, elevations, 3000, "m"),
        ("cold_10", "冰雪勇士", "零下 10 度行驶 10 公里以上", "天气", "rare", L, temps, -10, "°C"),
        ("hot_38", "火焰山", "38 度高温行驶 10 公里以上", "天气", "rare", M, temps, 38, "°C"),
        ("temp_span_40", "冰与火之歌", "经历过的气温跨度达到 40 度", "天气", "epic", M, span, 40, "°C"),
        ("arrive_5", "压线到达", "到达时电量不超过 5%", "电量", "rare", L, arrivals, 5, "%"),
        ("home_1", "刚好剩 1%", "回到家时电量不超过 1%", "电量", "legendary", L, home_arrivals, 1, "%"),
        ("eco_streak_7", "黄金右脚", "连续 7 个出行日平均能耗低于 150 Wh/km", "节能", "rare", M, eco_days, 7, "天"),
        ("eco_50_120", "滑行大师", "50 公里以上的行程能耗不超过 120 Wh/km", "节能", "epic", L, frugal, 120, "Wh/km"),
        ("streak_30", "风雨无阻", "连续 30 天都开车", "习惯", "rare", M,
         _run_lengths([(day, e["end"], True) for day, e in days], calendar=True), 30, "天"),
        ("night_20", "午夜幽灵", "凌晨 0 点到 5 点出发 20 次", "习惯", "rare", S,
         count(lambda d: d["start"].hour < 5), 20, "次"),
        ("early_30", "早起的鸟", "清晨 5 点到 7 点出发 30 次", "习惯", "common", S,
         count(lambda d: 5 <= d["start"].hour < 7), 30, "次"),
        ("weekend_10", "周末逃跑计划", "周末开出 100 公里以上的行程 10 次", "习惯", "rare", S,
         count(lambda d: d["start"].weekday() >= 5 and d["km"] >= 100), 10, "次"),
        ("day_trips_8", "停不下来的陀螺", "一天出行 8 次", "习惯", "rare", M, day_trips, 8, "次"),
        ("new_year", "在路上跨年", "开着车跨过新年零点", "彩蛋", "legendary", S, count(crosses_new_year), 1, "次"),
        ("leap_day", "四年一遇", "在 2 月 29 日开过车", "彩蛋", "epic", S,
         count(lambda d: (d["start"].month, d["start"].day) == (2, 29)), 1, "次"),
        ("city_10", "城市漫游者", "到过 10 座城市", "探索", "common", S,
         _first_seen([(d["end"], d.get("end_city")) for d in D]), 10, "座"),
        ("city_50", "城市收藏家", "到过 50 座城市", "探索", "epic", S,
         _first_seen([(d["end"], d.get("end_city")) for d in D]), 50, "座"),
        ("province_10", "点亮十省", "到过 10 个省级地区", "探索", "epic", S,
         _first_seen([(d["end"], d.get("end_state") or d.get("end_city")) for d in D]), 10, "个"),
        ("province_20", "半壁江山", "到过 20 个省级地区", "探索", "legendary", S,
         _first_seen([(d["end"], d.get("end_state") or d.get("end_city")) for d in D]), 20, "个"),
        ("places_100", "百地巡游", "到过 100 个不同的地点", "探索", "rare", S,
         _first_seen([(d["end"], d.get("end_address_id")) for d in D]), 100, "个"),
        ("charge_100", "百充不厌", "累计充电 100 次", "充电", "common", S, [(c["end"], 1.0) for c in C], 100, "次"),
        ("kwh_1000", "一度电都不浪费", "累计充入 1,000 kWh", "充电", "common", S, kwh_ev, 1000, "kWh"),
        ("kwh_10000", "私人电厂", "累计充入 10,000 kWh", "充电", "epic", S, kwh_ev, 10000, "kWh"),
        ("big_charge_60", "大胃王", "一次充入 60 kWh", "充电", "rare", M, kwh_ev, 60, "kWh"),
        ("charge_places_10", "补能漂流", "在 10 个不同地点充过电", "充电", "rare", S,
         _first_seen([(c["end"], c.get("address_id")) for c in C]), 10, "个"),
        ("ota_10", "常更常新", "经历 10 个车机版本", "彩蛋", "common", S,
         _first_seen([(_local(u.get("start_date")), u.get("version")) for u in updates]), 10, "个"),
    ]
    wall = []
    for aid, title, desc, category, rarity, method, events, target, unit in spec:
        value, when = method(events, target)
        if when is not None:
            pct = 100.0
        elif method is L or value is None:
            pct = 0.0   # "drop below" goals have no meaningful percentage
        else:
            pct = min(99.9, max(0.0, value / target * 100.0))
        wall.append({
            "id": aid, "title": title, "description": desc, "category": category,
            "rarity": rarity, "unlocked": when is not None,
            "unlocked_on": when.date().isoformat() if when else None,
            "current": round(value, 1) if value is not None else None,
            "target": target, "unit": unit, "progress_pct": round(pct, 1),
        })
    return wall


@mcp.tool(app=_VIEWER_APP)
async def tesla_achievement_wall(category: str | None = None, car_id: int | None = None) -> str:
    """Lifetime achievement wall: 36 badges with rarity, unlock date and progress bars.

    Args:
        category: Only one of 里程, 山川, 天气, 电量, 节能, 习惯, 探索, 充电, 彩蛋 (default: all)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_achievement_wall called")
    categories = ("里程", "山川", "天气", "电量", "节能", "习惯", "探索", "充电", "彩蛋")
    if category is not None and category not in categories:
        return f"❌ category must be one of: {', '.join(categories)}"
    cid = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("achievement_wall", cid, category), ttl=1800,
        fn=lambda: _achievement_wall_compute(cid, category),
    )


async def _achievement_wall_compute(cid: int, category: str | None) -> str:
    drives, charges, updates = await _gather_queries([
        _life_drives(cid), _life_charges(cid),
        _query_async("/* v16:updates */ SELECT start_date, version FROM updates "
                     "WHERE car_id = %s ORDER BY start_date", (cid,)),
    ])
    wall = _calc_achievement_wall(drives, charges, updates, _get_car_config(cid)["kwh_per_km"])
    if category:
        wall = [a for a in wall if a["category"] == category]
    done = sorted((a for a in wall if a["unlocked"]), key=lambda a: a["unlocked_on"], reverse=True)
    close = sorted((a for a in wall if not a["unlocked"] and a["progress_pct"] > 0),
                   key=lambda a: a["progress_pct"], reverse=True)[:3]
    summary = f"已解锁 {len(done)}/{len(wall)} 个成就。"
    if done:
        summary += f"最近一个是「{done[0]['title']}」（{done[0]['unlocked_on']}）。"
    if close:
        summary += f"离「{close[0]['title']}」最近，进度 {int(close[0]['progress_pct'])}%。"
    notes = []
    if not any(d.get("ascent") is not None for d in drives):
        notes.append("数据库没有爬升数据，爬升类成就暂时无法统计，升级 TeslaMate 后可用。")
    if _get_car_config(cid)["kwh_per_km"] <= 0:
        notes.append("未配置车辆电池参数，节能类成就无法统计。")
    return json.dumps({
        "view": "achievements", "summary": summary,
        "unlocked_count": len(done), "total_count": len(wall),
        "almost_there": [a["id"] for a in close],
        "achievements": done + sorted((a for a in wall if not a["unlocked"]),
                                      key=lambda a: a["progress_pct"], reverse=True),
        "notes": notes,
    }, ensure_ascii=False, indent=2)


# -- v1.5.1 Energy breakdown ------------------------------------------------------


def _calc_energy_breakdown(target: dict, samples: list[dict], kwh_per_km: float) -> dict | None:
    """Explain one drive's consumption against the owner's usual.

    Temperature and speed effects come from the owner's own drives, climbing is
    physics, and whatever is left is reported as unexplained.
    """
    others = [s for s in samples if s["id"] != target["id"]]
    same = [s for s in others if None not in target["route"] and s["route"] == target["route"]
            and 0.7 <= s["km"] / target["km"] <= 1.3]
    if len(same) >= 3:
        base, basis = same, "same_route"
    else:
        base = [s for s in others if 0.5 <= s["km"] / target["km"] <= 2.0]
        basis = "similar_distance"
        if len(base) < 5:
            return None
    km, base_km = target["km"], sum(s["km"] for s in base)

    def wmean(key):
        vals = [(s["km"], s[key]) for s in base if s[key] is not None]
        return sum(w * v for w, v in vals) / sum(w for w, _ in vals) if vals else None

    base_ratio, base_temp, base_speed = wmean("ratio"), wmean("temp"), wmean("speed")
    to_kwh = km * kwh_per_km
    diff = (target["ratio"] - base_ratio) * to_kwh

    def model(temp, speed):
        return _predict_ratio(others, temp, speed)["ratio"]

    factors = []
    reference = model(base_temp, base_speed)
    warmed = reference
    if target["temp"] is not None and base_temp is not None:
        warmed = model(target["temp"], base_speed)
        factors.append({"factor": "temperature", "label": "气温与空调",
                        "kwh": (warmed - reference) * to_kwh,
                        "detail": f"这趟 {_format_temp(target['temp'])}，平时 {_format_temp(base_temp)}"})
    at_speed = model(target["temp"] if target["temp"] is not None else base_temp, target["speed"])
    factors.append({"factor": "speed", "label": "车速与路况", "kwh": (at_speed - warmed) * to_kwh,
                    "detail": f"这趟平均 {_format_distance(target['speed'])}/h，平时 {_format_distance(base_speed)}/h"})
    climbs = [(s["km"], _lift_kwh(s["dh"])) for s in base if s["dh"] is not None]
    if target["dh"] is not None and climbs:
        usual = sum(k for _, k in climbs) / sum(w for w, _ in climbs) * km
        factors.append({"factor": "elevation", "label": "海拔变化",
                        "kwh": _lift_kwh(target["dh"]) - usual,
                        "detail": f"终点比起点{'高' if target['dh'] >= 0 else '低'} {abs(target['dh']):.0f} 米"})
    rest = diff - sum(f["kwh"] for f in factors)
    factors.append({"factor": "other", "label": "其他（风、载重、胎压、急加速等）", "kwh": rest,
                    "detail": "以上因素解释不了的部分"})
    for f in factors:
        f["kwh"] = round(f["kwh"], 2) + 0.0  # avoid "-0.0"
    return {
        "basis": basis, "baseline_drives": len(base), "baseline_km": round(base_km),
        "actual_kwh": round(target["ratio"] * to_kwh, 2),
        "usual_kwh": round(base_ratio * to_kwh, 2),
        "difference_kwh": round(diff, 2),
        "difference_pct": round((target["ratio"] / base_ratio - 1) * 100, 1),
        "actual_wh_per_km": round(target["ratio"] * kwh_per_km * 1000, 1),
        "usual_wh_per_km": round(base_ratio * kwh_per_km * 1000, 1),
        "factors": factors,
    }


@mcp.tool()
async def tesla_energy_breakdown(drive_id: int | None = None, car_id: int | None = None) -> str:
    """Where did the energy go? Explain why a drive used more or less than usual.

    Compares with the owner's history on the same route (or similar distances)
    and splits the difference into temperature, speed, elevation and the rest.

    Args:
        drive_id: Drive ID from tesla_drives (default: latest drive of 2 km or more)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_energy_breakdown called: drive_id={drive_id}")
    cid = _effective_car_id(car_id)
    cfg_err = _check_car_config(cid)
    if cfg_err:
        return cfg_err
    return await _cached_result(
        _vkey("energy_breakdown", cid, drive_id), ttl=300,
        fn=lambda: _energy_breakdown_compute(cid, drive_id),
    )


async def _energy_breakdown_compute(cid: int, drive_id: int | None) -> str:
    now = _utcnow()
    kwh_per_km = _get_car_config(cid)["kwh_per_km"]
    rows = await _energy_sample_rows(cid, now - timedelta(days=MAX_LOOKBACK_DAYS), now)
    samples = _prepare_energy_samples(rows, kwh_per_km)
    target = next((s for s in samples if drive_id is None or s["id"] == drive_id), None)
    if target is None:
        return ("❌ 没有可分析的行程。" if drive_id is None else
                f"❌ 行程 {drive_id} 不存在，或里程不足 2 公里、缺少续航数据，无法分析。")
    # Recent history only, so old tyres or firmware do not skew "usual".
    window = [s for s in samples if abs((target["start"] - s["start"]).days) <= 730]
    result = _calc_energy_breakdown(target, window, kwh_per_km)
    if result is None:
        return "❌ 可对比的历史行程不足 5 次，暂时无法分析。"
    cabin = await _query_one_async(
        """
        /* v16:breakdown_cabin */
        SELECT AVG(CASE WHEN is_climate_on THEN 100.0 ELSE 0.0 END) AS climate_pct,
               AVG(inside_temp) AS inside_temp
        FROM positions WHERE drive_id = %s AND is_climate_on IS NOT NULL
        """,
        (target["id"],),
    ) or {}
    diff = result["difference_kwh"]
    if abs(result["difference_pct"]) < 5:
        summary = f"这趟用电 {result['actual_kwh']:.1f} kWh，和平时差不多。"
    else:
        word = "多" if diff > 0 else "少"
        cause = max(result["factors"], key=lambda f: f["kwh"] * (1 if diff > 0 else -1))
        summary = (f"这趟比平时{word}用 {abs(diff):.1f} kWh（{result['difference_pct']:+.0f}%），"
                   f"影响最大的是{cause['label']}（{cause['kwh']:+.1f} kWh）。")
    climate = _float_or_none(cabin.get("climate_pct"))
    inside = _float_or_none(cabin.get("inside_temp"))
    return json.dumps({
        "summary": summary, "drive_id": target["id"], "start": _format_dt(target["start"]),
        "distance_km": round(target["km"], 1), **result,
        "cabin": {"climate_on_pct": round(climate) if climate is not None else None,
                  "inside_temp_c": round(inside, 1) if inside is not None else None},
        "note": "各项为基于个人历史数据的估算，不是车辆的实测分项。",
    }, ensure_ascii=False, indent=2)


# -- v1.5.1 Fast charger ranking --------------------------------------------------


def _calc_charger_ranking(soc_rows: list[dict], sessions: list[dict], min_sessions: int) -> list[dict]:
    """Rank fast-charging places by speed at equal SOC, and by price when known.

    Arriving at 70% always looks slow, so each session is compared with the
    owner's average power at the same battery level rather than by peak power.
    """
    by_soc: dict[int, list[float]] = defaultdict(list)
    curves: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for r in soc_rows:
        if r.get("soc") is None or r.get("kw") is None:
            continue
        bucket = int(float(r["soc"]) // 5) * 5
        by_soc[bucket].append(float(r["kw"]))
        curves[r["charging_process_id"]].append((bucket, float(r["kw"])))
    typical = {b: sum(v) / len(v) for b, v in by_soc.items()}
    peaks = {cid: max(kw for _, kw in pts) for cid, pts in curves.items()}

    places: dict[str, list[dict]] = defaultdict(list)
    for s in sessions:
        pts = curves.get(s.get("id"))
        if not pts:
            continue
        expected = sum(typical[b] for b, _ in pts)
        kwh, cost = _float_or_none(s.get("charge_energy_added")), _float_or_none(s.get("cost"))
        places[s.get("place") or "未知地点"].append({
            "speed": sum(kw for _, kw in pts) / expected if expected > 0 else 1.0,
            "peak": peaks[s["id"]], "kwh": kwh or 0.0,
            "cost": cost if cost is not None and kwh else None,
            "minutes": _float_or_none(s.get("duration_min")) or 0.0,
            "last": _coerce_dt(s.get("start_date")),
        })

    def price_of(group):
        paid = [x for x in group if x["cost"] is not None]
        kwh = sum(x["kwh"] for x in paid)
        return sum(x["cost"] for x in paid) / kwh if kwh > 0 else None

    prices = [p for p in (price_of(g) for g in places.values()) if p]
    mid_price = _median(prices) if prices else None
    out = []
    for name, group in places.items():
        if len(group) < min_sessions:
            continue
        speed = sum(x["speed"] for x in group) / len(group)
        throttled = sum(1 for x in group if x["speed"] < 0.7)
        price = price_of(group)
        score = min(100.0, speed * 70.0)
        if price is not None and mid_price:
            price_score = max(0.0, min(100.0, 70.0 + (1 - price / mid_price) * 100.0))
            score = 0.65 * score + 0.35 * price_score
        score -= 10.0 * throttled / len(group)
        minutes = sum(x["minutes"] for x in group)
        tag = ("样本不足" if len(group) < 2 else
               "红榜" if score >= 75 else "黑榜" if score < 55 else "普通")
        out.append({
            "place": name, "score": round(max(0.0, score)), "tag": tag, "sessions": len(group),
            "speed_vs_usual_pct": round(speed * 100),
            "peak_kw": round(max(x["peak"] for x in group)),
            "avg_kw": round(sum(x["kwh"] for x in group) * 60 / minutes, 1) if minutes > 0 else None,
            "slow_sessions": throttled,
            "price_per_kwh": round(price, 2) if price is not None else None,
            "last_visit": _format_dt(max(x["last"] for x in group if x["last"]))[:10]
            if any(x["last"] for x in group) else None,
        })
    return sorted(out, key=lambda x: (-x["score"], -x["sessions"]))


@mcp.tool(app=_VIEWER_APP)
async def tesla_charger_ranking(days: int | None = 730, min_sessions: int = 1, limit: int = 20,
                                car_id: int | None = None) -> str:
    """Fast-charger red/black list from the owner's own sessions.

    Ranks DC charging places by power at equal battery level, price per kWh
    (when costs are recorded in TeslaMate) and how often the charger was slow.

    Args:
        days: Look-back window in days (default: 730, None for all time)
        min_sessions: Hide places with fewer sessions (1-50, default: 1)
        limit: Maximum places returned (1-100, default: 20)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] tesla_charger_ranking called: days={days}")
    try:
        days = _validate_days(days)
    except ValueError as e:
        return f"❌ {e}"
    if not 1 <= min_sessions <= 50:
        return "❌ min_sessions must be between 1 and 50"
    if not 1 <= limit <= 100:
        return "❌ limit must be between 1 and 100"
    cid = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("charger_ranking", cid, days, min_sessions, limit), ttl=1800,
        fn=lambda: _charger_ranking_compute(cid, days, min_sessions, limit),
    )


async def _charger_ranking_compute(cid: int, days: int | None, min_sessions: int, limit: int) -> str:
    start = _cutoff_from_days(days)
    try:
        sessions, soc_rows = await _gather_queries([
            _life_charges(cid, start),
            _query_async(
                """
                /* v16:charger_soc_power */
                SELECT c.charging_process_id, c.battery_level AS soc, AVG(c.charger_power) AS kw
                FROM charges c
                JOIN charging_processes cp ON cp.id = c.charging_process_id
                WHERE cp.car_id = %s AND cp.end_date IS NOT NULL AND cp.start_date >= %s
                  AND c.charger_power > 0
                  AND (c.fast_charger_present IS TRUE OR c.charger_power >= 20)
                GROUP BY c.charging_process_id, c.battery_level
                """,
                (cid, start.isoformat()),
            ),
        ])
    except psycopg2.Error as exc:
        if getattr(exc, "pgcode", None) not in ("42P01", "42703"):
            raise
        return "❌ 数据库没有充电采样数据（charges 表），无法给快充站排名。"
    ranking = _calc_charger_ranking(soc_rows, sessions, min_sessions)
    if not ranking:
        return "❌ 所选时间内没有符合条件的直流快充记录。"
    rated = [r for r in ranking if r["tag"] != "样本不足"]
    summary = f"共比较 {len(ranking)} 个快充地点。"
    if rated:
        summary += f"综合最好的是「{rated[0]['place']}」（{rated[0]['score']} 分）"
        summary += f"，最差的是「{rated[-1]['place']}」（{rated[-1]['score']} 分）。" if len(rated) > 1 else "。"
    notes = ["速度分是和你自己在相同电量下的平均水平比较，100% 表示和平时一样快。"]
    if any(r["price_per_kwh"] is None for r in ranking):
        notes.append("部分地点没有录入充电费用，只按速度评分。")
    return json.dumps({
        "view": "chargers", "summary": summary, "total_places": len(ranking),
        "ranking": ranking[:limit], "notes": notes,
    }, ensure_ascii=False, indent=2)


# -- v1.5.1 Software update impact ------------------------------------------------


def _compare_consumption(before: list[dict], after: list[dict]) -> dict:
    """Compare two sets of drives only where they share temperature bands."""
    def bands(samples):
        out: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for s in samples:
            if s["temp"] is not None:
                b = out[math.floor(s["temp"] / 5)]
                b[0] += s["km"]
                b[1] += s["km"] * s["flat"]
        return out

    a, b = bands(before), bands(after)
    matched = old = new = 0.0
    for band in a.keys() & b.keys():
        w = min(a[band][0], b[band][0])
        if w >= 20:
            matched += w
            old += w * a[band][1] / a[band][0]
            new += w * b[band][1] / b[band][0]
    if matched < 100:
        return {"matched_km": round(matched), "change_pct": None, "verdict": "insufficient_data"}
    change = (new / old - 1) * 100
    return {
        "matched_km": round(matched), "change_pct": round(change, 1),
        "verdict": "no_clear_change" if abs(change) < 5 else "higher" if change > 0 else "lower",
        "confidence": "high" if matched >= 1000 else "medium" if matched >= 300 else "low",
    }


@mcp.tool()
async def tesla_update_impact(limit: int = 5, window_days: int = 60, car_id: int | None = None) -> str:
    """Did a software update change consumption? Before/after at matching temperatures.

    Args:
        limit: How many recent updates to check (1-20, default: 5)
        window_days: Days compared on each side of an update (14-180, default: 60)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] tesla_update_impact called")
    if not 1 <= limit <= 20:
        return "❌ limit must be between 1 and 20"
    if not 14 <= window_days <= 180:
        return "❌ window_days must be between 14 and 180"
    cid = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("update_impact", cid, limit, window_days), ttl=3600,
        fn=lambda: _update_impact_compute(cid, limit, window_days),
    )


async def _update_impact_compute(cid: int, limit: int, window_days: int) -> str:
    rows = await _query_async(
        """
        /* v16:updates_recent */
        SELECT version, start_date, COALESCE(end_date, start_date) AS installed
        FROM updates WHERE car_id = %s ORDER BY start_date DESC LIMIT %s
        """,
        (cid, limit + 1),
    )
    if not rows:
        return "❌ 没有车机升级记录。"
    now, window = _utcnow(), timedelta(days=window_days)
    marks = [(r["version"], _coerce_dt(r["installed"])) for r in rows]
    oldest = marks[min(limit, len(marks)) - 1][1]
    samples = _prepare_energy_samples(
        await _energy_sample_rows(cid, oldest - window, now), _get_car_config(cid)["kwh_per_km"])
    items = []
    for i, (version, at) in enumerate(marks[:limit]):
        # Never let a window reach into another version's period.
        lo = max(at - window, marks[i + 1][1]) if i + 1 < len(marks) else at - window
        hi = min(at + window, marks[i - 1][1]) if i else min(at + window, now)
        before = [s for s in samples if lo <= s["start"] < at]
        after = [s for s in samples if at <= s["start"] < hi]
        items.append({"version": str(version or "").split(" ")[0], "installed": _format_dt(at)[:10],
                      "previous_version": str(marks[i + 1][0] or "").split(" ")[0] if i + 1 < len(marks) else None,
                      "km_before": round(sum(s["km"] for s in before)),
                      "km_after": round(sum(s["km"] for s in after)),
                      **_compare_consumption(before, after)})
    words = {"no_clear_change": "没有明显变化", "higher": "能耗上升", "lower": "能耗下降"}
    known = next((x for x in items if x["change_pct"] is not None), None)
    summary = ("升级前后同温度下的行驶里程都不够，暂时无法判断。" if known is None else
               f"{known['version']} 升级后{words[known['verdict']]}（同温度下 {known['change_pct']:+.1f}%）。")
    return json.dumps({
        "summary": summary, "updates": items,
        "note": "只比较相同 5 度温度段内的行程，变化在 5% 以内视为正常波动。结果说明前后差异，不能证明由升级造成。",
    }, ensure_ascii=False, indent=2)


# -- v1.5.1 Sale report -----------------------------------------------------------


def _calc_range_retention(rows: list[dict]) -> dict | None:
    """Projected full range early vs recent, from charge-end readings (oldest first)."""
    full = [float(r["end_ideal_range_km"]) * 100.0 / float(r["end_battery_level"])
            for r in rows
            if r.get("end_ideal_range_km") is not None and (r.get("end_battery_level") or 0) >= 60]
    if len(full) < 6:
        return None
    n = min(10, len(full) // 2)
    early, recent = _median(full[:n]), _median(full[-n:])
    return {"early_full_range_km": round(early), "recent_full_range_km": round(recent),
            "retention_pct": round(recent / early * 100, 1), "readings": len(full)}


@mcp.tool()
async def generate_sale_report(format: str = "markdown", car_id: int | None = None) -> str:
    """One-page condition report for selling the car: battery, charging habits, mileage.

    Contains no VIN, addresses or trip details, so it can be shown to buyers.

    Args:
        format: "markdown" or "json"
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] generate_sale_report called")
    if format not in ("markdown", "json"):
        return "❌ format must be 'markdown' or 'json'"
    cid = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("sale_report", cid, format), ttl=3600,
        fn=lambda: _sale_report_compute(cid, format),
    )


async def _sale_report_compute(cid: int, format: str) -> str:
    cfg = _get_car_config(cid)
    car, odo, totals, ranges, charge_totals, update, habits_raw = await _gather_queries([
        _query_one_async("/* v16:sale_car */ SELECT model, trim_badging FROM cars WHERE id = %s", (cid,)),
        _query_one_async("/* v16:sale_odometer */ SELECT odometer, date FROM positions "
                         "WHERE car_id = %s AND odometer IS NOT NULL ORDER BY date DESC LIMIT 1", (cid,)),
        _query_one_async(
            """
            /* v16:sale_drives */
            SELECT MIN(start_date) AS first_drive, COUNT(*) AS trips, COALESCE(SUM(distance), 0) AS km,
                   SUM(start_ideal_range_km - end_ideal_range_km)
                       FILTER (WHERE start_ideal_range_km > end_ideal_range_km) AS range_used,
                   SUM(distance) FILTER (WHERE start_ideal_range_km > end_ideal_range_km) AS range_km,
                   SUM(distance) FILTER (WHERE start_date >= %s) AS last_year_km
            FROM drives WHERE car_id = %s AND end_date IS NOT NULL
            """,
            ((_utcnow() - timedelta(days=365)).isoformat(), cid)),
        _query_async(
            """
            /* v16:sale_ranges */
            SELECT end_ideal_range_km, end_battery_level FROM charging_processes
            WHERE car_id = %s AND end_date IS NOT NULL AND end_battery_level >= 60
              AND end_ideal_range_km IS NOT NULL
            ORDER BY start_date
            """, (cid,)),
        _query_async(
            """
            /* v16:sale_charging */
            SELECT COALESCE(f.fast, FALSE) AS fast, COUNT(*) AS sessions,
                   COALESCE(SUM(cp.charge_energy_added), 0) AS kwh
            FROM charging_processes cp
            LEFT JOIN (
                SELECT charging_process_id,
                       BOOL_OR(fast_charger_present IS TRUE OR charger_power >= 20) AS fast
                FROM charges GROUP BY charging_process_id
            ) f ON f.charging_process_id = cp.id
            WHERE cp.car_id = %s AND cp.end_date IS NOT NULL
            GROUP BY 1
            """, (cid,)),
        _query_one_async("/* v16:sale_update */ SELECT version FROM updates WHERE car_id = %s "
                         "ORDER BY start_date DESC LIMIT 1", (cid,)),
        _charging_habits_compute(cid, 365),
    ], limit=3)
    totals = totals or {}
    if not totals.get("trips"):
        return "❌ 没有行程数据，无法生成报告。"
    habits = json.loads(habits_raw)
    kwh_all = sum(float(r.get("kwh") or 0) for r in charge_totals)
    kwh_fast = sum(float(r.get("kwh") or 0) for r in charge_totals if r.get("fast"))
    odometer, recorded = _float_or_none((odo or {}).get("odometer")), float(totals.get("km") or 0)
    range_km = float(totals.get("range_km") or 0)
    retention = _calc_range_retention(ranges)
    data = {
        "generated_on": _utcnow().astimezone(USER_TZ).date().isoformat(),
        "car": {"model": (car or {}).get("model"), "trim": (car or {}).get("trim_badging"),
                "software": str((update or {}).get("version") or "").split(" ")[0] or None},
        "mileage": {
            "odometer_km": round(odometer) if odometer is not None else None,
            "recorded_km": round(recorded),
            "recorded_share_pct": round(min(100.0, recorded / odometer * 100)) if odometer else None,
            "recorded_since": _format_dt(totals.get("first_drive"))[:10],
            "last_12_months_km": round(float(totals.get("last_year_km") or 0)),
        },
        "battery": retention,
        "charging": {
            "total_kwh": round(kwh_all), "fast_charge_energy_pct": round(kwh_fast / kwh_all * 100) if kwh_all else None,
            "equivalent_full_cycles": round(kwh_all / cfg["kwh"]) if cfg["kwh"] > 0 else None,
            "sessions": sum(int(r.get("sessions") or 0) for r in charge_totals),
            "habit_score": habits.get("score"), "habit_grade": habits.get("grade"),
        },
        "consumption_wh_per_km": round(float(totals.get("range_used") or 0) * cfg["kwh_per_km"] * 1000 / range_km)
        if range_km > 0 and cfg["kwh_per_km"] > 0 else None,
        "disclaimer": "数据来自车主自建的 TeslaMate 记录，不包含事故、维修、保养和质保信息，不能替代专业检测。",
    }
    if format == "json":
        return json.dumps(data, ensure_ascii=False, indent=2)

    def dist(km):
        return _format_distance(km) if km is not None else "无数据"

    m, c = data["mileage"], data["charging"]
    title = " ".join(x for x in (f"Model {data['car']['model']}" if data["car"]["model"] else "Tesla",
                                 data["car"]["trim"]) if x)
    lines = [f"# {title} 车况报告", "", f"生成日期：{data['generated_on']}", "", "## 里程", "",
             f"- 表显里程：{dist(m['odometer_km'])}",
             f"- 有记录的里程：{dist(m['recorded_km'])}，自 {m['recorded_since']} 起"
             + (f"，覆盖表显里程的 {m['recorded_share_pct']}%" if m["recorded_share_pct"] is not None else ""),
             f"- 近 12 个月行驶：{dist(m['last_12_months_km'])}", "", "## 电池", ""]
    if retention:
        lines += [f"- 满电续航：记录初期 {dist(retention['early_full_range_km'])}，"
                  f"现在 {dist(retention['recent_full_range_km'])}",
                  f"- 续航保持率：{retention['retention_pct']}%（相对记录初期，不是相对出厂）"]
    else:
        lines.append("- 充电记录不足，无法评估续航保持率")
    if c["equivalent_full_cycles"] is not None:
        lines.append(f"- 等效满充循环：约 {c['equivalent_full_cycles']} 次")
    lines += ["", "## 充电习惯", "", f"- 累计充电：{c['sessions']} 次，共 {c['total_kwh']} kWh"]
    if c["fast_charge_energy_pct"] is not None:
        lines.append(f"- 快充电量占比：{c['fast_charge_energy_pct']}%")
    if c["habit_score"] is not None:
        lines.append(f"- 近一年充电习惯评分：{c['habit_score']} 分（{c['habit_grade']}）")
    if data["consumption_wh_per_km"]:
        lines += ["", "## 能耗", "", f"- 平均能耗：{_format_efficiency(data['consumption_wh_per_km'] / 1000, 1)}"]
    if data["car"]["software"]:
        lines += ["", "## 软件", "", f"- 当前版本：{data['car']['software']}"]
    return "\n".join(lines + ["", f"> {data['disclaimer']}"])


# -- v1.5.1 Track poster ----------------------------------------------------------

_POSTER_W, _POSTER_H = 900, 1200
_POSTER_THEMES = {  # background, glow, core
    "neon": ((8, 11, 24), (24, 140, 220), (225, 250, 255)),
    "sunset": ((22, 10, 20), (235, 90, 50), (255, 240, 205)),
    "mono": ((12, 12, 12), (130, 130, 130), (255, 255, 255)),
}
# 5x7 bitmap glyphs, one 5-bit row per hex pair: keeps the poster dependency-free.
_POSTER_FONT = {k: bytes.fromhex(v) for k, v in {
    "0": "0e11131519110e", "1": "040c040404040e", "2": "0e11010204081f", "3": "1f02040201110e",
    "4": "02060a121f0202", "5": "1f101e0101110e", "6": "0608101e11110e", "7": "1f010204080808",
    "8": "0e11110e11110e", "9": "0e11110f01020c", "A": "0e11111f111111", "D": "1c12111111121c",
    "E": "1f10101e10101f", "I": "0e04040404040e", "K": "11121418141211", "L": "1010101010101f",
    "M": "111b1515111111", "R": "1e11111e141211", "S": "0f10100e01011e", "T": "1f040404040404",
    "V": "11111111110a04", "Y": "1111110a040404", ",": "000000000c0408", "-": "0000001f000000",
    " ": "00000000000000",
}.items()}


def _privacy_anchors(rows: list[dict], count: int = 2) -> list[tuple[float, float]]:
    """Cluster frequent stops (500 m) and return the busiest centres, i.e. home and work."""
    clusters: list[list[float]] = []
    for r in sorted(rows, key=lambda r: -int(r.get("visits") or 0)):
        lat, lon = _float_or_none(r.get("latitude")), _float_or_none(r.get("longitude"))
        if lat is None or lon is None:
            continue
        for c in clusters:
            if _haversine_km(lat, lon, c[0], c[1]) <= 0.5:
                c[2] += int(r.get("visits") or 0)
                break
        else:
            clusters.append([lat, lon, int(r.get("visits") or 0)])
    return [(c[0], c[1]) for c in sorted(clusters, key=lambda c: -c[2])[:count]]


def _mask_centres(anchors: list[tuple[float, float]], radius_km: float) -> list[tuple[float, float]]:
    """Shift each mask by up to half its radius so the gap is not centred on the address."""
    out = []
    for lat, lon in anchors:
        digest = hashlib.sha256(f"{lat:.4f},{lon:.4f},{DB_PASS}".encode()).digest()
        angle, shift = digest[0] / 256 * 2 * math.pi, radius_km * 0.5 * digest[1] / 256
        out.append((lat + shift * math.sin(angle) / 111.0,
                    lon + shift * math.cos(angle) / (111.0 * max(0.1, math.cos(math.radians(lat))))))
    return out


def _poster_lines(points: list[dict], masks: list[tuple[float, float]],
                  radius_km: float) -> list[list[tuple[float, float]]]:
    """Split samples into visible polylines, cutting at masks, drives and GPS gaps."""
    lines, cur, prev_id = [], [], None
    for p in points:
        lat, lon = float(p["lat"]), float(p["lon"])
        hidden = any(_haversine_km(lat, lon, a, b) < radius_km for a, b in masks)
        if hidden or p["drive_id"] != prev_id or (cur and _haversine_km(lat, lon, *cur[-1]) > 10):
            if len(cur) > 1:
                lines.append(cur)
            cur = []
        if not hidden:
            cur.append((lat, lon))
        prev_id = p["drive_id"]
    if len(cur) > 1:
        lines.append(cur)
    return lines


def _poster_segments(lines: list[list[tuple[float, float]]],
                     local_km: float | None) -> list[tuple[float, float, float, float]]:
    """Project polylines to canvas pixels, fitted into the area above the caption."""
    lats = sorted(p[0] for ln in lines for p in ln)
    lons = sorted(p[1] for ln in lines for p in ln)
    if local_km:
        mid_lat, mid_lon = lats[len(lats) // 2], lons[len(lons) // 2]
        dlat = local_km / 111.0
        dlon = dlat / max(0.1, math.cos(math.radians(mid_lat)))
        box = (mid_lat - dlat, mid_lat + dlat, mid_lon - dlon, mid_lon + dlon)
    else:
        box = (lats[0], lats[-1], lons[0], lons[-1])
    k = max(0.1, math.cos(math.radians((box[0] + box[1]) / 2)))
    span_x, span_y = max((box[3] - box[2]) * k, 1e-4), max(box[1] - box[0], 1e-4)
    left, top, width, height = 60, 60, _POSTER_W - 120, _POSTER_H - 300
    scale = min(width / span_x, height / span_y)
    ox, oy = left + (width - span_x * scale) / 2, top + (height - span_y * scale) / 2

    def xy(p):
        return ox + (p[1] - box[2]) * k * scale, oy + (box[1] - p[0]) * scale

    def inside(x, y):
        return left <= x <= left + width and top <= y <= top + height

    segments = []
    for ln in lines:
        pts = [xy(p) for p in ln]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if inside(x0, y0) and inside(x1, y1):
                segments.append((x0, y0, x1, y1))
    return segments


def _render_poster_png(segments: list[tuple[float, float, float, float]],
                       title: str, caption: str, theme: str) -> bytes:
    """Rasterise glowing tracks into an 8-bit palette PNG using only the stdlib."""
    w, h, q = _POSTER_W, _POSTER_H, 4
    core = array("f", bytes(4 * w * h))
    gw, gh = w // q, h // q
    glow = array("f", bytes(4 * gw * gh))
    for x0, y0, x1, y1 in segments:
        dx, dy = x1 - x0, y1 - y0
        steps = max(1, math.ceil(max(abs(dx), abs(dy))))
        flat = abs(dx) >= abs(dy)
        for i in range(steps):
            x, y = x0 + dx * i / steps, y0 + dy * i / steps
            ix, iy = int(x), int(y)
            # Anti-alias across the minor axis.
            frac = (y - iy) if flat else (x - ix)
            at = iy * w + ix
            core[at] += 1.0 - frac
            core[at + (w if flat else 1)] += frac
            glow[(iy // q) * gw + ix // q] += 0.25
    for i, v in enumerate(glow):                # a road driven 500 times must not white out
        if v:
            glow[i] = 1 - math.exp(-v)
    for radius in (1, 2):                       # two box blurs approximate a soft halo
        for stride, span, lanes, lane_step in ((1, gw, gh, gw), (gw, gh, gw, 1)):
            for lane in range(lanes):
                base = lane * lane_step
                vals = [glow[base + i * stride] for i in range(span)]
                acc = sum(vals[:radius])
                for i in range(span):
                    if i + radius < span:
                        acc += vals[i + radius]
                    if i - radius - 1 >= 0:
                        acc -= vals[i - radius - 1]
                    glow[base + i * stride] = acc / (2 * radius + 1)
    for text, size, top in ((title, 12, h - 210), (caption, 4, h - 90)):
        x = (w - len(text) * 6 * size + size) // 2
        for ch in text:
            for row, bits in enumerate(_POSTER_FONT.get(ch, _POSTER_FONT[" "])):
                for col in range(5):
                    if bits >> (4 - col) & 1:
                        for yy in range(top + row * size, top + (row + 1) * size):
                            for xx in range(max(0, x + col * size), min(w, x + (col + 1) * size)):
                                core[yy * w + xx] = 3.0
            x += 6 * size

    bg, mid, hot = _POSTER_THEMES[theme]
    palette = bytearray()
    for i in range(256):
        t = i / 255
        a, b, f = (bg, mid, t / 0.55) if t < 0.55 else (mid, hot, (t - 0.55) / 0.45)
        palette += bytes(round(a[c] + (b[c] - a[c]) * f) for c in range(3))
    tone = [round(255 * (1 - math.exp(-i / 100))) for i in range(1024)]
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        line = y * w
        gline = min(gh - 1, y // q) * gw
        gnext = min(gh - 1, y // q + 1) * gw
        fy = (y % q) / q
        halo = [glow[gline + i] * (1 - fy) + glow[gnext + i] * fy for i in range(gw)]
        halo.append(halo[-1])
        row = core[line:line + w]
        raw += bytes(
            tone[min(1023, int(80 * row[x] + min(75.0, 250 * (
                halo[x // q] + (halo[x // q + 1] - halo[x // q]) * (x % q) / q))))]
            for x in range(w))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body)))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0))
            + chunk(b"PLTE", bytes(palette))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


@mcp.tool()
async def generate_track_poster(
    year: int | None = None,
    scope: str = "all",
    theme: str = "neon",
    privacy_radius_km: float = 1.0,
    car_id: int | None = None,
) -> ToolResult:
    """Glowing poster (PNG image) of a year's driving tracks, without any base map.

    The surroundings of the two most visited places (usually home and work)
    are left out.

    Args:
        year: Calendar year (default: current year); 0 for all time
        scope: "all" fits every track, "local" zooms to 40 km around the usual area
        theme: "neon", "sunset" or "mono"
        privacy_radius_km: Hidden radius around home and work, 0.3-20 (default: 1)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] generate_track_poster called: year={year} scope={scope}")
    if scope not in ("all", "local"):
        return ToolResult(content="❌ scope must be 'all' or 'local'")
    if theme not in _POSTER_THEMES:
        return ToolResult(content=f"❌ theme must be one of: {', '.join(_POSTER_THEMES)}")
    if not 0.3 <= privacy_radius_km <= 20:
        return ToolResult(content="❌ privacy_radius_km must be between 0.3 and 20")
    target = _utcnow().astimezone(USER_TZ).year if year is None else year
    if target != 0 and not 2000 <= target <= 2100:
        return ToolResult(content="❌ year must be 0 or between 2000 and 2100")
    cid = _effective_car_id(car_id)
    summary, png = await _cached_result(
        _vkey("track_poster", cid, target, scope, theme, privacy_radius_km), ttl=1800,
        fn=lambda: _track_poster_compute(cid, target, scope, theme, privacy_radius_km),
    )
    content = [TextContent(type="text", text=summary)]
    if png:
        content.append(Image(data=png, format="png").to_image_content())
    return ToolResult(content=content)


async def _track_poster_compute(cid: int, year: int, scope: str, theme: str,
                                radius_km: float) -> tuple[str, bytes | None]:
    if year:
        start, end = _year_bounds_tz(year)
    else:
        start, end = datetime(2000, 1, 1, tzinfo=timezone.utc), _utcnow()
    bounds = (cid, start.isoformat(), end.isoformat())
    stops, stats, points = await _gather_queries([
        _query_async(
            """
            /* v16:poster_stops */
            SELECT a.latitude, a.longitude, COUNT(*) AS visits
            FROM drives d JOIN addresses a ON a.id = d.end_address_id
            WHERE d.car_id = %s
            GROUP BY a.id, a.latitude, a.longitude
            ORDER BY visits DESC LIMIT 50
            """, (cid,)),
        _query_one_async(
            """
            /* v16:poster_stats */
            SELECT COALESCE(SUM(distance), 0) AS km, COUNT(*) AS trips
            FROM drives WHERE car_id = %s AND end_date IS NOT NULL
              AND start_date >= %s AND start_date < %s
            """, bounds),
        _query_async(
            f"""
            /* v16:poster_points */
            SELECT drive_id, FLOOR(EXTRACT(EPOCH FROM date) / {30 if year else 90}) AS slot,
                   AVG(latitude) AS lat, AVG(longitude) AS lon
            FROM positions
            WHERE car_id = %s AND date >= %s AND date < %s AND drive_id IS NOT NULL
            GROUP BY drive_id, slot
            ORDER BY drive_id, slot
            {_limit_sql(LIMIT_POSTER_POINTS)}
            """, bounds),
    ])
    label = f"{year} 年" if year else "所有年份"
    if not points:
        return f"❌ {label}没有轨迹数据。", None
    anchors = _privacy_anchors(stops)
    if not anchors:
        return "❌ 没有地址数据，无法识别并隐藏家和公司，为保护隐私没有生成海报。", None

    def draw() -> bytes | None:
        lines = _poster_lines(points, _mask_centres(anchors, radius_km), radius_km)
        segments = _poster_segments(lines, 40.0 if scope == "local" else None) if lines else []
        if not segments:
            return None
        km = float((stats or {}).get("km") or 0)
        dist = f"{km:,.0f} KM" if USE_METRIC_UNITS else f"{_km_to_mi(km):,.0f} MI"
        return _render_poster_png(segments, str(year) if year else "TESLA",
                                  f"{dist} - {int((stats or {}).get('trips') or 0):,} DRIVES", theme)

    png = await asyncio.to_thread(draw)
    if png is None:
        return "❌ 隐藏家和公司周边后没有剩余轨迹，可以调小 privacy_radius_km 再试。", None
    text = (f"🎨 {label}轨迹海报已生成，已隐藏最常去的 {len(anchors)} 个地点周边约 {radius_km:g} 公里的轨迹。"
            "其他常去地点仍会出现在图中，分享前请确认。")
    if scope == "all":
        text += "如果长途让日常路线变得太小，可以用 scope=\"local\" 放大常驻区域。"
    return text, png


# -- v1.5.1 Car diary -------------------------------------------------------------

_DIARY_VOICES = {
    "tsundere": "傲娇：嘴上嫌弃主人，其实很在意，偶尔说漏嘴。",
    "sarcastic": "毒舌：吐槽犀利但不伤人，每段至少有一个好笑的点。",
    "butler": "管家：彬彬有礼、措辞考究，称呼主人为「您」，含蓄地提出建议。",
}


def _calc_diary_events(drives: list[dict], charges: list[dict], known_places: set,
                       end: datetime) -> list[dict]:
    """Pick the moments of the week worth writing about, in time order."""
    D = [{**d, "s": _local(d.get("start_date")), "e": _local(d.get("end_date"))} for d in drives]
    D = [d for d in D if d["s"] and d["e"]]
    events: list[tuple[datetime, str, str]] = []

    def stamp(dt):
        return dt.strftime("%m-%d %H:%M")

    for d in D:
        if d["e"].hour < 5:
            events.append((d["e"], "late_night", f"{stamp(d['e'])} 凌晨才停在{d.get('end_place') or '某处'}"))
        battery = d.get("end_battery")
        if battery is not None and float(battery) <= 15:
            events.append((d["e"], "hungry", f"{stamp(d['e'])} 到达时电量只剩 {float(battery):.0f}%"))
    seen = set(known_places)
    for d in D:
        key = d.get("end_address_id")
        if key is not None and key not in seen:
            seen.add(key)
            events.append((d["e"], "new_place", f"{stamp(d['e'])} 第一次去{d.get('end_place') or '一个新地方'}"))
    if D:
        far = max(D, key=lambda d: float(d.get("distance") or 0))
        events.append((far["e"], "longest_drive",
                       f"{stamp(far['s'])} 本期最长一程，{_format_distance(float(far.get('distance') or 0))}，"
                       f"到{far.get('end_place') or '某处'}"))
        temps = [d for d in D if d.get("outside_temp_avg") is not None]
        if temps:
            cold = min(temps, key=lambda d: d["outside_temp_avg"])
            hot = max(temps, key=lambda d: d["outside_temp_avg"])
            if cold["outside_temp_avg"] <= 3:
                events.append((cold["s"], "cold", f"{stamp(cold['s'])} 在 {_format_temp(cold['outside_temp_avg'])} 出门"))
            if hot["outside_temp_avg"] >= 33:
                events.append((hot["s"], "hot", f"{stamp(hot['s'])} 在 {_format_temp(hot['outside_temp_avg'])} 出门"))
        gaps = [(b["s"] - a["e"], a) for a, b in zip(D, D[1:])] + [(end - D[-1]["e"], D[-1])]
        gap, last = max(gaps, key=lambda g: g[0])
        if gap >= timedelta(hours=24):
            events.append((last["e"], "lonely", f"{stamp(last['e'])} 起在{last.get('end_place') or '原地'}"
                                                f"连续停了 {gap.total_seconds() / 3600:.0f} 小时"))
    for c in charges:
        at = _local(c.get("start_date"))
        if at:
            events.append((at, "charge", f"{stamp(at)} 在{c.get('place') or '某处'}充电，"
                                         f"{c.get('start_battery_level')}% 到 {c.get('end_battery_level')}%"))
    return [{"type": kind, "text": text} for _, kind, text in sorted(events, key=lambda e: e[0])]


@mcp.tool()
async def get_car_diary_material(days: int = 7, personality: str = "tsundere",
                                 car_id: int | None = None) -> str:
    """Facts and writing guide for a diary written by the car in first person.

    The assistant should write the diary from the returned events and follow
    `writing_guide`; it must not invent events.

    Args:
        days: Days covered, 1-31 (default: 7)
        personality: "tsundere" (傲娇), "sarcastic" (毒舌) or "butler" (管家)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info(f"[TOOL] get_car_diary_material called: days={days}")
    if personality not in _DIARY_VOICES:
        return f"❌ personality must be one of: {', '.join(_DIARY_VOICES)}"
    try:
        days = _validate_days(days, 31)
    except ValueError as e:
        return f"❌ {e}"
    cid = _effective_car_id(car_id)
    return await _cached_result(
        _vkey("car_diary", cid, days, personality), ttl=300,
        fn=lambda: _car_diary_compute(cid, days, personality),
    )


async def _car_diary_compute(cid: int, days: int, personality: str) -> str:
    end = _utcnow()
    start = end - timedelta(days=days)
    drives, charges, car = await _gather_queries([
        _life_drives(cid, start, end), _life_charges(cid, start, end),
        _query_one_async("/* v16:diary_car */ SELECT name, model FROM cars WHERE id = %s", (cid,)),
    ])
    places = list({d["end_address_id"] for d in drives if d.get("end_address_id") is not None})
    known = set()
    if places:
        known = {r["addr_id"] for r in await _query_async(
            """
            /* v16:diary_known_places */
            SELECT DISTINCT end_address_id AS addr_id FROM drives
            WHERE car_id = %s AND start_date < %s AND end_address_id = ANY(%s)
            """, (cid, start.isoformat(), places))}
    events = _calc_diary_events(drives, charges, known, end)
    name = (car or {}).get("name") or (f"Model {car['model']}" if car and car.get("model") else "小特")
    return json.dumps({
        "car_name": name,
        "period": {"from": _format_dt(start)[:10], "to": _format_dt(end)[:10]},
        "totals": {"trips": len(drives), "charges": len(charges),
                   "distance": _format_distance(sum(float(d.get("distance") or 0) for d in drives))},
        "events": events,
        "writing_guide": [
            f"以{name}的第一人称写一篇 200 到 400 字的中文日记，读者是车主。",
            _DIARY_VOICES[personality],
            "只写 events 和 totals 里有的事，挑最有意思的三到五件，不要编造，也不要逐条罗列。",
            "没有出行记录时，写一篇独自停在原地的日记。" if not drives else "结尾留一句对下周的期待。",
        ],
    }, ensure_ascii=False, indent=2)


# -- v1.5.1 Trivia ----------------------------------------------------------------


def _number_options(value: float, rng: random.Random, fmt) -> tuple[list[str], int] | None:
    """Four distinct, plausible numbers including the right one."""
    factors = rng.sample([0.45, 0.6, 0.75, 1.35, 1.6, 2.0], 3)
    right = fmt(value)
    options = [right] + [fmt(value * f) for f in factors]
    if len(set(options)) < 4:
        return None
    rng.shuffle(options)
    return options, options.index(right)


def _calc_trivia(drives: list[dict], charges: list[dict], rng: random.Random) -> list[dict]:
    """Build every multiple-choice question the data supports."""
    D = [(d, _local(d.get("start_date"))) for d in drives]
    D = [(d, s) for d, s in D if s]
    if not D:
        return []
    out = []

    def add(question, options, answer, fact):
        out.append({"question": question, "options": options, "answer_index": answer, "fact": fact})

    def add_ranked(question, scores: dict, fmt, fact):
        """Right answer is the clear winner; wrong ones are other real entries."""
        top = sorted(scores, key=scores.get, reverse=True)
        if len(top) < 4 or scores[top[0]] == scores[top[1]]:
            return
        options = [fmt(x) for x in [top[0]] + rng.sample(top[1:], 3)]
        if len(set(options)) < 4:
            return
        right = options[0]
        rng.shuffle(options)
        add(question, options, options.index(right), fact(top[0], scores[top[0]]))

    def add_number(question, value, fmt, fact):
        made = _number_options(value, rng, fmt) if value else None
        if made:
            add(question, *made, fact)

    places: dict = defaultdict(int)
    for d, _ in D:
        if d.get("end_place"):
            places[d["end_place"]] += 1
    # Home and work are too easy, so ask about the third most visited and below.
    for name in sorted(places, key=places.get, reverse=True)[:2]:
        del places[name]
    add_ranked("除了家和公司，去年到现在去得最多的是哪里？", places, str, lambda k, v: f"{k}，一共去了 {v} 次。")
    months, weekdays, hours, longest = defaultdict(float), defaultdict(int), defaultdict(int), {}
    for d, s in D:
        km = float(d.get("distance") or 0)
        months[(s.year, s.month)] += km
        weekdays[s.weekday()] += 1
        hours[s.hour] += 1
        if d.get("end_place"):
            longest[d["end_place"]] = max(longest.get(d["end_place"], 0.0), km)
    names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    add_ranked("哪个月开得最多？", months, lambda m: f"{m[0]} 年 {m[1]} 月",
               lambda m, v: f"{m[0]} 年 {m[1]} 月，开了 {_format_distance(v)}。")
    add_ranked("一周里哪天出门次数最多？", weekdays, lambda i: names[i], lambda i, v: f"{names[i]}，共 {v} 次。")
    add_ranked("最常在几点出发？", hours, lambda h: f"{h} 点到 {h + 1} 点", lambda h, v: f"{h} 点多，共 {v} 次。")
    add_ranked("单次开得最远的那一程，终点是哪里？", longest, str, lambda k, v: f"{k}，那一程有 {_format_distance(v)}。")
    total = sum(float(d.get("distance") or 0) for d, _ in D)
    add_number("这段时间一共开了多远？", total, lambda v: _format_distance(round(v / 10) * 10),
               f"一共 {_format_distance(total)}。")
    add_number("这段时间一共充了多少次电？", len(charges), lambda v: f"{round(v)} 次", f"一共 {len(charges)} 次。")
    add_number("一共开了多少趟？", len(D), lambda v: f"{round(v)} 趟", f"一共 {len(D)} 趟。")
    lows = [float(d["end_battery"]) for d, _ in D if d.get("end_battery") is not None]
    if lows:
        add_number("到达目的地时，电量最低剩过多少？", min(lows), lambda v: f"{round(v)}%", f"最低剩过 {min(lows):.0f}%。")
    return out


@mcp.tool()
async def generate_car_trivia(count: int = 5, seed: int | None = None, car_id: int | None = None) -> str:
    """Family quiz about the car: multiple-choice questions from the last 12 months.

    The assistant hosts the game: ask one question at a time and only reveal
    the answer after the player has guessed.

    Args:
        count: Number of questions, 1-9 (default: 5)
        seed: Fix the random choice to replay the same quiz (default: new quiz each time)
        car_id: Filter by vehicle ID (default: TESLA_CAR_ID env or first car)
    """
    _log.info("[TOOL] generate_car_trivia called")
    if not 1 <= count <= 9:
        return "❌ count must be between 1 and 9"
    cid = _effective_car_id(car_id)
    start = _utcnow() - timedelta(days=365)
    drives, charges = await _gather_queries([_life_drives(cid, start), _life_charges(cid, start)])
    rng = random.Random(seed)
    questions = _calc_trivia(drives, charges, rng)
    if not questions:
        return "❌ 近一年的行程数据太少，还出不了题。"
    picked = rng.sample(questions, min(count, len(questions)))
    return json.dumps({
        "host_rules": [
            "一次只问一题，列出四个选项，等玩家回答后再公布答案和 fact。",
            "不要提前透露 answer_index，也不要一次展示所有题目。",
            "全部答完后报出得分，并给一句俏皮的点评。",
        ],
        "questions": picked,
    }, ensure_ascii=False, indent=2)


# -- v1.5.1 Prompt templates ------------------------------------------------------
# MCP clients list these as ready-made commands, so nobody has to remember tools.


@mcp.prompt(title="每日早报")
def daily_briefing() -> str:
    """今天用车前需要知道的事"""
    return ("请给我一份简短的用车早报，不超过 150 字。依次调用 tesla_parking_status、tesla_alerts 和 "
            "tesla_weather，告诉我电量够不够今天用、有没有需要处理的告警、天气是否影响用车。没有异常就一句话带过。")


@mcp.prompt(title="长途出发前检查")
def road_trip_check(destination: str) -> str:
    """检查电量、胎压和能否到达目的地"""
    return (f"我准备开车去「{destination}」。请调用 tesla_trip_feasibility（destination 填这个地点）、"
            "tesla_tpms_status 和 tesla_alerts，先用一句话告诉我能不能直接出发，再列出出发前要做的事。"
            "如果需要途中补电，再用 tesla_charger_ranking 看看我以前用过的快充站，只推荐确定顺路的。")


@mcp.prompt(title="周末复盘")
def weekly_review() -> str:
    """回顾这一周的用车情况"""
    return ("请复盘我这一周的用车。调用 tesla_period_insights（period 填 week）和 tesla_achievement_wall，"
            "说说和上周相比最明显的两三个变化、可能的原因，以及离哪个成就最近。语气轻松，不要罗列所有数字。")


@mcp.prompt(title="爱车日记")
def car_diary(personality: str = "tsundere") -> str:
    """让车用第一人称写这一周的日记"""
    return (f"请调用 get_car_diary_material（personality 填 {personality}），"
            "然后按返回的 writing_guide 写日记，直接给出日记正文。")


@mcp.prompt(title="猜猜我的车")
def car_quiz() -> str:
    """用真实用车数据玩问答游戏"""
    return "我们来玩「猜猜我的车」。请调用 generate_car_trivia 出 5 道题，按 host_rules 主持，一次只问一题。"


@mcp.prompt(title="这趟为什么费电")
def explain_last_drive() -> str:
    """分析最近一次行程的能耗"""
    return ("请调用 tesla_energy_breakdown 分析我最近一次行程，用大白话解释比平时多用或少用电的原因，"
            "并说明哪些是我能改变的。")


# -- Entry point ---------------------------------------------------------------

if __name__ == "__main__":
    _log.info(f"TeslaMate MCP Server {VERSION} starting...")
    _log.info(f"Database: {DB_HOST}:{DB_PORT}/{DB_NAME} (Car ID: {CAR_ID})")
    _log.info(f"Transport: {MCP_TRANSPORT} | Units: {'metric' if USE_METRIC_UNITS else 'imperial'}")
    if MCP_DEBUG:
        _log.info("Debug mode: MCP_DEBUG=true - verbose logging enabled")

    # Initialize database connection pool at startup (fail fast if misconfigured)
    _log.info("Initializing database connection pool...")
    _init_pool()
    _log.info("Database connection pool ready")

    if MCP_TRANSPORT == "streamable-http":
        _log.info(f"HTTP server listening on {HTTP_HOST}:{HTTP_PORT}")
        # Configure uvicorn access log with timestamps
        import uvicorn
        access_logger = logging.getLogger("uvicorn.access")
        access_logger.handlers.clear()
        access_handler = logging.StreamHandler(sys.stdout)
        access_handler.setFormatter(logging.Formatter(
            fmt="%(asctime)s %(client_addr)s - \"%(method)s %(path)s\" %(status_code)s",
            datefmt="%Y-%m-%d %H:%M:%S%z",
        ))
        access_logger.addHandler(access_handler)
        access_logger.setLevel(logging.DEBUG if MCP_DEBUG else logging.INFO)
        mcp.run(transport="streamable-http", host=HTTP_HOST, port=HTTP_PORT)
    else:
        mcp.run()
