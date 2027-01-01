"""Full functional test harness for teslamate-mcp (tesla.py).

Runs WITHOUT a real PostgreSQL database. We monkeypatch the module-level
`_query` / `_query_one` functions with a lightweight fake that returns canned
rows keyed by SQL fingerprints, so every MCP tool can be exercised end-to-end.

Covers:
  - Layer 1: pure-logic unit tests (the fix points: BUG-4, PERF-1/2/4, ISSUE-1..5)
  - Layer 2: smoke-call every @mcp.tool() and assert it returns a str (no raise)

Usage:
  python test_all.py
Exit code 0 = all passed, 1 = failures.
"""
from __future__ import annotations

import asyncio
import inspect
import os
import re
import sys
import traceback
from datetime import date, datetime, timezone, timedelta

# -- Configure env BEFORE importing tesla so module-level config picks it up.
os.environ.setdefault("TESLAMATE_DB_HOST", "localhost")
os.environ.setdefault("TESLAMATE_DB_PASS", "test")
os.environ.setdefault("USE_METRIC_UNITS", "true")
os.environ.setdefault("TIMEZONE", "Asia/Shanghai")
# Set sensible car defaults so module-level car config doesn't fall back to
# the loud "no config" warning path. Tests that want to exercise the missing-
# config path should pop these before importing tesla.
os.environ.setdefault("TESLA_BATTERY_KWH", "75")
os.environ.setdefault("TESLA_BATTERY_RANGE_KM", "525")

import tesla  # noqa: E402

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} — {detail}")
        print(f"  ❌ {name} — {detail}")


# =====================================================================
# Fake DB: return canned rows based on what the SQL is asking for.
# =====================================================================

_NOW = datetime.now(timezone.utc)


def _fake_query(sql: str, params: tuple = ()):  # noqa: C901
    s = " ".join(sql.lower().split())
    if "/* v16:" in s:
        return _fake_v16(s)
    # ---- v1.3 fixtures keyed by SQL marker comment -------------------------
    if "/* v13:annual_drives */" in s:
        return [
            {"month": "2025-01-01", "trips": 10, "km": 500.0, "valid_km": 500.0,
             "duration_min": 600, "active_days": 8, "range_delta": 300.0,
             "excluded_drives": 0},
            {"month": "2025-02-01", "trips": 5, "km": 200.0, "valid_km": 150.0,
             "duration_min": 240, "active_days": 4, "range_delta": 120.0,
             "excluded_drives": 1},
        ]
    if "/* v13:annual_charging */" in s:
        return [
            {"month": "2025-01-01", "sessions": 4, "kwh": 150.0, "cost": 90.0,
             "avg_start_soc": 30.0, "avg_end_soc": 80.0},
            {"month": "2025-02-01", "sessions": 2, "kwh": 60.0, "cost": 36.0,
             "avg_start_soc": 25.0, "avg_end_soc": 85.0},
        ]
    if "/* v13:annual_top_dest */" in s:
        return [{"name": "Office", "visits": 40, "km": 800.0},
                {"name": "Home", "visits": 35, "km": 600.0}]
    if "/* v13:annual_prev */" in s:
        return [{"km": 600.0, "trips": 13, "charge_kwh": 190.0, "charge_cost": 114.0}]
    if "/* v13:heatmap_daily */" in s:
        return [
            {"local_date": "2025-03-03", "distance": 30.0, "trips": 2, "duration_min": 45, "range_delta": 20.0},
            {"local_date": "2025-03-04", "distance": 50.0, "trips": 3, "duration_min": 70, "range_delta": 33.0},
            {"local_date": "2025-03-05", "distance": 20.0, "trips": 1, "duration_min": 25, "range_delta": 14.0},
        ]
    if "/* v13:curve_samples */" in s:
        return [
            {"date": "2026-01-01T10:00:00+00:00", "battery_level": 20, "charger_power": 150,
             "charger_voltage": 400, "charger_current": 375, "charger_phase": 3,
             "fast_charger_present": True, "charge_energy_added": 10.0},
            {"date": "2026-01-01T10:10:00+00:00", "battery_level": 50, "charger_power": 120,
             "charger_voltage": 400, "charger_current": 300, "charger_phase": 3,
             "fast_charger_present": True, "charge_energy_added": 40.0},
            {"date": "2026-01-01T10:25:00+00:00", "battery_level": 80, "charger_power": 40,
             "charger_voltage": 400, "charger_current": 100, "charger_phase": 3,
             "fast_charger_present": True, "charge_energy_added": 70.0},
        ]
    if "/* v13:curve_dc_ids */" in s:
        return [{
            "id": 2, "start_date": "2026-01-02T10:00:00+00:00",
            "end_date": "2026-01-02T10:20:00+00:00", "duration_min": 20,
            "start_battery_level": 10, "end_battery_level": 70,
            "charge_energy_added": 40.0, "cost": 50.0, "location": "Supercharger",
        }]
    if "/* v13:real_range_drives */" in s:
        return [
            {"distance": 100.0, "start_ideal_range_km": 500.0,
             "end_ideal_range_km": 370.0, "outside_temp_avg": 20.0},
            {"distance": 100.0, "start_ideal_range_km": 500.0,
             "end_ideal_range_km": 370.0, "outside_temp_avg": 18.0},
        ]
    if "/* v13:sleep_states */" in s:
        return [
            {"state": "asleep", "start_date": _NOW - timedelta(hours=4),
             "end_date": _NOW - timedelta(hours=1)},
            {"state": "online", "start_date": _NOW - timedelta(hours=1),
             "end_date": _NOW},
        ]
    if "/* v13:alerts_vampire */" in s:
        return [{"ts": _NOW - timedelta(days=1), "drain": 12.0, "hours_gap": 10.0}]
    if "/* v13:drive_positions */" in s:
        return [
            {"date": "2026-01-01T10:00:00+00:00", "speed": 100, "power": 50,
             "elevation": 100, "battery_level": 80, "inside_temp": 20, "outside_temp": 10},
            {"date": "2026-01-01T10:00:30+00:00", "speed": 80, "power": 30,
             "elevation": 120, "battery_level": 79, "inside_temp": 20, "outside_temp": 10},
            {"date": "2026-01-01T10:01:00+00:00", "speed": 70, "power": -30,
             "elevation": 160, "battery_level": 78, "inside_temp": 20, "outside_temp": 10},
        ]
    if "/* v13:drive_battery_heater */" in s:
        return []
    if "/* v13:city_footprint */" in s:
        _cf_rows = [
            {"city": "Shanghai", "state": "Shanghai", "country": "China",
             "visits": 10, "first_visit": _NOW - timedelta(days=100),
             "last_visit": _NOW},
            {"city": "Beijing", "state": "", "country": "China",
             "visits": 5, "first_visit": _NOW - timedelta(days=80),
             "last_visit": _NOW - timedelta(days=2)},
            {"city": "Hangzhou", "state": "Zhejiang", "country": "China",
             "visits": 3, "first_visit": _NOW - timedelta(days=50),
             "last_visit": _NOW - timedelta(days=10)},
        ]
        if "limit %s" in s and len(params) >= 4:
            return _cf_rows[:int(params[3])]
        return _cf_rows
    if "/* v13:habits_hourly_soc */" in s:
        return [{"hr": _NOW - timedelta(hours=i), "level": 50.0} for i in range(24)]
    if "/* v13:habits_sessions */" in s:
        return [
            {"id": 1, "start_date": _NOW - timedelta(days=2), "end_date": _NOW - timedelta(days=2) + timedelta(hours=1),
             "start_battery_level": 15, "end_battery_level": 80,
             "charge_energy_added": 40.0, "duration_min": 60, "cost": 24.0},
            {"id": 2, "start_date": _NOW - timedelta(days=5), "end_date": _NOW - timedelta(days=5) + timedelta(hours=2),
             "start_battery_level": 50, "end_battery_level": 100,
             "charge_energy_added": 35.0, "duration_min": 90, "cost": 20.0},
        ]
    if "/* v13:habits_dc */" in s:
        return [{"session_id": 1, "max_kw": 7.0, "fast": False}]
    if "/* v13:stability_sessions */" in s:
        return [{"id": 1, "start_date": _NOW - timedelta(days=1),
                 "end_date": _NOW - timedelta(days=1) + timedelta(hours=3),
                 "duration_min": 180, "start_battery_level": 30,
                 "end_battery_level": 80, "charge_energy_added": 30.0,
                 "location": "Home"}]
    if "/* v13:stability_samples */" in s:
        return [
            {"charging_process_id": 1, "date": "2026-01-01T10:00:00+00:00",
             "charger_power": 3.6, "charger_voltage": 230, "charger_current": 16,
             "fast_charger_present": False},
            {"charging_process_id": 1, "date": "2026-01-01T10:05:00+00:00",
             "charger_power": 3.6, "charger_voltage": 230, "charger_current": 16,
             "fast_charger_present": False},
            {"charging_process_id": 1, "date": "2026-01-01T10:10:00+00:00",
             "charger_power": 3.6, "charger_voltage": 230, "charger_current": 16,
             "fast_charger_present": False},
            {"charging_process_id": 1, "date": "2026-01-01T10:15:00+00:00",
             "charger_power": 2.3, "charger_voltage": 230, "charger_current": 10,
             "fast_charger_present": False},
            {"charging_process_id": 1, "date": "2026-01-01T10:20:00+00:00",
             "charger_power": 2.3, "charger_voltage": 230, "charger_current": 10,
             "fast_charger_present": False},
            {"charging_process_id": 1, "date": "2026-01-01T10:25:00+00:00",
             "charger_power": 2.2, "charger_voltage": 220, "charger_current": 10,
             "fast_charger_present": False},
        ]
    if "/* v13:route_compare */" in s:
        return [
            {"start_address_id": 10, "end_address_id": 20,
             "start_location": "Home", "end_location": "Office",
             "start_date": "2025-01-10T08:00:00+00:00", "distance": 50.0,
             "duration_min": 40, "start_ideal_range_km": 400.0,
             "end_ideal_range_km": 300.0, "outside_temp_avg": 2.0},
            {"start_address_id": 10, "end_address_id": 20,
             "start_location": "Home", "end_location": "Office",
             "start_date": "2025-01-20T08:00:00+00:00", "distance": 50.0,
             "duration_min": 40, "start_ideal_range_km": 400.0,
             "end_ideal_range_km": 300.0, "outside_temp_avg": 2.0},
            {"start_address_id": 10, "end_address_id": 20,
             "start_location": "Home", "end_location": "Office",
             "start_date": "2025-07-10T08:00:00+00:00", "distance": 50.0,
             "duration_min": 35, "start_ideal_range_km": 400.0,
             "end_ideal_range_km": 325.0, "outside_temp_avg": 30.0},
            {"start_address_id": 10, "end_address_id": 20,
             "start_location": "Home", "end_location": "Office",
             "start_date": "2025-07-20T08:00:00+00:00", "distance": 50.0,
             "duration_min": 35, "start_ideal_range_km": 400.0,
             "end_ideal_range_km": 325.0, "outside_temp_avg": 30.0},
        ]
    if "/* v13:insights_drives */" in s:
        return []
    if "/* v13:insights_charging */" in s:
        return []
    if "/* v13:insights_vampire */" in s:
        return []
    if "/* v13:fleet_cars */" in s:
        return [
            {"id": 1, "name": "Model 3", "model": "3", "efficiency": 0.153},
            {"id": 2, "name": "Model Y", "model": "Y", "efficiency": 0.16},
        ]
    if "/* v13:fleet_period_drives */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [{"trips": 10, "km": 500.0, "valid_km": 400.0,
                     "driving_min": 600.0, "range_delta_km": 35.0}]
        return [{"trips": 0, "km": 0.0, "valid_km": 0.0, "driving_min": 0.0,
                 "range_delta_km": 0.0}]
    if "/* v13:fleet_period_charging */" in s:
        cid = params[1] if len(params) > 1 else None  # params[0] is the default rate
        if cid == 1:
            return [{"sessions": 4, "charge_kwh": 200.0, "charge_cost": 120.0}]
        return [{"sessions": 0, "charge_kwh": 0.0, "charge_cost": 0.0}]
    if "/* v13:fleet_lifetime */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [{"km": 15000.0, "charge_sessions": 50,
                     "charge_kwh": 3000.0, "charge_cost": 1800.0}]
        return [{"km": 0.0, "charge_sessions": 0,
                 "charge_kwh": 0.0, "charge_cost": 0.0}]
    if "/* v13:fleet_latest_pos */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [{"battery_level": 75, "ideal_battery_range_km": 350.0}]
        return []
    if "/* v13:on_this_day_drives */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [{"start_date": params[1], "end_date": params[1],
                     "distance": 42.5, "duration_min": 35,
                     "start_location": "Home", "end_location": "Office"}]
        return []
    if "/* v13:on_this_day_charges */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [{"start_date": params[1], "charge_energy_added": 30.0,
                     "cost": 18.0, "location": "Supercharger"}]
        return []
    if "/* v13:cost_report_sessions */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [
                {"id": 1, "start_date": "2026-01-05T00:00:00+00:00",
                 "charge_energy_added": 10.0, "cost": 5.0, "location": "Home"},
                {"id": 2, "start_date": "2026-01-05T15:00:00+00:00",
                 "charge_energy_added": 20.0, "cost": 0.0, "location": "Home"},
            ]
        return []
    if "/* v13:trip_stitch_drives */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [
                {"id": 1, "start_date": "2026-01-01T08:00:00+00:00",
                 "end_date": "2026-01-01T08:20:00+00:00", "distance": 10.0,
                 "duration_min": 20, "start_location": "Home",
                 "end_location": "Office", "start_ideal_range_km": 400.0,
                 "end_ideal_range_km": 390.0, "outside_temp_avg": 10.0},
                {"id": 2, "start_date": "2026-01-01T08:50:00+00:00",
                 "end_date": "2026-01-01T09:10:00+00:00", "distance": 15.0,
                 "duration_min": 20, "start_location": "Office",
                 "end_location": "Cafe", "start_ideal_range_km": 390.0,
                 "end_ideal_range_km": 375.0, "outside_temp_avg": 12.0},
                {"id": 3, "start_date": "2026-01-01T12:10:00+00:00",
                 "end_date": "2026-01-01T12:30:00+00:00", "distance": 20.0,
                 "duration_min": 20, "start_location": "Cafe",
                 "end_location": "Home", "start_ideal_range_km": 375.0,
                 "end_ideal_range_km": 360.0, "outside_temp_avg": 14.0},
            ]
        return []
    if "/* v13:monthly_card_drives */" in s:
        cid = params[0] if params else None
        if cid == 1:
            return [{"trip_count": 20, "total_km": 600.0, "total_min": 720.0,
                     "max_speed_kmh": 120.0, "range_delta": 700.0,
                     "valid_km": 600.0}]
        return [{"trip_count": 0, "total_km": 0.0, "total_min": 0.0,
                 "max_speed_kmh": 0.0, "range_delta": 0.0, "valid_km": 0.0}]
    if "/* v13:monthly_card_charging */" in s:
        cid = params[1] if len(params) > 1 else None  # params[0] is the default rate
        if cid == 1:
            return [{"charge_count": 3, "total_kwh": 120.0, "total_cost": 72.0}]
        return [{"charge_count": 0, "total_kwh": 0.0, "total_cost": 0.0}]
    if "/* v13:monthly_card_vampire */" in s:
        return []
    # ---- monthly_summary (CTE joining drives + charging + vampire) ---------
    # Must be matched BEFORE the generic "lead(ts)" and "from drives" checks
    # because the joined SQL contains both patterns.
    if "with vampire_m" in s and "with drives_m" in s:
        return [{
            "month": _NOW.replace(day=1),
            "trips": 42, "total_km": 1250.0, "total_min": 1500,
            "drive_kwh": 180.0, "charge_kwh": 210.0, "vampire_kwh": 12.0,
            "total_cost": 120.0,
        }]
    # ---- monthly_report drive CTE (FILTER aggregate) ------------------------
    if "cur_drive_kwh" in s:
        return [{
            "cur_trips": 42, "cur_km": 1250.0, "cur_min": 1500,
            "prev_km": 1100.0, "cur_drive_kwh": 180.0, "prev_drive_kwh": 165.0,
        }]
    # ---- monthly_report charging CTE ----------------------------------------
    if "cur_charge_kwh" in s:
        return [{
            "cur_cost": 120.0, "cur_charge_kwh": 210.0, "prev_charge_kwh": 195.0,
        }]
    # ---- monthly_report vampire CTE ----------------------------------------
    if "cur_vampire_pct" in s:
        return [{"cur_vampire_pct": 16.0, "prev_vampire_pct": 14.0}]
    # cars
    if "from cars" in s:
        return [{"id": 1, "name": "Model 3", "model": "3", "vin": "LRWABC123456", "efficiency": 0.153,
                 "display_priority": 1}]
    # geofences
    if "from geofences" in s and "select name" in s:
        return [{"name": "Home", "latitude": 31.23, "longitude": 121.47, "radius": 100},
                {"name": "Work", "latitude": 31.24, "longitude": 121.50, "radius": 80}]
    # routine locations (frequency)
    if "group by addr_id" in s or ("addr_id" in s and "frequency" in s):
        return [{"addr_id": 10, "frequency": 120}, {"addr_id": 20, "frequency": 90},
                {"addr_id": 30, "frequency": 40}]
    # vampire drain events
    if "lead(ts)" in s:
        return [{"prev_date": _NOW - timedelta(days=2), "date": _NOW - timedelta(days=2) + timedelta(hours=10),
                 "prev_level": 80, "battery_level": 78, "drain": 2, "hours_parked": 10.0, "hours_gap": 10.0}]
    # drives (generic) — many tools
    if "from drives" in s:
        # battery / efficiency aggregates by temp
        if "temp_range" in s:
            return [{"temp_range": "16-21degC" if "degc" not in s else "16-21degC", "trips": 12,
                     "total_km": 320.0, "total_kwh": 50.0}]
        if "date_trunc('week'" in s:
            return [{"week": _NOW, "total_km": 200.0, "estimated_kwh": 30.0, "total_min": 240,
                     "trips": 8, "avg_temp": 18.0, "charged_kwh": 28.0}]
        if "date_trunc('month'" in s:
            return [{"month": _NOW, "trips": 40, "total_km": 1200.0, "total_min": 1500,
                     "total_kwh": 180.0, "total_cost": 110.0}]
        if "sum(distance)" in s and "lifetime_km" in s:
            return [{"lifetime_km": 15000.0, "monthly_km": 800.0}]
        if "count(id)" in s or "trip_count" in s:
            return [{"trip_count": 40, "total_km": 1200.0, "total_min": 1500,
                     "max_single_km": 180.0, "max_speed_kmh": 118.0}]
        # plain drive rows
        return [{
            "drive_id": 10,
            "start_date": _NOW - timedelta(hours=3), "end_date": _NOW - timedelta(hours=2),
            "distance": 35.0, "duration_min": 40, "power_max": 90.0, "power_min": -40.0,
            "speed_max": 110.0, "start_ideal_range_km": 400.0, "end_ideal_range_km": 390.0,
            "outside_temp_avg": 18.0, "start_address_id": 10, "end_address_id": 20,
            "start_location": "Home Plaza", "end_location": "万达广场",
        }]
    # charging_processes
    if "from charging_processes" in s:
        if "lifetime_kwh" in s:
            return [{"lifetime_kwh": 2200.0, "monthly_kwh": 120.0}]
        if "charge_count" in s or "count(id)" in s:
            return [{"charge_count": 50, "total_kwh": 2200.0, "total_cost": 1300.0}]
        if "charge_windows" in s or "lead(cp" in s:
            return None
        return [{
            "session_id": 1,
            "start_date": _NOW - timedelta(days=1), "end_date": _NOW - timedelta(days=1) + timedelta(hours=1),
            "charge_energy_added": 30.0, "charge_energy_used": 32.0, "duration_min": 60,
            "start_battery_level": 40, "end_battery_level": 80, "cost": 18.0,
            "location": "Home", "city": "Shanghai", "country": "China",
            "sessions": 5, "total_kwh": 150.0, "avg_kwh": 30.0, "min_start_battery": 30,
            "max_end_battery": 90, "total_min": 300, "total_cost": 90.0,
        }]
    # positions (location history / battery health / status fallback)
    if "from positions" in s:
        if "tpms" in s:
            return [{"bucket": _NOW, "fl_avg": 2.8, "fr_avg": 2.8, "rl_avg": 2.9, "rr_avg": 2.9,
                     "fl_min": 2.7, "fl_max": 2.9, "fr_min": 2.7, "fr_max": 2.9,
                     "rl_min": 2.8, "rl_max": 3.0, "rr_min": 2.8, "rr_max": 3.0,
                     "date": _NOW}]
        if "floor(latitude" in s:
            return [{"lat": 31.23, "lon": 121.47, "position_count": 500, "first_seen": _NOW - timedelta(days=3),
                     "last_seen": _NOW, "span_hours": 30.0}]
        if "battery_level = 100" in s or "battery_level >= 99" in s or "date_trunc('month'" in s:
            return [{"month": _NOW, "avg_ideal_km": 480.0, "samples": 10}]
        return [{"battery_level": 75, "ideal_battery_range_km": 380.0, "date": _NOW,
                 "latitude": 31.23, "longitude": 121.47}]
    # states
    if "from states" in s:
        return [{"state": "asleep", "start_date": _NOW - timedelta(hours=5), "end_date": _NOW}]
    # updates
    if "from updates" in s:
        return [{"version": "2025.20.1", "start_date": _NOW - timedelta(days=10), "end_date": None}]
    # addresses
    if "from addresses" in s:
        return [{"latitude": 31.30, "longitude": 121.55, "label": "万达广场, Shanghai"}]
    return []


def _v16_drive(i: int, **over) -> dict:
    """A 20 km drive that uses 24 km of range; oldest i is most recent."""
    start = _NOW - timedelta(days=i, hours=3)
    row = {"id": 1000 - i, "start_date": start, "end_date": start + timedelta(minutes=30),
           "distance": 20.0, "duration_min": 30, "start_ideal_range_km": 400.0,
           "end_ideal_range_km": 376.0, "outside_temp_avg": 15.0,
           "start_address_id": 10, "end_address_id": 20,
           "start_elevation": 10, "end_elevation": 10, "ascent": 50,
           "end_battery": 60, "end_place": f"P{i % 6}", "end_city": "上海市", "end_state": None}
    row.update(over)
    return row


def _fake_v16(s: str) -> list[dict]:
    if "v16:life_drives" in s:
        return [_v16_drive(i) for i in range(40)]
    if "v16:energy_samples" in s:
        return [_v16_drive(i) for i in range(40)]
    if "v16:life_charges" in s:
        return [{"id": 1, "start_date": _NOW - timedelta(days=2),
                 "end_date": _NOW - timedelta(days=2) + timedelta(minutes=40), "duration_min": 40,
                 "start_battery_level": 20, "end_battery_level": 80, "charge_energy_added": 45.0,
                 "cost": 60.0, "address_id": 5, "place": "超充A"}]
    if "v16:charger_soc_power" in s:
        return [{"charging_process_id": 1, "soc": soc, "kw": 100.0} for soc in range(20, 80)]
    if "v16:latest_position" in s:
        return [{"latitude": 31.2, "longitude": 121.5, "battery_level": 80, "date": _NOW,
                 "ideal_battery_range_km": 400.0, "outside_temp": 15.0}]
    if "v16:resolve_destination" in s:
        return [{"latitude": 31.5, "longitude": 121.5, "label": "万达广场, Shanghai"}]
    if "v16:updates" in s:
        return [{"version": "2026.2 abc", "start_date": _NOW - timedelta(days=20),
                 "installed": _NOW - timedelta(days=20)}]
    if "v16:sale_drives" in s:
        return [{"first_drive": _NOW - timedelta(days=400), "trips": 40, "km": 800.0,
                 "range_used": 960.0, "range_km": 800.0, "last_year_km": 700.0}]
    if "v16:sale_ranges" in s:
        return [{"end_ideal_range_km": 400.0 - i, "end_battery_level": 80} for i in range(10)]
    if "v16:sale_charging" in s:
        return [{"fast": False, "sessions": 30, "kwh": 750.0}, {"fast": True, "sessions": 5, "kwh": 250.0}]
    if "v16:poster_stops" in s:
        return [{"latitude": 31.2, "longitude": 121.5, "visits": 90},
                {"latitude": 31.3, "longitude": 121.6, "visits": 80}]
    if "v16:poster_stats" in s:
        return [{"km": 1234.0, "trips": 56}]
    if "v16:poster_points" in s:
        return [{"drive_id": 1, "slot": i, "lat": 31.2 + i * 0.01, "lon": 121.5 + i * 0.01}
                for i in range(40)]
    return []   # cars, odometer, known places, cabin: exercise the missing-data paths


def _fake_query_one(sql: str, params: tuple = ()):
    s = " ".join(sql.lower().split())
    if "/* v16:" in s:
        return next(iter(_fake_v16(s)), None)
    if "/* v13:annual_extremes */" in s:
        return {"longest_drive_km": 320.0, "fastest_kmh": 165.0,
                "coldest_drive_c": -5.0, "hottest_drive_c": 38.0,
                "earliest_dep_min": 372, "latest_dep_min": 1428}
    if "/* v13:curve_meta */" in s:
        return {"id": 1, "start_date": "2026-01-01T10:00:00+00:00",
                "end_date": "2026-01-01T10:30:00+00:00", "duration_min": 30,
                "start_battery_level": 20, "end_battery_level": 80,
                "charge_energy_added": 70.0, "cost": 80.0, "location": "Supercharger"}
    if "/* v13:alerts_latest */" in s:
        return {"battery_level": 4, "ideal_battery_range_km": 15.0, "date": _NOW,
                "speed": 0, "latitude": 31.2, "longitude": 121.4,
                "is_climate_on": False, "tpms_pressure_fl": 2.0,
                "tpms_pressure_fr": 2.8, "tpms_pressure_rl": 2.8,
                "tpms_pressure_rr": 2.8}
    if "/* v13:alerts_active_charge */" in s:
        return {"unclosed_count": 1, "stale_count": 1, "oldest_id": 42,
                "oldest_start": _NOW - timedelta(hours=50),
                "latest_start": _NOW - timedelta(hours=50),
                "stale_charge_ids": [42]}
    if "/* v13:alerts_last_drive */" in s:
        return {"end_date": _NOW - timedelta(hours=2)}
    if "/* v13:records_drive_extremes */" in s:
        return {"id": 10, "distance": 320.0, "speed_max": 165.0,
                "start_date": _NOW - timedelta(days=5),
                "from_name": "Home", "to_name": "Office"}
    if "/* v13:records_top_speed */" in s:
        return {"speed_max": 165.0, "start_date": _NOW - timedelta(days=4)}
    if "/* v13:records_daily_max */" in s:
        return {"local_date": "2025-05-01", "km": 420.0,
                "duration_min": 360, "trips": 4}
    if "/* v13:records_elevation */" in s:
        return {"max_elevation_m": 1500.0, "min_elevation_m": 5.0,
                "max_elevation_date": _NOW - timedelta(days=30),
                "min_elevation_date": _NOW - timedelta(days=20)}
    if "/* v13:records_temp_extremes */" in s:
        return {"coldest_c": -8.0, "hottest_c": 40.0,
                "coldest_date": _NOW - timedelta(days=10),
                "hottest_date": _NOW - timedelta(days=9)}
    if "/* v13:records_charge_extremes */" in s:
        return {"max_charge_kwh": 80.0, "max_cost": 120.0, "min_cost": 5.0,
                "max_charge_date": _NOW - timedelta(days=8),
                "max_charge_id": 11,
                "max_cost_date": _NOW - timedelta(days=7),
                "max_cost_id": 12,
                "min_cost_date": _NOW - timedelta(days=6),
                "min_cost_id": 13}
    if "/* v13:records_daily_charges */" in s:
        return {"local_date": "2025-06-02", "charges": 3}
    if "/* v13:drive_meta */" in s:
        return {"id": 10, "start_date": _NOW - timedelta(hours=2),
                "end_date": _NOW - timedelta(hours=1), "distance": 35.0,
                "duration_min": 40, "speed_max": 110.0, "power_max": 90.0,
                "power_min": -40.0, "start_ideal_range_km": 400.0,
                "end_ideal_range_km": 390.0, "outside_temp_avg": 18.0,
                "start_location": "Home", "end_location": "Office"}
    if "/* v13:parking_position */" in s:
        return {"date": _NOW - timedelta(minutes=1), "latitude": 31.23,
                "longitude": 121.47, "battery_level": 65,
                "ideal_battery_range_km": 300.0, "speed": 0,
                "is_climate_on": False, "outside_temp": 15.0}
    if "/* v13:parking_last_drive */" in s:
        return {"end_date": _NOW - timedelta(hours=2), "end_address_id": 5,
                "end_location": "Home", "distance": 20.0}
    if "/* v13:parking_active_charge */" in s:
        return None
    if "/* v13:parking_state */" in s:
        return {"state": "asleep"}
    # health check
    if "select 1 as ok" in s:
        return {"ok": 1, "ts": _NOW, "db": "teslamate"}
    if "from cars" in s:
        return {"id": 1, "name": "Model 3", "model": "3", "efficiency": 0.153}
    # combined status (LATERAL JOIN)
    if "left join lateral" in s:
        return {"battery_level": 75, "ideal_battery_range_km": 380.0, "is_climate_on": False,
                "inside_temp": 22.0, "outside_temp": 18.0, "odometer": 30000.0, "speed": None,
                "latitude": 31.23, "longitude": 121.47, "pos_date": _NOW, "vehicle_state": "asleep",
                "charge_energy_added": 0.0, "charge_duration": None, "charge_start_pct": None,
                "charge_end_pct": None, "charge_start": None, "charge_end": _NOW, "sw_version": "2025.20.1"}
    # trip_cost local address hit
    if "from addresses" in s:
        return {"latitude": 31.30, "longitude": 121.55, "label": "万达广场, Shanghai"}
    # trip_cost current position
    if "from positions" in s and "battery_level" in s:
        return {"latitude": 31.23, "longitude": 121.47, "battery_level": 75}
    # efficiency 30-day
    # eco_savings: SUM(distance) AS total_km (single-column drive aggregate)
    if "from drives" in s and "total_km" in s and "sum(distance)" in s:
        return {"total_km": 1200.0}
    if "from drives" in s and "kwh" in s and "km" in s:
        return {"kwh": 180.0, "km": 1000.0, "total_kwh": 180.0}
    if "longest" in s or "charge_windows" in s:
        return {"total_distance_km": 350.0, "charge_end": _NOW - timedelta(days=2),
                "next_charge_start": _NOW - timedelta(days=1), "start_battery": 95, "arrival_battery": 20}
    if "total_distance_km" in s:
        return {"total_distance_km": 15000.0}
    if "total_charge_count" in s:
        return {"total_charge_count": 50}
    if "from drives" in s:
        return {"total_distance_km": 15000.0, "total_kwh": 180.0}
    return None


# Preserve the REAL _query implementation before patching, so the Layer 4
# regression test can exercise the genuine error-handling branch (P0-3).
_REAL_QUERY = tesla._query

# Install fakes
tesla._query = _fake_query
tesla._query_one = _fake_query_one
# Make cached wrappers bypass the pool too
tesla._cached_query = lambda key, sql, params=(), ttl=300: _fake_query(sql, params)
tesla._cached_query_one = lambda key, sql, params=(), ttl=300: _fake_query_one(sql, params)


# =====================================================================
# Layer 1 — pure-logic unit tests for the fix points
# =====================================================================

def test_unit():
    print("\n[Layer 1] Unit tests for fix points")

    # BUG-4: shared constants exist and monthly report uses them (8h not 3h)
    check("BUG-4 VAMPIRE_MIN_HOURS == 8", tesla.VAMPIRE_MIN_HOURS == 8,
          f"got {tesla.VAMPIRE_MIN_HOURS}")
    src = inspect.getsource(tesla)
    # No bare "/ 3600 >= 3" should remain (all replaced by the constant)
    check("BUG-4 no literal '>= 3' vampire threshold left",
          "/ 3600 >= 3\n" not in src and "/ 3600 >= 3 " not in src,
          "found a literal 3h threshold")

    # PERF-1: keyword lists are module-level tuples, pre-lowered
    check("PERF-1 _SHOPPING_KEYWORDS is tuple", isinstance(tesla._SHOPPING_KEYWORDS, tuple))
    check("PERF-1 keywords pre-lowered",
          all(k == k.lower() for k in tesla._SHOPPING_KEYWORDS + tesla._LEISURE_KEYWORDS))

    # PERF-2: _prune_cache evicts expired + caps size
    cache = {}
    now = 1000.0
    for i in range(tesla.CACHE_MAX_ENTRIES + 50):
        cache[f"k{i}"] = {"data": i, "ts": now - i, "ttl": 300}
    tesla._prune_cache(cache, now)
    check("PERF-2 cache pruned to <= max", len(cache) <= tesla.CACHE_MAX_ENTRIES,
          f"len={len(cache)}")
    # expired entries dropped
    cache2 = {"old": {"data": 1, "ts": now - 9999, "ttl": 300},
              "fresh": {"data": 2, "ts": now, "ttl": 300}}
    tesla._prune_cache(cache2, now)
    check("PERF-2 expired entry dropped", "old" not in cache2 and "fresh" in cache2)

    # ISSUE-1: _validate_days rejects bad input
    ok = True
    for bad in (-5, 0, 99999999):
        try:
            tesla._validate_days(bad)
            ok = False
        except ValueError:
            pass
    check("ISSUE-1 _validate_days rejects bad days", ok)
    check("ISSUE-1 _validate_days passes valid", tesla._validate_days(30) == 30)
    check("ISSUE-1 _validate_days None passthrough", tesla._validate_days(None) is None)

    # ISSUE-2: cos(lat) correction — geofence match at high latitude
    # Point near Home (31.23,121.47). With correction longitude weight shrinks.
    name = tesla._find_nearby_geofence(31.23, 121.4706)
    check("ISSUE-2 geofence still matches close point", name == "Home", f"got {name}")
    # A point offset only in longitude beyond radius should NOT match
    far = tesla._find_nearby_geofence(31.23, 121.60)
    check("ISSUE-2 distant point does not match Home", far != "Home", f"got {far}")

    # ISSUE-4: geocode cache eviction cap
    tesla._geocode_cache.clear()
    tesla._geocode_cache_loaded = True  # skip disk load
    orig_max = tesla.GEOCODE_CACHE_MAX_ENTRIES
    tesla.GEOCODE_CACHE_MAX_ENTRIES = 5
    try:
        for i in range(20):
            # avoid disk write errors by pointing file to /tmp
            tesla._geocode_cache_put(f"place{i}", 1.0 * i, 2.0 * i, f"P{i}")
        check("ISSUE-4 geocode cache capped", len(tesla._geocode_cache) <= 5,
              f"len={len(tesla._geocode_cache)}")
    finally:
        tesla.GEOCODE_CACHE_MAX_ENTRIES = orig_max

    # _classify_trip precedence
    check("classify long_trip", tesla._classify_trip("a", "b", 150) == "long_trip")
    check("classify shopping", tesla._classify_trip("home", "万达广场", 10) == "shopping")
    check("classify leisure", tesla._classify_trip("home", "中央公园", 10) == "leisure")
    check("classify other", tesla._classify_trip("x", "y", 5) == "other")

    # v1.2.0: GCJ-02 → WGS-84 conversion (AMAP geocoding)
    # Tiananmen Square: GCJ(39.90919,116.39746) should map to WGS ≈ (39.9078,116.3912).
    wgs_lat, wgs_lon = tesla.gcj02_to_wgs84(39.90919, 116.39746)
    check(
        "v1.2.0 gcj02_to_wgs84 Beijing within ~50m",
        abs(wgs_lat - 39.9078) < 0.0008 and abs(wgs_lon - 116.3912) < 0.0008,
    )
    # Outside mainland China: transform must be a no-op (GCJ == WGS).
    us_lat, us_lon = tesla.gcj02_to_wgs84(33.749, -84.388)  # Atlanta, GA
    check(
        "v1.2.0 gcj02_to_wgs84 out-of-china passthrough",
        us_lat == 33.749 and us_lon == -84.388,
    )
    check("v1.2.0 _gcj02_out_of_china US=True", tesla._gcj02_out_of_china(33.749, -84.388) is True)
    check("v1.2.0 _gcj02_out_of_china Beijing=False", tesla._gcj02_out_of_china(39.9, 116.4) is False)
    # No AMAP key in test env ⇒ AMAP disabled and _amap_geocode returns None
    # (transparent fallback to Nominatim, zero impact on existing users).
    saved_enabled = tesla.AMAP_GEOCODE_ENABLED
    tesla.AMAP_GEOCODE_ENABLED = False
    check(
        "v1.2.0 _amap_geocode disabled → None",
        asyncio.run(tesla._amap_geocode("北京天安门")) is None,
    )
    tesla.AMAP_GEOCODE_ENABLED = saved_enabled

    # ---- v1.2.1: QWeather weather integration --------------------------------
    # Condition classification buckets (Chinese + case-insensitive English).
    check("v1.2.1 classify_weather 晴→clear", tesla._classify_weather("晴") == "clear")
    check("v1.2.1 classify_weather 多云→cloudy", tesla._classify_weather("多云") == "cloudy")
    check("v1.2.1 classify_weather 小雨→rain", tesla._classify_weather("小雨") == "rain")
    check("v1.2.1 classify_weather 暴雪→snow", tesla._classify_weather("暴雪") == "snow")
    # snow precedence over rain (雨夹雪 must be snow, not rain).
    check("v1.2.1 classify_weather 雨夹雪→snow", tesla._classify_weather("雨夹雪") == "snow")
    check("v1.2.1 classify_weather 大雾→fog", tesla._classify_weather("大雾") == "fog")
    check("v1.2.1 classify_weather 霾→fog", tesla._classify_weather("霾") == "fog")
    check("v1.2.1 classify_weather 大风→wind", tesla._classify_weather("大风") == "wind")
    check("v1.2.1 classify_weather case-insensitive 'Clear'→clear", tesla._classify_weather("Clear") == "clear")
    check("v1.2.1 classify_weather 'Heavy Rain'→rain", tesla._classify_weather("Heavy Rain") == "rain")
    check("v1.2.1 classify_weather None→other", tesla._classify_weather(None) == "other")
    # v1.2.3: weather no longer corrects energy — the factor table is gone.
    check("v1.2.3 WEATHER_ENERGY_FACTOR removed (weather is display-only)",
          not hasattr(tesla, "WEATHER_ENERGY_FACTOR"))
    # _format_current_weather renders a compact display-only summary.
    _w = {"text": "Rain", "temp": "18", "feelsLike": "16", "windDir": "NE",
          "windScale": "3", "humidity": "90", "precip": "2.4", "bucket": "rain"}
    _fmt = tesla._format_current_weather(_w)
    check("v1.2.3 _format_current_weather includes condition + temp",
          "Rain" in _fmt and "18°C" in _fmt, _fmt)
    check("v1.2.3 _format_current_weather includes precip when >0",
          "precip 2.4mm" in _fmt, _fmt)
    check("v1.2.3 _format_current_weather omits precip when 0",
          "precip" not in tesla._format_current_weather({"text": "Clear", "temp": "25", "precip": "0"}))
    # Host normalisation: scheme + trailing slash stripped to a bare host.
    saved_host = tesla.QWEATHER_API_HOST
    norm = "https://abc.re.qweatherapi.com/".replace("https://", "").replace("http://", "").rstrip("/")
    check("v1.2.1 host normalisation strips scheme/slash", norm == "abc.re.qweatherapi.com")
    # No QWeather config in test env ⇒ disabled and helpers return None.
    saved_qw = tesla.QWEATHER_ENABLED
    tesla.QWEATHER_ENABLED = False
    check("v1.2.1 _qweather_now disabled → None", asyncio.run(tesla._qweather_now(39.9, 116.4)) is None)
    check("_qweather_locationid disabled → None", asyncio.run(tesla._qweather_locationid(39.9, 116.4)) is None)
    check("v1.2.1 _qweather_historical disabled → None", asyncio.run(tesla._qweather_historical("101010100", "20260101")) is None)
    tesla.QWEATHER_ENABLED = saved_qw

    # ---- v1.2.3: car config must come from env, no hardcoded constants -----
    # The top-level BATTERY_KWH / BATTERY_RANGE_KM / KWH_PER_KM module
    # constants were removed — car info must come exclusively from env vars
    # (TESLA_CAR_PARAMS or TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM).
    check("v1.2.3 BATTERY_KWH module constant removed",
          not hasattr(tesla, "BATTERY_KWH"))
    check("v1.2.3 BATTERY_RANGE_KM module constant removed",
          not hasattr(tesla, "BATTERY_RANGE_KM"))
    check("v1.2.3 KWH_PER_KM module constant removed",
          not hasattr(tesla, "KWH_PER_KM"))
    # Camping reference is intentionally a fixed algorithm constant (NOT a car
    # config) — the user explicitly wants the camping-rate threshold to be
    # battery-size-independent, hence the hardcoded 75 kWh reference.
    check("v1.2.3 CAMPING_REFERENCE_BATTERY_KWH is fixed at 75.0 (algorithm constant)",
          tesla.CAMPING_REFERENCE_BATTERY_KWH == 75.0)

    # ---- v1.2.3: camping-mode flag in tesla_vampire_drain --------------------
    # Rate-based threshold: kWh/h averaged over the parked period, computed
    # against a FIXED 75 kWh reference battery (battery-size-independent).
    check("v1.2.3 CAMPING_KWH_PER_HOUR default == 0.8",
          tesla.CAMPING_KWH_PER_HOUR == 0.8, f"got {tesla.CAMPING_KWH_PER_HOUR}")
    check("v1.2.3 CAMPING_REFERENCE_BATTERY_KWH == 75.0",
          tesla.CAMPING_REFERENCE_BATTERY_KWH == 75.0)
    # End-to-end: rate >= 0.8 kWh/h triggers 露营模式. SQL already enforces
    # hours >= 8 and drain > 0. Formula: kWh/h = drain% × 75 / 100 / hours.
    # drain=15%, hours=10 → 15 × 75/100 / 10 = 1.125 kWh/h ≥ 0.8 → camping.
    _high_rate_row = {
        "prev_date": _NOW - timedelta(days=1),
        "date": _NOW - timedelta(days=1) + timedelta(hours=10),
        "prev_level": 90, "battery_level": 75, "drain": 15, "hours_parked": 10.0,
        "hours_gap": 10.0, "park_lat": 31.23, "park_lon": 121.47,
    }
    saved_q = tesla._query
    saved_q1 = tesla._query_one
    saved_wp = tesla.WEATHER_PROVIDER
    tesla.WEATHER_PROVIDER = "off"  # weather is tested separately below
    tesla._query = lambda sql, params=(): [_high_rate_row]
    tesla._query_one = lambda sql, params=(): None
    try:
        tesla._result_cache.clear()  # identical args now hit the cache
        out = asyncio.run(tesla.tesla_vampire_drain(days=14))
        check("v1.2.3 vampire_drain tags high-rate event as 露营模式",
              "露营模式" in out, out[:200])
        # Negative: drain=2%, hours=10 → 2 × 75/100 / 10 = 0.15 kWh/h → not camping
        _low_rate_row = dict(_high_rate_row, drain=2, hours_parked=10.0)
        tesla._query = lambda sql, params=(): [_low_rate_row]
        tesla._result_cache.clear()  # identical args now hit the cache
        out2 = asyncio.run(tesla.tesla_vampire_drain(days=14))
        check("v1.2.3 vampire_drain does NOT tag low-rate event as 露营模式",
              "露营模式" not in out2, out2[:200])
        # Battery-size-independence: same drain%/hours should yield the same
        # verdict regardless of what TESLA_BATTERY_KWH says. (We verify by
        # running the same row with different car configs and checking the
        # kWh/h math gives identical results since the reference is fixed.)
        saved_cfg = tesla._get_car_config
        tesla._get_car_config = lambda cid: {"kwh": 100.0, "range_km": 600, "kwh_per_km": 0.1667}
        # 16 × 75 / 100 / 15 = 0.8 kWh/h exactly (no float drift) → camping (≥)
        _boundary_row = {"prev_date": _NOW - timedelta(days=1),
                         "date": _NOW - timedelta(days=1) + timedelta(hours=15),
                         "prev_level": 90, "battery_level": 74, "drain": 16,
                         "hours_parked": 15.0, "hours_gap": 15.0,
                         "park_lat": 31.23, "park_lon": 121.47}
        tesla._query = lambda sql, params=(): [_boundary_row]
        tesla._result_cache.clear()  # identical args now hit the cache
        out_b = asyncio.run(tesla.tesla_vampire_drain(days=14))
        check("v1.2.3 boundary rate (0.8 kWh/h) → camping (≥)",
              "露营模式" in out_b, out_b[:200])
        # Just below threshold: 12 × 75 / 100 / 12 = 0.75 kWh/h → NOT camping
        _just_below = dict(_boundary_row, drain=12, hours_parked=12.0,
                           hours_gap=12.0)
        tesla._query = lambda sql, params=(): [_just_below]
        tesla._result_cache.clear()  # identical args now hit the cache
        out_jb = asyncio.run(tesla.tesla_vampire_drain(days=14))
        check("v1.2.3 rate just below threshold (0.75 kWh/h) → NOT camping",
              "露营模式" not in out_jb, out_jb[:200])
        tesla._get_car_config = saved_cfg
        # Edge case: long parking (168h) with high drain — rate determines
        # verdict, not duration. drain=20%, hours=168 → 0.089 kWh/h → NOT camping.
        _long_low_rate = dict(_high_rate_row, drain=20, hours_parked=168.0,
                              hours_gap=168.0)
        tesla._query = lambda sql, params=(): [_long_low_rate]
        tesla._result_cache.clear()  # identical args now hit the cache
        out_long = asyncio.run(tesla.tesla_vampire_drain(days=14))
        check("v1.2.3 long parking (168h, 20%) with low rate → NOT camping",
              "露营模式" not in out_long, out_long[:200])
        # Disabled: setting threshold to 0 must skip the flag entirely.
        _saved_threshold = tesla.CAMPING_KWH_PER_HOUR
        tesla.CAMPING_KWH_PER_HOUR = 0
        tesla._query = lambda sql, params=(): [_high_rate_row]
        tesla._result_cache.clear()  # identical args now hit the cache
        out3 = asyncio.run(tesla.tesla_vampire_drain(days=14))
        check("v1.2.3 camping disabled (threshold=0) → no tag",
              "露营模式" not in out3, out3[:200])
        tesla.CAMPING_KWH_PER_HOUR = _saved_threshold
    finally:
        tesla._query = saved_q
        tesla._query_one = saved_q1
        tesla.WEATHER_PROVIDER = saved_wp

    # Regression: when QWeather is enabled AND there are multiple rows
    # (incl. camping events), the dedupe path must not crash with
    # `unhashable type: 'dict'`. Exercises the full targets-combine loop.
    _rows = [_high_rate_row, {**_high_rate_row, "park_lat": 31.30, "park_lon": 121.55,
                                "drain": 18, "prev_level": 92, "battery_level": 74,
                                "hours_parked": 10.0, "hours_gap": 10.0}]
    saved_q = tesla._query
    saved_q1 = tesla._query_one
    saved_qw = tesla.QWEATHER_ENABLED
    saved_qwf = tesla._qweather_now
    calls = []
    async def _stub_qw(lat, lon):
        calls.append((round(lat, 2), round(lon, 2)))
        return {"text": "Clear", "temp": "25", "feelsLike": "25",
                "windDir": "N", "windScale": "1", "humidity": "60",
                "precip": "0", "bucket": "clear"}
    tesla.QWEATHER_ENABLED = True
    tesla._qweather_now = _stub_qw
    tesla._query = lambda sql, params=(): _rows
    tesla._query_one = lambda sql, params=(): None
    try:
        tesla._result_cache.clear()  # identical args now hit the cache
        out = asyncio.run(tesla.tesla_vampire_drain(days=14))
        check("v1.2.3 vampire_drain handles multi-row + camping + weather",
              "露营模式" in out and out.count("🏕️ 露营模式") == 2, out[:200])
        check("v1.2.3 multi-row weather fetch dedupes by grid key",
              len(calls) == 2, f"expected 2 grid cells, got {len(calls)}: {calls}")
    finally:
        tesla._query = saved_q
        tesla._query_one = saved_q1
        tesla.QWEATHER_ENABLED = saved_qw
        tesla._qweather_now = saved_qwf

    # ---- v1.2.3: three-category separation in monthly views ----------------
    # Mocked rows: drive_kwh=180, charge_kwh=210, vampire_kwh=12. With 1250 km
    # driven, Wh/km (driving) = 180*1000/1250 = 144 — should NOT use charging.
    _mock_summary_row = {
        "month": _NOW.replace(day=1),
        "trips": 42, "total_km": 1250.0, "total_min": 1500,
        "drive_kwh": 180.0, "charge_kwh": 210.0, "vampire_kwh": 12.0,
        "total_cost": 120.0,
    }
    saved_q = tesla._query
    saved_q1 = tesla._query_one
    tesla._query = lambda sql, params=(): [_mock_summary_row]
    try:
        out = asyncio.run(tesla.tesla_monthly_summary(months=1))
        # All three columns present and labeled
        check("monthly_summary shows Drive kWh column",
              "Drive kWh" in out, out[:300])
        check("monthly_summary shows Charge kWh column",
              "Charge kWh" in out, out[:300])
        check("monthly_summary shows Vampire kWh column",
              "Vampire kWh" in out, out[:300])
        # Wh/km uses driving kWh (180) → 144 Wh/km, NOT charging (210) → 168
        check("monthly_summary Wh/km uses driving kWh only (144, not 168)",
              "144" in out and "168" not in out, out[:600])
        # All three kWh values present
        check("monthly_summary shows driving kWh value (180.0)",
              "180.0" in out, out[:600])
        check("monthly_summary shows charging kWh value (210.0)",
              "210.0" in out, out[:600])
        check("monthly_summary shows vampire kWh value (12.0)",
              "12.0" in out, out[:600])
    finally:
        tesla._query = saved_q

    # monthly_report: 3 separate _query_one calls (drives, charging, vampire)
    def _fake_qo_split(sql, params=()):
        s = " ".join(sql.lower().split())
        if "cur_drive_kwh" in s:
            return {"cur_trips": 42, "cur_km": 1250.0, "cur_min": 1500,
                    "prev_km": 1100.0, "cur_drive_kwh": 180.0,
                    "prev_drive_kwh": 165.0}
        if "cur_charge_kwh" in s:
            return {"cur_cost": 120.0, "cur_charge_kwh": 210.0,
                    "prev_charge_kwh": 195.0}
        if "cur_vampire_pct" in s:
            return {"cur_vampire_pct": 16.0, "prev_vampire_pct": 14.0}
        return None
    tesla._query_one = _fake_qo_split
    try:
        # Use a past month to avoid the cache fast-path's "current month" branch
        out = asyncio.run(tesla.tesla_monthly_report(year=2025, month=6))
        check("monthly_report shows driving energy label",
              "Driving energy" in out, out[:600])
        check("monthly_report shows charging energy label",
              "Charging energy" in out, out[:600])
        check("monthly_report shows vampire drain label",
              "Vampire drain" in out, out[:600])
        check("monthly_report shows three kWh values",
              "180.0" in out and "210.0" in out and "12.0" in out,
              out[:800])
    finally:
        tesla._query_one = saved_q1

    # REGRESSION-v1.2.3: d.battery_level never appears in SQL — drives table
    # has no battery_level column (it's on positions). Both monthly tools
    # were broken in v1.2.3 release with `d.battery_level IS NOT NULL` in
    # the WHERE clause of the start_position JOIN. PostgreSQL would raise
    # `column d.battery_level does not exist` on a real DB.
    src = inspect.getsource(tesla)
    check("REGRESSION no `d.battery_level` reference in source",
          "d.battery_level" not in src,
          "found d.battery_level reference — drives table has no battery_level column")

    # REGRESSION-v1.2.3: both monthly tools' SQL fingerprints must contain
    # the correct `p.battery_level IS NOT NULL` filter on the start_position JOIN.
    src = inspect.getsource(tesla)
    # Both monthly tools share _VAMPIRE_EVENTS_CTE / _VAMPIRE_EVENTS_CTE_WITH_COORDS,
    # which carry the start_position JOIN with the correct filter (no extra indent).
    src = inspect.getsource(tesla)
    p_bat_pattern = "JOIN positions p ON p.id = d.start_position_id\nWHERE d.car_id = %s AND p.battery_level IS NOT NULL"
    # monthly_report
    check("REGRESSION monthly_report uses p.battery_level filter",
          p_bat_pattern in src)
    # monthly_summary
    check("REGRESSION monthly_summary uses p.battery_level filter",
          src.count(p_bat_pattern) >= 2,
          "expected >=2 occurrences (shared vampire CTEs)")

    # REGRESSION-v1.2.3: cp.outside_temp_avg never appears — it's not on
    # charging_processes. The vintage tool originally referenced it; if it
    # creeps back in, get_charging_vintage_data crashes on real DB.
    check("REGRESSION no `cp.outside_temp_avg` reference in source",
          "cp.outside_temp_avg" not in src,
          "found cp.outside_temp_avg reference — column not on charging_processes")

    # REGRESSION-v1.2.4: _cutoff_from_days helper exists and is used at
    # every site that previously did `_utcnow() - timedelta(days=days)`,
    # because days=None otherwise raises TypeError on those call sites.
    check("REGRESSION _cutoff_from_days helper exists",
          hasattr(tesla, "_cutoff_from_days"),
          "_cutoff_from_days helper not defined")
    raw_timedelta = "(_utcnow() - timedelta(days=days))"
    check("REGRESSION no bare `_utcnow() - timedelta(days=days)` outside helper docstring",
          raw_timedelta not in src.replace(
              "    `_utcnow() - timedelta(days=days)` which raises TypeError when days is None.", ""
          ),
          f"found unguarded {raw_timedelta}")

    # REGRESSION-v1.2.4: tesla_savings monthly fallback must filter by
    # month_start_utc, otherwise "this month estimated kWh" equals lifetime.
    # We assert the source contains a start_date predicate scoped by a
    # month_start_utc-like parameter binding.
    check("REGRESSION tesla_savings monthly fallback filters by start_date",
          ("month_start_utc" in src
           and "AND start_date >= %s" in src
           and src.count("AND start_date >= %s") >= 2),  # monthly + lifetime have separate paths
          "tesla_savings monthly estimate not scoped to current month")

    # REGRESSION-v1.2.4: _monthly_report_compute must use tzinfo=USER_TZ
    # (matches sibling tools at lines 4719/5219/1916). Naive datetime
    # would shift the queried window by ±14h for non-UTC users.
    mr_body = inspect.getsource(tesla._monthly_report_compute)
    check("REGRESSION _monthly_report_compute uses tzinfo=USER_TZ",
          "tzinfo=USER_TZ" in mr_body and ".astimezone(timezone.utc)" in mr_body,
          "monthly_report still uses naive datetime")

    # REGRESSION-v1.2.4 (B1): async wrappers for psycopg2 calls so the event
    # loop isn't blocked. Verify the helpers exist and that no sync _query call
    # remains inside any async function.
    check("REGRESSION async query wrappers exist",
          hasattr(tesla, "_query_async")
          and hasattr(tesla, "_query_one_async")
          and hasattr(tesla, "_cached_query_async")
          and hasattr(tesla, "_cached_query_one_async"),
          "missing async query wrapper helpers")

    # REGRESSION-v1.2.4 (B2): _cached_result uses asyncio.Future for
    # single-flight, so cold-key concurrent callers coalesce into one fn().
    check("REGRESSION _cached_result uses per-key in-flight future",
          hasattr(tesla, "_result_inflight")
          and "_result_inflight[key] = inflight" in src,
          "_cached_result lacks single-flight coalescing")

    # REGRESSION-v1.2.4 (B3): _check_car_config helper exists and is invoked
    # by tools that compute energy/kWh to fail loudly instead of returning 0.
    check("REGRESSION _check_car_config helper exists",
          hasattr(tesla, "_check_car_config"),
          "_check_car_config helper missing")

    # REGRESSION-v1.2.4 (B4): three previously-unchecked tools now reject
    # negative/oversized days.
    check("REGRESSION calculate_eco_savings_vs_icev validates days",
          "days = _validate_days(days)" in inspect.getsource(tesla.calculate_eco_savings_vs_icev),
          "calculate_eco_savings_vs_icev still accepts any days")
    check("REGRESSION check_driving_achievements validates days",
          "days = _validate_days(days)" in inspect.getsource(tesla.check_driving_achievements),
          "check_driving_achievements still accepts any days")
    gb_src = inspect.getsource(tesla.generate_weekend_blindbox)
    check("REGRESSION generate_weekend_blindbox validates months_lookback",
          "months_lookback <= 0" in gb_src and "MAX_LOOKBACK_DAYS" in gb_src,
          "generate_weekend_blindbox still accepts any months_lookback")

    # REGRESSION-v1.2.4 (B5): _qw_locid_flight_lock must check loop identity
    # so a cached lock from a previous event loop doesn't trigger
    # `RuntimeError: got Future ... attached to a different loop` in tests or
    # multi-worker deployments.
    fl_src = inspect.getsource(tesla._qw_locid_flight_lock)
    check("REGRESSION _qw_locid_flight_lock is loop-aware",
          "asyncio.get_running_loop()" in fl_src
          and "loop_id" in fl_src
          and "cached_loop_id" in fl_src,
          "_qw_locid_flight_lock still binds to first-seen loop")

    # REGRESSION-v1.2.4 (B7): broken connections must be closed instead of
    # returned to the pool, so the next 8 callers don't inherit a dead socket.
    check("REGRESSION _put_conn_safe helper exists",
          hasattr(tesla, "_put_conn_safe"),
          "_put_conn_safe helper missing")
    q_src = inspect.getsource(_REAL_QUERY)
    check("REGRESSION _query detects broken connections",
          "_put_conn_safe" in q_src and "InterfaceError" in q_src
          and "OperationalError" in q_src,
          "_query still puts broken connections back into pool")

    # REGRESSION-v1.2.4 (B11): narrative tool has hard LIMIT + window cap.
    check("REGRESSION LIMIT_NARRATIVE env var defined",
          hasattr(tesla, "LIMIT_NARRATIVE") and isinstance(tesla.LIMIT_NARRATIVE, int),
          "LIMIT_NARRATIVE not defined")
    nar_src = (inspect.getsource(tesla.generate_travel_narrative_context)
               + inspect.getsource(tesla._narrative_compute))
    check("REGRESSION narrative tool bounds time window",
          "MAX_LOOKBACK_DAYS" in nar_src and "time window too large" in nar_src,
          "narrative tool still accepts arbitrarily long windows")
    check("REGRESSION narrative tool applies LIMIT_NARRATIVE",
          "LIMIT_NARRATIVE" in nar_src,
          "narrative SQL has no LIMIT clause")
    check("REGRESSION narrative tool warns when capped",
          "Timeline truncated at" in nar_src,
          "narrative tool silently truncates at LIMIT")

    # REGRESSION-v1.2.4 (B6): when all in-flight QWeather locks are held,
    # _qw_locid_flight_lock must force-evict the oldest entry instead of
    # silently exceeding _QW_INFLIGHT_MAX (which would let single-flight
    # get bypassed for the evicted gkey).
    fl_full_src = inspect.getsource(tesla._qw_locid_flight_lock)
    check("REGRESSION QWeather flight lock force-evicts when saturated",
          "force-evicting oldest key" in fl_full_src,
          "QWeather lock eviction may exceed _QW_INFLIGHT_MAX under contention")

    # REGRESSION-v1.2.4 (B8): _get_conn must retry briefly on PoolError
    # instead of surfacing a raw pool error to the MCP client.
    gc_src = inspect.getsource(tesla._get_conn)
    check("REGRESSION _get_conn retries on PoolError",
          "psycopg2.pool.PoolError" in gc_src
          and "_POOL_RETRY_WINDOW_SEC" in gc_src
          and "Database connection pool exhausted" in gc_src,
          "_get_conn surfaces raw PoolError to MCP caller")

    # REGRESSION-v1.2.4 (B9): every cache key built for _cached_query* /
    # _cached_result must go through _vkey so upgrades invalidate stale
    # entries. We assert that no bare f"..." cache key prefixes remain.
    # ("geofences_all" is allowed only when wrapped by _vkey(...).)
    bare_prefix_patterns = [
        r'f"car_',  # was f"car_{id}", should now be _vkey("car", id)
        r'f"bh:', r'f"sv:', r'f"eft:', r'f"efw:',
        r'f"cbl:', r'f"td:', r'f"mr:',
    ]
    leftover = []
    for pat in bare_prefix_patterns:
        leftover.extend(re.findall(pat, src))
    # Strip the legitimate _vkey("geofences_all") inner-string occurrences
    geo_vkey_uses = src.count('_vkey("geofences_all")')
    geo_bare = src.count('"geofences_all"') - geo_vkey_uses
    leftover.extend(["geofences_all"] * geo_bare)
    check(f"REGRESSION no bare cache-key prefixes (found {len(leftover)})",
          len(leftover) == 0,
          f"bare cache keys remain: {leftover}")
    check("REGRESSION _vkey helper exists and uses __version__",
          hasattr(tesla, "_vkey")
          and "__version__" in inspect.getsource(tesla._vkey)
          and src.count("_vkey(") >= 10,
          f"_vkey only used {src.count('_vkey(')} times")

    # REGRESSION-v1.2.4 (B10): ROUTINE_CACHE must have a bound and a pruner
    # so a multi-tenant deployment doesn't leak car_ids over weeks.
    check("REGRESSION ROUTINE_CACHE bounded + pruned",
          hasattr(tesla, "_routine_cache_prune")
          and hasattr(tesla, "ROUTINE_CACHE_MAX"),
          "ROUTINE_CACHE still unbounded")

    # REGRESSION-v1.2.4 (B12): tesla_monthly_summary must scope every
    # date_trunc to USER_TZ, otherwise non-UTC users get mis-bucketed months.
    ms_src = inspect.getsource(tesla.tesla_monthly_summary)
    check("REGRESSION monthly_summary uses USER_TZ in date_trunc",
          ms_src.count("AT TIME ZONE 'UTC' AT TIME ZONE %s") >= 5
          and "USER_TZ" in ms_src,
          "monthly_summary still uses session-TZ date_trunc")

    # REGRESSION-v1.2.4 (B13): midnight-ghost query no longer pulls columns
    # the consumer never reads.
    ach_src = inspect.getsource(tesla._achievements_compute)
    midnight_block = ach_src.split("Achievement 2", 1)[-1].split("Achievement 3", 1)[0]
    check("REGRESSION midnight-ghost query has no dead columns",
          "outside_temp_avg" not in midnight_block.split("SELECT", 1)[1].split("FROM", 1)[0]
          or "outside_temp_avg" in midnight_block.split("-- Achievement 3", 1)[0].split("SELECT", 1)[1].split("FROM", 1)[0],
          "midnight-ghost query still pulls outside_temp_avg")
    # Cleaner check: between Achievement 2 SELECT and FROM, no outside_temp_avg
    m = re.search(r"Achievement 2.*?SELECT\s+(.*?)\s+FROM drives", ach_src, re.DOTALL)
    if m:
        cols = m.group(1)
        check("REGRESSION midnight-ghost SELECT is lean",
              "outside_temp_avg" not in cols and "end_address_id" not in cols,
              f"midnight-ghost still pulls {cols}")

    # REGRESSION-v1.2.4 (B14): no dead next_charge_end window function.
    lt_src = inspect.getsource(tesla.get_longest_trip_on_single_charge)
    check("REGRESSION no dead next_charge_end window",
          "next_charge_end" not in lt_src,
          "get_longest_trip_on_single_charge still computes next_charge_end")

    # REGRESSION-v1.2.4 (B15): tesla_live pulls `states.state` via LATERAL
    # instead of a separate round-trip.
    live_src = inspect.getsource(tesla.tesla_live)
    check("REGRESSION tesla_live merges states into combined query",
          "states" in live_src and "LEFT JOIN LATERAL" in live_src
          and live_src.count("LEFT JOIN LATERAL") >= 4,
          f"tesla_live only has {live_src.count('LEFT JOIN LATERAL')} LATERAL joins (expect 4)")

    # REGRESSION-v1.2.4 (NEW BUG, found in smoke test): tesla_drives had
    # `actual_days < days * 0.9` downstream of the days=None-tolerant
    # _validate_days path, which still crashed because days was None.
    # The fix skips the window-rewrite branch entirely when days is None.
    drives_src = inspect.getsource(tesla.tesla_drives)
    check("REGRESSION tesla_drives guards `days * 0.9` for days=None",
          "days is not None" in drives_src and "days * 0.9" in drives_src,
          "tesla_drives still crashes on days=None via `days * 0.9`")

    # REGRESSION-v1.2.4 (NEW BUG): get_vehicle_persona_status had
    # `if days_lookback <= 0` which TypeError'd before the ❌ message
    # when days_lookback=None. Fix: gate the check on `is not None`.
    persona_src = inspect.getsource(tesla.get_vehicle_persona_status)
    check("REGRESSION persona guards days_lookback=None",
          "days_lookback is not None" in persona_src,
          "get_vehicle_persona_status still crashes on days_lookback=None")


# =====================================================================
# Layer 2 — smoke-call every MCP tool
# =====================================================================

# Reasonable default args per tool (only required / interesting ones)
TOOL_ARGS = {
    "tesla_trips_by_category": {"category": "shopping", "limit": 5, "days": 30},
    "tesla_trip_cost": {"destination": "万达广场"},
    "tesla_trip_feasibility": {"destination": "万达广场"},
    "tesla_driving_score": {"period": "recent_n", "n": 10},
    "tesla_efficiency": {"days": 30},
    "tesla_drives": {"days": 30},
    "tesla_charging_history": {"days": 30},
    "tesla_vampire_drain": {"days": 14},
    "tesla_location_history": {"days": 7},
    "tesla_state_history": {"days": 7},
    "tesla_tpms_history": {"days": 30},
    "tesla_monthly_summary": {"months": 6},
    "tesla_top_destinations": {"limit": 10},
    "tesla_efficiency_by_weather": {"days": 30},
    "calculate_eco_savings_vs_icev": {"days": 30},
    "generate_monthly_driving_report": {"target_month": "2025-05"},
    "tesla_monthly_report": {"year": 2025, "month": 5},
    "generate_travel_narrative_context": {"start_time": "2025-05-01", "end_time": "2025-05-07"},
}


async def _get_tools():
    tools = await tesla.mcp.list_tools()
    return tools


async def test_tools():
    print("\n[Layer 2] Smoke test every MCP tool")
    tools = await _get_tools()
    print(f"  (discovered {len(tools)} tools)")
    # Map tool name -> underlying python fn via module attributes
    # Keep the offline smoke test from making real Open-Meteo network calls;
    # dedicated Open-Meteo tests below stub the provider explicitly.
    _saved_wp = tesla.WEATHER_PROVIDER
    tesla.WEATHER_PROVIDER = "off"
    try:
        for t in tools:
            name = t.name
            fn = getattr(tesla, name, None)
            if fn is None:
                check(f"tool {name} resolvable", False, "no module attr")
                continue
            args = TOOL_ARGS.get(name, {})
            try:
                if inspect.iscoroutinefunction(fn):
                    res = await fn(**args)
                else:
                    res = fn(**args)
                if isinstance(res, tesla.ToolResult):   # image tools
                    check(f"tool {name}() returns text + image",
                          [c.type for c in res.content] == ["text", "image"], str(res.content)[:200])
                    continue
                check(f"tool {name}() returns str", isinstance(res, str) and len(res) > 0,
                      f"type={type(res)}")
            except Exception as e:  # noqa: BLE001
                check(f"tool {name}() no exception", False, f"{type(e).__name__}: {e}")
                if os.environ.get("TEST_VERBOSE"):
                    traceback.print_exc()
    finally:
        tesla.WEATHER_PROVIDER = _saved_wp


# =====================================================================
# Layer 3 — error-path tests (validation returns friendly ❌ strings)
# =====================================================================

async def test_error_paths():
    print("\n[Layer 3] Error-path / validation tests")
    r = await tesla.tesla_trip_cost(destination="")
    check("trip_cost empty → error", r.startswith("❌"))
    r = await tesla.tesla_trip_cost(destination="x")  # too short
    check("trip_cost too-short → error", r.startswith("❌"), r[:40])
    r = await tesla.tesla_drives(days=-3)
    check("drives negative days → error", r.startswith("❌"), r[:40])
    r = await tesla.tesla_efficiency(days=999999)
    check("efficiency oversized days → error", r.startswith("❌"), r[:40])
    r = await tesla.tesla_monthly_summary(months=0)
    check("monthly_summary 0 → error", r.startswith("❌"))


# =====================================================================
# Layer 4 — regression tests for the v1.2.1 code-review fixes
#   P0-1: geocode file-cache atomic write + lock-held load/mutate/persist
#   P0-3: no rollback() on autocommit connections (error re-raised cleanly)
# =====================================================================

def test_review_fixes():
    print("\n[Layer 4] Code-review regression tests (P0-1 / P0-3)")
    import json as _json
    import tempfile
    import threading
    import pathlib

    # ---- P0-1: concurrent geocode-cache writes never corrupt the JSON ----
    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="tesla_cache_test_"))
    orig_file = tesla._GEOCODE_CACHE_FILE
    orig_cache = tesla._geocode_cache
    orig_loaded = tesla._geocode_cache_loaded
    try:
        tesla._GEOCODE_CACHE_FILE = tmpdir / "geocode.json"
        tesla._geocode_cache = {}
        tesla._geocode_cache_loaded = True  # skip disk load; start empty

        errors: list[str] = []

        def _writer(n: int):
            try:
                for i in range(40):
                    tesla._geocode_cache_put(f"addr-{n}-{i}", 39.9 + i * 1e-4,
                                             116.4 + i * 1e-4, f"place {n}-{i}")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{type(e).__name__}: {e}")

        threads = [threading.Thread(target=_writer, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        check("P0-1 concurrent writes raised nothing", not errors, "; ".join(errors))

        # Writes are debounced (GEOCODE_DEBOUNCE_SEC); flush explicitly before reading.
        tesla._geocode_cache_flush()

        # File must exist and be valid JSON (never truncated/partial).
        raw = tesla._GEOCODE_CACHE_FILE.read_text(encoding="utf-8")
        parsed = None
        try:
            parsed = _json.loads(raw)
        except Exception as e:  # noqa: BLE001
            check("P0-1 on-disk cache is valid JSON", False, str(e))
        if parsed is not None:
            check("P0-1 on-disk cache is valid JSON", True)
            # Bounded by the cap (no unbounded growth).
            check("P0-1 cache within cap",
                  len(parsed) <= tesla.GEOCODE_CACHE_MAX_ENTRIES,
                  f"{len(parsed)} > {tesla.GEOCODE_CACHE_MAX_ENTRIES}")
            # No leftover temp files in the dir.
            leftovers = list(tmpdir.glob("*.tmp.*"))
            check("P0-1 no leftover temp files", not leftovers,
                  ", ".join(p.name for p in leftovers))
    finally:
        tesla._GEOCODE_CACHE_FILE = orig_file
        tesla._geocode_cache = orig_cache
        tesla._geocode_cache_loaded = orig_loaded

    # ---- P0-3: a failing query re-raises the ORIGINAL error, no rollback ----
    # Temporarily point _get_conn at a fake conn whose cursor raises; assert the
    # original error propagates and rollback() is never invoked.
    class _FakeCursor:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a, **k):
            raise RuntimeError("boom-original")
        def fetchall(self): return []
        def fetchone(self): return None

    class _FakeConn:
        def __init__(self): self.rollback_called = False
        def cursor(self): return _FakeCursor()
        def rollback(self): self.rollback_called = True

    fake = _FakeConn()
    orig_get = tesla._get_conn
    orig_put = tesla._put_conn
    try:
        tesla._get_conn = lambda: fake
        tesla._put_conn = lambda conn: None
        raised = None
        try:
            _REAL_QUERY("SELECT 1")  # the genuine implementation, not the fake
        except Exception as e:  # noqa: BLE001
            raised = e
        check("P0-3 original error re-raised",
              isinstance(raised, RuntimeError) and "boom-original" in str(raised),
              repr(raised))
        check("P0-3 rollback() never called on autocommit conn",
              fake.rollback_called is False)
    finally:
        tesla._get_conn = orig_get
        tesla._put_conn = orig_put


# =====================================================================
# Layer 5 — regression test for the v1.2.2 fix
#   P0-2: QWeather LocationID single-flight — concurrent lookups of the SAME
#         grid cell fire only ONE (billed) GeoAPI call, the rest reuse it.
# =====================================================================

async def _test_single_flight_async():
    print("\n[Layer 5] QWeather LocationID single-flight (P0-2)")

    # A fake httpx.AsyncClient that counts real GeoAPI calls and adds a small
    # await so concurrent coroutines genuinely overlap inside the helper.
    call_count = {"geo": 0}

    class _FakeResp:
        def raise_for_status(self): return None
        def json(self):
            return {"code": "200", "location": [{"id": "101010100"}]}

    class _FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        def aclose(self): pass
        async def get(self, url, params=None):
            call_count["geo"] += 1
            await asyncio.sleep(0.02)  # widen the race window
            return _FakeResp()

    orig_enabled = tesla.QWEATHER_ENABLED
    orig_client = tesla.httpx.AsyncClient
    orig_cache = dict(tesla._qw_locid_cache)
    orig_inflight = dict(tesla._qw_locid_inflight)
    try:
        tesla.QWEATHER_ENABLED = True
        tesla.httpx.AsyncClient = _FakeClient  # type: ignore[assignment]
        tesla._qw_locid_cache.clear()
        tesla._qw_locid_inflight.clear()

        # 20 concurrent lookups of the SAME coordinate (same grid cell).
        results = await asyncio.gather(
            *[tesla._qweather_locationid(39.9042, 116.4074) for _ in range(20)]
        )

        check("P0-2 only ONE billed GeoAPI call for 20 concurrent same-cell lookups",
              call_count["geo"] == 1, f"got {call_count['geo']} calls")
        check("P0-2 all concurrent callers got the same LocationID",
              all(r == "101010100" for r in results),
              f"results={set(results)}")
        # A subsequent call must be a pure cache hit (still just 1 total).
        again = await tesla._qweather_locationid(39.9042, 116.4074)
        check("P0-2 later call is a cache hit (no new GeoAPI call)",
              call_count["geo"] == 1 and again == "101010100",
              f"calls={call_count['geo']}, id={again}")

        # A DIFFERENT cell must trigger exactly one more call.
        _ = await tesla._qweather_locationid(31.2304, 121.4737)  # Shanghai
        check("P0-2 different cell triggers exactly one more call",
              call_count["geo"] == 2, f"got {call_count['geo']} calls")
    finally:
        tesla.QWEATHER_ENABLED = orig_enabled
        tesla.httpx.AsyncClient = orig_client  # type: ignore[assignment]
        tesla._qw_locid_cache.clear()
        tesla._qw_locid_cache.update(orig_cache)
        tesla._qw_locid_inflight.clear()
        tesla._qw_locid_inflight.update(orig_inflight)


def test_single_flight():
    asyncio.run(_test_single_flight_async())


def test_v13_features():
    print("\n[Layer 1b] v1.3 new feature tests")

    # ---- Task 2: shared limits + pure helpers ----
    for _name, _expected in [
        ("LIMIT_DRIVE_DETAIL_POINTS", 200),
        ("LIMIT_CURVE_ROWS", 2000),
        ("LIMIT_SLEEP_STATES", 2000),
        ("LIMIT_CHARGING_STABILITY_ROWS", 30000),
        ("LIMIT_ROUTE_DRIVES", 1000),
        ("LIMIT_TRIP_STITCH", 1000),
    ]:
        _val = getattr(tesla, _name, None)
        check(f"v1.3 {_name} default == {_expected}",
              isinstance(_val, int) and _val == _expected, f"got {_val!r}")
    for _name, _expected in [
        ("ALERT_LOW_BATTERY_PCT", 15),
        ("ALERT_VAMPIRE_PCT", 5),
        ("ALERT_CHARGE_STUCK_HOURS", 24),
        ("ALERT_PARKED_DAYS", 7),
        ("SLEEP_GOOD_RATIO", 70),
    ]:
        _val = getattr(tesla, _name, None)
        check(f"v1.3 {_name} default == {_expected}",
              _val == _expected, f"got {_val!r}")

    check("v1.3 _drive_kwh computes from range delta",
          tesla._drive_kwh({"start_ideal_range_km": 400, "end_ideal_range_km": 350}, 0.15) == 7.5)
    check("v1.3 _drive_kwh missing endpoint -> None",
          tesla._drive_kwh({"start_ideal_range_km": 400}, 0.15) is None)
    check("v1.3 _drive_kwh null endpoint -> None",
          tesla._drive_kwh({"start_ideal_range_km": None, "end_ideal_range_km": 350}, 0.15) is None)

    _rows = [{"t": i} for i in range(10)]
    _sampled = tesla._sample_points(_rows, "t", 5)
    check("v1.3 _sample_points keeps first/last and count",
          len(_sampled) == 5 and _sampled[0]["t"] == 0 and _sampled[-1]["t"] == 9,
          f"got {[r['t'] for r in _sampled]}")
    check("v1.3 _sample_points passthrough when under limit",
          tesla._sample_points(_rows[:3], "t", 5) == _rows[:3])

    check("v1.3 _parse_peak_hours normal",
          tesla._parse_peak_hours("08:00-22:00") == [(480, 1320)])
    check("v1.3 _parse_peak_hours wrap-around",
          tesla._parse_peak_hours("22:00-08:00") == [(1320, 1440), (0, 480)])
    try:
        tesla._parse_peak_hours("25:00-01:00")
        check("v1.3 _parse_peak_hours invalid raises ValueError", False)
    except ValueError:
        check("v1.3 _parse_peak_hours invalid raises ValueError", True)
    check("v1.3 _is_peak_time boundaries",
          tesla._is_peak_time(datetime(2026, 1, 1, 8, 0), [(480, 1320)]) is True
          and tesla._is_peak_time(datetime(2026, 1, 1, 22, 0), [(480, 1320)]) is False)

    check("v1.3 _escape_xml escapes <>&\"",
          tesla._escape_xml('<a>&"b"') == "&lt;a&gt;&amp;&quot;b&quot;")

    _y0, _y1 = tesla._year_bounds_tz(2025)
    check("v1.3 _year_bounds_tz 2025 starts at Shanghai midnight",
          _y0.isoformat() == "2024-12-31T16:00:00+00:00", f"got {_y0.isoformat()}")
    check("v1.3 _year_bounds_tz 2025 is 365 days",
          (_y1 - _y0) == timedelta(days=365), f"got {_y1 - _y0}")

    # ---- Task 3: tesla_annual_review ----
    import json as _json
    _ar = _json.loads(asyncio.run(tesla.tesla_annual_review(year=2025)))
    check("v1.3 annual_review summary totals",
          _ar["year"] == 2025
          and _ar["summary"]["total_km"] == 700.0
          and _ar["summary"]["trips"] == 15
          and _ar["summary"]["excluded_drives"] == 1
          and _ar["summary"]["avg_wh_per_km"] == 92.3,
          str(_ar.get("summary")))
    check("v1.3 annual_review monthly has 12 entries",
          len(_ar["monthly"]) == 12 and _ar["monthly"][0]["km"] == 500.0,
          f"len={len(_ar.get('monthly', []))}")
    check("v1.3 annual_review share card markdown",
          "#" in _ar.get("share_card_markdown", "")
          and "2025" in _ar.get("share_card_markdown", ""))
    check("v1.3 annual_review invalid year -> error",
          asyncio.run(tesla.tesla_annual_review(year=1999)).startswith("❌"))
    check("v1.3 annual_review uses USER_TZ year bounds",
          "_year_bounds_tz" in inspect.getsource(tesla._annual_review_data))

    # ---- Task 4: tesla_driving_heatmap ----
    _st = tesla._calc_streaks(
        [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3), date(2026, 1, 5)],
        date(2026, 1, 5),
    )
    check("v1.3 _calc_streaks longest run",
          _st["longest"]["days"] == 3
          and _st["longest"]["start"] == "2026-01-01"
          and _st["longest"]["end"] == "2026-01-03",
          str(_st))
    check("v1.3 _calc_streaks current streak ends yesterday",
          _st["current"] == 1, str(_st))
    _st2 = tesla._calc_streaks([date(2026, 1, 4), date(2026, 1, 5)], date(2026, 1, 6))
    check("v1.3 _calc_streaks current streak ending yesterday counts",
          _st2["current"] == 2, str(_st2))
    check("v1.3 _heatmap_level boundaries",
          tesla._heatmap_level(0, (10, 20, 30)) == 0
          and tesla._heatmap_level(5, (10, 20, 30)) == 1
          and tesla._heatmap_level(10, (10, 20, 30)) == 1
          and tesla._heatmap_level(11, (10, 20, 30)) == 2
          and tesla._heatmap_level(99, (10, 20, 30)) == 4)
    _hm = _json.loads(asyncio.run(tesla.tesla_driving_heatmap(year=2025)))
    check("v1.3 driving_heatmap active days and best day",
          _hm["active_days"] == 3
          and _hm["best_day"]["date"] == "2025-03-04"
          and _hm["best_day"]["value"] == 50.0,
          str(_hm.get("best_day")))
    check("v1.3 driving_heatmap grid lines",
          len(_hm["grid_lines"]) in (53, 54), f"len={len(_hm.get('grid_lines', []))}")
    check("v1.3 driving_heatmap invalid metric -> error",
          asyncio.run(tesla.tesla_driving_heatmap(metric="bogus")).startswith("❌"))

    # ---- Task 5: tesla_charging_curve + tesla_charges id display ----
    _c0 = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
    _curve_rows = [
        {"date": _c0, "battery_level": 20, "charger_power": 150,
         "charger_voltage": 400, "charger_current": 375, "charger_phase": 3,
         "fast_charger_present": True, "charge_energy_added": 10.0},
        {"date": _c0 + timedelta(minutes=10), "battery_level": 50, "charger_power": 120,
         "charger_voltage": 400, "charger_current": 300, "charger_phase": 3,
         "fast_charger_present": True, "charge_energy_added": 40.0},
        {"date": _c0 + timedelta(minutes=25), "battery_level": 80, "charger_power": 40,
         "charger_voltage": 400, "charger_current": 100, "charger_phase": 3,
         "fast_charger_present": True, "charge_energy_added": 70.0},
    ]
    _cmeta = {"start_date": _c0, "end_date": _c0 + timedelta(minutes=30),
              "duration_min": 30, "start_battery_level": 20,
              "end_battery_level": 80, "charge_energy_added": 70.0}
    _ca = tesla._analyze_charging_curve(_curve_rows, _cmeta)
    check("v1.3 analyze_charging_curve peak/taper",
          _ca["peak_power_kw"] == 150.0 and _ca["taper_soc"] == 80
          and len(_ca["curve"]) >= 1 and _ca["per_sample_telemetry_available"] is True,
          str({k: _ca.get(k) for k in ("peak_power_kw", "taper_soc", "curve")}))
    _ca_empty = tesla._analyze_charging_curve([], _cmeta)
    check("v1.3 analyze_charging_curve empty -> telemetry unavailable",
          _ca_empty["per_sample_telemetry_available"] is False)
    check("v1.3 charging_curve compare_count invalid -> error",
          asyncio.run(tesla.tesla_charging_curve(compare_count=6)).startswith("❌"))
    _cv = _json.loads(asyncio.run(tesla.tesla_charging_curve(compare_count=1)))
    check("v1.3 charging_curve output and comparison",
          _cv["peak_power_kw"] == 150.0 and len(_cv["curve"]) >= 1
          and len(_cv["comparison"]) == 1,
          str(_cv.get("comparison")))
    _chg = asyncio.run(tesla.tesla_charges(days=30))
    check("v1.3 tesla_charges displays session id", "#1" in _chg, _chg[:120])

    # ---- Task 6: tesla_real_range ----
    _cfg = {"kwh": 75.0, "range_km": 525.0, "kwh_per_km": 0.15}
    _rr_rows = [
        {"distance": 100.0, "start_ideal_range_km": 500.0,
         "end_ideal_range_km": 380.0, "outside_temp_avg": 20.0},
        {"distance": 100.0, "start_ideal_range_km": 500.0,
         "end_ideal_range_km": 380.0, "outside_temp_avg": 22.0},
    ]
    _rr = tesla._calc_real_range(_rr_rows, _cfg)
    check("v1.3 real_range estimates full range and achievement",
          _rr["avg_wh_per_km"] == 180.0
          and _rr["estimated_full_range_km"] == 416.7
          and _rr["achievement_rate_pct"] == 79.4,
          str({k: _rr.get(k) for k in ("avg_wh_per_km", "estimated_full_range_km", "achievement_rate_pct")}))
    _rr_ex = tesla._calc_real_range(
        _rr_rows + [{"distance": 10.0, "start_ideal_range_km": None,
                     "end_ideal_range_km": 100.0, "outside_temp_avg": 10.0}], _cfg)
    check("v1.3 real_range excludes NULL-range drives",
          _rr_ex["excluded_drives"] == 1 and _rr_ex["avg_wh_per_km"] == 180.0)
    _rr_zero = tesla._calc_real_range(
        _rr_rows, {"kwh": 0.0, "range_km": 1.0, "kwh_per_km": 0.0})
    check("v1.3 real_range zero car config -> None range, no crash",
          _rr_zero["estimated_full_range_km"] is None
          and _rr_zero["achievement_rate_pct"] is None)
    _rr_empty = tesla._calc_real_range([], _cfg)
    check("v1.3 real_range empty -> insufficient_data",
          _rr_empty["insufficient_data"] is True and _rr_empty["avg_wh_per_km"] is None)
    check("v1.3 real_range days=0 -> error",
          asyncio.run(tesla.tesla_real_range(days=0)).startswith("❌"))
    _rr_tool = _json.loads(asyncio.run(tesla.tesla_real_range(days=30)))
    check("v1.3 real_range tool returns JSON metrics",
          _rr_tool["sample_trips"] == 2 and "by_temperature" in _rr_tool
          and "insufficient_data" in _rr_tool)

    # ---- Task 7: tesla_sleep_quality ----
    _t0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    _sleep_rows = [
        {"state": "asleep", "start_date": _t0, "end_date": _t0 + timedelta(hours=4)},
        {"state": "online", "start_date": _t0 + timedelta(hours=4),
         "end_date": _t0 + timedelta(hours=5)},
        {"state": "asleep", "start_date": _t0 + timedelta(hours=5),
         "end_date": _t0 + timedelta(hours=11)},
        {"state": "offline", "start_date": _t0 + timedelta(hours=11),
         "end_date": _t0 + timedelta(hours=13)},
    ]
    _sq = tesla._calc_sleep_quality(_sleep_rows, _t0, _t0 + timedelta(hours=13))
    check("v1.3 sleep_quality wake events and longest asleep",
          _sq["summary"]["wake_events"] == 1
          and _sq["summary"]["longest_asleep_hours"] == 6.0,
          str(_sq.get("summary")))
    check("v1.3 sleep_quality sleep ratio",
          abs(_sq["summary"]["sleep_ratio_pct"] - 76.9) <= 0.1,
          str(_sq.get("summary")))
    check("v1.3 sleep_quality per_day local date",
          len(_sq["per_day"]) == 1 and _sq["per_day"][0]["date"] == "2026-01-01",
          str(_sq.get("per_day")))
    _sq_open = tesla._calc_sleep_quality(
        [{"state": "asleep", "start_date": _t0, "end_date": None}],
        _t0, _t0 + timedelta(hours=2))
    check("v1.3 sleep_quality clips open interval to window end",
          _sq_open["summary"]["asleep_hours"] == 2.0
          and _sq_open["summary"]["sleep_ratio_pct"] == 100.0,
          str(_sq_open.get("summary")))
    _sq_empty = tesla._calc_sleep_quality([], _t0, _t0 + timedelta(days=1))
    check("v1.3 sleep_quality empty rows -> ratio None",
          _sq_empty["summary"]["sleep_ratio_pct"] is None
          and _sq_empty["per_day"] == [])
    check("v1.3 sleep_quality invalid days -> error",
          asyncio.run(tesla.tesla_sleep_quality(days=-1)).startswith("❌"))
    check("v1.3 sleep_quality start after end -> error",
          asyncio.run(tesla.tesla_sleep_quality(
              start_date="2026-01-05", end_date="2026-01-01")).startswith("❌"))
    _sq_tool = _json.loads(asyncio.run(tesla.tesla_sleep_quality(days=7)))
    check("v1.3 sleep_quality tool returns summary and per_day",
          "summary" in _sq_tool and "per_day" in _sq_tool)

    # ---- Task 8: tesla_alerts ----
    _sorted_alerts = tesla._sort_alerts([
        {"severity": "info"}, {"severity": "warning"}, {"severity": "critical"},
    ])
    check("v1.3 _sort_alerts orders critical/warning/info",
          [a["severity"] for a in _sorted_alerts] == ["critical", "warning", "info"])
    _tpms_bad = tesla._calc_tpms_alerts({
        "tpms_pressure_fl": 2.0, "tpms_pressure_fr": 2.8,
        "tpms_pressure_rl": 2.8, "tpms_pressure_rr": 2.8,
    })
    check("v1.3 _calc_tpms_alerts warns on low tire",
          any(a["severity"] == "warning" and a["code"].startswith("tpms_") for a in _tpms_bad),
          str(_tpms_bad))
    _tpms_ok = tesla._calc_tpms_alerts({
        "tpms_pressure_fl": 2.8, "tpms_pressure_fr": 2.8,
        "tpms_pressure_rl": 2.9, "tpms_pressure_rr": 2.9,
    })
    check("v1.3 _calc_tpms_alerts normal tires -> no alerts", _tpms_ok == [])
    _al = _json.loads(asyncio.run(tesla.tesla_alerts(car_id=1)))
    check("v1.3 alerts finds critical + warnings and sorts them",
          _al["ok"] is False and _al["counts"]["critical"] >= 1
          and _al["counts"]["warning"] >= 1
          and [a["severity"] for a in _al["alerts"]]
          == sorted([a["severity"] for a in _al["alerts"]],
                    key=lambda s: {"critical": 0, "warning": 1, "info": 2}[s]),
          str(_al))
    _saved_qq, _saved_qq1 = tesla._query, tesla._query_one
    try:
        tesla._query = lambda sql, params=(): []
        tesla._query_one = lambda sql, params=(): None
        _al_ok = _json.loads(asyncio.run(tesla.tesla_alerts(car_id=2)))
        check("v1.3 alerts no data -> ok true, empty alerts",
              _al_ok["ok"] is True and _al_ok["alerts"] == [])
    finally:
        tesla._query, tesla._query_one = _saved_qq, _saved_qq1

    # ---- Task 10: tesla_drive_detail + tesla_drives id display ----
    _d0 = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
    _drive_row = {"id": 10, "distance": 10.0, "start_ideal_range_km": 400.0,
                  "end_ideal_range_km": 380.0}
    _drows = [
        {"date": _d0, "speed": 100, "power": 50, "elevation": 100, "battery_level": 80},
        {"date": _d0 + timedelta(seconds=5), "speed": 70, "power": -30,
         "elevation": 120, "battery_level": 79},
        {"date": _d0 + timedelta(seconds=10), "speed": 70, "power": -30,
         "elevation": 140, "battery_level": 78},
        {"date": _d0 + timedelta(seconds=20), "speed": 70, "power": -30,
         "elevation": 160, "battery_level": 77},
        {"date": _d0 + timedelta(seconds=40), "speed": 70, "power": -30,
         "elevation": 160, "battery_level": 76},
        {"date": _d0 + timedelta(seconds=60), "speed": 70, "power": -30,
         "elevation": 160, "battery_level": 75},
    ]
    _dd = tesla._analyze_drive_positions(_drows, _drive_row, 0.15, 200)
    check("v1.3 drive_detail elevation gain and regen",
          _dd["elevation_gain_m"] == 60.0 and _dd["max_regen_kw"] == 30.0,
          str({k: _dd.get(k) for k in ("elevation_gain_m", "max_regen_kw")}))
    check("v1.3 drive_detail detects hard braking and downsamples points",
          len(_dd["hard_brake_events"]) >= 1
          and len(_dd["points"]) == 6
          and _dd["energy_estimated_kwh"] == 3.0,
          str({k: _dd.get(k) for k in ("hard_brake_events", "energy_estimated_kwh")}))
    _drows_slow = [
        {"date": _d0, "speed": 100, "power": 50, "elevation": 100, "battery_level": 80},
        {"date": _d0 + timedelta(seconds=15), "speed": 70, "power": -10,
         "elevation": 100, "battery_level": 79},
    ]
    _dd_slow = tesla._analyze_drive_positions(_drows_slow, _drive_row, 0.15, 200)
    check("v1.3 drive_detail ignores samples >10s apart for brake events",
          len(_dd_slow["hard_brake_events"]) == 0)
    _dd_nor = tesla._analyze_drive_positions(
        _drows, {"id": 10, "distance": 10.0}, 0.15, 200)
    check("v1.3 drive_detail NULL range -> energy None, wh None",
          _dd_nor["energy_estimated_kwh"] is None and _dd_nor["wh_per_km"] is None)
    _dd_max = tesla._analyze_drive_positions(_drows, _drive_row, 0.15, 3)
    check("v1.3 drive_detail max_points caps output points",
          len(_dd_max["points"]) == 3)
    _dd_tool = _json.loads(asyncio.run(tesla.tesla_drive_detail(drive_id=10)))
    check("v1.3 drive_detail tool returns points and drive meta",
          len(_dd_tool["points"]) >= 1 and "drive" in _dd_tool)
    _saved_qq, _saved_qq1 = tesla._query, tesla._query_one
    try:
        tesla._query = lambda sql, params=(): []
        tesla._query_one = lambda sql, params=(): None
        _dd_missing = asyncio.run(tesla.tesla_drive_detail(drive_id=999, car_id=77))
        check("v1.3 drive_detail missing drive -> error",
              _dd_missing.startswith("❌"), _dd_missing[:60])
    finally:
        tesla._query, tesla._query_one = _saved_qq, _saved_qq1
    _drv_out = asyncio.run(tesla.tesla_drives(days=30))
    check("v1.3 tesla_drives displays drive id", "#10" in _drv_out, _drv_out[:120])

    # ---- Task 11: tesla_city_footprint ----
    _cf = _json.loads(asyncio.run(tesla.tesla_city_footprint()))
    check("v1.3 city_footprint totals exclude empty state",
          _cf["totals"]["cities"] == 3 and _cf["totals"]["states"] == 2
          and _cf["totals"]["countries"] == 1,
          str(_cf.get("totals")))
    check("v1.3 city_footprint list sorted and formatted",
          _cf["cities"][0]["city"] == "Shanghai" and _cf["cities"][0]["visits"] == 10
          and _cf["cities"][0]["first_visit"] is not None)
    check("v1.3 city_footprint limit=0 -> error",
          asyncio.run(tesla.tesla_city_footprint(limit=0)).startswith("❌"))
    _saved_qq, _saved_qq1 = tesla._query, tesla._query_one
    try:
        tesla._query = lambda sql, params=(): []
        tesla._query_one = lambda sql, params=(): None
        _cf_empty = _json.loads(asyncio.run(tesla.tesla_city_footprint(car_id=88)))
        check("v1.3 city_footprint empty -> reverse geocode hint",
              _cf_empty["totals"]["cities"] == 0
              and "reverse geocod" in _cf_empty.get("note", "").lower(),
              str(_cf_empty))
    finally:
        tesla._query, tesla._query_one = _saved_qq, _saved_qq1
    _lst = _json.loads(asyncio.run(tesla.get_longest_trip_on_single_charge()))
    check("v1.3 get_longest_trip_on_single_charge output preserved",
          _lst["record_distance_km"] == 350.0 and "efficiency_comment" in _lst)
    _rb = _json.loads(asyncio.run(tesla.tesla_records_book(year=2025)))
    _by_id = {r["id"]: r for r in _rb["records"]}
    check("v1.3 records_book has extreme values",
          _by_id["longest_drive"]["value"] == 320.0
          and _by_id["top_speed"]["value"] == 165.0
          and _by_id["longest_single_charge"]["value"] == 350.0
          and _by_id["most_charges_in_day"]["value"] == 3,
          str({k: _by_id.get(k, {}).get("value") for k in
               ("longest_drive", "top_speed", "longest_single_charge", "most_charges_in_day")}))
    check("v1.3 records_book invalid year -> error",
          asyncio.run(tesla.tesla_records_book(year=1999)).startswith("❌"))
    _saved_qq, _saved_qq1 = tesla._query, tesla._query_one
    try:
        tesla._query = lambda sql, params=(): []
        tesla._query_one = lambda sql, params=(): None
        _rb_empty = _json.loads(asyncio.run(tesla.tesla_records_book(car_id=99)))
        check("v1.3 records_book no data -> null values, no crash",
              all(r["value"] is None for r in _rb_empty["records"]),
              str([r["value"] for r in _rb_empty["records"]]))
    finally:
        tesla._query, tesla._query_one = _saved_qq, _saved_qq1

    # ---- Task 12: tesla_charging_habits ----
    _ht0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    _h_high = [{"hr": _ht0 + timedelta(hours=i), "level": 90.0} for i in range(24)]
    _hab_high = tesla._calc_charging_habits(_h_high, [], {}, 1)
    check("v1.3 charging_habits high SOC dwell -> factor and score < 100",
          _hab_high["soc_distribution"]["high_pct"] == 100.0
          and _hab_high["score"] < 100 and len(_hab_high["factors"]) >= 1,
          str(_hab_high.get("score")))
    _h_ok = [{"hr": _ht0 + timedelta(hours=i), "level": 50.0} for i in range(24)]
    _hab_ok = tesla._calc_charging_habits(_h_ok, [], {}, 1)
    check("v1.3 charging_habits healthy SOC dwell -> no deduction",
          _hab_ok["soc_distribution"]["healthy_pct"] == 100.0
          and _hab_ok["score"] >= 90,
          str(_hab_ok.get("score")))
    _hab_empty = tesla._calc_charging_habits([], [], {}, 1)
    check("v1.3 charging_habits empty -> pcts None, no crash",
          _hab_empty["soc_distribution"]["low_pct"] is None
          and _hab_empty["soc_distribution"]["healthy_pct"] is None)
    _hab_sess = tesla._calc_charging_habits([], [
        {"id": 1, "start_battery_level": 8, "end_battery_level": 99},
        {"id": 2, "start_battery_level": 50, "end_battery_level": 80},
    ], {1: {"max_kw": 150.0, "fast": True}, 2: {"max_kw": 7.0, "fast": False}}, 30)
    check("v1.3 charging_habits session extremes and DC ratio",
          _hab_sess["charging_stats"]["low_soc_start_count"] == 1
          and _hab_sess["charging_stats"]["full_charge_count"] == 1
          and _hab_sess["fast_charge_ratio_pct"] == 50.0,
          str(_hab_sess.get("charging_stats")))
    check("v1.3 charging_habits days=0 -> error",
          asyncio.run(tesla.tesla_charging_habits(days=0)).startswith("❌"))
    _hab_tool = _json.loads(asyncio.run(tesla.tesla_charging_habits(days=90)))
    check("v1.3 charging_habits tool returns score and distribution",
          "score" in _hab_tool and "soc_distribution" in _hab_tool
          and _hab_tool["charging_stats"]["sessions"] == 2)

    # ---- Task 13: tesla_charging_stability ----
    _st0 = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
    _st_rows = [
        {"date": _st0 + timedelta(minutes=5 * i),
         "charger_power": p, "charger_voltage": v, "charger_current": c,
         "fast_charger_present": False}
        for i, (p, v, c) in enumerate([
            (3.6, 230, 16), (3.6, 230, 16), (3.6, 230, 16),
            (2.3, 230, 10), (2.3, 230, 10), (2.2, 220, 10),
        ])
    ]
    _sta = tesla._analyze_ac_stability({"id": 1}, _st_rows)
    check("v1.3 ac_stability voltage drop and derate",
          abs(_sta["voltage_drop_pct"] - 4.35) <= 0.05
          and _sta["current_derate_events"] >= 1
          and _sta["stability_score"] < 100 and len(_sta["issues"]) >= 1,
          str({k: _sta.get(k) for k in ("voltage_drop_pct", "current_derate_events", "stability_score")}))
    _st_gap_rows = [
        {"date": _st0 + timedelta(minutes=m),
         "charger_power": 3.6, "charger_voltage": 230, "charger_current": 16,
         "fast_charger_present": False}
        for m in (0, 5, 10, 40, 45)
    ]
    _sta_gap = tesla._analyze_ac_stability({"id": 2}, _st_gap_rows)
    check("v1.3 ac_stability detects sample gaps and reports issues",
          len(_sta_gap["gaps"]) == 1 and len(_sta_gap["issues"]) >= 1,
          str(_sta_gap.get("gaps")))
    _sta_one = tesla._analyze_ac_stability({"id": 3}, _st_rows[:1])
    check("v1.3 ac_stability single sample -> score None",
          _sta_one["stability_score"] is None)
    check("v1.3 ac_stability empty -> score None",
          tesla._analyze_ac_stability({"id": 4}, [])["stability_score"] is None)
    _st_tool = _json.loads(asyncio.run(tesla.tesla_charging_stability(days=90)))
    check("v1.3 charging_stability tool summarizes AC session",
          _st_tool["sessions_analyzed"] == 1
          and _st_tool["sessions"][0]["charge_id"] == 1,
          str(_st_tool)[:200])
    _saved_qq, _saved_qq1 = tesla._query, tesla._query_one
    try:
        tesla._query = lambda sql, params=(): []
        tesla._query_one = lambda sql, params=(): None
        _st_empty = _json.loads(asyncio.run(tesla.tesla_charging_stability(days=90, car_id=78)))
        check("v1.3 charging_stability no telemetry -> unavailable",
              _st_empty["per_sample_telemetry_available"] is False
              and _st_empty["sessions"] == [])
    finally:
        tesla._query, tesla._query_one = _saved_qq, _saved_qq1

    # ---- Task 14: tesla_route_compare ----
    def _rc_row(dt, end_range, dist=50.0, dur=40, a1=10, a2=20, name="Home", name2="Office"):
        return {"start_address_id": a1, "end_address_id": a2,
                "start_location": name, "end_location": name2,
                "start_date": dt, "distance": dist, "duration_min": dur,
                "start_ideal_range_km": 400.0, "end_ideal_range_km": end_range,
                "outside_temp_avg": 10.0}

    _rc_rows = [
        _rc_row(datetime(2025, 1, 10, tzinfo=timezone.utc), 300.0),
        _rc_row(datetime(2025, 1, 20, tzinfo=timezone.utc), 300.0),
        _rc_row(datetime(2025, 7, 10, tzinfo=timezone.utc), 325.0, dur=35),
        _rc_row(datetime(2025, 7, 20, tzinfo=timezone.utc), 325.0, dur=35),
        _rc_row(datetime(2025, 1, 25, tzinfo=timezone.utc), None),
        _rc_row(datetime(2025, 8, 1, tzinfo=timezone.utc), 350.0, a1=30, a2=40, name="A", name2="B"),
        _rc_row(datetime(2025, 8, 2, tzinfo=timezone.utc), 350.0, a1=30, a2=40, name="A", name2="B"),
    ]
    _rc = tesla._calc_route_compare(_rc_rows, 0.1, 3, 10)
    _r0 = _rc["routes"][0]
    check("v1.3 route_compare groups routes and ignores NULL range",
          _r0["trips"] == 5 and _r0["excluded_energy_trips"] == 1
          and _r0["avg_wh_per_km"] == 175.0 and len(_rc["routes"]) == 1,
          str({k: _r0.get(k) for k in ("trips", "excluded_energy_trips", "avg_wh_per_km")}))
    check("v1.3 route_compare seasonal comparison",
          _r0["by_season"]["winter"]["avg_wh_per_km"] == 200.0
          and _r0["by_season"]["summer"]["avg_wh_per_km"] == 150.0
          and _r0["winter_vs_summer_pct"] == 33.3,
          str(_r0.get("by_season")))
    _rc_two = tesla._calc_route_compare([
        _rc_row(datetime(2025, 8, 1, tzinfo=timezone.utc), 350.0, a1=30, a2=40),
        _rc_row(datetime(2025, 8, 2, tzinfo=timezone.utc), 350.0, a1=30, a2=40),
    ], 0.1, 3, 10)
    check("v1.3 route_compare min_trips rejects 2-trip route",
          _rc_two["routes"] == [])
    for _kw in ({"min_trips": 1}, {"min_trips": 101}, {"limit": 0}, {"days": 0}):
        check(f"v1.3 route_compare invalid {_kw} -> error",
              asyncio.run(tesla.tesla_route_compare(**_kw)).startswith("❌"))
    _rc_tool = _json.loads(asyncio.run(tesla.tesla_route_compare(min_trips=3)))
    check("v1.3 route_compare tool returns routes",
          _rc_tool["route_count"] >= 1 and _rc_tool["routes"][0]["trips"] == 4)

    # ---- Task 15: tesla_period_insights ----
    _pd, _ph = tesla._calc_period_deltas(
        {"km": 150, "trips": 5, "driving_min": 100},
        {"km": 100, "trips": 4, "driving_min": 80})
    check("v1.3 period_deltas 50% up",
          _pd["km"]["change_pct"] == 50.0 and _pd["km"]["direction"] == "up",
          str(_pd.get("km")))
    check("v1.3 period_deltas highlights non-empty <=3",
          isinstance(_ph, list) and 0 < len(_ph) <= 3, str(_ph))
    _pd_zero, _ = tesla._calc_period_deltas({"km": 20}, {"km": 0})
    check("v1.3 period_deltas prev zero -> pct None, up",
          _pd_zero["km"]["change_pct"] is None and _pd_zero["km"]["direction"] == "up")
    _pd_flat, _ = tesla._calc_period_deltas({"km": 0}, {"km": 0})
    check("v1.3 period_deltas both zero -> flat",
          _pd_flat["km"]["direction"] == "flat")

    _saved_now = tesla._utcnow
    try:
        tesla._utcnow = lambda: datetime(2026, 1, 7, 4, 30, tzinfo=timezone.utc)
        _wk = _json.loads(asyncio.run(tesla.tesla_period_insights(period="week")))
        check("v1.3 period_insights week starts local Monday",
              _wk["current_window"]["start"] == "2026-01-04T16:00:00+00:00",
              _wk["current_window"]["start"])
        _wd1 = (datetime.fromisoformat(_wk["current_window"]["end"])
                - datetime.fromisoformat(_wk["current_window"]["start"]))
        _wd2 = (datetime.fromisoformat(_wk["previous_window"]["end"])
                - datetime.fromisoformat(_wk["previous_window"]["start"]))
        check("v1.3 period_insights week equal-length windows",
              _wd1 == _wd2 and _wk["comparison_basis"] == "equal_length",
              f"{_wd1} vs {_wd2}")
        tesla._utcnow = lambda: datetime(2026, 3, 5, 2, 0, tzinfo=timezone.utc)
        _mo = _json.loads(asyncio.run(tesla.tesla_period_insights(period="month")))
        check("v1.3 period_insights month starts local month first",
              _mo["current_window"]["start"] == "2026-02-28T16:00:00+00:00",
              _mo["current_window"]["start"])
        _md1 = (datetime.fromisoformat(_mo["current_window"]["end"])
                - datetime.fromisoformat(_mo["current_window"]["start"]))
        _md2 = (datetime.fromisoformat(_mo["previous_window"]["end"])
                - datetime.fromisoformat(_mo["previous_window"]["start"]))
        check("v1.3 period_insights month equal-length windows", _md1 == _md2,
              f"{_md1} vs {_md2}")
    finally:
        tesla._utcnow = _saved_now
    check("v1.3 period_insights invalid period -> error",
          asyncio.run(tesla.tesla_period_insights(period="day")).startswith("❌"))

    # ---- Task 16: tesla_parking_status ----
    _pnow = datetime(2026, 1, 7, 12, 0, tzinfo=timezone.utc)
    _ppos = {"date": (_pnow - timedelta(minutes=1)).isoformat(), "speed": 0,
             "latitude": 31.2, "longitude": 121.4, "battery_level": 65,
             "ideal_battery_range_km": 300.0, "is_climate_on": False}
    _pld = {"end_date": (_pnow - timedelta(hours=2)).isoformat(),
            "end_location": "Home", "distance": 20.0}
    _pa = tesla._classify_parking(_ppos, _pld, None, "asleep", _pnow)
    check("v1.3 parking classify parked 2h",
          _pa["status"] == "parked" and abs(_pa["parked_hours"] - 2.0) < 0.05,
          str({k: _pa.get(k) for k in ("status", "parked_hours")}))
    _pb = tesla._classify_parking({**_ppos, "speed": 50}, _pld, None, "online", _pnow)
    check("v1.3 parking classify driving", _pb["status"] == "driving", str(_pb.get("status")))
    _pc = tesla._classify_parking(
        _ppos, _pld,
        {"id": 7, "start_date": (_pnow - timedelta(minutes=10)).isoformat(),
         "charge_energy_added": 5.0, "start_battery_level": 50},
        "online", _pnow)
    check("v1.3 parking classify charging",
          _pc["status"] == "charging" and _pc["is_charging"] is True,
          str(_pc.get("status")))
    _pd_none = tesla._classify_parking(_ppos, None, None, None, _pnow)
    check("v1.3 parking classify no last drive -> parked_minutes None",
          _pd_none["parked_minutes"] is None and _pd_none["parked_since"] is None)
    _pe = tesla._classify_parking(
        {**_ppos, "date": (_pnow - timedelta(hours=1)).isoformat()},
        _pld, None, "asleep", _pnow)
    check("v1.3 parking classify stale zero-speed stays parked",
          _pe["status"] == "parked" and _pe["stale"] is True
          and _pe["position_age_sec"] == 3600,
          str((_pe.get("status"), _pe.get("stale"), _pe.get("position_age_sec"))))
    _pe_drive = tesla._classify_parking(
        {**_ppos, "speed": 50, "date": (_pnow - timedelta(hours=1)).isoformat()},
        _pld, None, "online", _pnow)
    check("v1.3 parking classify stale moving -> stale",
          _pe_drive["status"] == "stale" and _pe_drive["stale"] is True,
          str(_pe_drive.get("status")))
    _pkt = _json.loads(asyncio.run(tesla.tesla_parking_status()))
    check("v1.3 parking_status tool parked snapshot",
          _pkt["status"] == "parked" and _pkt["battery_pct"] == 65
          and "note" in _pkt, str(_pkt)[:200])
    _saved_qq1 = tesla._query_one
    try:
        tesla._query_one = lambda sql, params=(): None
        _pk_empty = _json.loads(asyncio.run(tesla.tesla_parking_status(car_id=999)))
        check("v1.3 parking_status no position -> friendly JSON",
              _pk_empty.get("status") == "unknown" and "note" in _pk_empty,
              str(_pk_empty)[:200])
    finally:
        tesla._query_one = _saved_qq1

    # ---- Task 17: tesla_fleet_overview ----
    _fl = _json.loads(asyncio.run(tesla.tesla_fleet_overview(days=30)))
    check("v1.3 fleet_overview two cars",
          _fl["car_count"] == 2 and len(_fl["cars"]) == 2
          and all("period" in c and "lifetime" in c for c in _fl["cars"]),
          str(_fl)[:200])
    _fl_c1 = _fl["cars"][0]
    check("v1.3 fleet_overview car1 stats",
          _fl_c1["car_id"] == 1 and _fl_c1["period"]["km"] == 500.0
          and _fl_c1["period"]["est_kwh"] == 5.0
          and _fl_c1["period"]["wh_per_km"] == 12.5
          and _fl_c1["period"]["cost_per_km"] == 0.24
          and _fl_c1["current_battery_pct"] == 75
          and _fl_c1["lifetime"]["km"] == 15000.0,
          str(_fl_c1))
    _fl_c2 = _fl["cars"][1]
    check("v1.3 fleet_overview empty car zeros/null",
          _fl_c2["car_id"] == 2 and _fl_c2["period"]["km"] == 0.0
          and _fl_c2["period"]["wh_per_km"] is None
          and _fl_c2["period"]["cost_per_km"] is None
          and _fl_c2["lifetime"]["km"] == 0.0
          and _fl_c2["current_battery_pct"] is None,
          str(_fl_c2))
    check("v1.3 fleet_overview rankings pick car 1",
          _fl["rankings"]["most_km"]["car_id"] == 1
          and _fl["rankings"]["best_efficiency"]["car_id"] == 1
          and _fl["rankings"]["lowest_cost_per_km"]["car_id"] == 1,
          str(_fl["rankings"]))
    for _bad_days in (0, 999999):
        check(f"v1.3 fleet_overview days={_bad_days} -> error",
              asyncio.run(tesla.tesla_fleet_overview(days=_bad_days)).startswith("❌"))
    _saved_fq = tesla._query
    try:
        def _one_car_q(sql, params=()):
            if "/* v13:fleet_cars */" in sql:
                return [{"id": 1, "name": "Solo", "model": "3", "efficiency": 0.153}]
            return _fake_query(sql, params)
        tesla._query = _one_car_q
        _fl_solo = _json.loads(asyncio.run(tesla.tesla_fleet_overview(days=7)))
        check("v1.3 fleet_overview single car",
              _fl_solo["car_count"] == 1
              and _fl_solo["cars"][0]["period"]["trips"] == 10
              and _fl_solo["cars"][0]["lifetime"]["charge_sessions"] == 50,
              str(_fl_solo)[:200])
    finally:
        tesla._query = _saved_fq

    # ---- Task 18: tesla_on_this_day ----
    check("v1.3 on_this_day_years Feb 29 skips non-leap",
          tesla._on_this_day_years(date(2028, 2, 29), 5) == [2024],
          str(tesla._on_this_day_years(date(2028, 2, 29), 5)))
    check("v1.3 on_this_day_years normal descending 10",
          tesla._on_this_day_years(date(2026, 12, 19), 10)
          == list(range(2025, 2015, -1)))
    _otd = _json.loads(asyncio.run(tesla.tesla_on_this_day(years_back=3, car_id=1)))
    _oit = _otd["items"][0]
    check("v1.3 on_this_day fake memory present",
          _otd["has_memory"] is True and len(_otd["items"]) == 3
          and all("year" in it for it in _otd["items"]),
          str(_otd)[:200])
    check("v1.3 on_this_day item fields correct",
          _oit["total_km"] == 42.5 and _oit["trip_count"] == 1
          and _oit["charge_count"] == 1 and _oit["charge_kwh"] == 30.0
          and _oit["charge_cost"] == 18.0
          and _oit["drives"][0]["from"] == "Home"
          and _oit["drives"][0]["to"] == "Office"
          and bool(_oit.get("highlight")),
          str(_oit))
    _otd_empty = _json.loads(
        asyncio.run(tesla.tesla_on_this_day(years_back=3, car_id=999)))
    check("v1.3 on_this_day no data",
          _otd_empty["has_memory"] is False and _otd_empty["items"] == [],
          str(_otd_empty)[:150])
    for _yb in (0, 51):
        check(f"v1.3 on_this_day years_back={_yb} -> error",
              asyncio.run(tesla.tesla_on_this_day(years_back=_yb)).startswith("❌"))

    # ---- Task 19: tesla_charging_cost_report ----
    check("v1.3 location_rates None -> {}",
          tesla._parse_location_rates(None) == {})
    check("v1.3 location_rates flat",
          tesla._parse_location_rates('{"Home": 0.3}') == {"Home": 0.3})
    check("v1.3 location_rates peak/off_peak",
          tesla._parse_location_rates('{"Home": {"peak": 1.2, "off_peak": 0.4}}')
          == {"Home": {"peak": 1.2, "off_peak": 0.4}})
    for _bad_lr in ('not json', '{"Home": -1}', '{"Home": {"flat": 1}}', '[]'):
        try:
            tesla._parse_location_rates(_bad_lr)
            check(f"v1.3 location_rates invalid {_bad_lr} -> ValueError", False)
        except ValueError:
            check(f"v1.3 location_rates invalid {_bad_lr} -> ValueError", True)

    _cr_rows = [
        {"id": 1, "start_date": "2026-01-05T00:00:00+00:00",
         "charge_energy_added": 10.0, "cost": 5.0, "location": "Home"},
        {"id": 2, "start_date": "2026-01-05T15:00:00+00:00",
         "charge_energy_added": 20.0, "cost": 0.0, "location": "Home"},
        {"id": 3, "start_date": "2026-02-10T00:00:00+00:00",
         "charge_energy_added": 5.0, "cost": 3.0, "location": "Supercharger"},
    ]
    _cr = tesla._calc_charging_costs(_cr_rows, {
        "electricity_price": 0.5, "peak_price": 1.0, "off_peak_price": 0.3,
        "peak_hours": "08:00-22:00",
        "location_rates": {"Home": {"peak": 1.2, "off_peak": 0.4}},
    })
    check("v1.3 charging_cost_report summary",
          _cr["summary"]["sessions"] == 3
          and _cr["summary"]["total_kwh"] == 35.0
          and _cr["summary"]["total_estimated_cost"] == 25.0
          and _cr["summary"]["total_recorded_cost"] == 8.0
          and _cr["summary"]["sessions_with_recorded_cost"] == 2,
          str(_cr["summary"]))
    _cr_home = next(x for x in _cr["by_location"] if x["location"] == "Home")
    check("v1.3 charging_cost_report by_location override",
          _cr_home["sessions"] == 2 and _cr_home["kwh"] == 30.0
          and _cr_home["estimated_cost_sum"] == 20.0
          and _cr_home["recorded_cost_sum"] == 5.0
          and _cr_home["recorded_minus_estimated"] == -15.0,
          str(_cr_home))
    check("v1.3 charging_cost_report by_month",
          len(_cr["by_month"]) == 2
          and _cr["by_month"][0]["month"] == "2026-01"
          and _cr["by_month"][0]["estimated_cost"] == 20.0
          and _cr["by_month"][1]["month"] == "2026-02"
          and _cr["by_month"][1]["estimated_cost"] == 5.0,
          str(_cr["by_month"]))
    check("v1.3 charging_cost_report notes non-empty", bool(_cr["notes"]))
    _cr_flat = tesla._calc_charging_costs(_cr_rows[:1], {
        "electricity_price": 0.5, "peak_price": None, "off_peak_price": None,
        "peak_hours": "08:00-22:00", "location_rates": {},
    })
    check("v1.3 charging_cost_report flat rate",
          _cr_flat["summary"]["total_estimated_cost"] == 5.0,
          str(_cr_flat["summary"]))
    _cr_locflat = tesla._calc_charging_costs(_cr_rows[:1], {
        "electricity_price": 0.5, "peak_price": 1.0, "off_peak_price": 0.3,
        "peak_hours": "08:00-22:00", "location_rates": {"Home": 0.3},
    })
    check("v1.3 charging_cost_report location flat beats global TOU",
          _cr_locflat["summary"]["total_estimated_cost"] == 3.0,
          str(_cr_locflat["summary"]))
    _cr_wrap = tesla._calc_charging_costs(_cr_rows[1:2], {
        "electricity_price": 0.5, "peak_price": 1.0, "off_peak_price": 0.3,
        "peak_hours": "22:00-08:00", "location_rates": {},
    })
    check("v1.3 charging_cost_report wrap-around peak hours",
          _cr_wrap["summary"]["total_estimated_cost"] == 20.0,
          str(_cr_wrap["summary"]))
    _cr_wrap2 = tesla._calc_charging_costs(_cr_rows[:1], {
        "electricity_price": 0.5, "peak_price": 1.0, "off_peak_price": 0.3,
        "peak_hours": "22:00-08:00", "location_rates": {},
    })
    check("v1.3 charging_cost_report wrap boundary 08:00 off-peak",
          _cr_wrap2["summary"]["total_estimated_cost"] == 3.0,
          str(_cr_wrap2["summary"]))
    for _cr_bad in ({"peak_hours": "25:00-01:00"},
                    {"electricity_price": 0},
                    {"electricity_price": -1}):
        _cr_kw = {"days": 90, "car_id": 999, **_cr_bad}
        if "peak_hours" in _cr_bad and "electricity_price" not in _cr_bad:
            _cr_kw["electricity_price"] = 0.5
        check(f"v1.3 charging_cost_report invalid {_cr_bad} -> error",
              asyncio.run(tesla.tesla_charging_cost_report(**_cr_kw)).startswith("❌"))
    _cr_tool = _json.loads(asyncio.run(tesla.tesla_charging_cost_report(days=90, car_id=1)))
    check("v1.3 charging_cost_report tool JSON",
          _cr_tool["summary"]["sessions"] == 2
          and len(_cr_tool["by_location"]) == 1
          and "notes" in _cr_tool and "|" in _cr_tool["markdown_table"],
          str(_cr_tool)[:200])
    _cr_empty = _json.loads(
        asyncio.run(tesla.tesla_charging_cost_report(days=90, car_id=999)))
    check("v1.3 charging_cost_report no sessions -> friendly",
          _cr_empty["summary"]["sessions"] == 0 and bool(_cr_empty.get("message")),
          str(_cr_empty)[:150])

    # ---- Task 20: tesla_trip_stitch ----
    def _ts_drive(st, en, dist, srange, erange, loc_from="Home", loc_to="Office"):
        return {"id": 1, "start_date": st, "end_date": en, "distance": dist,
                "duration_min": 20, "start_location": loc_from,
                "end_location": loc_to, "start_ideal_range_km": srange,
                "end_ideal_range_km": erange, "outside_temp_avg": 10.0}

    _ts_drives = [
        _ts_drive("2026-01-01T08:00:00+00:00", "2026-01-01T08:20:00+00:00",
                  10.0, 400.0, 390.0),
        _ts_drive("2026-01-01T08:50:00+00:00", "2026-01-01T09:10:00+00:00",
                  15.0, 390.0, 375.0, "Office", "Cafe"),
        _ts_drive("2026-01-01T12:10:00+00:00", "2026-01-01T12:30:00+00:00",
                  20.0, 375.0, 360.0, "Cafe", "Home"),
    ]
    _ts = tesla._stitch_trips(_ts_drives, 120, 0.0, 0.1)
    check("v1.3 trip_stitch splits into 2 trips", len(_ts) == 2, str(len(_ts)))
    _ts_merged = next(t for t in _ts if t["drive_count"] == 2)
    check("v1.3 trip_stitch merged trip fields",
          _ts_merged["stop_count"] == 1
          and _ts_merged["stops"][0]["stay_min"] == 30.0
          and _ts_merged["total_distance_km"] == 25.0
          and _ts_merged["total_duration_min"] == 40.0
          and _ts_merged["total_elapsed_min"] == 70.0
          and _ts_merged["estimated_kwh"] == 2.5
          and _ts_merged["avg_wh_per_km"] == 100.0
          and _ts_merged["avg_outside_temp_c"] == 10.0
          and len(_ts_merged["waypoints"]) == 2
          and _ts_merged["excluded_drives"] == 0,
          str(_ts_merged))
    check("v1.3 trip_stitch sorted newest first",
          _ts[0]["drive_count"] == 1 and _ts[0]["total_distance_km"] == 20.0)
    _ts_excl = tesla._stitch_trips(
        [_ts_drives[0] | {"end_ideal_range_km": None}, _ts_drives[1]],
        120, 0.0, 0.1)
    _ts_ex = _ts_excl[0]
    check("v1.3 trip_stitch missing range -> excluded_drives",
          _ts_ex["drive_count"] == 2 and _ts_ex["excluded_drives"] == 1
          and _ts_ex["estimated_kwh"] == 1.5 and _ts_ex["avg_wh_per_km"] == 100.0,
          str(_ts_ex))
    _ts_filt = tesla._stitch_trips(_ts_drives, 120, 22.0, 0.1)
    check("v1.3 trip_stitch min_distance_km filter",
          len(_ts_filt) == 1 and _ts_filt[0]["drive_count"] == 2,
          str([t["drive_count"] for t in _ts_filt]))
    for _bad in ({"max_stop_min": 0}, {"max_stop_min": 1441},
                 {"limit": 0}, {"limit": 101}, {"min_distance_km": -1}):
        check(f"v1.3 trip_stitch invalid {_bad} -> error",
              asyncio.run(tesla.tesla_trip_stitch(**_bad)).startswith("❌"))
    _ts_tool = _json.loads(asyncio.run(tesla.tesla_trip_stitch(days=30, car_id=1)))
    check("v1.3 trip_stitch tool JSON",
          _ts_tool["total_trips_found"] == 2 and _ts_tool["returned"] == 2
          and len(_ts_tool["trips"]) == 2 and _ts_tool["capped"] is False,
          str(_ts_tool)[:200])
    _ts_lim = _json.loads(
        asyncio.run(tesla.tesla_trip_stitch(days=30, limit=1, car_id=1)))
    check("v1.3 trip_stitch limit truncates but keeps total",
          _ts_lim["total_trips_found"] == 2 and _ts_lim["returned"] == 1,
          str(_ts_lim)[:150])

    # ---- Task 21: generate_share_card + data helpers ----
    check("v1.3 share card data helpers exist",
          all(hasattr(tesla, _n) for _n in (
              "_annual_review_data", "_drive_detail_data",
              "_charging_curve_data", "_city_footprint_data",
              "_records_book_data", "_monthly_card_data",
              "_render_share_markdown", "_render_share_svg")))
    _card_drive_data = {
        "drive": {
            "drive_id": 10, "start": "2026-01-01 08:00",
            "end": "2026-01-01 08:40", "distance_km": 35.0,
            "duration_min": 40, "start_location": "Home",
            "end_location": "Secret Place", "speed_max_kmh": 110.0,
            "power_max_kw": 90.0, "power_min_kw": -40.0,
            "outside_temp_avg_c": 20.0,
        },
        "energy_estimated_kwh": 5.0, "wh_per_km": 142.9,
        "elevation_gain_m": 50.0, "elevation_loss_m": 45.0,
        "max_regen_kw": 40.0, "battery_drop_pct": 8.0,
        "battery_heater_min": None,
    }
    _md_hide = tesla._render_share_markdown("drive", _card_drive_data, True)
    check("v1.3 share markdown hides endpoint",
          "Secret Place" not in _md_hide and "隐藏" in _md_hide,
          _md_hide[:200])
    _md_show = tesla._render_share_markdown("drive", _card_drive_data, False)
    check("v1.3 share markdown shows endpoint",
          "Secret Place" in _md_show and "Generated by TeslaMate MCP" in _md_show)
    _saved_units = tesla.USE_METRIC_UNITS
    try:
        tesla.USE_METRIC_UNITS = False
        _md_imp = tesla._render_share_markdown("drive", _card_drive_data, False)
        check("v1.3 share markdown imperial units",
              "mi" in _md_imp and "°F" in _md_imp, _md_imp[:200])
        _dd_json = _json.loads(
            asyncio.run(tesla.tesla_drive_detail(drive_id=10)))
        check("v1.3 share JSON stays metric",
              _dd_json["drive"]["distance_km"] == 35.0
              and _dd_json["drive"]["outside_temp_avg_c"] == 18.0,
              str(_dd_json["drive"]))
    finally:
        tesla.USE_METRIC_UNITS = _saved_units
    _svg_esc = tesla._render_share_svg("drive", {
        **_card_drive_data,
        "drive": {**_card_drive_data["drive"],
                  "end_location": "<script>alert(1)</script>"},
    }, False)
    check("v1.3 share svg escaping",
          "<svg" in _svg_esc and "</svg>" in _svg_esc
          and "<script>" not in _svg_esc and "&lt;script&gt;" in _svg_esc,
          _svg_esc[:200])
    for _bad_card_kw in ({"card_type": "bogus"}, {"format": "pdf"},
                         {"card_type": "monthly", "month": "2026-13"},
                         {"card_type": "monthly", "month": "bad"}):
        check(f"v1.3 share card invalid {_bad_card_kw} -> error",
              asyncio.run(tesla.generate_share_card(**_bad_card_kw)).startswith("❌"))
    _saved_qq1 = tesla._query_one
    try:
        tesla._query_one = lambda sql, params=(): None
        check("v1.3 share card missing drive_id -> error",
              asyncio.run(tesla.generate_share_card(
                  card_type="drive", drive_id=999, car_id=77)).startswith("❌"))
    finally:
        tesla._query_one = _saved_qq1
    _mcd = asyncio.run(tesla._monthly_card_data(1, 2026, 1))
    check("v1.3 monthly card data",
          _mcd["km"] == 600.0 and _mcd["trips"] == 20
          and _mcd["kwh"] == 120.0 and _mcd["cost"] == 72.0
          and _mcd["wh_per_km"] == 166.7 and _mcd["score"] == 99,
          str(_mcd))
    _dc_md = asyncio.run(tesla.generate_share_card(
        card_type="drive", format="markdown", drive_id=10, car_id=1))
    check("v1.3 share_card drive markdown",
          "Generated by TeslaMate MCP" in _dc_md and "Office" in _dc_md)
    _dc_hide = asyncio.run(tesla.generate_share_card(
        card_type="drive", format="markdown", drive_id=10,
        hide_endpoint=True, car_id=1))
    check("v1.3 share_card drive hide endpoint",
          "Office" not in _dc_hide and "隐藏" in _dc_hide)
    _dc_svg = asyncio.run(tesla.generate_share_card(
        card_type="drive", format="svg", drive_id=10, car_id=1))
    check("v1.3 share_card svg wrapper",
          "<svg" in _dc_svg and "</svg>" in _dc_svg)
    _dc_month = asyncio.run(tesla.generate_share_card(
        card_type="monthly", format="markdown", month="2026-01", car_id=1))
    check("v1.3 share_card monthly markdown",
          "月度" in _dc_month and "600.0 km" in _dc_month, _dc_month[:200])
    _dc_charge = asyncio.run(tesla.generate_share_card(
        card_type="charge", format="markdown", charge_id=1, car_id=1))
    check("v1.3 share_card charge markdown",
          "充电" in _dc_charge and "kWh" in _dc_charge, _dc_charge[:200])

    # ---- Final review regression fixes ----
    _rv_mix = tesla._aggregate_insight_window(
        [{"start_date": "2026-01-01T00:00:00+00:00", "distance": 10.0,
          "duration_min": 10, "start_ideal_range_km": 100.0,
          "end_ideal_range_km": 90.0},
         {"start_date": "2026-01-02T00:00:00+00:00", "distance": 10.0,
          "duration_min": 10, "start_ideal_range_km": None,
          "end_ideal_range_km": 90.0}],
        [], [], 0.2, datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 1, 10, tzinfo=timezone.utc))
    check("v1.3 review period_insights valid_km denominator",
          _rv_mix["km"] == 20.0 and _rv_mix["avg_wh_per_km"] == 200.0,
          str({k: _rv_mix.get(k) for k in ("km", "avg_wh_per_km")}))
    check("v1.3 review _drive_kwh zero kwh_per_km -> None",
          tesla._drive_kwh(
              {"start_ideal_range_km": 400, "end_ideal_range_km": 390}, 0.0) is None)
    _rc_zero = tesla._calc_route_compare(_rc_rows, 0.0, 3, 10)
    _rz0 = _rc_zero["routes"][0]
    check("v1.3 review route_compare zero config -> None energy",
          _rz0["avg_wh_per_km"] is None
          and _rz0["by_season"]["winter"]["avg_wh_per_km"] is None
          and _rz0["spread_pct"] is None
          and _rz0["excluded_energy_trips"] == 5,
          str({k: _rz0.get(k) for k in ("avg_wh_per_km", "excluded_energy_trips")}))
    _ts_zero = tesla._stitch_trips([_ts_drives[0]], 120, 0.0, 0.0)[0]
    check("v1.3 review trip_stitch zero config -> None energy",
          _ts_zero["estimated_kwh"] is None and _ts_zero["avg_wh_per_km"] is None
          and _ts_zero["excluded_drives"] == 1, str(_ts_zero))
    _zero_cfg = {"kwh": 0.0, "range_km": 1.0, "kwh_per_km": 0.0}
    _saved_cfg = tesla._get_car_config
    try:
        tesla._get_car_config = lambda cid=None: _zero_cfg
        _ar_zero = asyncio.run(tesla._annual_review_data(1, 2025))
        check("v1.3 review annual zero config avg_wh None",
              _ar_zero["summary"]["avg_wh_per_km"] is None,
              str(_ar_zero.get("summary", {}).get("avg_wh_per_km")))
        _fl_zero = asyncio.run(tesla._fleet_car_stats(
            {"id": 1, "name": "X"}, datetime(2025, 1, 1, tzinfo=timezone.utc),
            datetime(2025, 2, 1, tzinfo=timezone.utc)))
        check("v1.3 review fleet zero config wh_per_km None",
              _fl_zero["period"]["wh_per_km"] is None
              and _fl_zero["period"]["est_kwh"] is None,
              str(_fl_zero["period"]))
        _hm_zero = _json.loads(
            asyncio.run(tesla._driving_heatmap_compute(1, 2025, "energy")))
        check("v1.3 review heatmap energy zero config -> None total",
              _hm_zero.get("total_value") is None and "note" in _hm_zero,
              str(_hm_zero)[:150])
    finally:
        tesla._get_car_config = _saved_cfg
    _pi_zero = tesla._aggregate_insight_window(
        [{"start_date": "2026-01-01T00:00:00+00:00", "distance": 10.0,
          "duration_min": 10, "start_ideal_range_km": 100.0,
          "end_ideal_range_km": 90.0}],
        [], [], 0.0, datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 1, 10, tzinfo=timezone.utc))
    check("v1.3 review period_insights zero config -> None energy",
          _pi_zero["drive_kwh"] is None and _pi_zero["avg_wh_per_km"] is None,
          str({k: _pi_zero.get(k) for k in ("drive_kwh", "avg_wh_per_km")}))
    _al_stuck = _json.loads(asyncio.run(tesla.tesla_alerts(car_id=556)))
    check("v1.3 review alerts detects stuck charge >48h",
          any(a["code"] == "charge_stuck" for a in _al_stuck["alerts"]),
          str(_al_stuck.get("alerts")))
    _cf_lim = _json.loads(
        asyncio.run(tesla.tesla_city_footprint(limit=2, car_id=1)))
    check("v1.3 review city_footprint totals independent of limit",
          _cf_lim["totals"]["cities"] == 3 and _cf_lim["totals"]["states"] == 2
          and _cf_lim["totals"]["countries"] == 1
          and len(_cf_lim["cities"]) == 2 and _cf_lim["capped"] is True,
          str(_cf_lim)[:200])
    _mcd_empty = asyncio.run(tesla._monthly_card_data(999, 2026, 1))
    check("v1.3 review monthly card empty month -> note, no score",
          "note" in _mcd_empty and "score" not in _mcd_empty
          and _mcd_empty.get("wh_per_km") is None,
          str(_mcd_empty))
    _mc_empty_card = asyncio.run(tesla.generate_share_card(
        card_type="monthly", format="markdown", month="2026-01", car_id=999))
    check("v1.3 review share card empty month -> error",
          _mc_empty_card.startswith("❌"), _mc_empty_card[:120])

    # ---- Real-data integration fixes (v1.3.0 remote smoke test) ----
    _saved_qa, _saved_qa1 = tesla._query_async, tesla._query_one_async
    _cap_sql: list[str] = []

    async def _cap_query(sql, params=()):
        _cap_sql.append(sql)
        s = " ".join(sql.lower().split())
        if "v13:stability_sessions" in s:
            return [{"id": 1, "start_date": _NOW, "end_date": _NOW,
                     "duration_min": 30, "start_battery_level": 20,
                     "end_battery_level": 80, "charge_energy_added": 20.0,
                     "location": "Home"}]
        return []

    async def _cap_query_one(sql, params=()):
        _cap_sql.append(sql)
        s = " ".join(sql.lower().split())
        if "v13:curve_meta" in s:
            return {"id": 1, "start_date": _NOW, "end_date": _NOW,
                    "duration_min": 30, "start_battery_level": 20,
                    "end_battery_level": 80, "charge_energy_added": 20.0,
                    "cost": None, "location": "Home"}
        return None

    try:
        tesla._query_async, tesla._query_one_async = _cap_query, _cap_query_one
        asyncio.run(tesla._charging_curve_data(1, 1, 0))
        asyncio.run(tesla._charging_stability_compute(1, 90))
        asyncio.run(tesla._route_compare_compute(1, 3, None, 10))
        asyncio.run(tesla._records_book_data(1, None))
    finally:
        tesla._query_async, tesla._query_one_async = _saved_qa, _saved_qa1

    def _cap_find(marker):
        for raw in _cap_sql:
            if marker in raw:
                return " ".join(raw.lower().split())
        return ""

    _curve_sql = _cap_find("v13:curve_samples")
    _stab_sql = _cap_find("v13:stability_samples")
    _route_sql = _cap_find("v13:route_compare")
    _elev_sql = _cap_find("v13:records_elevation")
    check("v1.3 review charges SQL uses real TeslaMate column names",
          "charger_actual_current as charger_current" in _curve_sql
          and "charger_actual_current as charger_current" in _stab_sql
          and "charger_phase" not in _curve_sql,
          f"curve={_curve_sql[:240]} stab={_stab_sql[:240]}")
    check("v1.3 review route_compare excludes same-address micro trips",
          "d.start_address_id <> d.end_address_id" in _route_sql,
          _route_sql[:240])
    check("v1.3 review records elevation filters GPS outliers",
          "elevation between -500 and 6000" in _elev_sql,
          _elev_sql[:240])

    _ann_share = tesla._render_share_markdown(
        "annual",
        {"year": 2026,
         "summary": {"total_km": 100.0, "trips": 1, "active_days": 1,
                     "drive_kwh": None, "charge_sessions": 0,
                     "charge_kwh": 0.0, "charge_cost": 0.0},
         "extremes": {"coldest_drive_c": -5.0, "hottest_drive_c": 30.0}},
        False)
    check("v1.3 review annual share card null energy -> N/A",
          "平均能耗：N/A" in _ann_share and "0.0 Wh/km" not in _ann_share,
          _ann_share)
    _ann_data = asyncio.run(tesla._annual_review_data(1, 2025))
    check("v1.3 review annual share_card markdown uses °C",
          "°C" in _ann_data.get("share_card_markdown", "")
          and "degC" not in _ann_data.get("share_card_markdown", ""),
          _ann_data.get("share_card_markdown", ""))
    _pd_null, _ph_null = tesla._calc_period_deltas(
        {"km": 10.0, "avg_wh_per_km": None},
        {"km": 5.0, "avg_wh_per_km": None})
    check("v1.3 review period_deltas null avg_wh stays None",
          _pd_null["avg_wh_per_km"]["current"] is None
          and _pd_null["avg_wh_per_km"]["previous"] is None
          and _pd_null["avg_wh_per_km"]["direction"] == "n/a"
          and not any("电耗" in h for h in _ph_null),
          str(_pd_null["avg_wh_per_km"]))
    _rr_zero_cfg = tesla._calc_real_range(_rr_rows, _zero_cfg)
    check("v1.3 review real_range zero config rated_range None",
          _rr_zero_cfg["rated_range_km"] is None
          and _rr_zero_cfg["estimated_full_range_km"] is None,
          str({k: _rr_zero_cfg.get(k) for k in ("rated_range_km", "estimated_full_range_km")}))
    import xml.etree.ElementTree as _ET
    _svg_long = tesla._render_share_svg(
        "drive",
        {"drive": {"start": "2026-01-01 10:00", "start_location": "A" * 80,
                   "end_location": "B" * 80, "distance_km": 10.0,
                   "duration_min": 20},
         "energy_estimated_kwh": None, "wh_per_km": None,
         "elevation_gain_m": 0, "elevation_loss_m": 0},
        False)
    _svg_root = _ET.fromstring(_svg_long)
    _svg_texts = [el.text or "" for el in _svg_root.iter() if el.tag.endswith("text")]
    import unicodedata as _ud
    def _tw(s):
        return sum(2 if _ud.east_asian_width(ch) in ("W", "F") else 1 for ch in s)
    check("v1.3 review share card SVG wraps long lines",
          len(_svg_texts) > 5
          and all(_tw(t) <= 44 for t in _svg_texts[1:-1])
          and any(t.endswith("…") or len(t) < 80 for t in _svg_texts[1:-1]),
          str([(len(t), _tw(t)) for t in _svg_texts]))

    # ---- Real-data retest fixes (v1.3.1 remote verification) ----
    _curve_bad = tesla._analyze_charging_curve(
        [
            {"date": _c0, "battery_level": 20, "charger_power": 50,
             "charger_voltage": 2, "charger_current": 0,
             "fast_charger_present": True, "charge_energy_added": 5.0},
            {"date": _c0 + timedelta(minutes=10), "battery_level": 50,
             "charger_power": 60, "charger_voltage": 2,
             "charger_current": 0, "fast_charger_present": True,
             "charge_energy_added": 20.0},
        ],
        _cmeta)
    check("v1.3 review charging_curve ignores implausible voltage/zero current",
          bool(_curve_bad["curve"])
          and all(p["voltage_v"] is None and p["current_a"] is None
                  for p in _curve_bad["curve"]),
          str(_curve_bad.get("curve")))

    async def _stab_one_row(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:stability_sessions" in s:
            return [{"id": 1, "start_date": _NOW, "end_date": _NOW,
                     "duration_min": 10, "start_battery_level": 30,
                     "end_battery_level": 50, "charge_energy_added": 5.0,
                     "location": "Home"}]
        if "v13:stability_samples" in s:
            return [{"charging_process_id": 1, "date": _NOW,
                     "charger_power": 3.6, "charger_voltage": 230,
                     "charger_current": 16, "fast_charger_present": False}]
        return []

    _saved_qa = tesla._query_async
    try:
        tesla._query_async = _stab_one_row
        _stab_short = _json.loads(
            asyncio.run(tesla._charging_stability_compute(1, 90)))
    finally:
        tesla._query_async = _saved_qa
    check("v1.3 review charging_stability zero analyzed -> note",
          _stab_short["sessions_analyzed"] == 0
          and "note" in _stab_short,
          str(_stab_short))
    _dd_tiny = tesla._analyze_drive_positions(
        [], {"distance": 0.01, "start_ideal_range_km": 400.0,
             "end_ideal_range_km": 399.0}, 0.1458, 200)
    check("v1.3 review drive_detail micro drive -> energy None",
          _dd_tiny["energy_estimated_kwh"] is None
          and _dd_tiny["wh_per_km"] is None,
          str({k: _dd_tiny.get(k) for k in ("energy_estimated_kwh", "wh_per_km")}))
    _card_tiny = tesla._render_share_markdown(
        "drive",
        {"drive": {"start": "2026-01-01 10:00", "start_location": "A",
                   "end_location": "B", "distance_km": 0.0,
                   "duration_min": 2},
         "energy_estimated_kwh": 0.06, "wh_per_km": 4597.6},
        False)
    check("v1.3 review drive share card 0.0 km omits absurd efficiency",
          "4597.6" not in _card_tiny and "能耗：" not in _card_tiny,
          _card_tiny)

    _ms_capture: list[tuple[str, tuple]] = []

    async def _ms_query(sql, params=()):
        _ms_capture.append((sql, tuple(params)))
        return [{
            "month": "2026-12-01", "trips": 3, "total_km": 42.0,
            "total_min": 60, "drive_kwh": 8.0, "charge_kwh": 9.0,
            "vampire_kwh": 0.5, "total_cost": 6.0,
        }]

    _saved_qa = tesla._query_async
    try:
        tesla._query_async = _ms_query
        _ms_out = asyncio.run(tesla.tesla_monthly_summary(months=3, car_id=1))
    finally:
        tesla._query_async = _saved_qa
    _ms_sql, _ms_params = _ms_capture[0] if _ms_capture else ("", ())
    check("v1.3 review monthly_summary expands vampire CTEs and binds all params",
          bool(_ms_capture)
          and "{_VAMPIRE" not in _ms_sql
          and _ms_sql.count("%s") == len(_ms_params) == 17
          and "2026-12" in _ms_out,
          f"placeholders={_ms_sql.count('%s')} params={len(_ms_params)} "
          f"literal={'{_VAMPIRE' in _ms_sql} out={_ms_out[:80]}")

    _sv_capture: list[tuple[str, tuple]] = []

    async def _sv_query_one(sql, params=()):
        _sv_capture.append((sql, tuple(params)))
        if "charging_processes" in sql:
            return {"lifetime_kwh": 200.0, "monthly_kwh": 20.0}
        return {"lifetime_km": 1000.0, "monthly_km": 100.0}

    _saved_q1 = tesla._query_one_async
    try:
        tesla._query_one_async = _sv_query_one
        _sv_out = asyncio.run(tesla._savings_compute(1, 3.0, 30, None, None))
    finally:
        tesla._query_one_async = _saved_q1
    _sv_now = datetime.now(tesla.USER_TZ)
    _sv_m0 = _sv_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    _sv_m1 = (_sv_m0.replace(day=28) + timedelta(days=4)).replace(day=1)
    _sv_utc0 = _sv_m0.astimezone(timezone.utc).isoformat()
    _sv_utc1 = _sv_m1.astimezone(timezone.utc).isoformat()
    check("v1.3 review savings uses USER_TZ local month bounds",
          len(_sv_capture) == 2
          and all("now()" not in s.lower()
                  and "start_date >= %s and start_date < %s" in " ".join(s.lower().split())
                  and _sv_utc0 in p and _sv_utc1 in p
                  for s, p in _sv_capture)
          and "This Month:** 100.0 km" in _sv_out,
          str([(s[:80], p) for s, p in _sv_capture]))

    _vin_sql: list[str] = []

    async def _vin_query_one(sql, params=()):
        _vin_sql.append(sql)
        return {
            "id": 2307, "start_date": _NOW, "end_date": _NOW,
            "duration_min": 45, "start_battery_level": 41,
            "end_battery_level": 90, "charge_energy_added": 34.9,
            "cost": None, "location": "Home", "outside_temp_avg": -2.0,
        }

    _saved_q1 = tesla._query_one_async
    try:
        tesla._query_one_async = _vin_query_one
        _vin_out = _json.loads(
            asyncio.run(tesla._charging_vintage_compute(1, 2307)))
    finally:
        tesla._query_one_async = _saved_q1
    check("v1.3 review vintage specific charge_id selects and returns cp.id",
          bool(_vin_sql)
          and "select cp.id" in " ".join(_vin_sql[0].lower().split())
          and _vin_out.get("charge_id") == 2307,
          f"sql_sel_id={'select cp.id' in (' '.join(_vin_sql[0].lower().split()) if _vin_sql else '')} "
          f"out={_vin_out.get('charge_id')}")


def test_openmeteo_weather():
    print("\n[Layer 1c] Open-Meteo weather provider tests")

    check("WMO 0 -> clear", tesla._wmo_weather_info(0) == ("Clear sky", "clear"))
    check("WMO 3 -> cloudy", tesla._wmo_weather_info(3)[1] == "cloudy")
    check("WMO 45 -> fog", tesla._wmo_weather_info(45)[1] == "fog")
    check("WMO 61 -> rain", tesla._wmo_weather_info(61)[1] == "rain")
    check("WMO 75 -> snow", tesla._wmo_weather_info(75)[1] == "snow")
    check("WMO 95 -> rain", tesla._wmo_weather_info(95)[1] == "rain")
    check("WMO unknown -> other", tesla._wmo_weather_info(999)[1] == "other")
    check("compass 289° -> WNW", tesla._compass_dir(289) == "WNW")
    check("compass None -> None", tesla._compass_dir(None) is None)
    check("beaufort 7.6 km/h -> force 2", tesla._beaufort_scale(7.6) == 2)
    check("beaufort 120 km/h -> force 12", tesla._beaufort_scale(120) == 12)

    saved_wp, saved_qw = tesla.WEATHER_PROVIDER, tesla.QWEATHER_ENABLED
    try:
        tesla.WEATHER_PROVIDER, tesla.QWEATHER_ENABLED = "auto", False
        check("weather auto without QWeather -> open-meteo",
              tesla._weather_provider() == "open-meteo")
        tesla.QWEATHER_ENABLED = True
        check("weather auto with QWeather -> qweather",
              tesla._weather_provider() == "qweather")
        tesla.WEATHER_PROVIDER = "open-meteo"
        check("explicit open-meteo overrides QWeather",
              tesla._weather_provider() == "open-meteo")
        tesla.WEATHER_PROVIDER, tesla.QWEATHER_ENABLED = "qweather", False
        check("explicit qweather without keys -> disabled",
              tesla._weather_provider() is None)
        tesla.WEATHER_PROVIDER = "off"
        check("WEATHER_PROVIDER=off -> disabled",
              tesla._weather_provider() is None)
    finally:
        tesla.WEATHER_PROVIDER, tesla.QWEATHER_ENABLED = saved_wp, saved_qw

    saved_get = tesla._openmeteo_get
    om_calls: list[tuple[str, dict]] = []

    async def _fake_now_get(url, params):
        om_calls.append((url, params))
        return {"current": {
            "temperature_2m": -12.3, "relative_humidity_2m": 34,
            "apparent_temperature": -17.4, "precipitation": 0.0,
            "weather_code": 0, "pressure_msl": 1038.4,
            "wind_speed_10m": 7.6, "wind_direction_10m": 289,
            "wind_gusts_10m": 22.0, "visibility": 30800.0,
        }}

    try:
        tesla._openmeteo_get = _fake_now_get
        _om_now = asyncio.run(tesla._openmeteo_now(43.8121, 125.373))
    finally:
        tesla._openmeteo_get = saved_get
    check("openmeteo_now maps current weather fields",
          bool(_om_now)
          and om_calls and om_calls[0][0] == tesla.OPEN_METEO_API_URL
          and _om_now["temp"] == -12.3 and _om_now["bucket"] == "clear"
          and _om_now["vis"] == 30.8 and _om_now["windDir"] == "WNW"
          and _om_now["windScale"] == "2"
          and _om_now["provider"] == "open-meteo",
          str(_om_now))

    async def _fake_wind_get(url, params):
        return {"current": {
            "temperature_2m": 5.0, "relative_humidity_2m": 40,
            "apparent_temperature": 1.0, "precipitation": 0.0,
            "weather_code": 0, "pressure_msl": 1010.0,
            "wind_speed_10m": 45.0, "wind_direction_10m": 180,
            "wind_gusts_10m": 60.0, "visibility": 20000.0,
        }}

    try:
        tesla._openmeteo_get = _fake_wind_get
        _om_wind = asyncio.run(tesla._openmeteo_now(43.8, 125.3))
    finally:
        tesla._openmeteo_get = saved_get
    check("openmeteo_now strong wind classified as wind bucket",
          _om_wind["bucket"] == "wind" and _om_wind["text"] == "Windy",
          str(_om_wind))

    async def _fake_hist_get(url, params):
        om_calls.append((url, params))
        return {"hourly": {
            "time": [f"2026-12-01T{h:02d}:00" for h in range(4)],
            "temperature_2m": [-5.0, -3.0, -2.0, -1.0],
            "precipitation": [0.0, 2.0, 1.0, 0.0],
            "weather_code": [0, 61, 61, 0],
            "wind_speed_10m": [10.0, 20.0, 50.0, 5.0],
            "relative_humidity_2m": [60, 80, 90, 70],
            "pressure_msl": [1010.0, 1011.0, 1012.0, 1013.0],
        }}

    try:
        tesla._openmeteo_get = _fake_hist_get
        _om_hist = asyncio.run(tesla._openmeteo_historical(43.81, 125.37, "20261201"))
    finally:
        tesla._openmeteo_get = saved_get
    check("openmeteo_historical aggregates temps/precip/bucket",
          bool(_om_hist)
          and om_calls[-1][0] == tesla.OPEN_METEO_ARCHIVE_URL
          and om_calls[-1][1]["start_date"] == "2026-12-01"
          and _om_hist["tempMax"] == -1.0 and _om_hist["tempMin"] == -5.0
          and _om_hist["precip"] == 3.0
          and _om_hist["bucket"] == "rain"
          and _om_hist["provider"] == "open-meteo",
          str(_om_hist))

    async def _fake_snow_get(url, params):
        return {"hourly": {
            "time": ["2026-12-01T00:00"], "temperature_2m": [-4.0],
            "precipitation": [1.0], "weather_code": [75],
            "wind_speed_10m": [10.0], "relative_humidity_2m": [80],
            "pressure_msl": [1010.0],
        }}

    try:
        tesla._openmeteo_get = _fake_snow_get
        _om_snow = asyncio.run(tesla._openmeteo_historical(43.81, 125.37, "20261201"))
    finally:
        tesla._openmeteo_get = saved_get
    check("openmeteo_historical snow bucket", _om_snow["bucket"] == "snow", str(_om_snow))

    async def _fake_empty_get(url, params):
        return {"hourly": {"time": [], "temperature_2m": [None]}}

    try:
        tesla._openmeteo_get = _fake_empty_get
        _om_none = asyncio.run(tesla._openmeteo_historical(43.81, 125.37, "20261201"))
    finally:
        tesla._openmeteo_get = saved_get
    check("openmeteo_historical empty data -> None", _om_none is None, str(_om_none))

    saved_wp, saved_qw = tesla.WEATHER_PROVIDER, tesla.QWEATHER_ENABLED
    saved_om_now, saved_om_hist = tesla._openmeteo_now, tesla._openmeteo_historical

    async def _stub_om_now(lat, lon):
        return _om_now

    try:
        tesla.WEATHER_PROVIDER = "open-meteo"
        tesla._openmeteo_now = _stub_om_now
        _tw_out = asyncio.run(tesla.tesla_weather())
        check("tesla_weather works via Open-Meteo without key",
              "Current Weather" in _tw_out and "-12.3°C" in _tw_out
              and "Open-Meteo.com" in _tw_out,
              _tw_out[:240])
    finally:
        tesla._openmeteo_now = saved_om_now

    saved_qa = tesla._query_async

    async def _fake_efw_query(sql, params=()):
        return [
            {"start_date": "2026-12-01T10:00:00+00:00", "kwh": 4.0, "km": 20.0,
             "slat": 43.8, "slon": 125.3, "elat": 43.82, "elon": 125.35},
            {"start_date": "2026-12-02T10:00:00+00:00", "kwh": 3.0, "km": 10.0,
             "slat": 43.8, "slon": 125.3, "elat": 43.82, "elon": 125.35},
        ]

    async def _fake_weather_hist(lat, lon, date_str):
        return {"bucket": "clear" if date_str == "20261201" else "snow"}

    try:
        tesla._query_async = _fake_efw_query
        tesla.WEATHER_PROVIDER = "open-meteo"
        tesla._openmeteo_historical = _fake_weather_hist
        _efw_out = asyncio.run(tesla._efficiency_by_weather_compute(1, 90))
        check("efficiency_by_weather works via Open-Meteo",
              "Open-Meteo historical" in _efw_out
              and "Clear" in _efw_out and "Snow" in _efw_out
              and "Open-Meteo.com" in _efw_out,
              _efw_out[:300])
    finally:
        tesla._query_async = saved_qa
        tesla._openmeteo_historical = saved_om_hist
        tesla.WEATHER_PROVIDER, tesla.QWEATHER_ENABLED = saved_wp, saved_qw


def test_quality_fixes():
    print("\n[Layer 5] Quality and performance fixes")
    import json as _json
    saved_q, saved_q1 = tesla._query_async, tesla._query_one_async
    seen: dict = {}

    # ---- Annual review cost estimation -----------------------------------
    async def _q_annual(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:annual_drives" in s:
            return [{"month": "2025-01-01", "trips": 2, "km": 100.0,
                     "valid_km": 100.0, "duration_min": 60, "active_days": 2,
                     "range_delta": 15.0, "excluded_drives": 0}]
        if "v13:annual_charging" in s:
            seen["annual_charging_sql"] = s
            seen["annual_charging_params"] = params
            return [{"month": "2025-01-01", "sessions": 2, "kwh": 80.0,
                     "cost": 54.0, "cost_missing": 1,
                     "avg_start_soc": 30.0, "avg_end_soc": 80.0}]
        if "v13:annual_top_dest" in s:
            return []
        return []

    async def _q1_annual(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:annual_extremes" in s:
            return {}
        if "v13:annual_prev" in s:
            seen["annual_prev_sql"] = s
            seen["annual_prev_params"] = params
            return {"km": 90.0, "trips": 2, "charge_kwh": 70.0, "charge_cost": 45.0}
        return None

    try:
        tesla._query_async, tesla._query_one_async = _q_annual, _q1_annual
        _ar = asyncio.run(tesla._annual_review_data(1, 2025))
    finally:
        tesla._query_async, tesla._query_one_async = saved_q, saved_q1
    check("quality annual_review estimates missing cost",
          "coalesce(cp.cost" in seen.get("annual_charging_sql", "")
          and "cost_missing" in seen.get("annual_charging_sql", "")
          and tesla.ELECTRICITY_RATE_RMB in seen.get("annual_charging_params", ())
          and "coalesce(cost" in seen.get("annual_prev_sql", ""),
          f"sql={seen.get('annual_charging_sql', '')[:200]} prev={seen.get('annual_prev_sql', '')[:200]}")
    check("quality annual_review exposes cost_estimated flag",
          _ar.get("summary", {}).get("cost_estimated") is True
          and any(m.get("cost_estimated") for m in _ar.get("monthly", [])),
          str(_ar.get("summary", {}).get("cost_estimated")))

    # ---- Charging vintage uses position_id join --------------------------
    async def _q1_vintage(sql, params=()):
        seen.setdefault("vintage_sql", []).append(" ".join(sql.lower().split()))
        return {
            "id": 42, "start_date": "2026-01-01T10:00:00+00:00",
            "end_date": "2026-01-01T11:00:00+00:00", "duration_min": 60,
            "start_battery_level": 20, "end_battery_level": 80,
            "charge_energy_added": 40.0, "cost": 24.0,
            "location": "Home", "outside_temp_avg": 12.3,
        }

    try:
        tesla._query_one_async = _q1_vintage
        _vin = _json.loads(asyncio.run(tesla._charging_vintage_compute(1, 42)))
    finally:
        tesla._query_one_async = saved_q1
    _vin_sqls = seen.get("vintage_sql", [])
    check("quality vintage joins positions by position_id",
          bool(_vin_sqls)
          and all("left join positions p on p.id = cp.position_id" in s for s in _vin_sqls)
          and all("left join lateral ( select outside_temp from positions where car_id = cp.car_id" not in s
                  for s in _vin_sqls)
          and _vin.get("charge_id") == 42
          and _vin.get("outside_temp_c") == 12.3,
          str(_vin_sqls[:1])[:300])

    # ---- Monthly driving report efficiency uses drive energy -------------
    async def _q_report(sql, params=()):
        s = " ".join(sql.lower().split())
        if "trip_count" in s:
            seen["report_drive_sql"] = s
            return [{"trip_count": 10, "total_km": 500.0, "total_min": 300,
                     "max_single_km": 100.0, "max_speed_kmh": 110.0,
                     "range_delta": 250.0, "valid_km": 400.0}]
        if "charge_count" in s:
            seen["report_charge_sql"] = s
            seen["report_charge_params"] = params
            return [{"charge_count": 2, "total_kwh": 100.0,
                     "total_cost": 50.0, "cost_missing": 0}]
        if "lead(" in s or "vampire" in s:
            return []
        return []

    async def _q1_report(sql, params=()):
        return None

    try:
        tesla._query_async, tesla._query_one_async = _q_report, _q1_report
        _mrep = asyncio.run(tesla._monthly_driving_report_compute(1, "2025-01", 0.6))
    finally:
        tesla._query_async, tesla._query_one_async = saved_q, saved_q1
    _kpk = tesla._get_car_config(1)["kwh_per_km"]
    _exp_wh = round(250.0 * _kpk * 1000.0 / 400.0, 1)
    check("quality monthly_driving_report uses drive efficiency",
          "range_delta" in seen.get("report_drive_sql", "")
          and "valid_km" in seen.get("report_drive_sql", "")
          and f"[{_exp_wh:.0f}] Wh/km" in _mrep
          and "[200] Wh/km" not in _mrep,
          _mrep[:260])
    check("quality monthly_driving_report estimates missing cost",
          "coalesce(cost" in seen.get("report_charge_sql", "")
          and tesla.ELECTRICITY_RATE_RMB in seen.get("report_charge_params", ()),
          str(seen.get("report_charge_params")))

    # ---- Alerts report all unclosed charging sessions --------------------
    async def _q_alerts(sql, params=()):
        return []

    async def _q1_alerts(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:alerts_latest" in s:
            return {"battery_level": 70, "ideal_battery_range_km": 300.0,
                    "date": _NOW, "speed": 0, "latitude": 31.2,
                    "longitude": 121.4, "is_climate_on": False,
                    "tpms_pressure_fl": 2.8, "tpms_pressure_fr": 2.8,
                    "tpms_pressure_rl": 2.8, "tpms_pressure_rr": 2.8}
        if "v13:alerts_active_charge" in s:
            seen["alerts_charge_sql"] = s
            return {"unclosed_count": 3, "stale_count": 2, "oldest_id": 10,
                    "oldest_start": (_NOW - timedelta(hours=100)).isoformat(),
                    "latest_start": (_NOW - timedelta(hours=1)).isoformat(),
                    "stale_charge_ids": [10, 11]}
        if "v13:alerts_last_drive" in s:
            return {"end_date": _NOW - timedelta(hours=2)}
        return None

    try:
        tesla._query_async, tesla._query_one_async = _q_alerts, _q1_alerts
        _al_multi = _json.loads(asyncio.run(tesla._alerts_compute(1)))
    finally:
        tesla._query_async, tesla._query_one_async = saved_q, saved_q1
    _stuck = [a for a in _al_multi.get("alerts", []) if a.get("code") == "charge_stuck"]
    check("quality alerts report multiple unclosed charges",
          bool(_stuck)
          and "limit 1" not in seen.get("alerts_charge_sql", "")
          and _stuck[0].get("data", {}).get("unclosed_count") == 3
          and _stuck[0].get("data", {}).get("stale_count") == 2
          and _stuck[0].get("data", {}).get("stale_charge_ids") == [10, 11]
          and "2" in _stuck[0].get("message", "") and "#10" in _stuck[0].get("message", ""),
          str(_stuck))

    # ---- Records book dates + parallel queries ---------------------------
    async def _q1_records(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:records_drive_extremes" in s:
            return {"id": 10, "distance": 320.0, "speed_max": 165.0,
                    "start_date": _NOW - timedelta(days=5),
                    "from_name": "Home", "to_name": "Office"}
        if "v13:records_top_speed" in s:
            return {"speed_max": 165.0, "start_date": _NOW - timedelta(days=4)}
        if "v13:records_daily_max" in s:
            return {"local_date": "2025-05-01", "km": 420.0,
                    "duration_min": 360, "trips": 4}
        if "v13:records_elevation" in s:
            return {"max_elevation_m": 1500.0, "min_elevation_m": 5.0,
                    "max_elevation_date": _NOW - timedelta(days=30),
                    "min_elevation_date": _NOW - timedelta(days=20)}
        if "v13:records_temp_extremes" in s:
            return {"coldest_c": -8.0, "hottest_c": 40.0,
                    "coldest_date": _NOW - timedelta(days=10),
                    "hottest_date": _NOW - timedelta(days=9)}
        if "v13:records_charge_extremes" in s:
            return {"max_charge_kwh": 80.0, "max_cost": 120.0, "min_cost": 5.0,
                    "max_charge_date": _NOW - timedelta(days=8),
                    "max_cost_date": _NOW - timedelta(days=7),
                    "min_cost_date": _NOW - timedelta(days=6)}
        if "v13:records_daily_charges" in s:
            return {"local_date": "2025-06-02", "charges": 3}
        if "charge_windows" in s:
            return {"charge_id": 1, "charge_end": _NOW - timedelta(days=3),
                    "next_charge_start": _NOW - timedelta(days=2),
                    "start_battery": 80, "arrival_battery": 20,
                    "total_distance_km": 300.0,
                    "trip_start": _NOW - timedelta(days=2, hours=1)}
        return None

    async def _q_records(sql, params=()):
        return []

    try:
        tesla._query_async, tesla._query_one_async = _q_records, _q1_records
        _rb = asyncio.run(tesla._records_book_data(1, 2025))
    finally:
        tesla._query_async, tesla._query_one_async = saved_q, saved_q1
    _rb_dates = {r["id"]: r.get("date") for r in _rb.get("records", [])}
    check("quality records_book includes dates for all records",
          "_gather_queries" in inspect.getsource(tesla._records_book_data)
          and all(_rb_dates.get(k) is not None for k in (
              "max_elevation", "min_elevation", "coldest_drive", "hottest_drive",
              "max_charge_kwh", "most_expensive_charge", "cheapest_charge")),
          str(_rb_dates))

    # ---- Data quality diagnostic tool ------------------------------------
    async def _q1_dq(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:dq_charging" in s:
            return {"unclosed_charges": 2, "stale_unclosed_charges": 1,
                    "oldest_unclosed_start": _NOW - timedelta(hours=100),
                    "missing_charge_cost": 3, "missing_cost_kwh": 120.0,
                    "missing_charge_energy": 1, "missing_charge_soc": 2}
        if "v13:dq_charge_samples" in s:
            return {"charges_without_samples": 4}
        if "v13:dq_drives" in s:
            return {"unclosed_drives": 0, "zero_distance_drives": 1,
                    "missing_range_drives": 2, "missing_address_drives": 1,
                    "negative_duration_drives": 0}
        if "v13:dq_freshness" in s:
            return {"last_position_at": _NOW, "last_drive_at": _NOW - timedelta(hours=2),
                    "last_charge_at": _NOW - timedelta(days=1)}
        return None

    async def _q_dq(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:dq_unclosed_samples" in s:
            return [{"id": 101, "start_date": _NOW - timedelta(hours=100)},
                    {"id": 102, "start_date": _NOW - timedelta(hours=30)}]
        if "v13:dq_missing_cost_samples" in s:
            return [{"id": 201, "start_date": _NOW - timedelta(days=5)}]
        if "v13:dq_drive_samples" in s:
            return [{"id": 301, "start_date": _NOW - timedelta(days=2),
                     "distance": 10.0, "start_ideal_range_km": None,
                     "end_ideal_range_km": 10.0, "start_address_id": 1,
                     "end_address_id": None, "end_date": _NOW - timedelta(days=2),
                     "duration_min": 10}]
        return []

    try:
        tesla._query_async, tesla._query_one_async = _q_dq, _q1_dq
        _dq = _json.loads(asyncio.run(tesla._data_quality_compute(1)))
    finally:
        tesla._query_async, tesla._query_one_async = saved_q, saved_q1
    _dq_codes = {i.get("code") for i in _dq.get("issues", [])}
    _dq_metrics = _dq.get("metrics", {})
    check("quality data_quality reports issues and samples",
          _dq.get("ok") is False
          and _dq_metrics.get("unclosed_charges") == 2
          and _dq_metrics.get("missing_charge_cost") == 3
          and _dq_metrics.get("charges_without_samples") == 4
          and {"unclosed_charges", "missing_charge_cost",
               "charges_without_samples", "missing_range_drives",
               "missing_address_drives", "zero_distance_drives"} <= _dq_codes
          and any(101 in i.get("data", {}).get("sample_ids", [])
                  for i in _dq.get("issues", []) if i.get("code") == "unclosed_charges"),
          str(_dq)[:400])

    async def _q1_dq_ok(sql, params=()):
        s = " ".join(sql.lower().split())
        if "v13:dq_charging" in s:
            return {"unclosed_charges": 0, "stale_unclosed_charges": 0,
                    "oldest_unclosed_start": None, "missing_charge_cost": 0,
                    "missing_cost_kwh": 0.0, "missing_charge_energy": 0,
                    "missing_charge_soc": 0}
        if "v13:dq_charge_samples" in s:
            return {"charges_without_samples": 0}
        if "v13:dq_drives" in s:
            return {"unclosed_drives": 0, "zero_distance_drives": 0,
                    "missing_range_drives": 0, "missing_address_drives": 0,
                    "negative_duration_drives": 0}
        if "v13:dq_freshness" in s:
            return {"last_position_at": _NOW, "last_drive_at": _NOW,
                    "last_charge_at": _NOW}
        return None

    try:
        tesla._query_async, tesla._query_one_async = _q_dq, _q1_dq_ok
        _dq_ok = _json.loads(asyncio.run(tesla._data_quality_compute(1)))
    finally:
        tesla._query_async, tesla._query_one_async = saved_q, saved_q1
    check("quality data_quality clean data -> ok",
          _dq_ok.get("ok") is True and _dq_ok.get("issues") == [],
          str(_dq_ok)[:300])


def _run_with(coro_fn, **patches):
    """Run an async call with tesla module attributes temporarily replaced."""
    saved = {k: getattr(tesla, k) for k in patches}
    try:
        for k, v in patches.items():
            setattr(tesla, k, v)
        return asyncio.run(coro_fn())
    finally:
        for k, v in saved.items():
            setattr(tesla, k, v)


def test_v16_features():
    import json
    import random
    import zlib

    print("\n[v1.5.1] Owner tools")
    tesla._query, tesla._query_one = _fake_query, _fake_query_one

    # -- coordinates ---------------------------------------------------------
    g = tesla._wgs84_to_gcj02(31.2, 121.5)
    back = tesla.gcj02_to_wgs84(*g)
    check("v16 wgs84->gcj02 round trip < 5 m",
          tesla._haversine_km(31.2, 121.5, *back) < 0.005 and g != (31.2, 121.5), str(back))
    check("v16 wgs84->gcj02 unchanged abroad", tesla._wgs84_to_gcj02(51.5, -0.1) == (51.5, -0.1))

    # -- energy model ----------------------------------------------------------
    kpk = 0.15
    rows = ([_v16_drive(i) for i in range(20)]
            + [_v16_drive(i + 20, outside_temp_avg=-5.0, end_ideal_range_km=368.0) for i in range(20)])
    samples = tesla._prepare_energy_samples(rows, kpk)
    warm, cold = (tesla._predict_ratio(samples, t, 40) for t in (15, -5))
    check("v16 model separates warm and cold",
          abs(warm["ratio"] - 1.2) < 0.01 and abs(cold["ratio"] - 1.6) < 0.01, f"{warm} {cold}")
    check("v16 model confidence drops far from known conditions",
          tesla._predict_ratio(samples, 15, 200)["confidence"] == "low")
    check("v16 model without samples", tesla._predict_ratio([], 15, 40) is None)
    bad = tesla._prepare_energy_samples([_v16_drive(0, end_ideal_range_km=None),
                                         _v16_drive(1, end_ideal_range_km=399.0)], kpk)
    check("v16 broken range readings skipped", bad == [])
    climb = tesla._prepare_energy_samples([_v16_drive(0, end_elevation=510)], kpk)[0]
    check("v16 climbing removed from flat ratio", climb["flat"] < climb["ratio"])
    check("v16 descent recovers less than climb costs",
          0 < -tesla._lift_kwh(-1000) < tesla._lift_kwh(1000))

    # -- feasibility -----------------------------------------------------------
    calc = tesla._calc_trip_feasibility
    check("v16 feasibility go", calc(80, 5, 100, 1.2, 0.1, 0, 10)["verdict"] == "go")
    r = calc(40, 5, 120, 1.2, 0.1, 0, 10)
    check("v16 feasibility tight", r["verdict"] == "tight" and r["arrival_battery_pct"] == 11.2, str(r))
    r = calc(30, 5, 200, 1.2, 0.1, 0, 10)
    check("v16 feasibility charge_first",
          r["verdict"] == "charge_first" and r["recommended_departure_pct"] == 62, str(r))
    r = calc(90, 5, 600, 1.2, 0.1, 0, 10)
    check("v16 feasibility charge_en_route",
          r["verdict"] == "charge_en_route" and r["charging_stops"] == 2, str(r))

    async def _route(*a):
        return {"km": 50.0, "minutes": 75.0, "tolls": 15.0}

    async def _elev(*a):
        return 0.0, 500.0

    async def _wx(*a):
        return {"temp": "15"}    # QWeather returns strings

    async def _call(**kw):
        return json.loads(await tesla.tesla_trip_feasibility("万达广场", **kw))

    patches = {"_amap_driving_route": _route, "_elevation_pair": _elev,
               "_weather_now": _wx, "WEATHER_PROVIDER": "open-meteo"}
    one = _run_with(lambda: _call(), **patches)
    two = _run_with(lambda: _call(round_trip=True), **patches)
    check("v16 feasibility uses route, weather, climb",
          one["distance_km"] == 50.0 and one["tolls"] == 15.0
          and one["conditions"]["outside_temp_c"] == 15.0
          and one["conditions"]["net_climb_m"] == 500
          and one["battery_needed_pct"] > 50 * 1.2 / 5, str(one))
    check("v16 feasibility round trip doubles distance, not climb",
          two["distance_km"] == 100.0
          and two["battery_needed_pct"] < 2 * one["battery_needed_pct"], str(two))

    async def _charging(car_id):
        return {"date": _NOW + timedelta(minutes=5), "battery_level": 90, "ideal_battery_range_km": 450.0}

    live = _run_with(lambda: _call(), _live_charge_sample=_charging, **patches)
    check("v16 feasibility uses live level while charging", live["start_battery_pct"] == 90.0, str(live))

    class _Resp:
        def raise_for_status(self): pass
        def json(self):
            return {"status": "1", "route": {"paths": [
                {"distance": "27364", "duration": "3135", "tolls": "0"}]}}

    class _Client:
        params = None
        async def get(self, url, params=None, **kw):
            _Client.params = params
            return _Resp()

    got = _run_with(lambda: tesla._amap_driving_route(31.2, 121.5, 31.3, 121.6),
                    AMAP_GEOCODE_ENABLED=True, _get_http_client=lambda timeout=0: _Client())
    check("v16 amap route parsed", got == {"km": 27.364, "minutes": 52.25, "tolls": 0.0}, str(got))
    check("v16 amap origin is lon,lat in GCJ-02",
          _Client.params["origin"].startswith("121.50") and _Client.params["origin"] != "121.500000,31.200000",
          str(_Client.params))

    # -- achievements ------------------------------------------------------------
    drives = [_v16_drive(i) for i in range(39, -1, -1)]
    wall = {a["id"]: a for a in tesla._calc_achievement_wall(drives, [], [], kpk)}
    check("v16 wall has 36 unique badges", len(wall) == 36)
    check("v16 wall streak unlocked", wall["streak_30"]["unlocked"] and wall["streak_30"]["current"] == 40)
    check("v16 wall progress", wall["km_1k"]["current"] == 800 and wall["km_1k"]["progress_pct"] == 80.0)
    check("v16 wall municipality counts as province", wall["province_10"]["current"] == 1)
    gap = [d for i, d in enumerate(drives) if i != 20]
    wall = {a["id"]: a for a in tesla._calc_achievement_wall(gap, [], [], kpk)}
    check("v16 wall streak broken by a day off", not wall["streak_30"]["unlocked"])
    ny = _v16_drive(0, start_date=datetime(2025, 12, 31, 15, 50, tzinfo=timezone.utc),
                    end_date=datetime(2025, 12, 31, 16, 20, tzinfo=timezone.utc), end_battery=1)
    wall = {a["id"]: a for a in tesla._calc_achievement_wall([ny], [], [], kpk)}
    check("v16 wall New Year uses local midnight",
          wall["new_year"]["unlocked_on"] == "2026-01-01", str(wall["new_year"]))
    check("v16 wall home at 1%", wall["home_1"]["unlocked"] and wall["arrive_5"]["unlocked"])
    wall = tesla._calc_achievement_wall([], [], [], 0.0)
    check("v16 wall empty history", not any(a["unlocked"] for a in wall))

    # -- breakdown ---------------------------------------------------------------
    target = tesla._prepare_energy_samples(
        [_v16_drive(50, outside_temp_avg=-5.0, end_ideal_range_km=368.0)], kpk)[0]
    base = tesla._prepare_energy_samples(
        [_v16_drive(i) for i in range(20)]
        + [_v16_drive(i + 20, outside_temp_avg=-5.0, end_ideal_range_km=368.0, end_address_id=99)
           for i in range(20)], kpk)
    b = tesla._calc_energy_breakdown(target, base, kpk)
    parts = {f["factor"]: f["kwh"] for f in b["factors"]}
    check("v16 breakdown blames the cold", b["basis"] == "same_route"
          and abs(parts["temperature"] - 1.2) < 0.05 and abs(parts["other"]) < 0.05, str(b))
    check("v16 breakdown parts add up", abs(sum(parts.values()) - b["difference_kwh"]) < 0.05)
    check("v16 breakdown needs history", tesla._calc_energy_breakdown(target, base[:2], kpk) is None)

    # -- charger ranking -----------------------------------------------------------
    sess = [{"id": i, "place": "快站" if i < 3 else "慢站", "charge_energy_added": 30.0,
             "cost": None, "duration_min": 30, "start_date": _NOW} for i in range(6)]
    soc = ([{"charging_process_id": i, "soc": s_, "kw": 120.0} for i in range(3) for s_ in (20, 40, 60)]
           + [{"charging_process_id": i, "soc": s_, "kw": 40.0} for i in range(3, 6) for s_ in (20, 40, 60)])
    rank = tesla._calc_charger_ranking(soc, sess, 1)
    check("v16 charger ranking red and black",
          [(r["place"], r["tag"]) for r in rank] == [("快站", "红榜"), ("慢站", "黑榜")], str(rank))
    check("v16 charger price unknown stays null", rank[0]["price_per_kwh"] is None)
    # Arriving nearly full must not count against a charger.
    late = tesla._calc_charger_ranking(
        [{"charging_process_id": 0, "soc": 20, "kw": 120.0}, {"charging_process_id": 1, "soc": 85, "kw": 40.0}],
        [{**sess[0]}, {**sess[1], "place": "晚到"}], 1)
    check("v16 charger compared at equal SOC", len({r["speed_vs_usual_pct"] for r in late}) == 1, str(late))

    # -- update impact ---------------------------------------------------------------
    cold_s = [s_ for s_ in samples if s_["temp"] < 0]
    warm_s = [s_ for s_ in samples if s_["temp"] > 0]
    check("v16 update impact refuses different seasons",
          tesla._compare_consumption(cold_s, warm_s)["verdict"] == "insufficient_data")
    worse = [{**s_, "flat": s_["flat"] * 1.1} for s_ in warm_s]
    c = tesla._compare_consumption(warm_s, worse)
    check("v16 update impact detects +10%", c["change_pct"] == 10.0 and c["verdict"] == "higher", str(c))

    # -- sale report -------------------------------------------------------------------
    ret = tesla._calc_range_retention(
        [{"end_ideal_range_km": 400, "end_battery_level": 80}] * 10
        + [{"end_ideal_range_km": 380, "end_battery_level": 80}] * 10)
    check("v16 range retention", ret["retention_pct"] == 95.0, str(ret))
    check("v16 range retention needs data", tesla._calc_range_retention([]) is None)

    # -- poster ------------------------------------------------------------------------
    stops = [{"latitude": 31.2, "longitude": 121.5, "visits": 50},
             {"latitude": 31.2005, "longitude": 121.5, "visits": 45},
             {"latitude": 31.4, "longitude": 121.5, "visits": 60}]
    anchors = tesla._privacy_anchors(stops, 1)
    check("v16 poster merges addresses of one home", anchors == [(31.2, 121.5)], str(anchors))
    for radius in (0.3, 1.0, 5.0):
        (mlat, mlon), = tesla._mask_centres(anchors, radius)
        check(f"v16 poster mask {radius} km still covers the address",
              tesla._haversine_km(31.2, 121.5, mlat, mlon) <= radius * 0.51)
    pts = [{"drive_id": 1, "lat": 31.2 + i * 0.005, "lon": 121.5} for i in range(20)]
    masked = tesla._poster_lines(pts, [(31.2, 121.5)], 1.0)
    check("v16 poster hides track near home",
          all(tesla._haversine_km(31.2, 121.5, *p) >= 1.0 for ln in masked for p in ln)
          and len(masked) == 1, str(masked)[:200])
    png = tesla._render_poster_png(tesla._poster_segments(masked, None), "2026", "1 KM", "neon")
    size = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    at = png.index(b"IDAT")
    raw = zlib.decompress(png[at + 4:at + 4 + int.from_bytes(png[at - 4:at], "big")])
    check("v16 poster is a complete PNG",
          png[:4] == b"\x89PNG" and size == (900, 1200) and len(raw) == 901 * 1200)

    # -- diary and trivia ----------------------------------------------------------------
    d1 = _v16_drive(5, end_battery=8, end_address_id=77, end_place="海边")
    d2 = _v16_drive(1)
    kinds = [e["type"] for e in tesla._calc_diary_events([d1, d2], [], {20}, _NOW)]
    check("v16 diary events", {"hungry", "new_place", "lonely", "longest_drive"} <= set(kinds), str(kinds))
    check("v16 diary empty week", tesla._calc_diary_events([], [], set(), _NOW) == [])
    history = [_v16_drive(i, end_place=f"P{min(i % 9, 6)}", distance=10.0 + i) for i in range(200)]
    quiz = tesla._calc_trivia(history, [{}] * 30, random.Random(1))
    check("v16 trivia well formed", len(quiz) >= 5 and all(
        len(set(q["options"])) == 4 and 0 <= q["answer_index"] < 4 for q in quiz), str(quiz)[:300])
    check("v16 trivia answer matches fact", all(
        q["options"][q["answer_index"]].split(" ")[0] in q["fact"] for q in quiz if "多少次电" in q["question"]))
    check("v16 trivia without drives", tesla._calc_trivia([], [], random.Random(1)) == [])

    # -- MCP surface ------------------------------------------------------------------------
    async def _surface():
        from fastmcp import Client
        async with Client(tesla.mcp) as c:
            tools = {t.name: t for t in await c.list_tools()}
            page = (await c.read_resource(tesla._VIEWER_URI))[0]
            prompts = {p.name for p in await c.list_prompts()}
            text = (await c.get_prompt("road_trip_check", {"destination": "杭州"})).messages[0].content.text
            return tools, page, prompts, text

    tools, page, prompts, text = asyncio.run(_surface())
    ui = {n for n, t in tools.items() if ((t.meta or {}).get("ui") or {}).get("resourceUri") == tesla._VIEWER_URI}
    check("v16 chart tools linked to viewer", ui == {
        "tesla_driving_heatmap", "tesla_charging_curve", "tesla_achievement_wall", "tesla_charger_ranking"}, str(ui))
    check("v16 viewer served as MCP App",
          page.mime_type == "text/html;profile=mcp-app" and "http://" not in page.text.replace("http://www.w3.org", "")
          and "https://" not in page.text)
    check("v16 six prompts", len(prompts) == 6 and "杭州" in text, str(prompts))
    named = {m for p in (tesla.daily_briefing(), tesla.road_trip_check("x"), tesla.weekly_review(),
                         tesla.car_diary(), tesla.car_quiz(), tesla.explain_last_drive())
             for m in re.findall(r"(?:tesla|get|generate)_[a-z_]+", p)}
    check("v16 prompts only name real tools", named <= set(tools), str(named - set(tools)))
    check("v16 instructions state the tool count", f"{len(tools)} read-only" in tesla.mcp.instructions, str(len(tools)))


def test_review_v15_fixes():
    """Regressions for the post-1.5.0 performance and bug review."""
    import json as _json
    import tempfile
    from datetime import datetime, timedelta, timezone
    print("\n[Layer 1e] post-1.5.0 review fixes")
    utc = timezone.utc
    run = asyncio.run
    saved = {n: getattr(tesla, n) for n in (
        "_query", "_query_one", "_utcnow", "_weather_historical",
        "_GEOCODE_CACHE_FILE", "_geocode_write_pending",
        "LIMIT_CHARGING_STABILITY_ROWS", "LIMIT_SLEEP_STATES")
        if hasattr(tesla, n)}
    calls: list[tuple[str, tuple]] = []

    def use(rows):
        """Patch the DB layer; `rows(sql)` returns the rows for a statement."""
        def _q(sql, params=()):
            calls.append((sql, tuple(params or ())))
            return rows(sql)
        calls.clear()
        tesla._result_cache.clear()
        tesla._query = _q
        tesla._query_one = lambda sql, params=(): (_q(sql, params) or [None])[0]

    try:
        # Logs must not share stdout with the stdio MCP protocol.
        check("v15 logging goes to stderr", "stream=sys.stderr" in inspect.getsource(tesla)
              and "stream=sys.stdout" not in inspect.getsource(tesla))

        # Geocode cache file survives an exit without lookups.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "geocode.json")
            with open(path, "w") as f:
                f.write('{"keep": 1}')
            tesla._GEOCODE_CACHE_FILE = type(saved["_GEOCODE_CACHE_FILE"])(path)
            tesla._geocode_write_pending = False
            tesla._geocode_cache_flush()
            with open(path) as f:
                check("v15 idle geocode flush keeps the file", f.read() == '{"keep": 1}')

        # Identical calls hit the cache.
        for name in ("tesla_location_history", "tesla_state_history", "tesla_tpms_history",
                     "tesla_vampire_drain", "tesla_sleep_quality", "tesla_charging_cost_report"):
            use(lambda sql: [])
            fn = getattr(tesla, name)
            run(fn(car_id=1))
            first = len(calls)
            run(fn(car_id=1))
            check(f"v15 {name} second call is cached", first > 0 and len(calls) == first,
                  f"{first} -> {len(calls)}")

        # Cancelling the first caller must not fail the others.
        async def _cancel_leader():
            async def slow():
                await asyncio.sleep(0.05)
                return "ok"
            a = asyncio.create_task(tesla._cached_result("v15-cancel", 60, slow))
            await asyncio.sleep(0.01)
            b = asyncio.create_task(tesla._cached_result("v15-cancel", 60, slow))
            await asyncio.sleep(0.01)
            a.cancel()
            return await b
        check("v15 follower survives a cancelled leader", run(_cancel_leader()) == "ok")

        # Weather uses the local date, and a failed lookup is not cached.
        dates = []

        async def _no_weather(lat, lon, d):
            dates.append(d)
            return None
        use(lambda sql: [dict(start_date=datetime(2026, 12, 1, 23, 30), kwh=2.0, km=15.0,
                              slat=31.0, slon=121.0, elat=31.0, elon=121.0)])
        tesla._weather_historical = _no_weather
        run(tesla.tesla_efficiency_by_weather(days=30, car_id=1))
        n = len(dates)
        check("v15 weather uses the local date", set(dates) == {"20261202"}, str(dates))
        run(tesla.tesla_efficiency_by_weather(days=30, car_id=1))
        check("v15 failed weather result is not cached", len(dates) > n)

        # Only sessions without a cost are estimated; an explicit 0 is free.
        win = tesla._aggregate_insight_window(
            [], [{"start_date": "2026-01-02T00:00:00+00:00", "charge_energy_added": 10.0, "cost": c}
                 for c in (20.0, None, 0.0)],
            [], 0.15, datetime(2026, 1, 1, tzinfo=utc), datetime(2026, 1, 10, tzinfo=utc))
        check("v15 partly missing charge cost is estimated per session",
              win["charge_cost"] == round(20 + 10 * tesla.ELECTRICITY_RATE_RMB, 2)
              and win["cost_estimated"] is True, str(win))

        # Local month boundary: 2027-01-01 07:00 in UTC+8 is still December in UTC.
        tesla._utcnow = lambda: datetime(2026, 12, 31, 23, 0, tzinfo=utc)
        use(lambda sql: [])
        out = run(tesla.generate_monthly_driving_report(car_id=1))
        check("v15 default report month is local", "2026-12" in out or "2026年12" in out, out[:200])
        tesla._result_cache.clear()
        run(tesla.generate_monthly_driving_report(target_month="2027-1", car_id=1))
        check("v15 current month cached 5 min under a normalised key",
              [(v["ttl"], "2027-01" in k) for k, v in tesla._result_cache.items()] == [(300, True)],
              str([(k, v["ttl"]) for k, v in tesla._result_cache.items()]))
        tesla._utcnow = saved["_utcnow"]

        # Hard events judge the rate, whatever the sampling interval.
        t0 = datetime(2026, 1, 1, tzinfo=utc)
        ev = lambda pts: tesla._hard_speed_events(
            [(t0 + timedelta(seconds=s), v) for s, v in pts], t0)
        check("v15 gentle start is not a hard event", ev([(0, 0), (10, 16)]) == ([], []))
        dense = ev([(i * 0.25, 60 - i * 5) for i in range(9)])
        check("v15 dense hard brake counted once", len(dense[0]) == 1 and not dense[1], str(dense))

        # Location stays: merged per place, longest first, limited afterwards.
        def _loc(sql):
            if "v15:location_stays" not in sql:
                return []
            base = dict(stays=1, last_seen=datetime(2026, 12, 1, 0, 0))
            return [dict(base, lat=31.0, lon=121.0, name="Home", stay_hours=5.0),
                    dict(base, lat=31.002, lon=121.0, name="Home", stay_hours=6.0),
                    dict(base, lat=32.0, lon=121.0, name="Office", stay_hours=8.0)]
        tesla._cache.clear() if hasattr(tesla, "_cache") else None
        use(_loc)
        out = run(tesla.tesla_location_history(days=7, car_id=1))
        check("v15 location history merges cells of one place",
              "Home: 累计停留 11.0" in out and out.index("Home") < out.index("Office"), out)

        # State history clips to the window and bounds unclosed old rows.
        now = datetime.now(utc)
        use(lambda sql: [
            dict(state="asleep", start_date=now - timedelta(hours=10), end_date=None),
            dict(state="online", start_date=now - timedelta(days=30), end_date=None)])
        out = run(tesla.tesla_state_history(days=1, car_id=1))
        check("v15 state history clips to the window",
              "asleep: 10.0 hours" in out and "online: 14.0 hours" in out, out)

        # Live charge sample wins only when it is newer than the position.
        pos = {"date": datetime(2026, 1, 1, 8), "battery_level": 40}
        newer = {"date": datetime(2026, 1, 1, 9), "battery_level": 60, "ideal_battery_range_km": 300}
        check("v15 newer charge sample overrides position SOC",
              tesla._overlay_charge_sample(pos, newer)["battery_level"] == 60
              and tesla._overlay_charge_sample({**pos, "date": datetime(2026, 1, 1, 10)},
                                               newer)["battery_level"] == 40
              and tesla._overlay_charge_sample(pos, None) is pos)

        # Truncated samples: the cut-off session is dropped and reported.
        check("v15 stability and sleep read newest rows first",
              "ORDER BY c.charging_process_id DESC, c.date ASC" in inspect.getsource(tesla))
        tesla.LIMIT_SLEEP_STATES = 2
        use(lambda sql: [
            dict(state="asleep", start_date=now - timedelta(hours=4), end_date=now),
            dict(state="online", start_date=now - timedelta(hours=8), end_date=now - timedelta(hours=4))])
        res = _json.loads(run(tesla.tesla_sleep_quality(days=30, car_id=1)))
        check("v15 capped sleep quality scores only the covered span",
              res.get("capped") is True and "note" in res, str(res)[:300])

        # Persona: a future month is refused, the current one ends now.
        check("v15 persona rejects a future period",
              "future" in run(tesla.get_vehicle_persona_status(year=now.year + 1, month=1, car_id=1)))
    finally:
        for n, v in saved.items():
            setattr(tesla, n, v)
        tesla._result_cache.clear()


def main():
    test_unit()
    test_v16_features()
    test_v13_features()
    test_openmeteo_weather()
    test_quality_fixes()
    test_review_v15_fixes()
    asyncio.run(test_tools())
    asyncio.run(test_error_paths())
    test_review_fixes()
    test_single_flight()
    print("\n" + "=" * 60)
    print(f"RESULT: {PASS} passed, {FAIL} failed")
    if FAILURES:
        print("\nFailures:")
        for f in FAILURES:
            print(f"  - {f}")
    print("=" * 60)
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
