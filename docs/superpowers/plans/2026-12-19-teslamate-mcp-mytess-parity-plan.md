# TeslaMate MCP — Mytess 功能对齐实施计划（v1.3.0）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `tesla.py` 中新增 19 个只读 MCP 工具（总数 38 → 57），对齐 Mytess 的年度回顾、热力图、充电曲线、睡眠质量、健康巡检、名人堂、足迹、成本等洞察能力，并发布 v1.3.0。

**Architecture:** 延续单文件 FastMCP 架构：每个工具是薄 `@mcp.tool()` async 包装 + `_..._compute`/`_..._data` 内部函数；纯计算逻辑抽成可单测的模块级函数；共享 `_query_async` / `_cached_result` / `_vkey` / `_get_car_config` / 单位格式化与 `USER_TZ` 半开日期边界。所有新 SQL 带唯一注释标记 `/* v13:<name> */`，`test_all.py` 的 `_fake_query` 按标记返回固定行，无需真实 PostgreSQL。

**Tech Stack:** Python ≥3.10，标准库（json、datetime、hashlib、math），现有 psycopg2 / FastMCP / httpx 依赖，无新依赖。

**Spec:** `docs/superpowers/specs/2026-12-19-teslamate-mcp-mytess-parity-design.md`（实现前必须先读完；本计划的输出字段、边界与降级规则以 spec 为准）

## Global Constraints

- 只读：不写库、不做车辆控制；不改现有 38 个工具的输出语义与缓存键。
- Python ≥3.10；不新增第三方依赖；不要求配置 AMAP / QWeather。
- 所有新工具用 `@mcp.tool()` + async；`car_id: int | None = None` 用 `_effective_car_id(car_id)`。
- 日期范围一律 `USER_TZ` 本地边界转 UTC 半开区间 `[start, end)`；SQL 按本地日/月/年分组用 `(col AT TIME ZONE 'UTC') AT TIME ZONE %s` 模式。
- 预算能量统一用 `(start_ideal_range_km - end_ideal_range_km) * kwh_per_km`，缺端点返回 `None` 并计数，不得当 0。
- 新缓存键一律 `_vkey("<prefix>", ...)`，不得出现裸字符串前缀；重计算走 `_cached_result`。
- 新行数上限用 `TESLA_LIMIT_*` / `TESLA_ALERT_*` / `TESLA_SLEEP_*` 环境变量，值取自 spec「新增配置与上限」，集中写在 `# -- Query limits` 段。
- JSON 输出数值统一公制（km、°C、kWh、Wh/km）；只有 Markdown / SVG 展示文本按 `USE_METRIC_UNITS` 用 `_format_*` 渲染。
- 参数非法返回 `"❌ ..."`；无数据返回非空友好字符串/JSON；DB 连接/查询错误与现有工具一致向上传播。
- 新 SQL 必须带唯一 `/* v13:<name> */` 注释；新测试放在 `test_all.py` 的新函数 `test_v13_features()`，由 `main()` 在 `test_unit()` 后调用。
- 每个任务结束 `python3 test_all.py` 必须 exit 0 后再 `git add` + `git commit`（提交信息按任务末尾给出）。
- 最低 schema 基线：当前标准 TeslaMate schema；仅 `charges` 缺失/为空与 `positions.battery_heater` 缺失需显式降级（见 spec §5）。

## Review Focus

- 理想续航字段为 NULL 的行程：必须排除并计入 `excluded_drives`，不能被当作 0 kWh 污染平均值（real_range / route_compare / annual_review / trip_stitch / drive_detail）。
- 本地时区跨日/跨月/跨年边界（含 `TIMEZONE=Asia/Shanghai` 的 UTC+8）：日分组、年度窗口、去年同比、`on_this_day` 的 2 月 29 日不能错位或崩溃。
- `charges` 无数据或会话采样 <2 行：curve / habits / stability 必须返回 `per_sample_telemetry_available: false` 或按缺省字段降级，不能除零或抛异常。
- 零值分母：`distance=0`、上期值=0、`kwh_per_km=0`（未配置车辆参数）、空数据列表不得触发 `ZeroDivisionError`，对应字段为 `null`。
- `USE_METRIC_UNITS=false`（英制）与 `hide_endpoint=True`：英制只影响分享卡 Markdown/SVG 文本，JSON 数值保持公制；隐藏终点时卡片文本不得出现终点名称/坐标。

---

### Task 1: 修复 `test_all.py` 既有 5 处陈旧断言，恢复基线全绿

**Files:**
- Modify: `test_all.py:656-674`（broken-connection 与 narrative 断言）、`test_all.py:736-750`（achievement 断言）
- Test: `test_all.py`

**Interfaces:**
- Consumes: `test_all._REAL_QUERY`、`tesla._narrative_compute`、`tesla._achievements_compute`
- Produces: 基线 `python3 test_all.py` exit 0

- [ ] **Step 1: 修复 broken-connection 断言**：把 `inspect.getsource(tesla._query)` 改为 `inspect.getsource(_REAL_QUERY)`，断言内容不变。
- [ ] **Step 2: 修复 narrative 三条断言**：用 `nar_src = inspect.getsource(tesla.generate_travel_narrative_context) + inspect.getsource(tesla._narrative_compute)` 拼接后断言 `MAX_LOOKBACK_DAYS` / `"time window too large"` / `LIMIT_NARRATIVE` / `"Timeline truncated at"`。
- [ ] **Step 3: 修复 achievement 断言**：`ach_src = inspect.getsource(tesla._achievements_compute)` 替换原 `inspect.getsource(tesla.check_driving_achievements)`（`check_driving_achievements validates days` 那条若仍成立保留 wrapper 检查）。
- [ ] **Step 4: 运行验证**：`python3 test_all.py; echo EXIT=$?` 期望 `RESULT: ... 0 failed` 且 `EXIT=0`。（不改任何产品代码。）
- [ ] **Step 5: Commit**

```bash
git add test_all.py
git commit -m "test: fix stale wrapper-era assertions so baseline suite passes"
```

---

### Task 2: 新增配置上限与共享纯函数

**Files:**
- Modify: `tesla.py` `# -- Query limits`（约 L562-583）、helpers 区（`# -- Timezone helpers` 附近，约 L595）
- Test: `test_all.py`（新增 `test_v13_features()` 并在 `main()` 调用）

**Interfaces:**
- Produces（常量）：`LIMIT_DRIVE_DETAIL_POINTS=200`, `LIMIT_CURVE_ROWS=2000`, `LIMIT_SLEEP_STATES=2000`, `LIMIT_CHARGING_STABILITY_ROWS=5000`, `LIMIT_ROUTE_DRIVES=1000`, `LIMIT_TRIP_STITCH=1000`, `ALERT_LOW_BATTERY_PCT=15`, `ALERT_VAMPIRE_PCT=5`, `ALERT_CHARGE_STUCK_HOURS=24`, `ALERT_PARKED_DAYS=7`, `SLEEP_GOOD_RATIO=70`（env 名称严格按 spec 表）。
- Produces（函数）：
  - `_year_bounds_tz(year: int) -> tuple[datetime, datetime]`：`USER_TZ` 的 `[Jan 1, next Jan 1)` 转 UTC；当前年时 end 取 `min(end, _utcnow())`。
  - `_drive_kwh(row: dict, kwh_per_km: float) -> float | None`
  - `_sample_points(rows: list[dict], key_time: str, max_points: int) -> list[dict]`：`len<=max_points` 返回原列表副本；否则等距取含首尾的 `max_points` 个。
  - `_parse_peak_hours(spec: str) -> list[tuple[int, int]]`：解析分钟区间，支持逗号多段与跨天（`"22:00-08:00"` → `[(1320,1440),(0,480)]`），非法抛 `ValueError`。
  - `_is_peak_time(local_dt: datetime, ranges: list[tuple[int, int]]) -> bool`
  - `_escape_xml(text: str) -> str`

- [ ] **Step 1: 写测试**（`test_v13_features()` 中）：断言常量默认值与 int 类型；`_drive_kwh({"start_ideal_range_km": 400, "end_ideal_range_km": 350}, 0.15) == 7.5`、缺一端为 `None`；`_sample_points` 10→5 保留首尾；`_parse_peak_hours("08:00-22:00") == [(480,1320)]`、`"22:00-08:00"` 跨天、非法 `"25:00-01:00"` 抛 `ValueError`；`_is_peak_time` 边界（08:00 算峰、22:00 不算）；`_escape_xml("<a>&\"b\"") == "&lt;a&gt;&amp;&quot;b&quot;"`；`_year_bounds_tz(2025)` 起点为 `2024-12-31T16:00:00+00:00`（Asia/Shanghai）且时长 365 天（2024 为 366）。
- [ ] **Step 2: 运行** `python3 test_all.py 2>&1 | tail -30` → 期望出现 FAIL/AttributeError（尚未实现）。
- [ ] **Step 3: 实现** 上述常量与函数于 `tesla.py` 对应位置；在 `test_all.main()` 中 `test_unit()` 后加 `test_v13_features()`。
- [ ] **Step 4: 运行** `python3 test_all.py` → exit 0。
- [ ] **Step 5: Commit** `git add tesla.py test_all.py && git commit -m "feat: add v1.3 shared limits and pure helpers"`

---

### Task 3: `tesla_annual_review`

**Files:** Modify `tesla.py`（新 section `# -- v1.3 Insight Tools`，插在 `# -- Entry point` 之前）、`test_all.py`（fake + tests）

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_annual_review(year: int | None = None, car_id: int | None = None) -> str`；内部 `_annual_review_compute(car_id: int, year: int) -> str`
- SQL markers: `/* v13:annual_drives */`, `/* v13:annual_charging */`, `/* v13:annual_top_dest */`, `/* v13:annual_extremes */`, `/* v13:annual_prev */`
- 输出字段见 spec「1. tesla_annual_review」；缓存 `_vkey("annual_review", car, year)`，历史年 86400s / 当前年 300s。

- [ ] **Step 1: 测试**：在 `_fake_query` 顶部加 5 个 marker 分支返回 spec 形态行（含 `monthly` 行列表）。在 `test_v13_features()` 加 async 调用断言：JSON 可解析、`year==2025`、`summary.total_km`、`monthly` 长 12、`share_card_markdown` 含年度标题；非法年份 `tesla_annual_review(year=1999)` 返回以 `❌` 开头；`timezone` 断言 `_year_bounds_tz` 用于 SQL 参数（检查 `_annual_review_compute` 源码含 `_year_bounds_tz`）。
- [ ] **Step 2: 运行** 期望 FAIL。
- [ ] **Step 3: 实现**：`year=None` 取 `_utcnow().astimezone(USER_TZ).year`；校验 2000–2100；5 条 SQL 按 spec 聚合；energy 用 `_drive_kwh` 逐行累加并记录 `excluded_drives`；缺数据返回 JSON `{"year": y, "note": "..."}`；生成 `share_card_markdown`（距离/温度用 `_format_distance`/`_format_temp`，遵循 `USE_METRIC_UNITS`）。
- [ ] **Step 4: 运行** `python3 test_all.py` → exit 0。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_annual_review tool"`

---

### Task 4: `tesla_driving_heatmap`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_driving_heatmap(year: int | None = None, metric: str = "distance", car_id: int | None = None) -> str`；纯函数 `_calc_streaks(active_dates: list[date], today: date) -> dict`（返回 `{"longest": {"start": str|None, "end": str|None, "days": int}, "current": int}`）与 `_heatmap_level(value: float, thresholds: tuple[float, ...]) -> int`（0–4）。
- SQL marker: `/* v13:heatmap_daily */`（按本地日聚合返回 `local_date, distance, trips, duration_min, range_delta`）。
- 输出字段见 spec「2. tesla_driving_heatmap」；缓存 `_vkey("heatmap", car, year, metric)`，历史年 86400 / 当前年 300。

- [ ] **Step 1: 测试**：纯函数断言：连续 3 天 streak=3、断档重置、current streak 截止昨天仍计入；level 分档边界。fake 分支返回 3 天行；async 调用断言 JSON 含 `grid_lines`（长度 53 或 54）、`active_days==3`、`metric` 校验：`metric="bogus"` → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现**：`metric` 白名单校验；SQL 按 `(start_date AT TIME ZONE 'UTC') AT TIME ZONE %s` 本地日分组，energy 需用 `kwh_per_km`（取该车配置）；Python 补全整年日期、分位数分档、53 周网格（周一起始，字符 `·▁▃▅▇`）。空数据返回友好 JSON。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_driving_heatmap tool"`

---

### Task 5: `tesla_charging_curve` + `tesla_charges` 行内显示 ID

**Files:** Modify `tesla.py`（新工具 + `tesla_charges` 输出行）、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_charging_curve(charge_id: int | None = None, compare_count: int = 0, car_id: int | None = None) -> str`；纯函数 `_analyze_charging_curve(rows: list[dict], meta: dict) -> dict`（spec 字段：`is_dc, peak_power_kw, avg_power_kw, taper_soc, time_10_80_min, curve, per_sample_telemetry_available`）。
- SQL markers: `/* v13:curve_meta */`, `/* v13:curve_samples */`, `/* v13:curve_dc_ids */`
- 缓存 `_vkey("chg_curve", car, charge_id, compare_count)`：目标会话为最近一次 300s，否则 86400s。
- `tesla_charges` 每行前缀加 `#{session_id}`（原字段保留）。

- [ ] **Step 1: 测试**：`_analyze_charging_curve` 用 3 条合成采样（SOC 20/50/80，功率 150/120/40）断言 `peak_power_kw==150`、`taper_soc==80`、`curve` 非空；`rows=[]` 返回 `per_sample_telemetry_available: false`；`compare_count=6` / `-1` → `❌`。fake 分支提供 meta + samples；async 断言 JSON 含 `curve` 与 `comparison`。`tesla_charges` 输出含 `#1`（fake 返回 `session_id=1`）。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现**：查询 `charging_processes`（含 geofence/address 名称）；采样 SQL 加 `LIMIT {LIMIT_CURVE_ROWS}`；`charges` 表 `psycopg2.Error` 且 `pgcode in ("42P01","42703")` 时返回 `per_sample_telemetry_available: false` JSON；`compare_count` 选最近 N 条 DC 会话并复用分析函数；修改 `tesla_charges` 行格式加 `#{r.get('session_id')}`。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_charging_curve tool with DC comparison"`

---

### Task 6: `tesla_real_range`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_real_range(days: int = 30, car_id: int | None = None) -> str`；纯函数 `_calc_real_range(rows: list[dict], car_cfg: dict) -> dict`（`avg_wh_per_km, estimated_full_range_km, achievement_rate_pct, by_temperature, sample_km, sample_trips, excluded_drives, insufficient_data`）。
- SQL marker: `/* v13:real_range_drives */`
- 缓存 `_vkey("real_range", car, days)` TTL 600s。

- [ ] **Step 1: 测试**：纯函数：(a) 两条有效行程（100km 均耗 180Wh/km，car_cfg 75kWh/525km）→ `estimated_full_range_km≈416.7`、`achievement_rate_pct≈79.4`；(b) 含 NULL range 行 → `excluded_drives==1` 且不影响均值；(c) `car_cfg={"kwh":0,...}` → range/rate 为 `None` 不除零；(d) 空 rows → `insufficient_data: True`；温度分桶键存在。async：`days=0` → `❌`；fake 行返回 JSON。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「4」：`_validate_days`、`_cutoff_from_days`/日期参数、`_drive_kwh`、温度桶 `<0/0-10/10-20/20-30/>30/unknown`。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_real_range tool"`

---

### Task 7: `tesla_sleep_quality`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_sleep_quality(days: int = 7, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str`；纯函数 `_calc_sleep_quality(state_rows: list[dict], start: datetime, end: datetime) -> dict`（`summary{sleep_ratio_pct, asleep_hours, online_hours, offline_hours, wake_events, longest_asleep_hours, score, grade}, per_day[], tips[]`）。
- SQL marker: `/* v13:sleep_states */`，上限 `LIMIT_SLEEP_STATES`。
- 缓存 `_vkey("sleep_quality", car, start_iso, end_iso)` TTL 300s。

- [ ] **Step 1: 测试**：纯函数：4 段状态（asleep 4h → online 1h → asleep 6h → offline 2h）断言 `wake_events==1`、`longest_asleep_hours` 合并为 6h 或按连续段计算（明确：6h）、`sleep_ratio_pct` 数值、`per_day` 按 USER_TZ 日期归并；未结束区间用传入 `end` 裁剪；空 rows → 友好 summary（ratio None）。`days=-1` → `❌`；`start_date > end_date` 返回 `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「5」：窗口重叠 SQL、裁剪、本地日累计、分数公式与 grade 阈值 `SLEEP_GOOD_RATIO`、tips 规则。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_sleep_quality tool"`

---

### Task 8: `tesla_alerts`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_alerts(car_id: int | None = None) -> str`；纯函数 `_calc_tpms_alerts(tpms: dict) -> list[dict]`、`_sort_alerts(alerts: list[dict]) -> list[dict]`（critical→warning→info）。
- SQL markers: `/* v13:alerts_latest */`, `/* v13:alerts_active_charge */`, `/* v13:alerts_last_drive */`, `/* v13:alerts_vampire */`（vampire 复用 `_VAMPIRE_EVENTS_CTE`/`_VAMPIRE_ORDERED_CTE`）。
- 输出 JSON 字段见 spec「6」；缓存 `_vkey("alerts", car)` TTL 300s。

- [ ] **Step 1: 测试**：`_sort_alerts` 顺序断言；TPMS 低于 `TPMS_MIN` 或偏差 > `TPMS_WARN_DELTA` 生成 warning，四轮正常返回 `[]`。async：fake 返回低电量 8% + 一例驻车掉电 → JSON `ok:false`、`counts.critical>=1`、alerts 按级别排序；全正常 fake → `ok:true, alerts:[]`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「6」：最新 position/active charge/last drive/近期 states + vampire CTE；避免对缺失行崩溃；alerts `code` 至少含 `tpms_low`, `tpms_mismatch`, `battery_low`, `charge_stuck`, `vampire_drain`, `parked_long`。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_alerts health check tool"`

---

### Task 9: `tesla_records_book` + 抽取 `_longest_single_charge_data`

**Files:** Modify `tesla.py`（重构 `_longest_single_charge_compute` 附近 + 新工具）、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_records_book(year: int | None = None, car_id: int | None = None) -> str`；`async def _longest_single_charge_data(car_id: int) -> dict | None`（返回原 `_longest_single_charge_compute` 的 result dict，找不到返回 `None`；原工具 `get_longest_trip_on_single_charge` 调用它并保持原 JSON 字段和 error 文案）。
- SQL markers: `/* v13:records_drive_extremes */`, `/* v13:records_daily_max */`, `/* v13:records_elevation */`, `/* v13:records_temp_extremes */`, `/* v13:records_charge_extremes */`, `/* v13:records_daily_charges */`
- 缓存 `_vkey("records_book", car, year)` TTL 3600s。

- [ ] **Step 1: 测试**：既有 `get_longest_trip_on_single_charge` 输出回归（含 `record_distance_km`）；fake 各 marker 行；async 断言 `records` 含 id `longest_drive`、`top_speed`、`longest_single_charge` 等且 `value` 正确；`year=1999` → `❌`；无数据时 `records` 缺项或 `value:null` 不崩。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现**：抽取 `_longest_single_charge_data` 并让旧工具复用（保持 wrapper 与缓存键不变）；records 依次查 9 类记录（单个 SQL 失败/空返回 None 即跳过）；`year` 用 `_year_bounds_tz` 过滤（在 SQL 参数加窗口条件或全时段窗口）；输出 JSON 按 spec「7」。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_records_book and extract reusable single-charge record data"`

---

### Task 10: `tesla_drive_detail` + `tesla_drives` 行内显示 ID

**Files:** Modify `tesla.py`（新工具 + `tesla_drives` select/输出行）、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_drive_detail(drive_id: int | None = None, car_id: int | None = None) -> str`；纯函数 `_analyze_drive_positions(rows: list[dict], drive: dict, kwh_per_km: float, max_points: int) -> dict`（`points, elevation_gain_m, elevation_loss_m, hard_brake_events, hard_accel_events, max_regen_kw, regen_sample_count, energy_estimated_kwh, wh_per_km, battery_drop_pct, sampling_note`）。
- SQL markers: `/* v13:drive_meta */`, `/* v13:drive_positions */`, 可选 `/* v13:drive_battery_heater */`
- 缓存 `_vkey("drive_detail", car, drive_id)`：`drive_id=None` 时 TTL 300s，否则 3600s。
- `tesla_drives` SQL 增选 `d.id AS drive_id`，输出行前缀 `#{drive_id}`（不删字段）。

- [ ] **Step 1: 测试**：纯函数：合成 6 个 positions（含 elevation 100→160、speed 100→70 在 5s 内、power -30）断言 `elevation_gain_m==60`、`hard_brake_events` 至少 1、`max_regen_kw==30`；相邻样本 dt>10s 不产生急刹事件；`_sample_points` 点数受限；NULL range → `energy_estimated_kwh is None` 不除零。async：fake 缺失 drive → `❌`；正常返回 JSON 且 `points` 非空；`tesla_drives` 输出含 `#` 与 drive id。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「8」：drive 定位（按 id 或最新已完成）、positions 查询与 `_sample_points` 降采样、可选 battery_heater 查询用 try/except 忽略列缺失、事件启发式（dt≤10s）；修改 `tesla_drives` select/格式。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_drive_detail telemetry analysis"`

---

### Task 11: `tesla_city_footprint`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_city_footprint(car_id: int | None = None, limit: int = 100) -> str`；SQL marker `/* v13:city_footprint */`（drives 起点+终点 UNION ALL charging_processes 地址，JOIN addresses 过滤 car_id）；输出 `totals{cities, states, countries}, cities[], capped`。
- 缓存 `_vkey("city_footprint", car)` TTL 3600s。

- [ ] **Step 1: 测试**：fake 返回 3 行（上海/北京/杭州，州/国字段含空值）→ 断言 `totals.cities==3`、空州不计入 states 数；`limit=0` → `❌`；全部 city 为 NULL → 返回含 "reverse geocod" 提示的 JSON。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「9」，limit 校验 1–1000，`_limit_sql(limit)` 或 SQL LIMIT。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_city_footprint tool"`

---

### Task 12: `tesla_charging_habits`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_charging_habits(days: int = 90, car_id: int | None = None) -> str`；纯函数 `_calc_charging_habits(hourly_rows: list[dict], sessions: list[dict], dc_map: dict, days: int) -> dict`（`soc_distribution, charging_stats, fast_charge_ratio_pct, score, grade, factors, tips`）。
- SQL markers: `/* v13:habits_hourly_soc */`, `/* v13:habits_sessions */`, `/* v13:habits_dc */`（`charges` 表异常/空降级 `fast_charge_ratio_pct: null`）。
- 缓存 `_vkey("charging_habits", car, days)` TTL 1800s。

- [ ] **Step 1: 测试**：纯函数：(a) 24 个每小时样本全 90% → `high_pct` 高、`score<100` 且 factors 非空；(b) 全 50% → `healthy_pct` 高、扣分少；(c) 空数据不除零，`soc_distribution` 各 pct 为 None/0；(d) 会话含 start ≤10 与 end ≥98 统计正确；`days=0` → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「10」：小时降采样 SQL、会话查询、DC 聚合（`charges` 异常/空则 `dc_map={}`）、评分扣分规则、tips 生成。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_charging_habits tool"`

---

### Task 13: `tesla_charging_stability`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_charging_stability(days: int = 90, car_id: int | None = None) -> str`；纯函数 `_analyze_ac_stability(session_meta: dict, rows: list[dict]) -> dict`（`voltage_avg_v, voltage_min_v, voltage_drop_pct, current_derate_events, gaps, stability_score, issues`）。
- SQL markers: `/* v13:stability_sessions */`, `/* v13:stability_samples */`（限 `LIMIT_CHARGING_STABILITY_ROWS`）。
- 缓存 `_vkey("charging_stability", car, days)` TTL 3600s。

- [ ] **Step 1: 测试**：纯函数：(a) 6 个样本电压 230→220 断言 `voltage_drop_pct` 约 4.35、分数下降；(b) 相邻样本间隔 30 分钟出现 gap、`issues` 非空；(c) 电流 16A→10A 并持续 → `current_derate_events>=1`；(d) 单样本不除零、空 rows 返回 score None。async：fake 空 samples → `per_sample_telemetry_available:false`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「11」：仅取 `fast_charger_present IS NOT TRUE` 的采样分组；中位数基线电压；gap 阈值 `max(10min, 3×median_interval)`；排序按 score 升序，返回前 20 个 sessions + summary。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_charging_stability tool"`

---

### Task 14: `tesla_route_compare`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_route_compare(min_trips: int = 3, days: int | None = None, limit: int = 10, car_id: int | None = None) -> str`；纯函数 `_calc_route_compare(rows: list[dict], kwh_per_km: float, min_trips: int, limit: int) -> dict`（`routes[{from,to,trips,avg_distance_km,avg_duration_min,avg_wh_per_km,best_wh_per_km,worst_wh_per_km,spread_pct,by_season,winter_vs_summer_pct,latest_vs_avg_pct}]`）。
- SQL marker: `/* v13:route_compare */`（上限 `LIMIT_ROUTE_DRIVES`，返回 drive 明细含 start/end address id 与 display_name）。
- 缓存 `_vkey("route_compare", car, min_trips, days, limit)` TTL 3600s。

- [ ] **Step 1: 测试**：纯函数：同一路线 4 次（冬季 200Wh/km ×2、夏季 150 ×2）→ `trips==4`、`by_season` 有冬夏、`winter_vs_summer_pct≈33.3`；路线只有 2 次且 `min_trips=3` 被排除；部分行 range NULL 不计入平均；参数越界 `min_trips=1`/`101`、`limit=0`、`days=0` → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「12」：SQL 取窗口内按 `(start_address_id, end_address_id)` 分组 trips≥min_trips 的记录（可用窗口函数或 Python 过滤后再截 top）；`_drive_kwh`；季节按本地月份；输出 JSON。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_route_compare tool"`

---

### Task 15: `tesla_period_insights`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_period_insights(period: str = "week", car_id: int | None = None) -> str`；纯函数 `_calc_period_deltas(current: dict, previous: dict) -> tuple[dict, list[str]]`（deltas 每项 `{current, previous, change_pct, direction}`，highlights 最多 3 条中文）。
- SQL markers: `/* v13:insights_drives */`, `/* v13:insights_charging */`, `/* v13:insights_vampire */`（FILTER 同时查两个等长窗口）。
- 缓存 `_vkey("period_insights", car, period, current_start_iso)` TTL 300s。

- [ ] **Step 1: 测试**：纯函数：previous.km=100/current.km=150 → `change_pct==50.0, direction=="up"`；previous=0/current=20 → `change_pct is None, direction=="up"`；均 0 → `"flat"`；highlights 非空。窗口计算：在固定 `_utcnow` monkeypatch 下（周一/周三/跨月）断言 current 起点为本地周一/月初、两窗口等长。非法 `period="day"` → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「13」：week=本地周一 00:00 至今，month=本地月首 00:00 至今；previous 为同长度紧邻窗口（`prev_start = current_start - length`，`prev_end = current_start`）；drives/charging/vampire 汇总，drive_kwh 用 `_drive_kwh`；cost 为 0 且 kwh>0 时给 `cost_estimated` 标记；输出 JSON。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_period_insights tool"`

---

### Task 16: `tesla_parking_status`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_parking_status(car_id: int | None = None) -> str`；纯函数 `_classify_parking(latest_pos: dict, last_drive: dict | None, active_charge: dict | None, vehicle_state: str | None, now: datetime) -> dict`（`status, parked_since, parked_minutes, parked_hours, is_charging` 等）。
- SQL markers: `/* v13:parking_position */`, `/* v13:parking_last_drive */`, `/* v13:parking_active_charge */`, `/* v13:parking_state */`
- 缓存 `_vkey("parking_status", car)` TTL 60s。

- [ ] **Step 1: 测试**：纯函数：(a) 最新 position speed=0、last_drive end 2h 前 → `status=="parked"`, `parked_hours≈2.0`；(b) speed=50 → `status=="driving"`；(c) active_charge 存在 → `status=="charging"`, `is_charging True`；(d) last_drive None → `parked_minutes is None`；(e) position 时间超过合理窗口 → 标记 stale（字段 `position_age_sec`），不崩。async：无 position 返回友好提示 JSON。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「14」：查询四条 SQL、`_find_nearby_geofence` 放 `asyncio.to_thread` 且 try/except 同 `tesla_live`、范围估算同 `tesla_live`、输出含 `note`。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_parking_status tool"`

---

### Task 17: `tesla_fleet_overview`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_fleet_overview(days: int = 30) -> str`；输出 `period_days, car_count, cars[], rankings{}`；逐车统计函数 `_fleet_car_stats(car: dict, cutoff: datetime, end: datetime) -> dict`。
- SQL markers: `/* v13:fleet_cars */`, `/* v13:fleet_period_drives */`, `/* v13:fleet_period_charging */`, `/* v13:fleet_lifetime */`, `/* v13:fleet_latest_pos */`
- 缓存 `_vkey("fleet_overview", days)` TTL 600s。

- [ ] **Step 1: 测试**：fake 两辆车（id 1/2，各带不同 `_get_car_config` 或同一默认）→ 断言 `car_count==2`、每车有 `period`/`lifetime`、rankings 选出 km 最大车；单辆车正常；`days=0`/`999999` → `❌`；某车 driven 数据为空时该车字段为 0/null 不崩。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「15」：查全车、逐车窗口内 drives（range delta 乘该车 `_get_car_config(cid)["kwh_per_km"]`）、charging、lifetime、最新 position；cost/km、wh/km 分母保护；rankings 只含非空项。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_fleet_overview multi-car comparison"`

---

### Task 18: `tesla_on_this_day`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_on_this_day(years_back: int = 10, car_id: int | None = None) -> str`；纯函数 `_on_this_day_years(today: date, years_back: int) -> list[int]`（降序年份，2/29 时跳过非闰年）。
- SQL markers: `/* v13:on_this_day_drives */`, `/* v13:on_this_day_charges */`
- 缓存 `_vkey("on_this_day", car, mm_dd, years_back)` TTL 3600s。

- [ ] **Step 1: 测试**：纯函数：`_on_this_day_years(date(2028,2,29), 5)` 只返回闰年历史年份 `[2024]`（2028 为当年不查，2027/2026/2025/2023 非闰年跳过）；普通 `date(2026,12,19)` + `years_back=10` 返回 10 个降序年份。async：fake 某年有行程/充电 → `has_memory True`、item 字段正确；fake 无数据 → `has_memory False, items []`；`years_back=0/51` → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「16」：`today_local = _utcnow().astimezone(USER_TZ)`；对每个历史年份构造本地日 `[start,end)` UTC；查询 drives/charging 并汇总；输出 JSON。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_on_this_day memory tool"`

---

### Task 19: `tesla_charging_cost_report`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_charging_cost_report(days: int = 90, start_date: str | None = None, end_date: str | None = None, electricity_price: float | None = None, peak_price: float | None = None, off_peak_price: float | None = None, peak_hours: str = "08:00-22:00", location_rates_json: str | None = None, car_id: int | None = None) -> str`；纯函数 `_parse_location_rates(raw: str | None) -> dict`、`_calc_charging_costs(rows: list[dict], params: dict) -> dict`（`summary, by_location, by_month, notes`）。
- SQL marker: `/* v13:cost_report_sessions */`
- 缓存 `_vkey("charging_cost_report", car, start_iso, end_iso, electricity_price, peak_price, off_peak_price, peak_hours, location_rates_json or "")` TTL 900s。

- [ ] **Step 1: 测试**：`_parse_location_rates(None)=={}`、`'{"Home": 0.3}'`、`'{"Home": {"peak": 1.2, "off_peak": 0.4}}'`，非法 JSON/负数/未知字段抛 `ValueError` 并返回 `❌`。`_calc_charging_costs`：flat 价、峰谷按开始小时（08:00 峰、23:00 谷）、location 覆盖优先；recorded cost 有值同时给出；跨天 `peak_hours="22:00-08:00"` 正确。非法 `peak_hours` → `❌`；`electricity_price<=0` → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「18」：聚合 SQL + Python 计算、费率优先级、按地点/月汇总、`markdown_table` 可选、notes 注明分时近似口径。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_charging_cost_report tool"`

---

### Task 20: `tesla_trip_stitch`

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Produces: `@mcp.tool() async def tesla_trip_stitch(days: int = 30, max_stop_min: int = 120, min_distance_km: float = 0.0, limit: int = 20, car_id: int | None = None) -> str`；纯函数 `_stitch_trips(drives: list[dict], max_stop_min: int, min_distance_km: float, kwh_per_km: float) -> list[dict]`（`start_time, end_time, drive_count, stop_count, total_distance_km, total_duration_min, total_elapsed_min, estimated_kwh, avg_wh_per_km, excluded_drives, avg_outside_temp_c, waypoints, stops, date`）。
- SQL marker: `/* v13:trip_stitch_drives */`（上限 `LIMIT_TRIP_STITCH`，过滤 `end_date IS NOT NULL`）。
- 缓存 `_vkey("trip_stitch", car, days, max_stop_min, min_distance_km, limit)` TTL 600s。

- [ ] **Step 1: 测试**：纯函数：3 个 drive（间隔 30min、90min、180min，`max_stop_min=120`）→ 分成 2 个 trip，第一个 `drive_count==2, stop_count==1`、stops 含 stay_min=30；`min_distance_km` 过滤短 trip；缺 range drive 计入 `excluded_drives` 不崩；`max_stop_min=0/1441`、`limit=0/101`、`min_distance_km=-1` → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「19」：查询按 start_date ASC、读地点/温度/range；`_stitch_trips`；按 start_time 倒序取前 limit；`total_trips_found` 为截断前；`capped` 在输入触顶时提示。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add tesla_trip_stitch tool"`

---

### Task 21: `generate_share_card` + 底层 `_..._data` 重构

**Files:** Modify `tesla.py`、`test_all.py`

**Interfaces:**
- Refactor: `tesla_annual_review` compute 拆为 `async def _annual_review_data(car_id: int, year: int) -> dict`（wrapper 负责 `json.dumps`，输出 JSON 字段不变）；`_drive_detail_data(car_id, drive_id) -> dict | None`；`_charging_curve_data(car_id, charge_id, compare_count) -> dict | None`；`_city_footprint_data(car_id, limit) -> dict`；`_records_book_data(car_id, year) -> dict`；新增 `async def _monthly_card_data(car_id: int, year: int, month: int) -> dict`（km/trips/kwh/cost/wh_per_km/score 复用现有 `_monthly_driving_report_compute` 口径）。
- Produces: `@mcp.tool() async def generate_share_card(card_type: str = "drive", format: str = "markdown", year: int | None = None, month: str | None = None, drive_id: int | None = None, charge_id: int | None = None, hide_endpoint: bool = False, car_id: int | None = None) -> str`；纯函数 `_render_share_markdown(card_type: str, data: dict, hide_endpoint: bool) -> str`、`_render_share_svg(card_type: str, data: dict, hide_endpoint: bool) -> str`。
- `card_type` 白名单 `{"drive","annual","monthly","charge","city","records"}`；`format` 白名单 `{"markdown","svg"}`。

- [ ] **Step 1: 测试**：重构后既有工具输出回归（annual/drive_detail/charging_curve/city/records 的 JSON 仍含原字段）；`_render_share_markdown("drive", data, hide_endpoint=True)` 断言不含终点名且含 "隐藏"；`hide_endpoint=False` 含终点名；markdown 英制模式（monkeypatch `tesla.USE_METRIC_UNITS=False`）出现 `mi`/`°F`，JSON 输出仍为 km/°C；`_render_share_svg` 含 `<svg`、`</svg>`、动态文本已转义（注入 `<script>` 被转义）；非法 `card_type`/`format` → `❌`；month 非法格式 → `❌`；缺失 drive_id → `❌`。
- [ ] **Step 2: 运行** → FAIL。
- [ ] **Step 3: 实现** 按 spec「17」：抽取 data helpers 并保持原工具 wrapper 输出/缓存键不变（缓存键仍在 wrapper `_cached_result`）；`generate_share_card` 直接调 data helper 再渲染；月卡 `month` 格式 `"YYYY-MM"` 校验；SVG 600×800 纯字符串模板 + `_escape_xml`；`hide_endpoint` 隐藏终点名称/坐标。
- [ ] **Step 4: 运行** → PASS。
- [ ] **Step 5: Commit** `git commit -am "feat: add generate_share_card with reusable data helpers"`

---

### Task 22: 文档、版本与最终验证

**Files:** Modify `tesla.py`（`__version__ = "1.3.0"`、`FastMCP` instructions 工具数量 57）、`README.md`、`README_en.md`、`CHANGELOG.md`、`CLAUDE.md`

**Interfaces:**
- Consumes: 全部 19 个工具
- Produces: 发布文档与版本号一致；全部测试通过。

- [ ] **Step 1: 更新 `__version__` 与 FastMCP instructions**：`__version__ = "1.3.0"`；instructions 文案改为 57 个只读分析工具（与 `python3 -c "import tesla, asyncio; print(len(asyncio.run(tesla.mcp.list_tools())))"` 结果一致；若数量不符以实际为准修正）。
- [ ] **Step 2: 更新文档**：README/README_en 工具目录加入 19 个新工具分组（洞察/充电/足迹/游戏化/分享），环境变量表加入 spec 新增配置项；CHANGELOG 顶部加 `## v1.3.0` 条目；CLAUDE.md 更新工具数量与新增 section 导航。
- [ ] **Step 3: 全量验证**：运行 `python3 test_all.py; echo EXIT=$?` 期望 0 failed / `EXIT=0`；运行 `python3 -c "import tesla; print(tesla.__version__)"` 期望 `1.3.0`；运行工具计数命令期望 `57`。
- [ ] **Step 4: Commit**

```bash
git add tesla.py test_all.py README.md README_en.md CHANGELOG.md CLAUDE.md docs/superpowers/specs/2026-12-19-teslamate-mcp-mytess-parity-design.md docs/superpowers/plans/2026-12-19-teslamate-mcp-mytess-parity-plan.md
git commit -m "docs(release): v1.3.0 — 19 Mytess-inspired insight tools"
```

---

## Self-Review 检查记录

- **Spec 覆盖**：19 个工具全部各有 Task 3–21；共享配置/助手 Task 2；基线修复 Task 1；文档/版本 Task 22。spec 的每节输出字段、降级规则、缓存 TTL、限制常量均在对应 Task 中引用。
- **Step 扫描**：每个 Task 都是"测试 → 失败 → 实现签名/关键规则 → 通过 → 提交"；无 TBD/“适当处理”占位。
- **类型一致性**：`_drive_kwh(row, kwh_per_km)`、`_sample_points(rows, key_time, max_points)`、`_parse_peak_hours(spec)`、`_year_bounds_tz(year)` 在 Task 2 定义并在后续 Task 以同一签名使用；各纯函数名与 spec 对应。
- **Review Focus 覆盖**：NULL range（Task 6/9/10/14/20）、时区/闰年（Task 3/4/18）、charges 缺失/少采样（Task 5/12/13）、零分母（Task 6/12/13/15/17/19）、英制与隐藏终点（Task 21）。
- **比例**：计划只给签名、断言与 spec 钉死的值，不抄写函数实现体。
