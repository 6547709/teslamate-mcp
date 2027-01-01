# TeslaMate MCP Server

**English** | [中文](README.md)

A Model Context Protocol (MCP) server providing Tesla vehicle analytics through **TeslaMate** PostgreSQL database. Read-only — no vehicle commands. Works with [Claude Code](https://claude.ai/code), [OpenClaw](https://openclaw.dev), and any MCP-compatible client.

**Upstream:** This project is a fork of [loddev/mcp-teslamate-fleet](https://github.com/lodordev/mcp-teslamate-fleet), heavily customized for this deployment.

---

## ✨ What's New

| Version | Date | Tools | Highlights |
|---------|------|-------|------------|
| [v1.5.1](#v151) | 2027-01-01 | 58 → **67** | 9 owner tools, 6 prompt templates, in-chat charts, plus performance and metric fixes |
| [v1.5.0](#v150) | 2026-12-19 | 57 → **58** | Data quality audit, plus cost and efficiency fixes |
| [v1.4.0 and earlier](#v130) | 2026-12-19 | 38 → **57** | Free weather, 19 insight and sharing tools |

None of these releases change the database. Pull the new image to upgrade:

```bash
docker pull ghcr.io/6547709/teslamate-mcp:1.5.1   # or :latest
```

See [CHANGELOG.md](CHANGELOG.md) for the full notes of each version.

<a id="v151"></a>

### 🚀 v1.5.1 (2027-01-01)

**9 new tools.** No need to remember the names, just ask:

| Ask something like | What you get | Tool |
|------|------|------|
| "Do I have enough charge to drive to West Lake now?" | Predicted arrival battery and a suggested departure charge | `tesla_trip_feasibility` |
| "Why did my last drive use so much?" | Comparison with the same route, split into temperature, speed, elevation and more | `tesla_energy_breakdown` |
| "Rank the fast chargers I've used" | Power at equal battery level, plus price per kWh | `tesla_charger_ranking` |
| "Did recent software updates raise my consumption?" | Consumption before and after updates at matching temperatures | `tesla_update_impact` |
| "Make a report for selling my car" | One-page condition report, without VIN, addresses or trips | `generate_sale_report` |
| "Show my achievement wall" | 36 badges with rarity, unlock date and progress | `tesla_achievement_wall` |
| "Make this year's track poster" | Glowing PNG poster, hiding the area around your two most visited places | `generate_track_poster` |
| "Write a sarcastic diary entry from my car" | A diary in the car's voice: tsundere, sarcastic or butler | `get_car_diary_material` |
| "Let's play guess my car" | A quiz built from your real data | `generate_car_trivia` |

**6 new prompt templates**: daily briefing, road trip check, weekly review, car diary, car quiz and "why did this drive use so much". Your client needs to support MCP prompts.

**New in-chat charts**: the heatmap, charging curve, achievement wall and charger ranking can appear as interactive charts. Your client needs to support MCP Apps; others still get text.

**Main fixes and improvements**

- **Faster**: repeated calls to several history tools now hit the cache; `tesla_location_history` and `tesla_records_book` run lighter queries
- **More accurate costs**: when only some charges lack a cost, each is estimated instead of lowering the total; a recorded 0 stays free
- **Fresher data while charging**: battery level, range and added energy come from the newest charging sample
- **One timezone**: weather dates, the default report month, driving-score months and weekly efficiency all use `TIMEZONE`
- **Fairer metrics**: hard braking and acceleration are judged by rate of change; an in-progress annual review compares with the same span of last year
- **More reliable**: the geocode cache is no longer wiped on exit; stdio mode logs to stderr so logs can't corrupt the MCP stream

**Configuration**: new optional `TESLA_LIMIT_LIFE_DRIVES`, `TESLA_LIMIT_ENERGY_SAMPLES` and `TESLA_LIMIT_POSTER_POINTS`; `TESLA_LIMIT_CHARGING_STABILITY_ROWS` now defaults to 30000 (was 5000). Everything works without setting them.

<a id="v150"></a>

### 🩺 v1.5.0 (2026-12-19)

**1 new tool**

| Ask something like | What you get | Tool |
|------|------|------|
| "Check my TeslaMate data for problems" | Unclosed charges and drives, missing costs (with estimated impact), samples, range and addresses, and data freshness | `tesla_data_quality` |

**Main fixes and improvements**

- `tesla_annual_review`: missing charge costs are estimated from your electricity rate and flagged with `cost_estimated`
- `get_charging_vintage_data`: optimized query, noticeably faster on the first call
- `generate_monthly_driving_report`: average efficiency matches the annual review, and missing charge costs are estimated
- `tesla_alerts`: checks every unclosed charge, not just the latest
- `tesla_records_book`: runs queries concurrently and adds dates or charge IDs to elevation, temperature and charging records

---

<a id="v130"></a>

## v1.3.0 – v1.4.0 — Mytess-Inspired Insights & Sharing

> **0 database changes**. Tool count 38 → **57**, all read-only queries. `git pull` or pull the new image to upgrade — no migration or downtime.
>
> **v1.3.1 patch (2026-12-19)**: after real-database testing, fixed `charges` column names that made charging curve/stability report telemetry unavailable, annual share card showing `0.0 Wh/km` without energy config, period comparison rendering null energy as `0`, SVG long-text overflow, route comparison same-address micro-trip flooding, and bogus GPS elevation records.
>
> **v1.3.2 patch (2026-12-19)**: charging curve ignores placeholder voltage and zero current (reports `null` instead), and stability now explains when no analyzable AC sessions exist.
>
> **v1.3.3 patch (2026-12-19)**: micro drives under 0.1 km no longer show absurd energy estimates.
>
> **v1.3.4 patch (2026-12-19)**: fixed `tesla_monthly_summary` failing with a parameter-formatting error because its vampire CTE template was not expanded; `tesla_savings` now scopes "this month" to the `TIMEZONE` local calendar month; `get_charging_vintage_data` now returns the session ID when an explicit `charge_id` is supplied.
>
> **v1.4.0 update (2026-12-19)**: weather now defaults to **free Open-Meteo** — `tesla_weather`, `tesla_efficiency_by_weather`, and trip/vampire weather display work with no API key. QWeather is still supported; `WEATHER_PROVIDER=auto|open-meteo|qweather|off` selects the provider.

### 🆕 19 new tools

- **Insights & Health**: `tesla_annual_review` annual wrap-up, `tesla_period_insights` this week/month vs previous period, `tesla_on_this_day` memories from past years, `tesla_driving_heatmap` driving calendar heatmap, `tesla_sleep_quality` sleep quality score, `tesla_alerts` proactive alerts, `tesla_parking_status` parking status, `tesla_fleet_overview` multi-car comparison, `tesla_records_book` hall of fame records
- **Charging Deep Dive**: `tesla_charging_curve` power curve with DC comparison, `tesla_charging_habits` charging habit score, `tesla_charging_stability` AC stability, `tesla_charging_cost_report` cost report (flat/TOU/per-location tariffs), `tesla_real_range` real range by temperature band
- **Trips & Footprint**: `tesla_drive_detail` single-drive deep dive, `tesla_route_compare` repeated-route comparison, `tesla_trip_stitch` multi-leg trip stitching, `tesla_city_footprint` cities/provinces/countries visited
- **Share Cards**: `generate_share_card` renders drive/annual/monthly/charge/city/records cards as Markdown or SVG (optional hide endpoint)

### 🚗 Multi-car support

- All 19 new tools accept an optional `car_id` parameter; `tesla_fleet_overview` intentionally aggregates every car in the `cars` table with period/lifetime rankings
- `TESLA_CAR_PARAMS` configures per-car battery capacity and range; energy metrics use each car's own config
- `tesla_drives` / `tesla_charges` output now includes `#drive_id` / `#session_id` for detail tools; every new SQL query filters by `car_id` or by that car's session IDs

### 🔧 Fixes & upgrades

- Fixed `calculate_eco_savings_vs_icev` not forwarding `icev_mpg` / `gas_price` / `electricity_price` to the compute function and cache key
- Fixed NULL-range drives diluting energy averages, unconfigured cars emitting `0` instead of `null`, `tesla_alerts` missing charges stuck >48h, `tesla_parking_status` reporting normal parked cars as `stale`, `tesla_city_footprint` totals truncated by `limit`, and empty-month share cards scoring 100/100
- Base environment upgrade: Python ≥3.11, Docker base image `python:3.13-slim` with pip upgrade, dependency floors raised to `fastmcp>=4.2.10`, `httpx>=0.29.0`, `psycopg2-binary>=2.9.13`, `cryptography>=51.0.1`, GitHub Actions upgraded to latest major versions
- New `TESLA_LIMIT_*` row caps and `TESLA_ALERT_*` / `TESLA_SLEEP_GOOD_RATIO` thresholds (see config example below)

---

## v1.2.5 — Correctness + Performance Patch

> **0 database changes**. Fixes **7 HIGH-severity bugs** (data errors, unit mistakes, DST drift, cancellation deadlock), ships **6 performance optimizations** (async, parallel, cache, client reuse, debounced writes), and **5 consistency cleanups**. All changes are read-only SELECT text optimizations or Python logic improvements — **`git pull` to upgrade, no migration or downtime**. New `test_bugfixes.py` covers 19 groups / 36+ assertions, all passing.

### 🔴 Key fixes (7 HIGH bugs)

- 🏎️ **`tesla_live` speed unit wrong** — TeslaMate stores km/h; the old code treated it as m/s, so 100 km/h real speed reported as **360 km/h** (3.6× inflated). Now uses km/h directly; imperial goes through `0.621371`.
- 🔋 **NULL range endpoints produced fake energy** — Multiple tools computed `(start - end) * kwh_per_km` with `or 0` coercion; one NULL endpoint produced `(400-0)*0.15 = 60 kWh` of phantom energy. Added `IS NOT NULL` predicates + `FILTER` clauses to 10 SQL aggregates; `tesla_drives` Python loop now uses `is None` to skip incomplete rows.
- 🕐 **`end_date` DST drift** — 9 tools built the exclusive end boundary as `parse_date(end) + timedelta(days=1)`, which over-counts 1h on spring-forward (23h) days and under-counts 1h on fall-back (25h) days. New `_next_local_day()` helper computes the next local calendar date then re-parses — DST-safe.
- 📊 **Monthly vampire misclassified long drives as parked drain** — `_monthly_report_compute` / `tesla_monthly_summary` lost the `kind` column from the `events` CTE; a 10h drive_end → drive_start pair (with 20% battery drop) was counted as vampire. Added `kind='drive_end' AND next_kind IN (...)` filter; hardcoded 8h/168h replaced with `%s` params.
- 📅 **`persona_status` ignored `year/month` end** — Computed `start` and `end` but every SQL only used `start_date >= cutoff`. Added `FILTER ... AND start_date < end_boundary` to all 3 queries; state intervals clipped to `[start, end]`.
- 📍 **`location_history` reported span, not cumulative stay** — `MAX(date) - MIN(date)` reported ~120h for "Mon 1h + Fri 1h". Replaced with `LAG()` + intra-cluster `SUM(stay_seconds)`.
- 🔒 **`_cached_result` was not cancellation-safe** — Leader cancellation left the shared future pending forever → follower deadlock. Follower cancellation propagated to the future → leader's `set_result` raised `InvalidStateError`. Now uses `except BaseException` + follower wraps in `asyncio.shield(inflight)`.

### ⚡ Performance optimizations (6)

- **`_savings_compute._merge` async** — Nested sync function blocked the event loop; 30s `statement_timeout` froze the entire MCP server. Now `async def _merge` + `_query_one_async`.
- **`TESLA_DB_MAXCONN` env actually works** — Hardcoded `maxconn=8` misled operators (the error message even told them to raise `TESLA_DB_MAXCONN`). Now reads env (`maxconn` + `minconn` both supported).
- **13 expensive tools cached** — `tesla_vampire_drain` / `tesla_driving_score` / `tesla_location_history` / `tesla_state_history` / `tesla_tpms_history` / `generate_monthly_driving_report` (24h historical / 5min current month) / `check_driving_achievements` / `check_daily_quest` / `get_driver_profile` / `get_charging_vintage_data` / `generate_weekend_blindbox` / `generate_travel_narrative_context` / `get_longest_trip_on_single_charge` / `calculate_eco_savings_vs_icev` all wrapped in `_cached_result(_vkey(...), ttl=...)`.
- **QWeather `asyncio.gather` parallel** — 5 parking spots in `tesla_vampire_drain` + 60 samples × 2 calls in `tesla_efficiency_by_weather` moved from serial to parallel. **Measured 5× speedup** (serial 0.51s → parallel 0.10s).
- **`httpx.AsyncClient` module-level singleton** — 5 call sites (AMAP / QWeather ×3 / Nominatim) each rebuilt a client → 50-200ms TCP/TLS handshake per call. Extracted `_get_http_client()`, saves ~100ms per QWeather call.
- **geocode cache compact JSON + debounced writes** — Every miss rewrote 150KB with `indent=2`. Now `separators=(",", ":")` (~40% smaller) + `threading.Timer` 1s debounce coalescing bursts. `atexit` safety net.

### 🔧 Consistency cleanup (R-M1 ~ R-M5)

- Hardcoded `3650` in `tesla_charges` / `persona_status` replaced with `MAX_LOOKBACK_DAYS` constant — `TESLA_MAX_LOOKBACK_DAYS` env now applies everywhere.
- 5 vampire-drain sites share `_VAMPIRE_EVENTS_CTE` / `_VAMPIRE_ORDERED_CTE` / `_VAMPIRE_MATCH_FILTER` constants. Eliminates 4× UNION-ALL duplication and 2× f-string SQL interpolation of `VAMPIRE_MIN_HOURS`/`MAX_HOURS` (now `%s`-bound).
- `tesla_version`'s `tool_count` fallback updated from `36` to `38`.
- `tesla_charging_by_location(days=-30)` now returns `❌ days must be >= 0` instead of silently scanning the whole table.
- 4 silent `except Exception: pass` sites narrowed to specific exception classes (`FileNotFoundError`/`PackageNotFoundError`/`psycopg2.Error`/etc).

### 🔄 Deploy

```bash
docker pull ghcr.io/6547709/teslamate-mcp:1.2.5   # or :latest (now points to v1.2.5)
```

Multi-arch image: **linux/amd64 + linux/arm64**. Full list in [CHANGELOG.md](CHANGELOG.md).

<details>
<summary>📜 v1.2.3 energy-categorisation (click to expand)</summary>

> **0 database changes**. Splits the previously entangled power-consumption metric into **three independent categories** (driving / charging / parking), each computed from its primary source, displayed side-by-side, and never mixed in calculations. Also adds a "camping mode" detector. 38 tools, no-database test suite 110/110 passing.

- 🏕️ **Camping mode flag in `tesla_vampire_drain`** (rate-based) — parked periods with parking time >8 hours AND average drain rate ≥ `TESLA_CAMPING_KWH_PER_HOUR` (default 0.8 kWh/h) are tagged 🏕️ 露营模式. Fixed 75 kWh reference battery. Sentry / 3rd-party apps not distinguished.
- 📊 **Three independent kWh columns in `tesla_monthly_summary`** — Drive kWh / Charge kWh / Vampire kWh, shown side-by-side. Wh/km uses driving kWh only.
- 📈 **Three energy lines in `tesla_monthly_report`** — per-category prev-month delta.
- 🔁 **`tesla_vampire_drain` weather-dedup bug fix** — `id(r)`-keyed dedup.
- 🏷️ **`tesla_efficiency` labels clarified** — "Two independent metrics — never mixed".

</details>

<details>
<summary>📜 v1.2.1 weather & AMAP (click to expand)</summary>

- 🌦️ **New tool `tesla_weather`** — real-time weather at the car\'s latest GPS via QWeather.
- 📉 **New tool `tesla_efficiency_by_weather`** — efficiency grouped by actual weather.
- 🗺️ **AMAP (高德) geocoding** — better Chinese-address accuracy with built-in GCJ-02 → WGS-84 conversion.
- 🛡️ **Graceful degradation** — features auto-disable when keys are unset.

</details>

> 📌 **Full changelog & history**: see [CHANGELOG.md](CHANGELOG.md) (bilingual).
> 📌 **How to enable QWeather**: see [Third-party APIs (optional)](#-third-party-apis-optional) below.
---

## Features

**67 tools** across twelve categories — multi-vehicle support via optional `car_id` parameter

**Multi-vehicle:** All tools accept an optional `car_id` parameter to query a specific vehicle. Use `tesla_cars()` to list all registered vehicles.

### 🚗 Vehicle Status

| Tool | Description |
|------|-------------|
| `tesla_version` | **Server version & diagnostic info (version, tool count, DB connectivity, Python/fastmcp versions)** |
| `tesla_cars` | List all vehicles registered in TeslaMate |
| `tesla_status` | Current state — battery, range, location, climate, odometer |
| `tesla_live` | Latest polled state (GPS, battery, climate, TPMS, charging) |
| `tesla_tpms_status` | Current tyre pressures with anomaly warnings |
| `tesla_tpms_history` | Recent TPMS pressure history |

### 📊 Trips & Driving

| Tool | Description |
|------|-------------|
| `tesla_drives` | Recent drives with distance, duration, efficiency (supports date_from/date_to) |
| `tesla_driving_score` | Driving score (acceleration, braking, speed habits) |
| `tesla_trips_by_category` | Filter trips by category (commute / shopping / leisure / long_trip / other) |
| `tesla_trip_categories` | Trip count breakdown by category |
| `tesla_longest_trips` | Top drives ranked by distance |
| `tesla_top_destinations` | Most visited locations |
| `tesla_location_history` | Where the car has been — time at each location |

### 🔋 Battery & Charging

| Tool | Description |
|------|-------------|
| `tesla_charging_history` | Charging sessions over N days (supports date_from/date_to) |
| `tesla_charges` | Detailed charging sessions with location and cost breakdown |
| `tesla_charging_by_location` | Charging patterns by location (supports date filter) |
| `tesla_battery_health` | Battery degradation trend (range at 100% over time) |
| `tesla_vampire_drain` | Battery loss while parked (overnight drain analysis) |

### ⚡ Energy & Efficiency

| Tool | Description |
|------|-------------|
| `tesla_efficiency` | Energy consumption trends (Wh/km weekly averages) |
| `tesla_efficiency_by_temp` | Efficiency curve by outside temperature |
| `tesla_efficiency_by_weather` | **Efficiency grouped by actual weather (clear/rain/snow/fog/wind) · free Open-Meteo by default, QWeather optional** |
| `tesla_monthly_report` | Monthly driving report with comparison to previous month |
| `tesla_monthly_summary` | Monthly summary table (distance / kWh / cost / efficiency) |

### 🌦️ Weather (free Open-Meteo by default; QWeather optional)

| Tool | Description |
|------|-------------|
| `tesla_weather` | **Real-time weather at the car's location (temp / feels-like / humidity / wind / precipitation / visibility / conditions)** |
| `tesla_efficiency_by_weather` | **Efficiency grouped by actual weather (back-fills historical weather, shows delta vs clear)** |

> 💡 Weather features **work out of the box**: the default provider is free [Open-Meteo](https://open-meteo.com/) with no API key (free for non-commercial use; attribution shown in output), covering both real-time and historical weather. You can optionally set `QWEATHER_API_KEY` + `QWEATHER_API_HOST` to use QWeather instead (auto mode prefers QWeather when configured), or set `WEATHER_PROVIDER=off` to disable weather lookups. Weather appears in `tesla_trip_cost` and `tesla_vampire_drain` for reference only (it does not change energy estimates); `tesla_efficiency_by_weather` also shows deltas vs clear weather.

### 💰 Savings & Eco

| Tool | Description |
|------|-------------|
| `tesla_savings` | Gas savings scorecard — how much you've saved vs a gas car |
| `tesla_trip_cost` | Estimate trip cost to a destination (kWh, cost, range check) |
| `calculate_eco_savings_vs_icev` | EV vs ICEV cost/CO₂ comparison with tree equivalents |

### 🏆 Achievements & Fun

| Tool | Description |
|------|-------------|
| `check_driving_achievements` | Detect achievements (极限续航幸存者 / 午夜幽灵 / 冰雪勇士) |
| `generate_travel_narrative_context` | Travel timeline for LLM-powered blogging / Vlog scripts |
| `generate_weekend_blindbox` | Weekend "memory blindbox" — rare one-time destination recommendation |
| `generate_monthly_driving_report` | Polished Markdown monthly report with Emoji |
| `get_vehicle_persona_status` | Vehicle persona metrics (activity / fatigue / extremes / health) |
| `get_charging_vintage_data` | Single charge session detailed parameters |
| `get_driver_profile` | Driver rank, milestones, Easter eggs |
| `check_daily_quest` | Today's random driving challenge |
| `get_longest_trip_on_single_charge` | Longest distance between two charges |

### 🔧 System & History

| Tool | Description |
|------|-------------|
| `tesla_state_history` | Vehicle state transitions (online / asleep / offline) |
| `tesla_software_updates` | Firmware version history |

### 🔍 Insights & Health (new in v1.3)

| Tool | Description |
|------|-------------|
| `tesla_annual_review` | Annual wrap-up: totals, monthly trend, extremes, YoY, share card |
| `tesla_period_insights` | This week/month vs previous equal-length period with highlights |
| `tesla_on_this_day` | "On this day" memories for past years (drives and charging) |
| `tesla_driving_heatmap` | Annual driving calendar heatmap (distance/trips, ASCII grid) |
| `tesla_sleep_quality` | Vehicle sleep quality score (sleep ratio, wakeups, tips) |
| `tesla_alerts` | Proactive alerts: low battery, charge stuck, vampire drain, parked days, TPMS |
| `tesla_parking_status` | Current parked/charging/driving status, parked duration and location |
| `tesla_fleet_overview` | Multi-car comparison overview (period/lifetime stats and rankings) |
| `tesla_records_book` | Hall of fame: lifetime or per-year driving and charging records |
| `tesla_data_quality` | Data quality audit: unclosed records, missing cost/samples/range/address, freshness |

### ⚡ Charging Deep Dive (new in v1.3)

| Tool | Description |
|------|-------------|
| `tesla_charging_curve` | Charging power curve by SOC with optional DC session comparison |
| `tesla_charging_habits` | Charging habit score (SOC band distribution, shallow cycling, DC share) |
| `tesla_charging_stability` | AC charging stability (voltage drop, current derate, sample gaps) |
| `tesla_charging_cost_report` | Cost report: flat/TOU/per-location tariff estimates vs recorded cost |
| `tesla_real_range` | Real-world full-charge range estimated by temperature band |

### 🧭 Trips & Footprint (new in v1.3)

| Tool | Description |
|------|-------------|
| `tesla_drive_detail` | Deep dive into one drive (speed/power/elevation/battery profile and events) |
| `tesla_route_compare` | Compare repeated routes (seasonality, latest vs average drift) |
| `tesla_trip_stitch` | Stitch drives separated by short stops into multi-leg trips |
| `tesla_city_footprint` | Cities/provinces/countries visited ("lit up" footprint) |

### 🚀 Trip Decisions & Fun (new in v1.5.1)

| Tool | Description |
|------|-------------|
| `tesla_trip_feasibility` | Can I make it: predicts arrival battery from your own consumption at similar temperature and speed, weather and elevation, and suggests a departure charge |
| `tesla_energy_breakdown` | Where the energy went: compares a drive with your history on the same route and splits out temperature, speed and elevation |
| `tesla_charger_ranking` | Fast-charger red/black list: power at equal battery level, plus price per kWh |
| `tesla_update_impact` | Consumption before and after software updates at matching temperatures |
| `generate_sale_report` | One-page condition report for selling the car, without VIN, addresses or trips |
| `tesla_achievement_wall` | 36 badges with rarity, unlock date and progress |
| `generate_track_poster` | Glowing PNG poster of a year's tracks, hiding the area around your two most visited places |
| `get_car_diary_material` | Material for a diary written by the car (tsundere, sarcastic or butler) |
| `generate_car_trivia` | Quiz built from your real data |

**Prompt templates**: clients that support MCP prompts offer daily briefing, road trip check, weekly review, car diary, car quiz and "why did this drive use so much".

**In-chat charts**: clients that support [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) (such as Claude web and desktop) show the heatmap, charging curve, achievement wall and charger ranking as interactive charts. Other clients get the same text output as before.

> With `AMAP_API_KEY`, `tesla_trip_feasibility` uses AMAP's real route and tolls; otherwise it estimates straight-line distance × 1.3. Elevation comes from Open-Meteo and is skipped when `WEATHER_PROVIDER` is `off` or `qweather`.

### 🎨 Share Cards (new in v1.3)

| Tool | Description |
|------|-------------|
| `generate_share_card` | Shareable drive/annual/monthly/charge/city/records card (Markdown or SVG, optional hide endpoint) |

---

## Quick Start

### Deploy on Synology NAS (Docker)

This service is designed to run alongside your existing TeslaMate installation.

**1. Add to your TeslaMate `docker-compose.yml`:**

All configuration is done via environment variables. Below is the **complete reference** with all available options:

```yaml
services:
  teslamate-mcp:
    image: ghcr.io/6547709/teslamate-mcp:latest
    container_name: teslamate-mcp
    restart: always
    ports:
      - "30002:8080"              # host:container
    environment:
      # ── TeslaMate Database (Required) ──────────────────────
      - TESLAMATE_DB_HOST=database      # PostgreSQL host (use 'database' on same docker network)
      - TESLAMATE_DB_PORT=5432          # PostgreSQL port
      - TESLAMATE_DB_USER=teslamate     # PostgreSQL user
      - TESLAMATE_DB_PASS=secret        # PostgreSQL password  ← CHANGE THIS
      - TESLAMATE_DB_NAME=teslamate     # Database name

      # ── Server Mode ────────────────────────────────────────
      - MCP_TRANSPORT=streamable-http   # stdio = CLI, streamable-http = container
      - HTTP_HOST=0.0.0.0              # Bind address (⚠️ put behind reverse proxy with auth)
      - HTTP_PORT=8080                 # HTTP port inside container
      # - MCP_DEBUG=false              # Set true for verbose logging

      # ── Database connection pool (v1.2.5) ─────────────────
      # - TESLA_DB_MAXCONN=8              # Pool max (default 8, scale with concurrency)
      # - TESLA_DB_MINCONN=2              # Pool min (default 2)
      # - TESLA_DB_POOL_RETRY_WINDOW_SEC=2.0  # Pool-exhaustion retry window
      # - TESLA_DB_POOL_RETRY_SLEEP_SEC=0.05  # Retry step

      # ── Timezone ───────────────────────────────────────────
      - TIMEZONE=Asia/Shanghai          # IANA timezone (e.g. Asia/Shanghai, America/Los_Angeles)

      # ── Units & Currency ───────────────────────────────────
      - USE_METRIC_UNITS=true           # true = km/°C/¥/Wh/km, false = mi/°F/$/Wh/mi
      - TESLA_ELECTRICITY_RATE_RMB=0.6  # Electricity price (RMB/kWh)
      # - TESLA_ELECTRICITY_RATE_USD=0.12  # Electricity price (USD/kWh, fallback)
      # - TESLA_GAS_PRICE=3.50          # Gas price (USD/gallon, for eco savings calc)
      # - TESLA_GAS_MPG=28              # ICEV fuel economy (MPG, for eco savings calc)

      # ── Vehicle (multi-car config) ────────────────────────
      # JSON format: key = TeslaMate car_id, value = {kwh, range_km}
      # All tools accept an optional car_id parameter. When TESLA_CAR_PARAMS
      # is set, it overrides the single-car defaults below.
      - TESLA_CAR_PARAMS={"1":{"kwh":78.4,"range_km":675},"2":{"kwh":82,"range_km":751}}
      #   ├─ car_id=1: Model 3 Performance (CN, refresh-2 / 2021.12): 78.4 kWh, 675 km CLTC
      #   └─ car_id=2: Model YL Long Range 6-seater (2025.08): 82.0 kWh, 751 km CLTC
      # For single-car deployments, the simpler vars below still work as fallback:
      # - TESLA_BATTERY_KWH=78.4          # Usable battery capacity (kWh, fallback)
      # - TESLA_BATTERY_RANGE_KM=675      # EPA range at 100% (km, fallback)
      - TESLA_CAR_ID=1                  # Default car ID (check TeslaMate dashboard)

      # ── TPMS Thresholds (Optional) ────────────────────────
      # - TESLA_TPMS_MIN_THRESHOLD=2.5  # Low pressure warning (bar)
      # - TESLA_TPMS_MAX_THRESHOLD=3.5  # High pressure warning (bar)

      # ── Vampire / Camping Thresholds (Optional) ───────────
      # - TESLA_VAMPIRE_MIN_HOURS=8     # Min parked interval to flag (hours)
      # - TESLA_VAMPIRE_MAX_HOURS=168   # Max parked interval (hours)
      # - TESLA_VAMPIRE_WEATHER_MAX=5   # Drain events with weather lookup (v1.2.3+)
      # - TESLA_CAMPING_KWH_PER_HOUR=0.8 # Camping threshold (kWh/h, 75 kWh ref)

      # ── Performance / Cache (v1.2.5) ───────────────────────
      # - TESLA_LIMIT_NARRATIVE=500       # Max drives returned by narrative
      # - TESLA_ROUTINE_CACHE_MAX=256     # Routine address cache cap
      # - TESLA_GEOCODE_CACHE_MAX=1000    # Persistent geocode cache cap
      # - TESLA_GEOCODE_CACHE_DEBOUNCE_SEC=1.0  # Disk-write debounce (v1.2.5)
      # - TESLA_MAX_LOOKBACK_DAYS=3650    # Unified max look-back days

      # ── Third-party APIs (Optional) ⚠️ PLACEHOLDERS — use YOUR OWN! ──
      # AMAP (高德): better Chinese-address geocoding for tesla_trip_cost
      #   Apply: https://lbs.amap.com -> Create app -> generate a "Web服务 / Web Service" key
      # - AMAP_API_KEY=xxx***                          # your AMAP Web-Service key
      # - TESLA_AMAP_TIMEOUT=8                          # optional, request timeout (s)
      # Weather: default is free Open-Meteo (no API key needed) and works out of the box
      # - WEATHER_PROVIDER=auto            # auto (default: QWeather if configured, else Open-Meteo) / open-meteo / qweather / off
      # - TESLA_OPEN_METEO_TIMEOUT=8       # optional, Open-Meteo request timeout (s)
      # Optional: QWeather (和风天气) — auto mode prefers it when configured
      #   Apply: https://dev.qweather.com -> Console -> create a project -> get API Key + dedicated Host
      #   Note: you MUST use your account's dedicated host (e.g. xxxx.re.qweatherapi.com);
      #         the legacy public devapi/api.qweather.com now returns 403.
      # - QWEATHER_API_KEY=xxx***                       # your QWeather API key
      # - QWEATHER_API_HOST=xxx***.re.qweatherapi.com   # your dedicated host
      # - TESLA_QWEATHER_TIMEOUT=8                       # optional, request timeout (s)
      # - TESLA_WEATHER_SAMPLE_MAX=60                    # optional, drives sampled by weather efficiency

      # ── Query Limits (Optional, set -1 for unlimited) ─────
      # - TESLA_LIMIT_DRIVES=500             # tesla_drives max rows
      # - TESLA_LIMIT_CHARGING=500           # tesla_charging_history max rows
      # - TESLA_LIMIT_TRIP_CATEGORIES=500    # tesla_trip_categories analyzed drives
      # - TESLA_LIMIT_BATTERY_HEALTH=60      # tesla_battery_health monthly snapshots
      # - TESLA_LIMIT_BATTERY_SAMPLES=30     # tesla_battery_health fallback samples
      # - TESLA_LIMIT_LOCATION_HISTORY=50    # tesla_location_history clusters
      # - TESLA_LIMIT_STATE_HISTORY=500      # tesla_state_history transitions
      # - TESLA_LIMIT_SOFTWARE_UPDATES=30    # tesla_software_updates records
      # - TESLA_LIMIT_CHARGING_BY_LOCATION=50  # tesla_charging_by_location locations
      # - TESLA_LIMIT_TPMS_HISTORY=60        # tesla_tpms_history records
      # - TESLA_LIMIT_VAMPIRE_DRAIN=50       # tesla_vampire_drain events

      # ── v1.3 Insight Limits & Thresholds (Optional) ────────
      # - TESLA_LIMIT_DRIVE_DETAIL_POINTS=200      # tesla_drive_detail downsampled points
      # - TESLA_LIMIT_CURVE_ROWS=2000              # tesla_charging_curve sample rows
      # - TESLA_LIMIT_SLEEP_STATES=2000            # tesla_sleep_quality state rows
      # - TESLA_LIMIT_CHARGING_STABILITY_ROWS=30000 # tesla_charging_stability sample rows
      # - TESLA_LIMIT_ROUTE_DRIVES=1000            # tesla_route_compare drive rows
      # - TESLA_LIMIT_TRIP_STITCH=1000             # tesla_trip_stitch input drives
      # - TESLA_LIMIT_LIFE_DRIVES=50000            # drives read by the achievement wall and similar tools
      # - TESLA_LIMIT_ENERGY_SAMPLES=10000         # drives read by the energy model
      # - TESLA_LIMIT_POSTER_POINTS=200000         # track poster sample points
      # - TESLA_ALERT_LOW_BATTERY_PCT=15           # tesla_alerts low battery threshold (%)
      # - TESLA_ALERT_VAMPIRE_PCT=5                # tesla_alerts single vampire drain threshold (%)
      # - TESLA_ALERT_CHARGE_STUCK_HOURS=24        # tesla_alerts unfinished charge threshold (hours)
      # - TESLA_ALERT_PARKED_DAYS=7                # tesla_alerts parked too long threshold (days)
      # - TESLA_SLEEP_GOOD_RATIO=70                # tesla_sleep_quality good sleep ratio threshold (%)
    depends_on:
      - database
```

> 💡 Commented-out variables (`#`) show default values. Uncomment and change only what you need.

#### 🔑 Third-party APIs (optional)

The features below require you to **apply for your own** API key / host. The `xxx***` values in the config are placeholders — **replace them with your own**. If left unset, the corresponding feature is disabled and everything else still works.

| Service | Enables | Required env vars | Apply at |
|---------|---------|-------------------|----------|
| **AMAP (高德)** | Chinese-address geocoding (more accurate `tesla_trip_cost`) | `AMAP_API_KEY` | [lbs.amap.com](https://lbs.amap.com) → Create app → **Web服务 / Web Service** key |
| **Open-Meteo (free default)** | `tesla_weather`, `tesla_efficiency_by_weather`, trip/vampire weather display | none required | No signup (free for non-commercial use; data credit [open-meteo.com](https://open-meteo.com/) shown in output) |
| **QWeather (和风天气, optional)** | Alternative real-time + historical weather provider | `QWEATHER_API_KEY` + `QWEATHER_API_HOST` | [dev.qweather.com](https://dev.qweather.com) → Console → create a project |

> ⚠️ **QWeather note:** since 2024 you must use your account's **dedicated API host** (e.g. `xxxx.re.qweatherapi.com`); the legacy public `devapi/api.qweather.com` now returns `403 Invalid Host`. The host may include or omit the scheme / trailing slash — it's normalised automatically.

**Battery capacity reference (China):**

| Year | Model | Version | Battery (kWh) | Range (km) | Note |
|------|-------|---------|--------------|------------|------|
| 2014-2016 | Model S | Early imported (60/75/85/90) | 60-90 | 280-440 | Early 18650 NCM |
| 2016-2018 | Model S/X | 100D series (imported) | 100.0 | 450-510 | Panasonic 18650 NCM |
| 2019.02 | Model 3 | Imported Performance / Long Range RWD | 75.0 | ~490 | Panasonic 2170 NCM |
| 2019.05 | Model 3 | Imported Standard Range+ | 52.0 | ~380 | Panasonic 2170 NCM |
| 2019.12 | Model 3 | China SR (first batch) | 52.5 | ~380 | CATL LFP / NCM |
| 2020.04 | Model 3 | China Long Range RWD | 75.0 | ~490 | LG NCM |
| 2021.01 | Model Y | China Long Range / Performance | 76.8/78.4 | 480-505 | LG NCM |
| 2021.07 | Model Y | China RWD (SR) | 60.0 | ~435 | CATL LFP |
| 2021.11 | Model 3 | China RWD (60 kWh) | 60.0 | ~439 | CATL LFP |
| 2022.03 | Model 3 | 2022 Performance (P) | 78.4 | ~507 | LG NCM |
| 2023.01 | Model S/X | New generation (Plaid/dual motor) | 100.0 | 520-620 | NCM (18650 improved) |
| 2023.09 | Model 3 | Refresh RWD / Long Range | 60/78.4 | 438-550 | LFP / NCM |
| 2024.04 | Model 3 | Refresh Performance (P) | 78.4 | ~480 | LG NCM |
| 2025.01 | Model 3+ | Refresh Long Range RWD | 78.4 | ~620 | NCM (new) |
| 2025.03 | Model Y L | Long Range 6-seater | 82.0 | ~580 | NCM |


**2. Start the container:**

```bash
docker-compose up -d teslamate-mcp
```

**3. Verify it's running:**

```bash
docker logs teslamate-mcp
```

You should see:
```
Uvicorn running on http://0.0.0.0:8080 (Press CTRL+C to quit)
```

---

### Configure MCP Client

#### OpenClaw

In your OpenClaw settings, add a new MCP server:

```json
{
  "mcpServers": {
    "teslamate": {
      "url": "http://192.168.10.200:30002/mcp"
    }
  }
}
```

#### Claude Code (`~/.claude/settings.json` or project `.mcp.json`)

```json
{
  "mcpServers": {
    "tesla": {
      "url": "http://192.168.10.200:30002/mcp"
    }
  }
}
```

> **Note:** If Claude Code is running on a different machine than your NAS, ensure port 30002 is accessible through your network.

---

---

## Architecture

Single-file Python server using **FastMCP**. All data comes directly from TeslaMate PostgreSQL (with optional AMAP for geocoding; weather uses free Open-Meteo by default, optionally QWeather):

```
┌─────────────┐     ┌──────────────┐     ┌───────────┐     ┌────────────┐
│  TeslaMate   │────▶│   Postgres   │────▶│ tesla.py  │────▶│ MCP Client │
│  (logger)    │     │  (TeslaMate) │     │(HTTP/:8080)│     │(OpenClaw,   │
└─────────────┘     └──────────────┘     └───────────┘     │ Claude Code)│
                                                            └────────────┘
```

**How it works:**
- All data is read directly from TeslaMate's PostgreSQL database
- No Tesla Owner API, no separate Tesla Developer account, no API tokens required

---

## GitHub Actions

Docker images are built and pushed to GitHub Container Registry on each version tag:

```bash
# Tag a release
git tag v0.1.0
git push origin v0.1.0
```

```bash
# Tag a release
git tag v1.2.4
git push origin v1.2.4
```

Image tags:

| Tag | Purpose |
|---|---|
| `ghcr.io/6547709/teslamate-mcp:latest` | Always points to the most recent release (currently v1.2.4) |
| `ghcr.io/6547709/teslamate-mcp:v1.2.4` | Lock to the current version |
| `ghcr.io/6547709/teslamate-mcp:1.2` | Track the 1.2.x minor line |
| `ghcr.io/6547709/teslamate-mcp:sha-<commit>` | Immutable commit reference |

Multi-arch: `linux/amd64` + `linux/arm64` (Docker buildx).

---

## Limitations

- **Single vehicle** — queries use a configurable `car_id`
- **Imperial units by default** — set `USE_METRIC_UNITS=true` for metric
- **Estimated energy** — kWh is estimated from ideal range deltas (~90-95% accuracy)

---

## Acknowledgments

This project is a fork of [loddev/mcp-teslamate-fleet](https://github.com/lodordev/mcp-teslamate-fleet) by [@lodordev](https://github.com/lodordev). The original project provided the foundation for Tesla MCP integration. This fork removes command functionality for security, uses TeslaMate database as the sole data source, and adds enhanced analytics features.

Built with [FastMCP](https://github.com/jlowin/fastmcp) and [TeslaMate](https://github.com/teslamate-org/teslamate).

---

## License

MIT
