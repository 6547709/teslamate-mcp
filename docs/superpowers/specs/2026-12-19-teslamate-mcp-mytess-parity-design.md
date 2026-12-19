# TeslaMate MCP — Mytess 功能对齐设计（v1.3.0）

## 背景与目标

`teslamate-mcp` 当前提供 38 个只读分析工具，基础查询（状态、行程、充电、成本、电池健康、月报、游戏化）已完整；对照 Mytess iOS 客户端，缺口集中在三块：

1. **把原始数据变成洞察**：年度回顾、热力图、睡眠质量、环比洞察、真实续航、充电习惯。
2. **深度分析单条记录**：单次行程遥测复盘、DC 充电曲线、AC 供电稳定性、同路线对比。
3. **更有趣的展示与聚合**：历史之最名人堂、城市足迹、历史上的今天、行程拼合、分享卡片、一站式健康巡检、停车/多车/停车计时等。

本设计把这些缺口落成 **19 个新 MCP 工具**（总数 38 → 57），保持项目定位：**只读、基于本地 TeslaMate PostgreSQL、所有可选外部服务缺失时静默降级**。

### 目标

- 新增 19 个工具，全部遵守现有 `@mcp.tool()` → `_compute`/`_data` 约定、多车 `car_id`、`USER_TZ` 半开区间、单位格式化、缓存与行数上限。
- 每个工具在无数据、无遥测、参数非法时返回人类可读提示字符串，不抛异常。数据库连接/查询本身失败时沿用现有工具行为（`_query` 抛出的 `psycopg2` 异常向上传播，由 FastMCP 处理），不在单个新工具里吞掉。
- 所有新分析逻辑可被 `test_all.py`（无真实 PostgreSQL）用 fake query 覆盖；纯计算逻辑抽成独立函数做单元测试。
- 新工具不引入新的必填第三方依赖；不要求配置 AMAP / QWeather。
- JSON 数值字段统一使用规范公制单位（km、°C、kWh、Wh/km），不做英制换算；只有在 Markdown / SVG 展示文本（`generate_share_card`、`tesla_annual_review.share_card_markdown`）中按 `USE_METRIC_UNITS` 转换。

### 非目标 / 反向目标（做了即失败）

- 不做车辆远程控制、不做任何数据库写入。
- 不做 iOS 原生承载面（小组件、Live Activity、灵动岛、Apple Watch、推送、Spotlight、桌面布局）。
- 不引入交互式地图/动画/照片上传/路径编辑。
- 不因新功能破坏现有 38 个工具的输出语义与缓存键；不重命名已有 `_vkey` 前缀。
- 不让任一工具因 `charges` 表缺失/为空、字段 NULL、里程数据缺失而抛异常。

---

## 共享设计决策（由实现者按此执行）

### 1. 输出格式

- 分析型工具统一返回 **JSON 字符串**（`json.dumps(..., ensure_ascii=False, indent=2)`），包含 `summary` 或 `highlights` 便于 LLM 直接转述；JSON 数值字段一律为规范公制单位（文档字符串注明单位），不做英制转换。
- `generate_share_card` 直接返回 Markdown 文本或原始 SVG 文本（按 `format` 参数），文本中的距离/温度等按 `USE_METRIC_UNITS` 用 `_format_*` 渲染。
- `tesla_annual_review` 额外在 JSON 中附带 `share_card_markdown` 字段（同样遵循 `USE_METRIC_UNITS`）。
- 现有 `tesla_drives`、`tesla_charges` 做**加法式**展示调整：在每行加入记录 ID（`#id`），便于用户把 `drive_id` / `charge_id` 传给新工具；不删除任何现有字段。

### 2. 公共约定（与现状保持一致）

- `car_id: int | None = None`：`effective_car_id = _effective_car_id(car_id)`（等价于现有 `car_id if car_id is not None else CAR_ID`）。
- 日期/时间边界：一律在 `USER_TZ` 计算本地日/月/年边界，再 `.astimezone(timezone.utc)` 得到半开区间 `[start, end)`；SQL 中按本地日分组统一用 `(start_date AT TIME ZONE 'UTC') AT TIME ZONE %s`（与 `tesla_monthly_summary` / 午夜成就一致）。
- 参数校验失败返回 `"❌ ..."`；无数据返回简短友好文本（不要返回空字符串）。
- 能量估算沿用仓库现有口径：`drive_kwh = (start_ideal_range_km - end_ideal_range_km) * kwh_per_km`，缺任一端点的行程**排除**并计数（`excluded_drives`），不把 NULL 当 0。`kwh_per_km` 来自 `_get_car_config(car_id)`。
- 距离/温度/能耗/费用展示使用 `_format_distance` / `_format_temp` / `_format_efficiency` / `_format_cost`；JSON 中的数值字段统一公制（km、°C、kWh、Wh/km），展示层再按 `USE_METRIC_UNITS` 处理。
- 所有异步 DB 调用用 `_query_async` / `_query_one_async` / `_cached_query*_async`，不要直接调同步 `_query`。
- 缓存键一律 `_vkey("<prefix>", car_id, ...)`，新前缀不得与现有前缀冲突。历史数据不可变 → TTL 长（1h–24h）；包含"当前/至今"数据的 → TTL 短（60–600s）。
- 新行数上限全部做成 `TESLA_LIMIT_*` 环境变量并集中在 `# -- Query limits` 段，`-1` 表示不限；触顶时在结果里带 `warning` 或 `capped` 字段。
- 多车隔离：凡涉及 `addresses`（无 `car_id` 列）的查询必须经由该车的 `drives` / `charging_processes` JOIN 过滤，不能直接全表扫 `addresses`。

### 3. 新增配置与上限（集中放在 `# -- Query limits`）

| 环境变量 | 默认值 | 用途 |
|---|---|---|
| `TESLA_LIMIT_DRIVE_DETAIL_POINTS` | 200 | `tesla_drive_detail` 返回的降采样点数上限 |
| `TESLA_LIMIT_CURVE_ROWS` | 2000 | `tesla_charging_curve` 单次会话读取的 `charges` 行上限 |
| `TESLA_LIMIT_SLEEP_STATES` | 2000 | `tesla_sleep_quality` 读取的 `states` 行上限 |
| `TESLA_LIMIT_CHARGING_STABILITY_ROWS` | 5000 | `tesla_charging_stability` 读取的 `charges` 行上限 |
| `TESLA_LIMIT_ROUTE_DRIVES` | 1000 | `tesla_route_compare` 读取的 `drives` 行上限 |
| `TESLA_LIMIT_TRIP_STITCH` | 1000 | `tesla_trip_stitch` 输入 `drives` 行上限 |
| `TESLA_ALERT_LOW_BATTERY_PCT` | 15 | `tesla_alerts` 低电量阈值 |
| `TESLA_ALERT_VAMPIRE_PCT` | 5 | `tesla_alerts` 单次驻车掉电告警阈值（%） |
| `TESLA_ALERT_CHARGE_STUCK_HOURS` | 24 | `tesla_alerts` 充电未结束告警阈值 |
| `TESLA_ALERT_PARKED_DAYS` | 7 | `tesla_alerts` 长期未移动提示阈值 |
| `TESLA_SLEEP_GOOD_RATIO` | 70 | `tesla_sleep_quality` 睡眠率评级阈值（%） |

### 4. 新增共享纯函数 / 小工具（放 `# -- Helpers` 对应位置）

- `_year_bounds_tz(year: int) -> tuple[datetime, datetime]`：本地年 `[Jan 1, next Jan 1)` 转 UTC；对当前年把 end 截到 `_utcnow()`。
- `_month_bounds_tz(year, month)` / 沿用现有内联写法即可，不强制抽取。
- `_drive_kwh(row: dict, kwh_per_km: float) -> float | None`：两端 range 齐全才计算，否则 `None`。
- `_sample_points(rows: list[dict], key_time: str, max_points: int) -> list[dict]`：均匀降采样（首尾保留），供 `drive_detail` 和 `charging_curve` 使用。
- `_parse_peak_hours(spec: str) -> list[tuple[int, int]]`：解析 `"HH:MM-HH:MM"`（支持逗号分隔多段与跨天，如 `"22:00-08:00"`），非法抛 `ValueError`。
- `_is_peak_time(local_dt: datetime, ranges) -> bool`。
- `_escape_xml(s: str) -> str`：SVG 文本转义。
- `_severity_rank` 排序辅助（alerts 用）。

### 5. 事务与表依赖

- **最低 schema 基线**：与现有 38 个工具已经假定的一致——当前标准 TeslaMate schema（v1.28+）。核心表字段（`drives`、`charging_processes`、`positions`、`states`、`addresses`、`geofences`、`cars`、`updates` 及本设计引用的列，包括 `positions.elevation`、`addresses.state`、`positions.tpms_*`）视为可用；**不做**逐列 `information_schema` 探测。仅以下两处做显式降级：
  - `charges` 表（本仓库此前未查询）结果为空或表不存在（捕获 `psycopg2.Error` 且 `pgcode` 为 `42P01`/`42703`）→ 相关工具返回 `per_sample_telemetry_available: false` 的提示 JSON。
  - `positions.battery_heater` 列缺失 → 行程详情单独用可选查询读取，失败/缺列即忽略并置 `battery_heater_min: null`，不阻断主结果。

### 6. 版本与文档

- 版本号 `1.2.5` → `1.3.0`。
- 更新 `mcp = FastMCP(..., instructions=...)` 的工具描述（不再写死过时数字，改为 `57 read-only analytics tools` 或与实现同步的准确数字）。
- 更新 `README.md` / `README_en.md` 工具目录与环境变量表、`CHANGELOG.md` 新增 v1.3.0 条目、`CLAUDE.md` 工具数量说明。

### 7. 测试基线说明（实现时必须先处理）

当前工作区 `python3 test_all.py` 有 **5 处既有失败**，全部是 v1.2.4 把工具拆成薄包装 + `_compute` 之后遗留的陈旧测试断言，而非产品缺陷：

1. `_query detects broken connections`：`test_all.py` 在 import 后 monkeypatch 了 `tesla._query = _fake_query`，`inspect.getsource(tesla._query)` 实际看到的是 fake（`test_all.py:210` 已保存 `_REAL_QUERY`）。改为 inspect `_REAL_QUERY`。
2. `narrative tool bounds time window` / `narrative tool applies LIMIT_NARRATIVE` / `narrative tool warns when capped`：检查的是 `generate_travel_narrative_context` 包装函数，但校验/ SQL / warning 已移至 `_narrative_compute`。改为拼接检查 `generate_travel_narrative_context` + `_narrative_compute` 的源码（或直接检查 `_narrative_compute`）。
3. `test_unit()` 第 739 行 `IndexError`：对 `check_driving_achievements`（薄包装）split `"Achievement 2"`，相关 SQL 在 `_achievements_compute`。改为 inspect `_achievements_compute`。

实施计划第一步修复这 5 处测试断言（预期不改产品代码），恢复 `python3 test_all.py` 退出码 0，再做任何新功能。

---

## 工具规格

约定：每个工具都是 `@mcp.tool()` async 函数 + 内部 `_..._compute(car_id, ...)`；参数校验在包装层或 compute 入口完成；结果走 `_cached_result`。

---

### P0（第一批，8 个）

#### 1. `tesla_annual_review(year: int | None = None, car_id: int | None = None) -> str`

- `year=None` → `USER_TZ` 当前年；当前年数据截止 `_utcnow()` 并标记 `in_progress: true`。
- 校验 `2000 <= year <= 2100`，非法年份返回 `"❌ ..."`。
- 查询（均按 car_id + 半开年区间）：
  1. `drives` 年度汇总 + 按月分组：trips、km、duration_min、有数据天数、drive_kwh（逐行算后汇总）、excluded_drives。
  2. `charging_processes` 年度汇总 + 按月：sessions、kwh、cost、avg start/end SOC。
  3. 常去地点 Top 5：按 `drives.end_address_id` → `addresses.display_name` 分组计数、总里程。
  4. 年度极值：最长行程、最高均速/最高时速（`speed_max`）、最冷/最热行程（`outside_temp_avg`）、最早/最晚出发（本地小时）。
  5. 上一年同口径汇总（km、trips、kwh、cost）用于同比。
- 派生：平均能耗 Wh/km、每公里成本、充电次数、单次最远、活跃天数、记录（可选 `records` 子集复用记录逻辑）。
- 输出 JSON：
  ```json
  {
    "year": 2026, "in_progress": false,
    "summary": {"total_km": 15000.0, "trips": 420, "driving_hours": 310.5,
                "active_days": 280, "avg_wh_per_km": 152.3,
                "charge_sessions": 80, "charge_kwh": 2600.0,
                "charge_cost": 1560.0, "cost_per_km": 0.104},
    "monthly": [{"month": 1, "km": 1200.0, "trips": 35, "kwh": 200.0, "cost": 120.0}],
    "top_destinations": [{"name": "公司", "visits": 120, "km": 1800.0}],
    "extremes": {"longest_drive_km": 520.0, "fastest_kmh": 180.0,
                 "coldest_drive_c": -8.0, "hottest_drive_c": 41.0,
                 "earliest_departure": "05:12", "latest_departure": "23:48"},
    "comparison_prev_year": {"km_change_pct": 12.5, "charge_cost_change_pct": -3.2},
    "share_card_markdown": "# 🚗 我的 2026 年度回顾 ..."
  }
  ```
- 无数据：返回 JSON `{"year": y, "note": "No driving data in ..."}` 或简短文本。
- 缓存：历史年 24h；当前年 300s。Key：`_vkey("annual_review", car, year)`。

#### 2. `tesla_driving_heatmap(year: int | None = None, metric: str = "distance", car_id: int | None = None) -> str`

- `metric` ∈ `{"distance", "trips", "energy", "duration"}`，非法返回 `"❌ ..."`。
- 查询按本地日聚合的 drives（`GROUP BY (start_date AT TIME ZONE 'UTC') AT TIME ZONE %s::date` 或等价表达式；按 `USER_TZ` 分组）：
  - distance：`SUM(distance)`
  - trips：`COUNT(*)`
  - energy：逐日/逐行估算 drive_kwh（需要 kwh_per_km，可在 Python 按行计算后按本地日期归并；若量大，SQL 取 date+distance+range 三列即可）
  - duration：`SUM(duration_min)`
- 纯计算（可单测）：补全整年 365/366 天数组；`_calc_streaks(active_dates)` 得 longest_streak（含起止日期）与 current_streak（截止今天或昨天）；level 0–4 用分位数（P50/P75/P90/P99 或最大值线性分档）；按周排布为 53×7 的字符串行（周一起始），用字符 `· ▁ ▃ ▅ ▇` 或 `⬛🟩...`（JSON 中返回 level 数字矩阵可选 + `grid_lines` 文本行）。
- 输出 JSON：`year, metric, unit, totals, active_days, longest_streak, current_streak, best_day, best_weekday, best_month, monthly, grid_lines, levels_legend`。
- 缓存：历史年 24h；当前年 300s。Key：`_vkey("heatmap", car, year, metric)`。

#### 3. `tesla_charging_curve(charge_id: int | None = None, compare_count: int = 0, car_id: int | None = None) -> str`

- 目标会话：`charge_id` 指定则校验属于该 car 且已完成；`None` 取最近一条已完成 `charging_processes`。
- `compare_count`：0 = 只分析目标；1..5 = 额外对比最近 N 条已完成的快充（DC）会话（`charges.fast_charger_present = true` 或 `MAX(charger_power) >= 20`）。越界返回 `"❌ ..."`。
- 查询：
  1. 会话元信息：`charging_processes`（start/end、start/end SOC、charge_energy_added、duration_min、location 名称 via geofence/address）。
  2. 采样：`SELECT date, battery_level, charger_power, charger_voltage, charger_actual_current AS charger_current, fast_charger_present, charge_energy_added FROM charges WHERE charging_process_id = %s ORDER BY date`；应用 `LIMIT_CURVE_ROWS`。
  3. 对比会话：先查最近 N 条 DC 会话 id，再对每个 id 拉采样（或一次性 `WHERE charging_process_id = ANY(%s)`）。
- 计算（纯函数 `_analyze_charging_curve(rows, meta)`）：
  - `is_dc`：任一行 `fast_charger_present=true` 或 `max(charger_power) >= 20`（kW，TeslaMate 单位）。
  - 采样曲线按 SOC 5% 桶聚合：每桶平均/最大 power、平均 voltage/current；返回升序点列表 `[{soc, power_kw, voltage_v, current_a, energy_kwh, time_min}]`（`time_min` 相对会话开始，`energy_kwh` 取该桶末尾累计值，缺失则 null）。
  - `peak_power_kw`、`avg_power_kw`（按能量/时长或采样均值，注明口径：用 `charge_energy_added / (duration_min/60)` 得平均功率，更稳）、`taper_soc`（峰值后首次持续 power < 50% 峰值的 SOC；找不到则 null）、`time_10_80_min`（若采样覆盖 10% 与 80% 的电池百分比，按时间插值；否则 null）、`temp_c`（会话期间平均 outside temp，来自 `drives`/`positions` 可跳过，设为 null 若无）。
  - 数据点不足（<2 行）：返回 `per_sample_telemetry_available: false` + 会话摘要 + 提示（TeslaMate 未记录采样数据或会话太短）。
- 对比输出：目标 `curve` + `comparison` 列表（每个会话：charge_id、date、start_soc、end_soc、kwh、duration_min、peak_power_kw、avg_power_kw、taper_soc、delta_peak_kw）。
- 缓存：历史会话 24h；目标是最近一次或进行中 300s。Key：`_vkey("chg_curve", car, charge_id, compare_count)`。

#### 4. `tesla_real_range(days: int = 30, car_id: int | None = None) -> str`

- 校验 `days = _validate_days(days)`（默认 30，1..MAX）。
- 查询窗口内 `drives`（end_date 非空）：distance、start/end ideal range、outside_temp_avg、start_date。逐行 `_drive_kwh`；排除无效行并计数。
- 计算（纯函数 `_calc_real_range(rows, car_cfg)`）：
  - `total_km`、`total_kwh` → `avg_wh_per_km = total_kwh*1000/total_km`（仅 distance>0）。样本里程过小（如 `total_km < 20` 或有效行程 < 3）→ `insufficient_data: true` 并给出所需最少数据提示，但仍返回已算字段。
  - `estimated_full_range_km = car_cfg["kwh"] * 1000 / avg_wh_per_km`（若 `kwh <= 0` 或 avg<=0 则 null）。
  - `rated_range_km = car_cfg["range_km"]`，`achievement_rate_pct = estimated/rated*100`。
  - 按温度分桶：`<0°C`, `0–10`, `10–20`, `20–30`, `>30°C`（基于 `outside_temp_avg`，missing 单独 `unknown`）；每桶返回 trips、km、avg_wh_per_km、estimated_range_km。
  - 能耗口径说明：基于理想续航差估算，非充电桩实测。
- 输出 JSON：`period_days, sample_trips, sample_km, excluded_drives, avg_wh_per_km, rated_range_km, estimated_full_range_km, achievement_rate_pct, by_temperature, note`。
- 缓存 10min。Key：`_vkey("real_range", car, days)`。

#### 5. `tesla_sleep_quality(days: int = 7, start_date: str | None = None, end_date: str | None = None, car_id: int | None = None) -> str`

- 日期参数按现有 `_validate_days`/`_parse_date` 约定；默认最近 7 天。
- 查询：
  1. `states`（state, start_date, end_date）满足与窗口重叠：`(end_date > %s OR end_date IS NULL) AND start_date < %s`，按 start_date 升序；上限 `LIMIT_SLEEP_STATES`。
  2. `drives`（start_date, end_date, duration_min）在窗口内，用于计算"在线非驾驶"时间（可选）。
- 计算（纯函数 `_calc_sleep_quality(state_rows, drive_rows, start, end)`）：
  - 将每个 state 区间裁剪到 `[start, end]`；缺 `end_date` 用 `now`；按 `USER_TZ` 归入本地日累计 asleep/online/offline 小时。
  - 状态转换计数：`asleep -> online` 为一次 wake_event；`asleep -> offline` 单独统计；离线后回 asleep 不重复算唤醒。
  - `sleep_ratio_pct = asleep_hours / (asleep+online+offline) * 100`（分母为 0 时 null）。
  - `longest_asleep_hours`：最长的连续 asleep 区间（合并相邻 asleep 段）。
  - 分数：`score = round(min(100, max(0, sleep_ratio_pct * 0.7 + wake_component * 0.3)))`，其中 `wake_component` 按每 24h 唤醒次数线性映射（0 次 = 100，≥10 次 = 0）；`grade`：≥85 优秀 / ≥70 良好 / ≥50 一般 / 否则 差；阈值可用 `TESLA_SLEEP_GOOD_RATIO` 参与评级或提示。
  - `per_day`: `[{date, asleep_hours, online_hours, offline_hours, wake_events, score, grade}]`。
- 输出 JSON：`period, summary{...}, per_day, tips`（tips 由简单规则生成，如睡眠率低/唤醒多）。
- 无 states 数据：友好 JSON 提示。
- 缓存 5min（窗口含当前时间）。Key：`_vkey("sleep_quality", car, start_iso, end_iso)`。

#### 6. `tesla_alerts(car_id: int | None = None) -> str`

- 汇总式只读巡检，查询全部围绕该车最新数据：
  1. 最新 position（`ORDER BY id DESC LIMIT 1`）：battery_level、soc/ideal_battery_range_km、is_charging 可通过 charging_processes 活跃会话、tpms 四轮、latitude/longitude、date。
  2. TPMS：复用与 `tesla_tpms_status` 相同的阈值逻辑（常量 `TPMS_MIN/TPMS_MAX/TPMS_WARN_DELTA`，± `TPMS_WARN_DELTA`）；只用最新一条非空 TPMS 值；缺数据不报。
  3. 低电量：`battery_level < TESLA_ALERT_LOW_BATTERY_PCT` → warning；≤5% → critical。
  4. 充电异常：存在 `charging_processes` `end_date IS NULL` 且 `start_date` 早于 `now - TESLA_ALERT_CHARGE_STUCK_HOURS` → warning（提示可能充电异常/记录未结束）。
  5. 驻车异常掉电：复用 `_VAMPIRE_EVENTS_CTE`/`_VAMPIRE_ORDERED_CTE` 最近 14 天，取 `drain` 超过 `TESLA_ALERT_VAMPIRE_PCT` 的单次驻车事件 → warning（列最多 3 次最严重的日期/时长/掉电%）。
  6. 长期未移动：最近一次 drive 的 end_date（或 charging_process 活跃）距今 > `TESLA_ALERT_PARKED_DAYS` 天 → info。
  7. 无数据（刚提车、无 position 行）→ 返回 `ok: true` 加一条 info 提示或空告警列表；数据库连接/查询失败与其它工具一致向上传播，不在本工具内吞掉。
- 输出 JSON：
  ```json
  {
    "car_id": 1, "checked_at": "...",
    "ok": false,
    "counts": {"critical": 0, "warning": 2, "info": 0},
    "alerts": [
      {"severity": "warning", "code": "tpms_low", "title": "...", "message": "...", "data": {...}}
    ]
  }
  ```
- `alerts` 按严重级别（critical→warning→info）排序；全部通过时 `ok: true, alerts: []` 并给一条 info/summary 字段 `status_text`。
- 缓存 5min。Key：`_vkey("alerts", car)`。

#### 7. `tesla_records_book(year: int | None = None, car_id: int | None = None) -> str`

- `year=None` 为全时段；指定 year 则按 `_year_bounds_tz` 过滤（多处极值查询加日期条件）。校验年份。
- 记录列表（每项尽量一条 SQL；不可得的置 null 并跳过该项，不失败）：
  1. 最长单次行程（`drives.distance`）— 日期、起终点名。
  2. 单日最远里程（按本地日 `GROUP BY local_date`，`SUM(distance)`）— 日期。
  3. 单日最长驾驶时长/最多行程次数（可按需合并进单日记录）。
  4. 最高时速（`MAX(drives.speed_max)`）— 日期。
  5. 最高海拔 / 最低海拔（`positions.elevation` 的 MAX/MIN，含日期；列缺失/为空则 null）。
  6. 最冷 / 最热行程（`drives.outside_temp_avg` MIN/MAX，distance>0）。
  7. 单次充电最远（复用一个提取出的 `_longest_single_charge_data(car_id)`，返回值 dict；原工具 `get_longest_trip_on_single_charge` 改为调用它再序列化，保持输出字段不变）。
  8. 单次充入最多电量 / 最贵充电 / 最便宜充电（`charging_processes.charge_energy_added/cost`，cost 为 null 的行排除）。
  9. 单日最多充电次数（按本地日分组）。
- 输出 JSON：`period`（`"all_time"` 或 `year`）、`records`: `[{id, title, value, unit, date, detail}]`，按固定顺序排列，缺项 `value: null` 或省略。
- 缓存 1h。Key：`_vkey("records_book", car, year)`。

#### 8. `tesla_drive_detail(drive_id: int | None = None, car_id: int | None = None) -> str`

- 查询 drive：`drive_id` 指定则 `WHERE d.car_id = %s AND d.id = %s`；`None` 取该车最近一条已完成 drive（`end_date IS NOT NULL ORDER BY start_date DESC LIMIT 1`）。找不到 → `"❌ ..."`。
- Drive 行字段：id, start/end date, distance, duration_min, speed_max, power_max, power_min, start/end ideal range, outside_temp_avg, start/end address display_name, start/end geofence name（若 drives 表有 end_geofence_id 则 join geofences；否则只地址）。
- 查询该时间窗内 `positions`：`date, speed, power, elevation, battery_level, inside_temp, outside_temp`（按 date）；可选探测 `battery_heater` 列：查询放在 try/except 中，缺列则把它置 None 跳过 SQL 列（或拆成第二条可选查询，失败即忽略）。上限 `LIMIT_DRIVE_DETAIL_POINTS` 是**输出点数**，SQL 仍可按时间均匀采样或限制原始行（如先按秒/分钟? 简单做法：SQL 不加 LIMIT 取窗口内 positions，Python 均匀抽样到 max_points；对长行程行数可能上千，可接受但加一个安全上限如 20000 行或限制时间窗）。设计采用：SQL `SELECT ... ORDER BY date`，在 Python 中 `_sample_points` 均匀抽样至 `LIMIT_DRIVE_DETAIL_POINTS`（首尾保留）。
- 计算：
  - `points`: `[{t_min, speed_kmh, power_kw, elevation_m, battery_pct, outside_temp_c}]`（每点相对行程开始的分钟数）。
  - `elevation_gain_m` / `elevation_loss_m`：相邻非空 elevation 差的正/负累加（原始口径，不滤波；文档说明）。
  - 速度统计：avg/max speed（max 优先 `drives.speed_max`，缺失用采样）。
  - 功率：max_power（`drives.power_max`）、max_regen（`|drives.power_min|`，若为负）、regen_sample_count（采样中 power < -10 的连续片段数或点数，注明）。
  - 事件启发式（仅当相邻样本 dt ≤ 10s）：急刹 = 3s 内速度下降 ≥ 15 km/h（用最近样本近似：`speed_prev - speed_cur >= 15` 且 dt ≤ 10s）；急加速对称。返回 `hard_brake_events`、`hard_accel_events`（计数 + 时间点，最多列 10 个）。
  - 电池加热时长：若 battery_heater 列可用，统计 true 区间的分钟数；否则 `battery_heater_min: null`；输出 `battery_heater_note` 说明。
  - `energy_estimated_kwh` 用 `_drive_kwh`（含 `kwh_per_km`）并与 drive.distance 得 `wh_per_km`。
  - `battery_drop_pct` = start/end battery 采样首尾差（若 positions 有 battery_level）或 drive 的 range 推算（标注来源）。
- 输出 JSON：drive 元信息 + 上述统计 + `points` + `sampling_note`（如 "sampled N of M positions"）。
- 缓存 10min（进行中的 drive 会被 `end_date IS NULL` 排除；已完成 drive 基本不可变 → 可 1h；取 600s 保守）。Key：`_vkey("drive_detail", car, drive_id)` — `drive_id=None` 时需在 compute 内解析实际 id 后再设定缓存键？包装层 `_cached_result` 的 key 含 `drive_id`（None 时 key 为 "latest"），TTL 用 300s 避免最新 drive 变化。

---

### P1（第二批，8 个）

#### 9. `tesla_city_footprint(car_id: int | None = None) -> str`

- 查询（按车过滤，只统计有 city 的地址）：
  ```sql
  -- 行程到访（起点+终点）与充电地点合并
  SELECT a.city, a.state, a.country,
         COUNT(*) AS visits, MIN(ts) AS first_visit, MAX(ts) AS last_visit
  FROM (
    SELECT start_address_id AS addr_id, start_date AS ts FROM drives WHERE car_id = %s
    UNION ALL
    SELECT end_address_id, end_date FROM drives WHERE car_id = %s AND end_date IS NOT NULL
    UNION ALL
    SELECT address_id, start_date FROM charging_processes WHERE car_id = %s AND address_id IS NOT NULL
  ) v JOIN addresses a ON a.id = v.addr_id
  WHERE a.city IS NOT NULL AND a.city <> ''
  GROUP BY a.city, a.state, a.country
  ORDER BY visits DESC
  ```
  （`end_date` 为 null 时可回退 start_date；按需用 COALESCE。）
- 计算：distinct 城市/省州/国家总数；国家级可降级（country 空则归 "Unknown" 不计入国家数？设计：未知值不计入 distinct 统计，在输出中说明）。返回最多 `limit`（可选参数 `limit: int = 100`？保持无参或 `limit=100` 校验 1..1000）。
- 输出 JSON：`totals {cities, states, countries}`, `cities: [{city, state, country, visits, first_visit, last_visit}]`, `capped`。
- 空数据/城市字段全空 → 提示 TeslaMate 未配置反向地理编码（addresses.city 为空）。
- 缓存 1h。Key：`_vkey("city_footprint", car)`。

#### 10. `tesla_charging_habits(days: int = 90, car_id: int | None = None) -> str`

- 校验 `days = _validate_days(days)`。
- 查询：
  1. 每小时 SOC 采样（降采样控量）：`SELECT date_trunc('hour', date) AS hr, AVG(battery_level) AS level FROM positions WHERE car_id = %s AND date >= %s AND date < %s AND battery_level IS NOT NULL GROUP BY 1 ORDER BY 1`。
  2. `charging_processes` 窗口内已完成会话：start/end SOC、charge_energy_added、duration_min、cost、start_date。
  3. `charges` 按会话聚合最大充电功率（判断 DC）：`SELECT charging_process_id, MAX(charger_power) AS max_kw, BOOL_OR(fast_charger_present) AS fast FROM charges WHERE charging_process_id IN (...) GROUP BY 1`；若 `charges` 无数据则 DC 占比 null。
- 计算：
  - SOC 停留分布：相邻小时样本间按 1h 权重（首尾间隔大于 2h 视为数据缺口不权重？设计：每点权重 1h，限制总权重为该窗口小时数，忽略超过 2h 的间隔段；简化并注明）。分带：`0-20`, `20-40`, `40-60`, `60-80`, `80-100` 返回每带小时占比；再汇总 `low (<20)`, `healthy (20-80)`, `high (80-100)`。
  - 充电统计：会话数、平均起始 SOC、平均结束 SOC、`full_charge_count`（end_battery_level >= 98）及占比、`low_soc_start_count`（start <= 10）。
  - `fast_charge_ratio_pct`（有 DC 判定时）：DC 会话数 / 总有判定会话数。
  - 评分（透明规则）：基础 100，每项扣分写入 `factors`：high_soc_pct > 40% 扣 `round((high-40)/2)` 最多 20；low_soc_start_ratio > 10% 扣最多 15；full_charge_ratio > 30% 扣最多 10（并给 LFP/日常 80% 提示，避免断言电池化学类型）；DC 占比 > 50% 扣最多 10。`score = max(0, 100 - sum)`；`grade`：≥85 优秀 / ≥70 良好 / ≥50 一般 / 其他 待改善。
  - `tips`: 规则生成的中文建议。
- 输出 JSON：`days, soc_distribution{buckets[], low_pct, healthy_pct, high_pct}, charging_stats{...}, score, grade, factors, tips`。
- 缓存 30min。Key：`_vkey("charging_habits", car, days)`。

#### 11. `tesla_charging_stability(days: int = 90, car_id: int | None = None) -> str`

- 校验 days。
- 查询：窗口内已完成 `charging_processes`（id, start/end, start/end SOC, duration_min, charge_energy_added, 地点名）且通过 `charges` 关联有 samples：
  - 主查询取会话与采样合并行或分两步：先取窗口内会话列表（上限如 200 个，按 start_date DESC），再取 `charges` 中属于这些会话且 `fast_charger_present IS NOT TRUE` 的行（`ORDER BY charging_process_id, date`），总行数受 `LIMIT_CHARGING_STABILITY_ROWS` 限制。若 `charges` 无数据 → `per_sample_telemetry_available: false` 提示。
- 对每个 AC 会话（采样行数 ≥ 2）：
  - 基础：max_kw、avg_kw、avg_voltage、min_voltage、voltage_drop_pct = (baseline_voltage - min_voltage)/baseline*100，baseline 用采样 voltage 的中位数（排除启动前低值？简化：排除前 10% 样本或 <100V 的异常）。
  - 电流降档：在功率平台期内，相邻样本 current 下降 ≥ 20% 且之后 3 个样本未恢复到原水平的次数 → `current_derate_events`（给出简化实现 + 纯函数可测）。
  - 中断/缺口：相邻样本时间间隔 > max(10 分钟, 3×会话中位采样间隔) → `gaps` 列表（开始、结束、分钟数）。
  - `stability_score`：100 减 voltage_drop_pct*2、derate*10、gap*10，夹在 0..100。
  - `issues` 文本列表。
- 输出 JSON：`days, sessions_analyzed, anomalies_count, sessions: [{charge_id, date, location, max_kw, avg_kw, voltage_avg_v, voltage_min_v, voltage_drop_pct, current_derate_events, gaps, stability_score, issues}]`，按 stability_score 升序（问题最多在前），最多返回前 20 个问题会话 + 汇总 `summary`（平均/中位 score、异常会话数）。
- 缓存 1h。Key：`_vkey("charging_stability", car, days)`。

#### 12. `tesla_route_compare(min_trips: int = 3, days: int | None = None, car_id: int | None = None) -> str`

- 校验 `min_trips` 2..100；`days = _validate_days(days)`（None = all time）。可选参数 `limit: int = 10`（1..50）默认 10 条路线。
- 查询（窗口 + car + start/end address_id 都非空 + distance > 0.5），读取 drive 行：start/end address id 与 display_name、start_date、distance、duration_min、range/estimated kwh、outside_temp_avg。用窗口函数挑出出现次数 ≥ min_trips 的 `(start_address_id, end_address_id)` 对（仅取 top `limit` 组），或先 SQL 聚合取 top 路线对，再取这些对的行明细；行数上限 `LIMIT_ROUTE_DRIVES`。注意匹配 SQL 时保持 fingerprint 稳定。
- 纯计算 `_calc_route_compare(rows, kwh_per_km)`：
  - 按 `(start_addr_id, end_addr_id)` 分组：只统计 `_drive_kwh` 非 None 的行程（缺失计数）。
  - 每条路线：from/to 名称、trips、avg_distance_km、avg_duration_min、avg_wh_per_km、best/worst wh/km、spread_pct = (worst-best)/best*100、by_season：按本地月份映射 春(3-5)/夏(6-8)/秋(9-11)/冬(12,1,2) 平均 wh/km（仅有数据季节）；`winter_vs_summer_pct` 若有春夏平均（winter/summer -1）；`latest_vs_avg_pct`（最近 3 次平均 vs 全部平均）。
  - 按 trips 降序。
- 输出 JSON：`period_days, min_trips, route_count, routes: [...]`。
- 无路线 → 友好 JSON 提示 "no route pair met min_trips"。
- 缓存 1h。Key：`_vkey("route_compare", car, min_trips, days, limit)`。

#### 13. `tesla_period_insights(period: str = "week", car_id: int | None = None) -> str`

- `period` ∈ `{"week", "month"}`；非法返回 `"❌ ..."`。
- 计算窗口（`USER_TZ`）：
  - week：本周一 00:00 至 now；previous = 上周一 00:00 至 now-7天（等长到当前时刻，保证公平）。
  - month：本月 1 日 00:00 至 now；previous = 上月 1 日 00:00 至 `now - 1 month`（同日期同时间，跨月用日历减法：取上月同日同时刻，超出上月天数则取上月末；实现可简化：按日偏移等长天数并注明"同至上月同期"；设计建议：按自然区间对比，如果担心不等长，在 JSON 提供 `period_length_days` 并在 `comparison_basis` 字段说明）。
  - 精确实现：previous start = 上个自然周/月起点；previous end = previous start + (now - current start)——即等长滑动窗口，严格公平。在输出里给出 current/previous 区间 ISO 时间。
- 数据（每个窗口一组查询，可用 FILTER 一次查两窗口）：
  - drives：trips、km、driving_min、drive_kwh（Python 逐行算需要行数据，或 SQL 取 sum distance + sum range delta * kwh_per_km，两条窗口一次查；用每行 Python 汇总更简单，窗口数据量不大）。
  - charging_processes：sessions、charge_kwh、cost（0 时用估算？保持 recorded cost；额外给 `cost_estimated` 当 recorded 为 0 时用 `ELECTRICITY_RATE_RMB` * kwh，并标记）。
  - 驻车掉电：复用 `_VAMPIRE_EVENTS_CTE` 查两窗口的 drain 总事件数与总掉电%，或简化用 average per event；输出 `vampire_events`、`vampire_drain_pct_total`。
  - avg_wh_per_km = drive_kwh / km。
- 计算 deltas（纯函数 `_calc_period_deltas(current, previous)`）：对 km、trips、driving_min、avg_wh_per_km、charge_kwh、charge_cost、charge_sessions、vampire 计算 percent change：previous==0 时返回绝对值或 null + `direction`（"up"/"down"/"flat"）。生成 `highlights` 数组：最多 3 条中文洞察（最大变化项；如 km 上升可注明 charging cost 变化等，不引用不存在的数据）。
- 输出 JSON：`period, current_window{start,end}, previous_window{start,end}, comparison_basis:"equal_length", current{}, previous{}, deltas{}, highlights[]`。
- 缓存 300s（窗口随当前时间移动）。Key：`_vkey("period_insights", car, period, current_start_iso)`。

#### 14. `tesla_parking_status(car_id: int | None = None) -> str`

- 查询（并行或顺序）：
  1. 最新 position（`ORDER BY id DESC LIMIT 1`）：date、lat、lon、battery_level、ideal_battery_range_km、speed、is_climate_on、outside_temp。
  2. 最近 drive：`SELECT start_date, end_date, end_address_id, end_geofence_id, distance FROM drives WHERE car_id=%s AND end_date IS NOT NULL ORDER BY end_date DESC LIMIT 1`（若 drives 有 `end_geofence_id`? TeslaMate drives 标准列有 `end_geofence_id`；为兼容，可只 join addresses 并通过 `geofence_id` 可选。设计：查询 `d.end_address_id, ea.display_name` + `d.end_geofence_id, gf.name` 两列；若测试 fake 无这些字段，用 `.get` 兜底。）提示：现有 `tesla_drives` 只用 start/end_address_id，drives 标准 schema 确有 start_geofence_id/end_geofence_id，但为降低风险，设计只用 addresses + `_find_nearby_geofence(lat, lon)` 判断围栏名称。
  3. 活跃 charging_process：`SELECT id, start_date, charge_energy_added, start_battery_level, end_battery_level FROM charging_processes WHERE car_id=%s AND end_date IS NULL AND start_date > NOW() - INTERVAL '48 hours' ORDER BY start_date DESC LIMIT 1`。
  4. 最新 state：`SELECT state FROM states WHERE car_id=%s ORDER BY id DESC LIMIT 1`。
- 计算：
  - 最新 position.speed > 0 → `status: "driving"`（位置时间在 5 分钟内；否则 stale），不展示停车时长（或给上次 drive end）。
  - 活跃充电 → `status: "charging"`，parked_since 仍为 last drive end，`charging_progress`。
  - 否则 `status: "parked"`（若 state asleep/offline/online 记录在 `vehicle_state`）。
  - `parked_since` = last drive end_date（如果晚于最新 position 且合理）；`parked_minutes` / `parked_hours` = now - parked_since（夹 ≥0）；若从来没有 drive，返回 `parked_since: null`。
  - `location`: address display_name（最近 drive 的 end address；若最新 position 与 end address 坐标相差很小则可信），或 `None`；同时返回 lat/lon。
  - `near_geofence`: 用 `_find_nearby_geofence(lat, lon)`（同步 DB 调用，放 `asyncio.to_thread` 或 try/except 如 tesla_live 的用法）。
  - `battery_pct`, `range_km`（用 ideal_battery_range_km 或 car cfg 估算，同 tesla_live），`climate_on`。
  - `note`: 数据来自 TeslaMate 轮询，非实时。
- 输出 JSON：`status, parked_since, parked_minutes, parked_hours, location, latitude, longitude, near_geofence, battery_pct, range_km, vehicle_state, is_charging, charging_detail, position_age_sec, note`。
- 无 position 数据 → 友好提示。
- 缓存 60s。Key：`_vkey("parking_status", car)`。

#### 15. `tesla_fleet_overview(days: int = 30) -> str`

- 不加 `car_id` 过滤（按 `cars` 表全部车辆）；校验 days。
- 查询：
  1. `SELECT id, name, model, efficiency FROM cars ORDER BY display_priority NULLS LAST, id`（与 tesla_cars 一致）。
  2. 对每辆车：
     - 周期内 drives：`SELECT COUNT(*) AS trips, COALESCE(SUM(distance),0) AS km, COALESCE(SUM(duration_min),0) AS min, ... range sums`（为计算 kWh 可查 `SUM(CASE WHEN both ranges not null THEN start_ideal_range_km - end_ideal_range_km END)` 再乘以该车 kwh_per_km，或查两段范围之和；使用 `_drive_kwh` 口径：SQL 给 `SUM(start_ideal_range_km - end_ideal_range_km) FILTER (WHERE ...)`，Python 乘 `_get_car_config(cid)["kwh_per_km"]`）。
     - 周期内 charging：sessions、kwh、cost。
     - 全生命周期 drives 总里程 / 充电次数（或复用已有查询模式）。
     - 最新 position：battery_level、ideal_battery_range_km。
  3. 逐车循环（车数通常 1–5，可接受；如未来很多车可并发 gather）。
- 计算与输出 JSON：`period_days, car_count, cars: [{car_id, name, model, current_battery_pct, current_range_km, period{km, trips, driving_min, est_kwh, wh_per_km, charge_sessions, charge_kwh, charge_cost, cost_per_km}, lifetime{km, charge_sessions, charge_kwh, charge_cost}}], rankings{most_km, best_efficiency, lowest_cost_per_km}`（无数据项为 null）。
- 单辆车也正常返回。
- 缓存 10min。Key：`_vkey("fleet_overview", days)`（不含 car_id；如需可含全部 car ids? 用 `_vkey("fleet_overview", days)` 即可，`_vkey` 已含版本）。

#### 16. `tesla_on_this_day(years_back: int = 10, car_id: int | None = None) -> str`

- 校验 `years_back` 1..50。
- 今天本地日期 `today_local = _utcnow().astimezone(USER_TZ)`；对 `year` 从 `today_local.year - 1` 往前到 `today_local.year - years_back`（下限 2000）：
  - 计算该年 `MM-DD` 本地日 `[start, end)`（注意 2/29：非闰年跳过，返回 skipped note 或跳过该年）。
  - 查询该车当日 drives（距离、时长、起终点名、时间）+ charging_processes（kwh、cost、地点）。
  - 汇总：total_km、trip_count、drives 数组（最多 5 条摘要）、charge_count、charge_kwh、charge_cost、`highlight`（最长行程或首次充电等简单规则）；无数据年份可放入 `items` 但 `has_data: false`，或只保留有数据年份并给 `years_checked`。设计：`items` 只含有数据的年份，按年份倒序；整体 `has_memory = len(items) > 0`。
- 输出 JSON：`today_local: "MM-DD"`, `current_year`, `years_back`, `years_checked`, `has_memory`, `items: [{year, total_km, trip_count, charge_count, charge_kwh, charge_cost, drives: [{start, end, distance_km, from, to}], highlight}]`。
- 缓存 1h。Key：`_vkey("on_this_day", car, today_local.strftime("%m-%d"), years_back)`。

---

### P2（第三批，3 个）

#### 17. `generate_share_card(card_type: str = "drive", format: str = "markdown", year: int | None = None, month: str | None = None, drive_id: int | None = None, charge_id: int | None = None, hide_endpoint: bool = False, car_id: int | None = None) -> str`

- `card_type` ∈ `{"drive", "annual", "monthly", "charge", "city", "records"}`；`format` ∈ `{"markdown", "svg"}`；非法值返回 `"❌ ..."`。
- 数据来源（复用而非重写 SQL）：
  - 把 `tesla_annual_review`、`tesla_drive_detail`、`tesla_charging_curve`、`tesla_city_footprint`、`tesla_records_book` 的 compute 拆为 `_..._data(...) -> dict`，工具 wrapper 负责 `json.dumps`，分享卡直接调用 `_..._data`。
  - monthly：可从 `tesla_monthly_report` 现有计算或简单复用 `_monthly_driving_report_compute` 的统计（设计：为 monthly 卡片调用 `_monthly_report_stats(car, year, month)` 新建轻量 helper，输出 km/trips/charging/cost/efficiency）。
- `hide_endpoint=True`：行程/卡片中不显示终点名称与终点坐标（显示 "终点已隐藏"），仅在 drive 卡和含地点字段的卡片生效。
- Markdown 输出：固定模板 `# <emoji> 标题` + 关键指标列表/表格 + 一句亮点 + `*Generated by TeslaMate MCP*`；不依赖外部资源。示例：
  - drive: 日期、起终点（可隐藏）、距离、时长、能耗、极值、海拔爬升。
  - annual: 年、总里程、充电、成本、最远、Top 地点。
  - monthly: 月、里程、充电、电费、能耗、评分。
  - charge: 时间、地点、SOC 变化、kWh、峰值功率、费用、充电曲线要点。
  - city: 点亮城市数、省份数、Top 城市。
  - records: 名人堂 Top 记录列表。
- SVG 输出：简单 600×800 卡片，`<svg xmlns="..." viewBox="0 0 600 800">`，深/浅不依赖外部；用 `_escape_xml` 转义所有动态文本；无图片/字体外链；返回原始 SVG 字符串（实现时可用纯字符串拼接模板；不引第三方库）。
- 错误传播：底层无数据时返回对应友好提示（不输出半成品卡片）。
- 缓存：不额外缓存（底层 data helper 自带缓存）；无需 `_cached_result`。

#### 18. `tesla_charging_cost_report(days: int = 90, start_date: str | None = None, end_date: str | None = None, electricity_price: float | None = None, peak_price: float | None = None, off_peak_price: float | None = None, peak_hours: str = "08:00-22:00", location_rates_json: str | None = None, car_id: int | None = None) -> str`

- 校验：日期同现有约定（`_validate_days`、`_parse_date`）；`electricity_price/peak_price/off_peak_price` 若提供必须 > 0；`peak_hours` 通过 `_parse_peak_hours`，非法返回 `"❌ ..."`；`location_rates_json` 解析为 JSON，结构允许：
  - `{"<location>": 0.35}` 或 `{"<location>": {"peak": 1.2, "off_peak": 0.4}}`；键大小写敏感？设计用精确匹配 + 不区分大小写 fallback；非法 JSON/值类型返回 `"❌ ..."`。
- 默认费率：`electricity_price` 未传 → `ELECTRICITY_RATE_RMB`（0.6）；若未提供 peak/off_peak 则全部按 flat 价估算。
- 查询：窗口内已完成 `charging_processes`（id, start_date, charge_energy_added, cost, location via geofence/address, start_battery_level/end_battery_level）。
- 对每个会话计算（纯函数 `_calc_charging_costs(rows, params)`）：
  - location 键 = `COALESCE(geofence.name, address.display_name, "Unknown")`。
  - 费率选择优先级：location_rates 匹配 → 若匹配值是对象且提供 peak/off_peak 则按本地 start_date 时刻落在 peak_hours 内选峰/谷，否则 flat；否则若 peak_price/off_peak_price 提供 → 按 start 本地时刻选峰/谷；否则 flat（electricity_price 或默认）。
  - `estimated_cost = kwh * selected_rate`；`recorded_cost = cp.cost`（可能 null/0）。
  - 按 location 聚合：sessions、kwh、recorded_cost_sum、estimated_cost_sum、`recorded_minus_estimated`；按月份聚合：month、kwh、estimated_cost、recorded_cost。
  - 总计：total_kwh、total_estimated_cost、total_recorded_cost、sessions_with_recorded_cost。
  - 说明：分时按充电开始时刻近似；会在输出 `notes` 中注明。
- 输出 JSON：`period, rates_used, summary{}, by_location[], by_month[], notes[]`；附 `markdown_table` 可选（方便直接展示）。无会话 → 友好提示。
- 缓存 15min。Key：`_vkey("charging_cost_report", car, start_iso, end_iso, prices..., peak_hours, location_rates_json or "")`（注意 key 长度/可哈希，用规范化后的字符串）。

#### 19. `tesla_trip_stitch(days: int = 30, max_stop_min: int = 120, min_distance_km: float = 0.0, limit: int = 20, car_id: int | None = None) -> str`

- 校验：`days` 用 `_validate_days`；`max_stop_min` 1..1440；`min_distance_km` >= 0；`limit` 1..100。
- 查询窗口内 `drives`（按 `start_date ASC`，上限 `LIMIT_TRIP_STITCH`）：id、start/end_date、distance、duration_min、start/end address display_name、start/end ideal range、outside_temp_avg。缺 `end_date` 的 drive（进行中）忽略或截断（设计：过滤 end_date IS NOT NULL；进行中行程不拼）。
- 纯函数 `_stitch_trips(drives, max_stop_min, min_distance_km)`：
  - 遍历按 start 排序的 drives；若当前 trip 存在且 `gap_min = (next.start - prev.end)` 满足 `0 <= gap_min <= max_stop_min`，则并入同一 trip（记录该停留点：地点=prev.end_location、到达=prev.end_date、离开=next.start_date、stay_min=gap_min）；否则开启新 trip。
  - 每个 trip：start_time、end_time、drive_count、stop_count = drive_count-1、total_distance_km、total_duration_min、total_elapsed_min、estimated_kwh（有效行求和）、avg_wh_per_km（total_kwh / 有效续航行程里程，缺则 null；实施裁定：与 Review Focus 一致，缺续航行程的里程不计入分母，total_distance_km 仍含全部行程）、excluded_drives、avg_outside_temp_c（有值平均）、waypoints: 各 drive 的 from/to 地点、stops: 停留点列表、`date`（本地）。
  - 过滤：`total_distance_km >= min_distance_km`；按 start_time 倒序，返回前 `limit` 条；`total_trips_found` 为过滤后总数（截断前）。
- 输出 JSON：`period_days, max_stop_min, total_trips_found, returned, trips: [...]`, `capped`（若输入 drives 触顶）。
- 无数据 → 友好提示。
- 缓存 10min。Key：`_vkey("trip_stitch", car, days, max_stop_min, min_distance_km, limit)`。

---

## 数据表与字段清单（新工具引用）

| 表 | 字段 |
|---|---|
| `drives` | id, car_id, start_date, end_date, distance, duration_min, speed_max, power_max, power_min, start_ideal_range_km, end_ideal_range_km, outside_temp_avg, start_address_id, end_address_id（+ 现有代码已用的 start/end 关联） |
| `charging_processes` | id, car_id, start_date, end_date, charge_energy_added, start_battery_level, end_battery_level, duration_min, cost, geofence_id, address_id |
| `charges`（新） | charging_process_id, date, battery_level, charger_power, charger_voltage, charger_actual_current, charger_phases, fast_charger_present, charge_energy_added |
| `positions` | id, date, latitude, longitude, speed, power, elevation, battery_level, ideal_battery_range_km, is_climate_on, inside_temp, outside_temp, tpms_pressure_fl/fr/rl/rr（battery_heater 可选） |
| `states` | state, start_date, end_date |
| `addresses` | id, display_name, name, city, state, country, latitude, longitude |
| `geofences` | id, name, latitude, longitude, radius |
| `cars` | id, name, model, efficiency, display_priority |
| `updates` | 现有工具使用，不新增 |

---

## 测试策略

1. **先修复基线**：`test_all.py` line 739 的既有崩溃（inspect 目标改为 `_achievements_compute` 或按实际结构断言），确保 `python3 test_all.py` 退出码 0 后再加新测试。
2. **Layer 1 纯逻辑单测**：为 `_calc_streaks`、`_calc_real_range`、`_analyze_charging_curve`、`_calc_sleep_quality`、`_calc_period_deltas`、`_stitch_trips`、`_parse_peak_hours`、`_calc_charging_costs`、`_sample_points`、alerts 排序/TPMS 阈值、`_escape_xml` 等写确定性用例（含空数据、NULL 字段、跨时区日期、跨天 peak_hours、闰年/2-29、能源数据缺失、负数/零除保护）。
3. **Layer 2 全部工具 smoke**：`test_all.py` 自动发现所有 `@mcp.tool()`，无需逐一登记，但需在 `TOOL_ARGS` 为需要参数的卡（如 `generate_share_card` 指定 `card_type`）补默认参数，并在 `_fake_query` / `_fake_query_one` 增加新 SQL fingerprint 分支，让每个新工具在 fake DB 下走主路径并断言返回的是非空 `str`。至少每个新工具的 key 字段出现在 fake 返回里（如 annual review 的 summary、alerts 的 alerts 列表）。
4. **Layer 3 错误路径**：新增非法参数用例（非法年份/月份/month 格式、非法 metric、charge_id 不存在、非法 peak_hours、非法 location_rates_json、min_trips 越界、days 越界）。
5. **既有回归保护**：保持 38 个旧工具测试全部通过；确认 `_vkey` 前缀检查测试不出现裸前缀（新 key 全部用 `_vkey`）；确认新增 `LIMIT_*` 都是环境变量可配置。
6. **可选依赖缺失**：新工具不调用 AMAP/QWeather，测试无需设置对应 key。

## 分阶段交付

- **Phase 1（P0 核心，8 个工具 + 基线修复 + 展示 ID）**：`tesla_annual_review`、`tesla_driving_heatmap`、`tesla_charging_curve`、`tesla_real_range`、`tesla_sleep_quality`、`tesla_alerts`、`tesla_records_book`、`tesla_drive_detail`；`tesla_drives`/`tesla_charges` 行内加 ID；修复 `test_all.py` 基线。
- **Phase 2（P1 洞察与足迹，8 个工具）**：`tesla_city_footprint`、`tesla_charging_habits`、`tesla_charging_stability`、`tesla_route_compare`、`tesla_period_insights`、`tesla_parking_status`、`tesla_fleet_overview`、`tesla_on_this_day`。
- **Phase 3（P2 分享与成本，3 个工具 + 发布收尾）**：`tesla_charging_cost_report`、`tesla_trip_stitch`、`generate_share_card`（含底层 `_..._data` 重构）、更新 README/README_en/CHANGELOG/CLAUDE.md、`__version__` → `1.3.0`、FastMCP instructions 工具数量。
