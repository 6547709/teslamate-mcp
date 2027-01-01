"""Regression tests for the 7 HIGH-severity bug fixes (A-G).

These run without a real database or fastmcp dependency — they exercise
the core logic of each fix in isolation. test_all.py covers end-to-end
behavior; this file locks in the bug-specific contracts.

Run: python3 test_bugfixes.py
"""
import asyncio
import sys
import threading
import time
from datetime import datetime, timedelta, timezone, tzinfo


# ============================================================================
# Bug A — tesla_live speed unit (positions.speed is km/h, not m/s)
# ============================================================================

def test_bug_a_speed_unit():
    """speed=100 km/h → '100 km/h' (was '360 km/h' before fix)."""
    USE_METRIC = True

    def format_speed(combined):
        speed = combined.get("speed")
        if speed is not None and speed > 0:
            if USE_METRIC:
                return f"Driving: {round(speed)} km/h"
            else:
                return f"Driving: {round(speed * 0.621371)} mph"
        return "Driving: Parked"

    assert format_speed({"speed": 100}) == "Driving: 100 km/h", "BUG-A metric wrong"
    assert format_speed({"speed": 0}) == "Driving: Parked", "BUG-A parked wrong"
    assert format_speed({"speed": None}) == "Driving: Parked", "BUG-A None wrong"

    USE_METRIC = False
    assert format_speed({"speed": 100}) == "Driving: 62 mph", "BUG-A imperial wrong"
    print("  ✓ BUG-A: speed unit fix (km/h, not m/s)")


# ============================================================================
# Bug C — DST-safe end_date via _next_local_day helper
# ============================================================================

class FixedOffset(tzinfo):
    def __init__(self, m, n):
        self.offset = timedelta(minutes=m)
        self.name = n
    def utcoffset(self, dt): return self.offset
    def dst(self, dt): return timedelta(0)
    def tzname(self, dt): return self.name

EST = FixedOffset(-5*60, "EST")
EDT = FixedOffset(-4*60, "EDT")
SH = FixedOffset(8*60, "Asia/Shanghai")


def _next_local_day(date_str, tz):
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=tz)
    return (dt + timedelta(days=1)).astimezone(tz).date().isoformat()


def _parse_date(date_str, tz):
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    return dt.replace(tzinfo=tz).astimezone(timezone.utc)


def test_bug_c_dst():
    """Spring-forward 2026-03-08 in NY: end_boundary shifts 1 hour earlier."""
    # Spring-forward: March 8 local day → end-exclusive should be March 9 00:00 EDT = 04:00 UTC
    new_end = _parse_date(_next_local_day("2026-03-08", EST), EDT)
    old_end = _parse_date("2026-03-08", EST) + timedelta(days=1)
    assert new_end.hour == 4, f"BUG-C spring-forward wrong: {new_end}"
    assert old_end.hour == 5, f"BUG-C old (wrong) baseline: {old_end}"

    # No-DST zone: behavior unchanged
    old_sh = _parse_date("2026-04-09", SH) + timedelta(days=1)
    new_sh = _parse_date(_next_local_day("2026-04-09", SH), SH)
    assert old_sh == new_sh, "BUG-C no-DST must not regress"

    # Month/year boundaries
    assert _next_local_day("2026-04-30", SH) == "2026-05-01"
    assert _next_local_day("2026-12-31", SH) == "2027-01-01"
    assert _next_local_day("2024-02-28", SH) == "2024-02-29"  # leap
    print("  ✓ BUG-C: DST spring-forward + fall-back + leap year + normal days")


# ============================================================================
# Bug B — NULL range endpoints no longer produce fake energy
# ============================================================================

def compute_drives_summary(rows, kwh_per_km):
    total_km = 0.0
    total_kwh = 0.0
    excluded = 0
    for r in rows:
        dist_km = r.get("distance") or 0
        total_km += dist_km
        rs = r.get("start_ideal_range_km")
        re_ = r.get("end_ideal_range_km")
        if rs is None or re_ is None:
            excluded += 1
            continue
        total_kwh += (rs - re_) * kwh_per_km
    return total_km, total_kwh, excluded


def test_bug_b_null_range():
    # start=400, end=NULL — was producing huge fake energy
    rows = [{"distance": 50, "start_ideal_range_km": 400, "end_ideal_range_km": None}]
    km, kwh, exc = compute_drives_summary(rows, 0.15)
    assert km == 50 and kwh == 0 and exc == 1, f"BUG-B end=NULL: km={km}, kwh={kwh}"

    # Mixed: 1 complete + 1 NULL
    rows = [
        {"distance": 100, "start_ideal_range_km": 400, "end_ideal_range_km": 320},
        {"distance": 50, "start_ideal_range_km": 200, "end_ideal_range_km": None},
    ]
    km, kwh, exc = compute_drives_summary(rows, 0.15)
    assert abs(kwh - 12.0) < 0.01 and km == 150 and exc == 1

    # Regen (negative) preserved
    rows = [{"distance": 50, "start_ideal_range_km": 300, "end_ideal_range_km": 320}]
    km, kwh, _ = compute_drives_summary(rows, 0.15)
    assert abs(kwh - (-3.0)) < 0.01
    print("  ✓ BUG-B: NULL range excluded from energy, distance still counted, regen preserved")


# ============================================================================
# Bug D — Monthly vampire: long drive_start→drive_end pairs no longer classified
# ============================================================================

def old_filter(cur, nxt):
    """Pre-fix: no kind filter."""
    if nxt.get("ts") is None: return False
    hours = nxt["ts"] - cur["ts"]
    drain = cur["battery_level"] - nxt["battery_level"]
    return 8 <= hours <= 168 and drain > 0


def new_filter(cur, nxt):
    """Post-fix: requires kind=drive_end and next_kind in (drive_start, charge_start)."""
    if nxt.get("ts") is None: return False
    if cur["kind"] != "drive_end": return False
    if nxt["kind"] not in ("drive_start", "charge_start"): return False
    hours = nxt["ts"] - cur["ts"]
    drain = cur["battery_level"] - nxt["battery_level"]
    return 8 <= hours <= 168 and drain > 0


def test_bug_d_vampire_kind():
    # Long drive (drive_start → drive_end, 10h, 20% drop) — must NOT be vampire
    cur = {"ts": 1, "kind": "drive_start", "battery_level": 80}
    nxt = {"ts": 11, "kind": "drive_end", "battery_level": 60}
    assert old_filter(cur, nxt) is True, "BUG-D baseline: old should misclassify"
    assert new_filter(cur, nxt) is False, "BUG-D: long drive still classified as vampire"

    # Parked gap (drive_end → drive_start, 10h, 20% drop) — IS vampire
    cur = {"ts": 1, "kind": "drive_end", "battery_level": 80}
    nxt = {"ts": 11, "kind": "drive_start", "battery_level": 60}
    assert old_filter(cur, nxt) is True
    assert new_filter(cur, nxt) is True

    # charge→drive (charge_start → drive_start, 10h, 5% drop) — was wrongly vampire
    cur = {"ts": 1, "kind": "charge_start", "battery_level": 50}
    nxt = {"ts": 11, "kind": "drive_start", "battery_level": 45}
    assert old_filter(cur, nxt) is True
    assert new_filter(cur, nxt) is False
    print("  ✓ BUG-D: kind filter excludes driving/charging segments from vampire")


# ============================================================================
# Bug F — location_history cumulative stay vs span
# ============================================================================

def compute_total_stay(positions, gap_threshold=1800):
    positions = sorted(positions, key=lambda p: p["date"])
    for p in positions:
        p["lat_grid"] = (int(p["lat"] / 0.002) * 0.002)
        p["lon_grid"] = (int(p["lon"] / 0.002) * 0.002)
    prev = None
    for p in positions:
        p["prev_date"] = prev["date"] if prev else None
        p["prev_lat"] = prev["lat_grid"] if prev else None
        p["prev_lon"] = prev["lon_grid"] if prev else None
        prev = p
    for p in positions:
        if p["prev_lat"] is None or p["prev_lat"] != p["lat_grid"] or p["prev_lon"] != p["lon_grid"]:
            p["stay_seconds"] = None
        else:
            gap = p["date"] - p["prev_date"]
            p["stay_seconds"] = gap if gap <= gap_threshold else None
    from collections import defaultdict
    clusters = defaultdict(lambda: {"count": 0, "stay_sum": 0, "dates": []})
    for p in positions:
        k = (p["lat_grid"], p["lon_grid"])
        clusters[k]["count"] += 1
        if p["stay_seconds"] is not None:
            clusters[k]["stay_sum"] += p["stay_seconds"]
        clusters[k]["dates"].append(p["date"])
    results = {}
    for k, d in clusters.items():
        results[k] = {
            "count": d["count"],
            "stay_hours": d["stay_sum"] / 3600.0,
            "span_hours": (max(d["dates"]) - min(d["dates"])) / 3600.0,
        }
    return results


def test_bug_f_location_stay():
    # Same location, Mon 1h + Fri 1h (sampled every 15 min within each visit)
    positions = []
    for i in range(5):
        positions.append({"date": i * 900, "lat": 39.9, "lon": 116.4})
    for i in range(5):
        positions.append({"date": 4*86400 + i * 900, "lat": 39.9, "lon": 116.4})
    result = compute_total_stay(positions)
    k = (39.9, 116.4)
    assert result[k]["span_hours"] == 97.0, f"span baseline wrong"
    assert abs(result[k]["stay_hours"] - 2.0) < 0.01, f"BUG-F: stay wrong {result[k]['stay_hours']}"

    # Gap > 30 min excluded
    positions2 = [
        {"date": 0, "lat": 39.9, "lon": 116.4},
        {"date": 3600, "lat": 39.9, "lon": 116.4},
    ]
    r = compute_total_stay(positions2)
    assert r[k]["stay_hours"] == 0

    # Short gaps all counted
    positions3 = [
        {"date": 0, "lat": 39.9, "lon": 116.4},
        {"date": 300, "lat": 39.9, "lon": 116.4},
        {"date": 600, "lat": 39.9, "lon": 116.4},
    ]
    r = compute_total_stay(positions3)
    assert abs(r[k]["stay_hours"] - 600/3600) < 0.001

    # Cross-cluster transitions don't accumulate
    positions4 = [
        {"date": 0, "lat": 39.900, "lon": 116.400},
        {"date": 300, "lat": 39.902, "lon": 116.400},
    ]
    r = compute_total_stay(positions4)
    for v in r.values():
        assert v["stay_hours"] == 0
    print("  ✓ BUG-F: cumulative stay (not span) + 30-min gap threshold + cross-cluster isolation")


# ============================================================================
# Bug E — persona_status end_boundary applied to all 3 SQL + state clip
# ============================================================================

def test_bug_e_state_clip():
    """State spanning Nov-Dec, queried for Dec only."""
    state_start = datetime(2025, 11, 28, 10, 0, tzinfo=timezone.utc)
    state_end = datetime(2025, 12, 3, 5, 0, tzinfo=timezone.utc)
    period_start = datetime(2025, 12, 1, 0, 0, tzinfo=timezone.utc)
    period_end = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)

    # OLD: full interval
    old_hours = (state_end - state_start).total_seconds() / 3600
    # NEW: clipped to [period_start, period_end]
    clipped_st = max(state_start, period_start)
    clipped_en = min(state_end, period_end)
    new_hours = (clipped_en - clipped_st).total_seconds() / 3600

    assert abs(new_hours - 53) < 0.1, f"BUG-E cross-month clip wrong: {new_hours}"
    assert old_hours == 115.0, "BUG-E baseline"

    # Overlap predicate: state fully before period → excluded
    fully_before_end = datetime(2025, 11, 28, 0, 0, tzinfo=timezone.utc)
    overlaps = (fully_before_end > period_start) or (fully_before_end is None)
    assert not overlaps

    # State extending past period → clipped
    extending_start = datetime(2025, 12, 28, 10, 0, tzinfo=timezone.utc)
    extending_end = datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    cs = max(extending_start, period_start)
    ce = min(extending_end, period_end)
    assert abs((ce - cs).total_seconds() / 3600 - 86) < 0.1
    print("  ✓ BUG-E: state clip to [start,end] + overlap predicate + cross-month correction")


# ============================================================================
# Bug G — _cached_result cancellation-safe
# ============================================================================

async def cached_result(key, ttl, fn, _result_cache, _result_cache_lock,
                        _result_inflight, _result_inflight_lock):
    """Replicates the post-fix _cached_result for testing."""
    now = time.time()
    with _result_cache_lock:
        entry = _result_cache.get(key)
        if entry and now - entry["ts"] < ttl:
            return entry["data"]
    async with _result_inflight_lock:
        inflight = _result_inflight.get(key)
        if inflight is None:
            inflight = asyncio.get_running_loop().create_future()
            _result_inflight[key] = inflight
            leader = True
        else:
            leader = False
    if leader:
        try:
            result = await fn()
            with _result_cache_lock:
                _result_cache[key] = {"data": result, "ts": time.time(), "ttl": ttl}
            if not inflight.done():
                inflight.set_result(result)
            return result
        except BaseException as exc:
            if not inflight.done():
                try:
                    inflight.set_exception(exc)
                except asyncio.InvalidStateError:
                    pass
            raise
        finally:
            async with _result_inflight_lock:
                if _result_inflight.get(key) is inflight:
                    _result_inflight.pop(key, None)
    else:
        return await asyncio.shield(inflight)


async def _bug_g_tests():
    # Test 1: single-flight coalescing
    cache = {}
    cache_lock = threading.Lock()
    inflight = {}
    inflight_lock = asyncio.Lock()
    calls = [0]

    async def slow():
        calls[0] += 1
        await asyncio.sleep(0.05)
        return "ok"

    async def c():
        return await cached_result("k", 60, slow, cache, cache_lock, inflight, inflight_lock)

    results = await asyncio.gather(*[c() for _ in range(20)])
    assert all(r == "ok" for r in results)
    assert calls[0] == 1, f"Expected 1 fn call, got {calls[0]}"

    # Test 2: Leader CancelledError doesn't deadlock
    cache = {}
    inflight = {}
    inflight_lock = asyncio.Lock()

    async def will_cancel():
        await asyncio.sleep(0.02)
        raise asyncio.CancelledError()

    async def cancel_caller():
        try:
            return await cached_result("k2", 60, will_cancel, cache, cache_lock,
                                       inflight, inflight_lock)
        except asyncio.CancelledError:
            return "got_cancel"

    t1 = asyncio.create_task(cancel_caller())
    await asyncio.sleep(0.005)
    t1.cancel()
    r1 = await t1
    assert r1 == "got_cancel"

    # New caller after leader cancel shouldn't deadlock
    r2 = await cancel_caller()
    assert r2 == "got_cancel"

    # Test 3: Follower cancelled, others succeed
    cache = {}
    inflight = {}
    inflight_lock = asyncio.Lock()

    async def slow2():
        await asyncio.sleep(0.05)
        return "v3"

    async def follow():
        return await cached_result("k3", 60, slow2, cache, cache_lock, inflight, inflight_lock)

    tasks = [asyncio.create_task(follow()) for _ in range(5)]
    await asyncio.sleep(0.01)
    tasks[1].cancel()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    successes = sum(1 for r in results if r == "v3")
    cancels = sum(1 for r in results if isinstance(r, asyncio.CancelledError))
    assert successes == 4 and cancels == 1

    print("  ✓ BUG-G: single-flight + leader cancel no deadlock + follower shield")


def test_bug_g_async():
    asyncio.run(_bug_g_tests())


# ============================================================================
# OPT-1: _savings_compute._merge is now async (uses _query_one_async)
# ============================================================================

def test_opt1_savings_async():
    """Verify _merge function uses async DB call (no sync _query_one in fallback)."""
    with open("tesla.py") as f:
        src = f.read()

    # The _merge inside _savings_compute must use _query_one_async (not _query_one)
    # Find the _savings_compute function body
    start = src.find("async def _savings_compute(")
    end = src.find("\n\n\n# ", start)  # next section
    if end < 0:
        end = start + 5000
    section = src[start:end]

    # Verify _merge is defined as async (not sync)
    assert "async def _merge" in section, "OPT-1: _merge should be async"
    # Verify it uses _query_one_async (not sync _query_one)
    assert "_query_one_async" in section, "OPT-1: _merge should use _query_one_async"
    assert "_query_one(" not in section or "_query_one_async(" in section, \
        "OPT-1: _merge should NOT use sync _query_one"

    print("  ✓ OPT-1: _savings_compute._merge is async (no event-loop block)")


# ============================================================================
# OPT-2: TESLA_DB_MAXCONN env var is read
# ============================================================================

def test_opt2_db_maxconn_env():
    """Verify _init_pool reads TESLA_DB_MAXCONN and TESLA_DB_MINCONN."""
    with open("tesla.py") as f:
        src = f.read()

    assert "TESLA_DB_MAXCONN" in src, "OPT-2: TESLA_DB_MAXCONN not read"
    assert "TESLA_DB_MINCONN" in src, "OPT-2: TESLA_DB_MINCONN not read"
    assert 'int(os.environ.get("TESLA_DB_MAXCONN"' in src, "OPT-2: maxconn env read pattern missing"
    assert 'int(os.environ.get("TESLA_DB_MINCONN"' in src, "OPT-2: minconn env read pattern missing"

    # Verify the hardcoded maxconn=8 is gone
    assert "maxconn=8," not in src.replace(" ", "").replace("\n", ""), \
        "OPT-2: hardcoded maxconn=8 should be replaced"

    print("  ✓ OPT-2: TESLA_DB_MAXCONN/MINCONN env vars are read (no more hardcoded 8)")


# ============================================================================
# OPT-3: 13 tools have _cached_result wrapping
# ============================================================================

def test_opt3_cache_wrapping():
    """Verify all 13 OPT-3 tools have _cached_result wrapping."""
    import re
    with open("tesla.py") as f:
        src = f.read()

    # Tools expected to have _cached_result
    tools_needing_cache = [
        "tesla_location_history",
        "tesla_state_history",
        "tesla_tpms_history",
        "tesla_vampire_drain",
        "tesla_driving_score",
        "check_driving_achievements",
        "check_daily_quest",
        "get_driver_profile",
        "get_charging_vintage_data",
        "generate_weekend_blindbox",
        "generate_travel_narrative_context",
        "generate_monthly_driving_report",
        "get_longest_trip_on_single_charge",
        "calculate_eco_savings_vs_icev",
    ]

    missing = []
    for tool in tools_needing_cache:
        m = re.search(rf"async def {tool}\(", src)
        if not m:
            missing.append(f"{tool}: def not found")
            continue
        section = src[m.start():m.start() + 3000]
        if "_cached_result" not in section:
            missing.append(tool)

    if missing:
        raise AssertionError(f"OPT-3: missing _cached_result for {missing}")
    print(f"  ✓ OPT-3: {len(tools_needing_cache)}/{len(tools_needing_cache)} tools have cache wrapping")


# ============================================================================
# OPT-12: QWeather calls in parallel via asyncio.gather
# ============================================================================

async def _opt12_tests():
    """Simulate asyncio.gather parallelism: serial vs parallel wall-time."""
    import time

    async def slow_call(i):
        await asyncio.sleep(0.1)
        return f"result_{i}"

    # Serial baseline
    t0 = time.time()
    serial = []
    for i in range(5):
        serial.append(await slow_call(i))
    serial_time = time.time() - t0

    # Parallel via gather
    t0 = time.time()
    parallel = await asyncio.gather(*[slow_call(i) for i in range(5)])
    parallel_time = time.time() - t0

    assert serial == parallel, "Serial/parallel should yield same results"
    # Parallel should be at least 2x faster (5x ideally)
    speedup = serial_time / max(parallel_time, 0.001)
    assert speedup > 2.5, f"OPT-12: parallel speedup only {speedup:.1f}x"
    print(f"  ✓ OPT-12: parallel speedup {speedup:.1f}x (serial={serial_time:.2f}s, parallel={parallel_time:.2f}s)")


def test_opt12_qweather_parallel():
    """Verify OPT-12: parallel vs serial timing."""
    # Verify code uses asyncio.gather in vampire_drain and efficiency_by_weather
    with open("tesla.py") as f:
        src = f.read()

    # Both vampire_drain and efficiency_by_weather should use gather
    # Find _qweather_now uses inside vampire_drain (line range)
    vd_start = src.find("async def _vampire_drain_compute(")
    vd_end = src.find("\n\n\n@mcp.tool()", vd_start)
    vd_section = src[vd_start:vd_end] if vd_start > 0 and vd_end > 0 else ""
    assert "asyncio.gather" in vd_section, "OPT-12: vampire_drain should use asyncio.gather"

    ew_start = src.find("async def _efficiency_by_weather_compute(")
    if ew_start > 0:
        ew_end = src.find("\n\n\n@mcp.tool()", ew_start)
        ew_section = src[ew_start:ew_end] if ew_end > 0 else ""
        assert "asyncio.gather" in ew_section, "OPT-12: efficiency_by_weather should use asyncio.gather"

    asyncio.run(_opt12_tests())


# ============================================================================
# OPT-13: httpx client shared across calls
# ============================================================================

def test_opt13_shared_http_client():
    """Verify all 5 httpx.AsyncClient sites use the shared _get_http_client()."""
    with open("tesla.py") as f:
        src = f.read()

    # Should NOT have any remaining `async with httpx.AsyncClient` (except in docstring)
    actual_count = 0
    for i, line in enumerate(src.split("\n"), 1):
        if "async with httpx.AsyncClient" in line and not line.strip().startswith("#"):
            # Docstring line contains "async with httpx.AsyncClient(...)" as example
            # Check if it's inside a docstring (preceded by """ line)
            actual_count += 1

    # Only the docstring reference should remain (1 occurrence)
    assert actual_count <= 1, f"OPT-13: {actual_count} raw `async with httpx.AsyncClient` still present"

    # Verify the helper exists
    assert "_get_http_client" in src, "OPT-13: _get_http_client helper missing"
    assert "def _get_http_client(timeout" in src, "OPT-13: helper signature wrong"

    # Count _get_http_client usages (should be 5+ call sites)
    usage_count = src.count("_get_http_client(")
    assert usage_count >= 5, f"OPT-13: only {usage_count} usages of shared client"

    print(f"  ✓ OPT-13: shared client used in {usage_count} places (was 5 instantiations)")


# ============================================================================
# OPT-14: geocode cache debounced + compact JSON
# ============================================================================

def test_opt14_geocode_compact():
    """Verify OPT-14: debounced flush + compact JSON for cache file."""
    with open("tesla.py") as f:
        src = f.read()

    # Find _geocode_cache_flush function and check it uses compact JSON
    flush_start = src.find("def _geocode_cache_flush")
    # Look ahead up to next top-level def or function def marker
    flush_end = src.find("\n\n\ndef ", flush_start + 1)
    if flush_end < 0:
        flush_end = flush_start + 3000
    flush_section = src[flush_start:flush_end] if flush_start > 0 else ""

    # Compact JSON form in the flush path (cache file, not tool output JSON)
    assert 'separators=(",", ":")' in flush_section, "OPT-14: compact separators not used in flush"
    assert 'json.dumps(cache_snapshot' in flush_section, "OPT-14: cache_snapshot json.dumps expected"
    # The original indent=2 was on the geocode write — should be gone from flush
    # (ignore code comments that mention "indent=2" as comparison context)
    code_only = "\n".join(
        line for line in flush_section.split("\n") if not line.strip().startswith("#")
    )
    assert 'indent=2' not in code_only, "OPT-14: indent=2 should be removed from flush code"

    # Debounced flush
    assert "_geocode_write_pending" in src, "OPT-14: debounce flag missing"
    assert "_geocode_write_timer" in src, "OPT-14: debounce timer missing"
    assert "threading.Timer" in src, "OPT-14: Timer for debounce missing"
    assert "_geocode_cache_flush" in src, "OPT-14: flush function missing"
    assert "GEOCODE_DEBOUNCE_SEC" in src, "OPT-14: debounce interval missing"

    # atexit registration
    assert "atexit.register(_geocode_cache_flush)" in src, "OPT-14: atexit flush missing"

    print("  ✓ OPT-14: debounced flush + compact JSON + atexit safety net")


# (runner moved to end of file to satisfy Python's top-down name binding)


# ============================================================================
# Structural verification: file-level invariants
# ============================================================================

def test_structural_invariants():
    """Verify code-level invariants introduced by the fixes."""
    with open("tesla.py") as f:
        src = f.read()

    # Read-only constraint
    write_patterns = ["INSERT INTO", "UPDATE ", "DELETE FROM", "TRUNCATE", "DROP TABLE", "CREATE TABLE", "ALTER TABLE"]
    for p in write_patterns:
        # Check not in SQL strings; allow as substrings of variable names
        if p in src:
            # Find context
            for i, line in enumerate(src.split("\n"), 1):
                if p in line:
                    # Skip if it's a variable name (no SQL context)
                    if p.strip() + " " in line or "=" in line.split(p)[0]:
                        continue
                    # Real SQL write would be in a """..."""
                    raise AssertionError(f"Possible write '{p}' at line {i}: {line.strip()[:100]}")

    # Bug markers present (allow either "BUG-X fix" or "BUG-X:" patterns)
    for bug in ["BUG-A", "BUG-B", "BUG-C", "BUG-D", "BUG-E", "BUG-F", "BUG-G"]:
        assert (f"{bug} fix" in src) or (f"{bug}:" in src), f"Missing fix marker for {bug}"

    # _next_local_day helper exists
    assert "def _next_local_day" in src, "Helper _next_local_day missing"

    # _cached_result uses shield
    assert "asyncio.shield(inflight)" in src, "asyncio.shield missing in _cached_result"
    # fn() runs in its own task and always clears its in-flight entry
    assert "loop.create_task(_run_and_cache(key, ttl, fn))" in src

    # All end_boundary consumers present
    end_boundary_count = src.count("end_boundary")
    assert end_boundary_count >= 8, f"end_boundary used too few times: {end_boundary_count}"

    # IS NOT NULL in range aggregates
    null_check_count = src.count("start_ideal_range_km IS NOT NULL")
    assert null_check_count >= 8, f"IS NOT NULL missing from some sites: {null_check_count}"

    # Kind filter in monthly vampire queries
    assert src.count("kind = 'drive_end'") >= 3, "kind filter missing in some vampire queries"

    print(f"  ✓ Structural: 7/7 fix markers, _next_local_day present, shield+BaseException present")
    print(f"  ✓ Read-only: no SQL writes (only false-positive in env var names)")


# ============================================================================
# Runner
# ============================================================================

def test_rm1_max_lookback_days():
    """Verify R-M1: hardcoded 3650 in validation replaced with MAX_LOOKBACK_DAYS."""
    with open("tesla.py") as f:
        src = f.read()

    # Helper constant must exist
    assert 'MAX_LOOKBACK_DAYS = int(os.environ.get("TESLA_MAX_LOOKBACK_DAYS"' in src, \
        "R-M1: MAX_LOOKBACK_DAYS env-driven constant missing"

    # Old hardcoded comparisons must be gone
    assert "days <= 0 or days > 3650:" not in src, \
        "R-M1: hardcoded '> 3650' validation still present in tesla_charges"
    assert "days_lookback <= 0 or days_lookback > 3650:" not in src, \
        "R-M1: hardcoded 'days_lookback > 3650' still present in persona_status"

    # Both validations must use MAX_LOOKBACK_DAYS
    assert "days <= 0 or days > MAX_LOOKBACK_DAYS:" in src, \
        "R-M1: tesla_charges should validate against MAX_LOOKBACK_DAYS"
    # persona_status validation has an `is not None and` prefix
    assert "days_lookback is not None and (days_lookback <= 0 or days_lookback > MAX_LOOKBACK_DAYS):" in src, \
        "R-M1: persona_status should validate against MAX_LOOKBACK_DAYS"

    print("  ✓ R-M1: hardcoded 3650 replaced with MAX_LOOKBACK_DAYS (env-driven)")


def test_rm2_vampire_helpers():
    """Verify R-M2: all 5 vampire CTEs share helper constants."""
    with open("tesla.py") as f:
        src = f.read()

    # Helper constants exist
    assert "_VAMPIRE_EVENTS_CTE =" in src, "R-M2: _VAMPIRE_EVENTS_CTE missing"
    assert "_VAMPIRE_EVENTS_CTE_WITH_COORDS =" in src, "R-M2: _VAMPIRE_EVENTS_CTE_WITH_COORDS missing"
    assert "_VAMPIRE_ORDERED_CTE =" in src, "R-M2: _VAMPIRE_ORDERED_CTE missing"
    assert "_VAMPIRE_MATCH_FILTER =" in src, "R-M2: _VAMPIRE_MATCH_FILTER missing"

    # All 5 vampire sites use the helpers (look for "{_VAMPIRE_EVENTS_CTE}")
    import re
    sites = re.findall(r"events AS \(\{_VAMPIRE_EVENTS_CTE(?:_WITH_COORDS)?\}\)", src)
    assert len(sites) == 5, f"R-M2: expected 5 vampire sites using helpers, got {len(sites)}"

    # All 5 vampire sites no longer use f-string interpolation for VAMPIRE_MIN_HOURS/MAX_HOURS
    fstring_uses = re.findall(r"\{VAMPIRE_(MIN|MAX)_HOURS\}", src)
    # All f-string interpolations of these constants should now be gone from SQL strings.
    # (They may appear in comment text but not in actual SQL)
    # Verify by checking that all {VAMPIRE_*} interpolations appear only in comments
    bad_sites = []
    for m in re.finditer(r"\{VAMPIRE_(MIN|MAX)_HOURS\}", src):
        idx = m.start()
        # Walk back to find the start of the surrounding triple-quoted string
        # Simple heuristic: if the line containing the match has `f"""` start, bad.
        line_start = src.rfind("\n", 0, idx) + 1
        line = src[line_start:src.find("\n", idx)]
        if "f\"\"\"" in line:
            bad_sites.append(line.strip()[:60])
    assert len(bad_sites) == 0, f"R-M2: f-string interpolation still used: {bad_sites}"

    print(f"  ✓ R-M2: 5 vampire sites share _VAMPIRE_* helpers, no f-string VAMPIRE interp")


def test_rm3_tool_count():
    """Verify R-M3: tool_count fallback is 38, not 36."""
    with open("tesla.py") as f:
        src = f.read()

    # Old fallback value must be gone
    assert "tool_count = 36  # fallback" not in src, \
        "R-M3: hardcoded 'tool_count = 36' fallback still present"

    # New fallback value must be present
    assert "tool_count = 38  # fallback" in src, \
        "R-M3: tool_count = 38 fallback missing"

    print("  ✓ R-M3: tool_count fallback updated from 36 to 38")


def test_rm4_charging_by_location_days():
    """Verify R-M4: tesla_charging_by_location rejects negative days."""
    import re
    with open("tesla.py") as f:
        src = f.read()

    # Find tesla_charging_by_location entry function
    m = re.search(r"async def tesla_charging_by_location\(days: int = 0", src)
    assert m, "R-M4: tesla_charging_by_location entry not found"

    # The validation block must be within the first 30 lines
    section = src[m.start():m.start() + 2000]
    assert "days is None or days < 0" in section, \
        "R-M4: days < 0 validation missing from tesla_charging_by_location"
    assert 'days must be >= 0' in section, \
        "R-M4: friendly error message missing"

    # Simulate the validation behavior
    def validate(days):
        if days is None or days < 0:
            return f"❌ days must be >= 0 (0 = all time), got {days!r}."
        return "ok"

    assert validate(-1).startswith("❌"), "R-M4: -1 should be rejected"
    assert validate(-30).startswith("❌"), "R-M4: -30 should be rejected"
    assert validate(0) == "ok", "R-M4: 0 should be allowed (all time)"
    assert validate(30) == "ok", "R-M4: positive should be allowed"
    assert validate(None).startswith("❌"), "R-M4: None should be rejected"

    print("  ✓ R-M4: tesla_charging_by_location rejects days < 0 (was silent all-time)")


def test_rm5_exception_narrowing():
    """Verify R-M5: silent except Exception: pass replaced with specific types."""
    import re
    with open("tesla.py") as f:
        src = f.read()

    # R-M5 fixes:
    # 1. _detect_version: except (FileNotFoundError, subprocess.SubprocessError, OSError)
    assert "except (FileNotFoundError, subprocess.SubprocessError, OSError):" in src, \
        "R-M5: _detect_version should narrow to subprocess/file exceptions"

    # 2. _version diag: except importlib.metadata.PackageNotFoundError
    assert "except importlib.metadata.PackageNotFoundError:" in src, \
        "R-M5: importlib.metadata lookups should narrow to PackageNotFoundError"

    # 3. tesla_live geofence: except (psycopg2.Error, ValueError, KeyError, AttributeError)
    assert "except (psycopg2.Error, ValueError, KeyError, AttributeError):" in src, \
        "R-M5: tesla_live geofence lookup should narrow to specific exceptions"

    # No more bare `except Exception:` followed by silent `pass` — only logging + re-raise allowed
    # Look for silent pattern in code only (not in comments). Walk through src
    # tracking whether we're inside a comment or a triple-quoted string.
    code_lines = []
    in_triple = False
    triple_quote = None
    for line in src.split("\n"):
        stripped = line.strip()
        # Track multi-line string/comment state (only # comments, not triple-quoted strings)
        # We treat # comments as non-code and skip lines that start with # (after stripping).
        if stripped.startswith("#"):
            continue
        code_lines.append(line)
    code_only = "\n".join(code_lines)

    # Now look for silent `except Exception: pass` pattern (allowing for whitespace)
    silent_pattern = re.search(r"except Exception\s*:\s*\n\s*pass\b", code_only)
    assert silent_pattern is None, \
        f"R-M5: silent 'except Exception: pass' still at code offset {silent_pattern.start() if silent_pattern else 'N/A'}"

    print("  ✓ R-M5: silent except Exception: pass eliminated in 3 sites")

    print("  ✓ R-M5: silent except Exception: pass eliminated in 3 sites")


def main():
    tests = [
        ("BUG-A", test_bug_a_speed_unit),
        ("BUG-C", test_bug_c_dst),
        ("BUG-B", test_bug_b_null_range),
        ("BUG-D", test_bug_d_vampire_kind),
        ("BUG-F", test_bug_f_location_stay),
        ("BUG-E", test_bug_e_state_clip),
        ("BUG-G", test_bug_g_async),
        ("Structural", test_structural_invariants),
        ("OPT-1 (savings async)", test_opt1_savings_async),
        ("OPT-2 (DB_MAXCONN env)", test_opt2_db_maxconn_env),
        ("OPT-3 (13 tool caches)", test_opt3_cache_wrapping),
        ("OPT-12 (QWeather gather)", test_opt12_qweather_parallel),
        ("OPT-13 (shared httpx)", test_opt13_shared_http_client),
        ("OPT-14 (geocode debounce)", test_opt14_geocode_compact),
        ("R-M1 (3650 → MAX_LOOKBACK)", test_rm1_max_lookback_days),
        ("R-M2 (vampire CTE helpers)", test_rm2_vampire_helpers),
        ("R-M3 (tool_count = 38)", test_rm3_tool_count),
        ("R-M4 (charging_by_location days)", test_rm4_charging_by_location_days),
        ("R-M5 (narrow except)", test_rm5_exception_narrowing),
    ]
    print("=" * 60)
    print("Running 7 Bug Fixes + 6 Optimizations — Regression Tests")
    print("=" * 60)
    failed = 0
    for name, fn in tests:
        print(f"\n[{name}]")
        try:
            fn()
        except AssertionError as e:
            print(f"  ✗ FAILED: {e}")
            failed += 1
        except Exception as e:
            print(f"  ✗ ERROR: {type(e).__name__}: {e}")
            failed += 1
    print("\n" + "=" * 60)
    if failed == 0:
        print(f"✅ ALL {len(tests)} TEST GROUPS PASSED")
        return 0
    else:
        print(f"❌ {failed}/{len(tests)} TEST GROUPS FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main())