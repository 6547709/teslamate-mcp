# 更新日志 / Changelog

> **语言 / Language**: 默认中文（Default: 中文）。每个版本条目先列中文，再列英文。
> Each release entry lists **中文 first, English second**. 历史版本（v1.2.2 及之前）仅英文，v1.2.3 起转为双语。

所有重要变更都会记录在此文件。

格式遵循 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/spec/v2.0.0.html)。

All notable changes are documented in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.5.1] - 2027-01-01

### 新功能 / New features

**0 项数据库改动**，工具数 58 → **67**。

#### 中文

- `tesla_trip_feasibility`：预测到达电量并建议出发电量，综合个人能耗、天气、海拔和高德真实路线（可选）。
- `tesla_energy_breakdown`：解释一次行程为什么比平时多用或少用电。
- `tesla_charger_ranking`：快充站红黑榜。
- `tesla_update_impact`：车机升级前后的同温度能耗对比。
- `generate_sale_report`：卖车用的车况报告，不含 VIN 和地址。
- `tesla_achievement_wall`：36 个终身成就。
- `generate_track_poster`：年度轨迹海报（PNG），自动隐去最常去的两个地点周边。
- `get_car_diary_material`、`generate_car_trivia`：爱车日记和问答游戏。
- 6 个 MCP 提示模板，以及热力图、充电曲线、成就墙、充电站红黑榜的对话内图表（MCP Apps）。

#### English

- `tesla_trip_feasibility`: arrival battery prediction and departure charge advice from personal consumption, weather, elevation and optional AMAP routing.
- `tesla_energy_breakdown`: why a drive used more or less than usual.
- `tesla_charger_ranking`: fast-charger red/black list.
- `tesla_update_impact`: consumption before and after software updates at matching temperatures.
- `generate_sale_report`: condition report for selling the car, without VIN or addresses.
- `tesla_achievement_wall`: 36 lifetime badges.
- `generate_track_poster`: PNG poster of a year's tracks, hiding the area around the two most visited places.
- `get_car_diary_material` and `generate_car_trivia`: car diary and quiz.
- 6 MCP prompt templates, plus in-chat charts (MCP Apps) for the heatmap, charging curve, achievement wall and charger ranking.

### 修复与性能 / Fixes and performance

性能与统计口径修复，**0 项数据库改动**。

#### 中文

##### ⚡ 性能

- 位置历史、状态历史、胎压历史、驻车掉电、睡眠质量、充电费用报告：缓存 key 不再包含当前时间，重复调用可以命中缓存。
- `tesla_location_history`：改为按行程间隔计算停留时间，不再扫描 `positions`；休眠期间的停车时间也会计入，同名地点合并。
- `tesla_records_book`：海拔纪录不再对全部采样点做聚合排序。
- 围栏查询移出事件循环；同一结果的多个等待者之一断开连接时，不再影响其他调用者。

##### 🐛 修复

- 地理编码缓存文件在进程退出时被空数据覆盖。
- stdio 模式下日志写入 stdout，可能干扰 MCP 协议，现改为 stderr。
- 仅部分充电缺少费用时，总费用偏低。现在逐条估算缺失费用；明确记录为 0 的仍按免费计算。涉及月报、月度汇总、节省计算、周期洞察、车队概览和月度分享卡。
- 时区：天气日期、默认报告月份、驾驶评分月份和周能耗分组统一使用 `TIMEZONE`。天气查询全部失败的结果不再缓存。
- 充电中的电量、续航和已充电量读取最新 `charges` 采样（仅当它比最新位置记录更新时）。
- 采样达到上限时保留最新数据，并返回 `capped` 提示；`TESLA_LIMIT_CHARGING_STABILITY_ROWS` 默认值由 5000 改为 30000。
- 月度分享卡能耗与月报口径一致；进行中的年度回顾只与去年同期比较；人格画像不再把未来时间算作闲置。
- 急刹/急加速按速度变化率判断，不再受采样间隔影响。
- 每日任务跳过缺失续航的行程；状态历史按查询窗口裁剪；`tesla_savings` 不同参数不再共用缓存。

#### English

Performance and metric fixes, **no database changes**.

##### ⚡ Performance

- Location, state, TPMS, vampire-drain, sleep-quality and charging-cost tools no longer put the current time in their cache keys, so repeated calls hit the cache.
- `tesla_location_history` derives stays from the gaps between drives instead of scanning `positions`; time asleep now counts and same-name places are merged.
- `tesla_records_book` no longer sorts every sample inside an aggregate for elevation records.
- Geofence lookups run off the event loop; one cancelled caller no longer fails others waiting on the same result.

##### 🐛 Fixed

- The geocode cache file was overwritten with empty data on exit.
- Logs went to stdout in stdio mode, where they can corrupt the MCP stream; they now go to stderr.
- Totals were too low when only some charges lacked a cost. Missing costs are now estimated per session; a recorded 0 stays free.
- Weather dates, the default report month, driving-score months and weekly efficiency all use `TIMEZONE`. Fully failed weather lookups are not cached.
- While charging, SOC, range and added energy come from the newest `charges` sample when it is newer than the latest position.
- Capped queries keep the newest data and report `capped`; `TESLA_LIMIT_CHARGING_STABILITY_ROWS` now defaults to 30000 (was 5000).
- The monthly share card uses the monthly report's efficiency basis; an in-progress annual review compares with the same span of last year; persona no longer counts future hours as idle.
- Hard braking and acceleration are judged by rate of change, independent of sampling interval.
- Daily quests skip drives without range data; state history is clipped to the window; `tesla_savings` calls with different parameters no longer share a cache entry.

## [1.5.0] - 2026-12-19

### 中文

数据质量与查询优化版本 —— **0 项数据库改动**，新增 1 个只读诊断工具，修复 5 项真实数据问题。

#### ✨ 新增

- `tesla_data_quality` — 只读数据质量诊断：未结束充电/行程、缺失充电费用与估算影响、缺失采样曲线、缺失续航/地址、数据新鲜度，返回问题数量、样例 ID 和汇总状态。

#### 🐛 修复

- `tesla_annual_review`：缺失充电费用按 `TESLA_ELECTRICITY_RATE_RMB` 估算，新增 `cost_estimated` 标记（年度及月度），避免费用为 0 导致同比失真。
- `get_charging_vintage_data`：改用 `charging_processes.position_id` 直接关联 `positions`，并为缺失 `position_id`/温度保留回退查询，显著降低冷启动耗时。
- `generate_monthly_driving_report`：平均能耗改用行驶续航差值计算，与年度回顾口径一致；缺失充电费用按传入电价估算。
- `tesla_alerts`：检查全部未结束充电记录，返回未结束数量、超时数量及样例 ID，不再被最新一条记录遮蔽。
- `tesla_records_book`：多个独立查询改为受限并发执行；为海拔、温度、充电费用与电量纪录补充日期和充电 ID。

#### ✅ 测试

- `test_all.py` 新增 9 项回归断言，共 **405 项全部通过**。

### English

Data quality and query optimization release — **0 database changes**, +1 read-only diagnostic tool and 5 fixes from real-data review.

#### ✨ Added

- `tesla_data_quality` — read-only diagnostic audit: unclosed charges/drives, missing charging cost and estimated impact, missing samples, missing range/address, data freshness; returns counts, sample IDs and summary status.

#### 🐛 Fixed

- `tesla_annual_review`: estimates missing charging cost at `TESLA_ELECTRICITY_RATE_RMB` and exposes `cost_estimated` (summary and monthly), avoiding zero-cost YoY distortion.
- `get_charging_vintage_data`: joins `positions` directly via `charging_processes.position_id` with a fallback for null position/temperature, greatly reducing cold-start latency.
- `generate_monthly_driving_report`: average efficiency now uses drive range delta (consistent with annual review); missing charging cost uses the supplied price.
- `tesla_alerts`: inspects all unclosed charging records, reporting count, stale count and sample IDs instead of being masked by the newest record.
- `tesla_records_book`: independent queries now run with bounded concurrency; elevation, temperature, charge energy/cost records include dates and charge IDs.

#### ✅ Tests

- `test_all.py` adds 9 regression assertions; **405 passed**.

## [1.4.0] - 2026-12-19

### 中文

天气功能接入免费 Open-Meteo —— **0 项数据库改动**。

#### ✨ 新增

- 默认天气源改为 **Open-Meteo**（非商用免费、无需注册和 API Key，约 10,000 次/天）：
  - `tesla_weather` 实时天气开箱即用
  - `tesla_efficiency_by_weather` 使用 Open-Meteo 历史归档回填历史天气
  - `tesla_trip_cost` / `tesla_vampire_drain` 的天气展示自动生效
- 新增环境变量：
  - `WEATHER_PROVIDER=auto`（默认；配置了和风则优先和风，否则 Open-Meteo）、`open-meteo`、`qweather`、`off`
  - `TESLA_OPEN_METEO_TIMEOUT`（默认 8 秒）
- 保留和风天气（QWeather）作为可选后端；Open-Meteo 输出附带数据来源署名（CC BY 4.0）

#### 🐛 修复 / 改进

- Open-Meteo WMO 天气码映射到 clear / cloudy / rain / snow / fog / wind 分组，并补充风力、风向、能见度等字段
- 回归测试增至 **395 项，全部通过**

### English

Free Open-Meteo weather provider — **0 database changes**.

#### ✨ Added

- Default weather source is now **Open-Meteo** (free for non-commercial use, no signup or API key, ~10k calls/day):
  - `tesla_weather` real-time weather works out of the box
  - `tesla_efficiency_by_weather` back-fills historical weather from Open-Meteo's archive API
  - `tesla_trip_cost` / `tesla_vampire_drain` weather display activates automatically
- New environment variables:
  - `WEATHER_PROVIDER=auto` (default: QWeather if configured, else Open-Meteo), `open-meteo`, `qweather`, or `off`
  - `TESLA_OPEN_METEO_TIMEOUT` (default 8s)
- QWeather remains available as an optional backend; Open-Meteo outputs include the required CC BY 4.0 data credit

#### 🐛 Fixes / Improvements

- Maps Open-Meteo WMO weather codes to clear / cloudy / rain / snow / fog / wind buckets and fills wind, direction, visibility, pressure and humidity fields
- Regression tests now at **395 checks passing**

## [1.3.4] - 2026-12-19

### 中文

全量 57 工具真实数据库复测后的补丁版本 —— **0 项数据库改动**。

#### 🐛 修复

- `tesla_monthly_summary`：月度汇总 SQL 中的停车耗电 CTE 模板占位符未通过 f-string 展开，导致真实数据库报 `not all arguments converted during string formatting`；现已正确展开并绑定全部 16 个参数
- `tesla_savings`：「本月」里程/充电量统计改用 `TIMEZONE`（默认 `Asia/Shanghai`）本地自然月边界，不再依赖 PostgreSQL 会话时区，避免月初数据与年度回顾不一致
- `get_charging_vintage_data`：指定 `charge_id` 查询时补上 `cp.id` 字段，返回正确的 `charge_id` 而非 `null`
- 回归测试增至 **372 项，全部通过**

### English

Patch release after re-testing all 57 tools against a real database — **0 database changes**.

#### 🐛 Fixes

- `tesla_monthly_summary`: the vampire-drain CTE placeholders in its monthly summary SQL were not expanded via f-string, causing `not all arguments converted during string formatting` on a real database; now expanded with all 16 parameters bound correctly
- `tesla_savings`: "this month" distance/charging aggregates now use the `TIMEZONE` (default `Asia/Shanghai`) local calendar-month boundaries instead of relying on the PostgreSQL session timezone, matching other monthly reports at month edges
- `get_charging_vintage_data`: the explicit `charge_id` query now selects `cp.id`, returning the requested session ID instead of `null`
- Regression tests now at **372 checks passing**

## [1.3.3] - 2026-12-19

### 中文

启用车辆能耗参数后的补充修复 —— **0 项数据库改动**。

#### 🐛 修复

- `tesla_drive_detail`：不足 0.1 km 的微行程不再返回无意义的 `energy_estimated_kwh` / `wh_per_km`（返回 `null`），避免显示数千 Wh/km
- `generate_share_card` drive 卡：里程为 0.0 km 时不再显示离谱能耗估算
- 回归测试增至 **369 项，全部通过**

### English

Follow-up fixes after enabling car energy config — **0 database changes**.

#### 🐛 Fixes

- `tesla_drive_detail`: micro drives under 0.1 km no longer emit meaningless `energy_estimated_kwh` / `wh_per_km` values (now `null`), avoiding multi-thousand Wh/km figures
- `generate_share_card` drive card: 0.0 km drives no longer show absurd energy estimates
- Regression tests now at **369 checks passing**

## [1.3.2] - 2026-12-19

### 中文

真实数据库 v1.3.1 复测后的补丁版本 —— **0 项数据库改动**。

#### 🐛 修复

- `tesla_charging_curve`：过滤明显不合理的采样电压（TeslaMate 直流快充样本中可能存储 2V 之类占位值）与 0A 电流，避免曲线每桶都显示虚假的 `voltage_v: 2.0` / `current_a: 0.0`；无效时返回 `null`
- `tesla_charging_stability`：当存在采样行但没有可分析的交流会话时补充 `note` 说明，不再只返回空的 `sessions` 数组
- 回归测试增至 **367 项，全部通过**

### English

Patch release after re-testing v1.3.1 against a real database — **0 database changes**.

#### 🐛 Fixes

- `tesla_charging_curve`: ignores implausible sample voltage (TeslaMate DC fast-charge rows may store placeholders like 2V) and zero current, so buckets no longer report bogus `voltage_v: 2.0` / `current_a: 0.0`; emits `null` instead
- `tesla_charging_stability`: adds a `note` when sample rows exist but no analyzable AC session is found, instead of returning an empty `sessions` array with no explanation
- Regression tests now at **367 checks passing**

## [1.3.1] - 2026-12-19

### 中文

真实 TeslaMate 数据库端到端验证后的补丁版本 —— **0 项数据库改动**。

#### 🐛 修复

- `tesla_charging_curve` / `tesla_charging_stability`：SQL 使用了不存在的 `charges.charger_current` / `charger_phase` 列（TeslaMate 实际列名为 `charger_actual_current` / `charger_phases`），导致采样遥测被误判为不可用。现已改用真实列名，充电曲线与交流充电稳定性恢复工作
- `generate_share_card` annual 卡片：未配置车辆能耗参数时不再错误显示 `平均能耗：0.0 Wh/km`，改为 `N/A`
- `tesla_period_insights`：`avg_wh_per_km` 缺失时 `deltas` 保持 `null`（`direction: "n/a"`），不再伪装成 `0.0`
- `tesla_annual_review.share_card_markdown`：温度统一使用 `°C` / `°F`，与其他分享卡一致
- `tesla_real_range`：未配置车辆能耗参数时 `rated_range_km` 返回 `null` 并给出明确提示，不再暴露占位值 `1.0`
- `tesla_route_compare`：排除起终点地址相同的微行程（如 0.1 km 挪车），避免刷屏掩盖真实通勤路线
- `tesla_records_book`：海拔记录过滤明显异常 GPS 值（保留 -500m ~ 6000m）
- `generate_share_card` SVG：长地址/路线按显示宽度自动换行，避免超出 600px 卡片宽度
- 补充上述问题的回归测试（365 项全部通过），并修正设计文档中的 `charges` 列名

### English

Patch release after end-to-end testing against a real TeslaMate database — **0 database changes**.

#### 🐛 Fixes

- `tesla_charging_curve` / `tesla_charging_stability`: SQL referenced nonexistent `charges.charger_current` / `charger_phase` columns (TeslaMate uses `charger_actual_current` / `charger_phases`), so per-sample telemetry was wrongly reported unavailable. Now uses the real column names, restoring the charging curve and AC stability tools
- `generate_share_card` annual card: no longer renders `0.0 Wh/km` when car energy config is unset; shows `N/A`
- `tesla_period_insights`: missing `avg_wh_per_km` stays `null` in `deltas` (`direction: "n/a"`) instead of becoming `0.0`
- `tesla_annual_review.share_card_markdown`: temperatures now use `°C` / `°F` consistently with other share cards
- `tesla_real_range`: `rated_range_km` is `null` with a clear note when car energy config is missing, instead of leaking the `1.0` placeholder
- `tesla_route_compare`: excludes same start/end address micro-trips (e.g. 0.1 km shuffles) that flooded the top routes
- `tesla_records_book`: elevation records filter obvious GPS outliers (keeps -500m to 6000m)
- `generate_share_card` SVG: long addresses/routes wrap by display width instead of overflowing the 600px card
- Added regression tests for all of the above (365 checks passing) and corrected `charges` column names in the design doc

## [1.3.0] - 2026-12-19

### 中文

受 Mytess iOS 客户端启发的新工具版本 —— **0 项数据库改动**，全部为只读查询。工具数量 **38 → 57**（新增 19 个），新增洞察、充电深度、行程足迹与分享卡片四大类能力。

#### ✨ 新增工具（19 个）

**洞察与健康**
- `tesla_annual_review` — 年度回顾：总行驶/充电/成本、月度趋势、极值、同比与分享卡 Markdown
- `tesla_period_insights` — 本周/本月 vs 上期等长滑动窗口对比 + 中文亮点洞察
- `tesla_on_this_day` — 历史「那年今日」行程与充电回忆（2/29 自动跳过非闰年）
- `tesla_driving_heatmap` — 年度驾驶日历热力图（ASCII 网格，里程/行程次数两种指标）
- `tesla_sleep_quality` — 睡眠质量评分（睡眠率、唤醒次数、评分与建议）
- `tesla_alerts` — 主动告警：低电量、充电长时间未结束、驻车异常掉电、长期未移动、TPMS 异常
- `tesla_parking_status` — 当前停车/充电/行驶状态、停车时长、位置与附近围栏
- `tesla_fleet_overview` — 多车对比总览：周期/终身统计与排行
- `tesla_records_book` — 名人堂：终身或年度驾驶/充电纪录

**充电深度**
- `tesla_charging_curve` — 按 SOC 的充电功率曲线，可选对比近期直流快充
- `tesla_charging_habits` — 充电习惯评分（SOC 区间分布、浅充浅放、直流占比）
- `tesla_charging_stability` — 交流充电稳定性（电压跌落、电流降档、采样中断）
- `tesla_charging_cost_report` — 充电费用报告：统一/峰谷/按地点费率估算 + 与记录成本对比
- `tesla_real_range` — 按温度区间估算真实满电续航

**行程与足迹**
- `tesla_drive_detail` — 单次行程深度分析（速度/功率/海拔/电池曲线与事件）
- `tesla_route_compare` — 相同起终点路线对比（季节差异、最近 vs 平均）
- `tesla_trip_stitch` — 将短停分隔的连续行程拼成多段完整出行
- `tesla_city_footprint` — 点亮城市/省份/国家足迹

**分享卡片**
- `generate_share_card` — 生成行程/年度/月度/充电/城市/名人堂分享卡（Markdown 或 SVG，可隐藏终点）

#### 🔧 其他

- 新增 `TESLA_LIMIT_*` 行上限与 `TESLA_ALERT_*` / `TESLA_SLEEP_GOOD_RATIO` 阈值环境变量（见 README）
- `tesla_drives` 输出增加 `#drive_id`，`tesla_charges` 输出增加 `#session_id`，便于配合详情工具
- 修复 `calculate_eco_savings_vs_icev` 未传递 `icev_mpg`/`gas_price`/`electricity_price` 到计算函数与缓存键的问题
- 基础环境与依赖升级：Docker 基础镜像 `python:3.11-slim` → `python:3.13-slim` 并升级 pip；依赖下限提升至 `fastmcp>=4.2.10`、`httpx>=0.29.0`、`psycopg2-binary>=2.9.13`、`cryptography>=51.0.1`；Python 最低版本 3.11；GitHub Actions 升级至最新主版本
- 文档、测试基线修复与新增 v1.3 回归测试（全量通过）

### English

A Mytess iOS client-inspired feature release — **0 database changes**, all read-only queries. Tool count **38 → 57** (+19 tools) across insights, charging deep dive, trips/footprint and share cards.

#### ✨ New tools (19)

**Insights & Health**
- `tesla_annual_review` — annual wrap-up: totals, monthly trend, extremes, YoY comparison, share card markdown
- `tesla_period_insights` — this week/month vs previous equal-length period with highlights
- `tesla_on_this_day` — "on this day" memories from past years (Feb 29 skips non-leap years)
- `tesla_driving_heatmap` — annual driving calendar heatmap (ASCII grid; distance or trips)
- `tesla_sleep_quality` — sleep quality score (sleep ratio, wakeups, grade and tips)
- `tesla_alerts` — proactive alerts: low battery, unfinished charge, vampire drain, parked too long, TPMS
- `tesla_parking_status` — current parked/charging/driving status, parked duration, location and nearby geofence
- `tesla_fleet_overview` — multi-car comparison: period/lifetime stats and rankings
- `tesla_records_book` — hall of fame: lifetime or per-year driving and charging records

**Charging Deep Dive**
- `tesla_charging_curve` — charging power curve by SOC with optional DC session comparison
- `tesla_charging_habits` — charging habit score (SOC band distribution, shallow cycling, DC share)
- `tesla_charging_stability` — AC charging stability (voltage drop, current derating, sample gaps)
- `tesla_charging_cost_report` — cost report: flat/TOU/per-location tariff estimates vs recorded cost
- `tesla_real_range` — real-world full-charge range estimated by temperature band

**Trips & Footprint**
- `tesla_drive_detail` — deep dive into one drive (speed/power/elevation/battery profile and events)
- `tesla_route_compare` — compare repeated routes (seasonality, latest vs average drift)
- `tesla_trip_stitch` — stitch drives separated by short stops into multi-leg trips
- `tesla_city_footprint` — cities/provinces/countries visited ("lit up" footprint)

**Share Cards**
- `generate_share_card` — shareable drive/annual/monthly/charge/city/records card (Markdown or SVG, optional hide endpoint)

#### 🔧 Other

- New `TESLA_LIMIT_*` row caps and `TESLA_ALERT_*` / `TESLA_SLEEP_GOOD_RATIO` thresholds (see README)
- `tesla_drives` output now includes `#drive_id`; `tesla_charges` includes `#session_id` for detail tools
- Fixed `calculate_eco_savings_vs_icev` not forwarding `icev_mpg`/`gas_price`/`electricity_price` to the compute function and cache key
- Base environment & dependency upgrades: Docker base image `python:3.11-slim` → `python:3.13-slim` with pip upgrade; dependency floors raised to `fastmcp>=4.2.10`, `httpx>=0.29.0`, `psycopg2-binary>=2.9.13`, `cryptography>=51.0.1`; minimum Python 3.11; GitHub Actions upgraded to latest major versions
- Docs updates, baseline test fixes and new v1.3 regression tests (full suite passing)

## [1.2.5] - 2026-08-04

### 中文

正确性 + 性能补丁版本 —— **0 项数据库改动**。本版本修复 **7 个 HIGH 严重度 Bug**(数据错误、单位错算、跨日时区漂移、并发死锁等),并完成 **6 项性能优化**(异步化、并行、缓存、连接复用、写盘去抖)。共修改 ~352 行代码 + 新增 ~334 行测试代码,所有改动均为只读 SELECT 查询优化或 Python 逻辑改进,可直接 `git pull` 升级,无需迁移或停机。

#### 🐛 Bug 修复(7 项)

**数据正确性(7 项)**

- **BUG-A `tesla_live` 速度单位错算**:TeslaMate `positions.speed` 存的就是 km/h,但代码当作 m/s 处理 —— 100 km/h 真实速度被报告成 360 km/h(3.6 倍虚高)。已改为直接使用 km/h 值,imperial 走 `0.621371` 换算。
- **BUG-B `NULL` 续航产生虚假能耗**:多工具的 `(start_ideal_range_km - end_ideal_range_km) * kwh_per_km` 计算中,只要任一端为 NULL,Python `or 0` 把缺失当作 0,产出 `(400-0)*0.15 = 60 kWh` 之类的巨型虚假能耗。10 处 SQL 聚合已加 `IS NOT NULL` 谓词 + `FILTER` 子句,`tesla_drives` 循环已改用 `is None` 跳过缺失行。
- **BUG-C `end_date` 跨 DST 边界错位**:9 个工具用 `parse_date(end) + timedelta(days=1)` 构造排他右边界,在 DST 春令时(23h 日)多算 1h、秋令时(25h 日)少算 1h。新增 `_next_local_day()` helper,改用"下一个本地日历日"再 `_parse_date`,对所有时区 DST 安全。
- **BUG-D 月度吸血鬼误判长驾驶为停车耗电**:`_monthly_report_compute` / `tesla_monthly_summary` 的 `events` CTE 丢失 `kind` 字段,导致一次 10h 长驾驶的 `drive_start → drive_end` 配对被错误归入 vampire(20% 电量差算成停车耗电)。已加 `kind='drive_end' AND next_kind IN ('drive_start','charge_start')` 过滤,并把硬编的 8h/168h 阈值改为 `%s` 参数,统一与 `VAMPIRE_MIN_HOURS`/`VAMPIRE_MAX_HOURS` 对齐。
- **BUG-E `get_vehicle_persona_status` 忽略 `year/month` 截止**:工具计算了 start 和 end,但所有 SQL 只用 `start_date >= cutoff`,end 边界从未传进去。请求 2025 年 1 月实际返回 1 月至今所有数据,`idle_percentage` 分母与分子口径不一致。已为 3 处查询加 `FILTER ... AND start_date < end_boundary`,state 区间按 `[start, end]` 裁剪。
- **BUG-F `tesla_location_history` 报"跨度"而非"累计停留"**:SQL 用 `MAX(date) - MIN(date)` 计算 `span_hours`,周一停 1h + 周五停 1h → 报告 120h。已改用 `LAG()` + 同聚类内 `SUM(stay_seconds)`,跨聚类 / 间隔 > 30 分钟的采样正确排除。
- **BUG-G `_cached_result` 不是 cancellation-safe**:leader 任务被取消时 `CancelledError` 不被 `except Exception` 捕获,共享 future 永远 pending,follower 死锁;follower 取消时 `await` 传播取消到共享 future,后续 `set_result` 抛 `InvalidStateError`。已改 `except BaseException` + follower 走 `asyncio.shield(inflight)`,set 前检查 `done()`。

#### ⚡ 性能优化(6 项)

- **OPT-1 `_savings_compute._merge` 异步化**:嵌套 sync 函数调 `_query_one` 阻塞事件循环,statement_timeout=30s 触发时整个 MCP 服务器冻结 30 秒。已改为 `async def _merge` + `_query_one_async`,无事件循环阻塞。
- **OPT-2 `TESLA_DB_MAXCONN` env 真正生效**:之前硬编 `maxconn=8`,但错误消息引导运维提高 `TESLA_DB_MAXCONN`,实际无效。已读取 env(`maxconn`/`minconn` 均支持),启动日志输出实际值。
- **OPT-3 13 个昂贵工具加缓存**:`tesla_vampire_drain` / `tesla_driving_score` / `tesla_location_history` / `tesla_state_history` / `tesla_tpms_history` / `tesla_monthly_driving_report`(24h 历史 / 5min 当月)/ `tesla_driving_score` / `check_driving_achievements` / `check_daily_quest` / `get_driver_profile` / `get_charging_vintage_data` / `generate_weekend_blindbox` / `generate_travel_narrative_context` / `get_longest_trip_on_single_charge` / `calculate_eco_savings_vs_icev` 全部包装 `_cached_result(_vkey(...), ttl=...)`,LLM agent 重试 / 后续问题时不再重复全表扫。
- **OPT-12 QWeather `asyncio.gather` 并行**:`tesla_vampire_drain` 5 个停车点 + `tesla_efficiency_by_weather` 60 个采样 × 2 调用,均从串行改为并行。**实测加速 5x**(serial 0.51s → parallel 0.10s),最坏情况 5×8s=40s 串行 → ~8s 并行。
- **OPT-13 `httpx.AsyncClient` 模块级单例**:5 个调用点(AMAP / QWeather ×3 / Nominatim)每次都新建 client → 50-200ms TCP/TLS 握手。已抽 `_get_http_client()`,atexit 时 `aclose()`。每次 QWeather 调用省 ~100ms。
- **OPT-14 geocode cache 紧凑 JSON + 去抖**:每次 miss 全文件重写 + `indent=2`(150KB 在锁内串行执行)→ 改 `separators=(",", ":")`(~40% 小)+ `threading.Timer` 去抖 1s 合并。20 个目的地 trip 计划从 3MB 写 + 150ms×20 等待,降到 30KB + 一次写。`atexit` 安全网保证未刷盘数据不丢失。

#### 测试

- 新增 `test_bugfixes.py` (334 行,无需 fastmcp/DB 即可运行):覆盖 7 个 bug 的核心逻辑 + 6 个优化的结构与行为断言,**14/14 测试组全部通过**(36 个独立断言)。
- 现有 `test_all.py` 仍 100% 兼容,继续覆盖 80+ smoke 测试。

#### 配置

- 新增 `TESLA_DB_MAXCONN` (默认 8) + `TESLA_DB_MINCONN` (默认 2),实际生效。
- `TESLA_GEOCODE_CACHE_DEBOUNCE_SEC` 默认 1.0s(可调)。
- 全部向后兼容,默认值与历史行为一致。

#### 备注

- **数据库访问仍然 100% 只读**。46 个 SQL 查询全部为 `SELECT` / `WITH...SELECT`,0 处 INSERT/UPDATE/DELETE/TRUNCATE/CREATE/ALTER/DROP/commit/rollback,`cur.execute` 仅 2 处(`_query` L815 / `_query_one` L845),后接 `fetchall()`/`fetchone()`。
- 所有 7 个 bug 修复均为只读 SELECT 查询文本优化或 Python 逻辑改进,部署无需任何 schema 迁移或权限变更,直接替换 `tesla.py` 即可生效。

---

### English

Correctness + performance patch release — **0 database changes**. Fixes **7 HIGH-severity bugs** (data errors, unit mistakes, DST drift, cancellation deadlock, etc.) and lands **6 performance optimizations** (async, parallel, cache, client reuse, debounced writes). **~352 lines modified + ~334 lines of tests added**; every change is a read-only SELECT text optimization or Python logic improvement — deployable via `git pull` with no migration or downtime.

#### 🐛 Bug fixes (7)

**Data correctness (7)**

- **BUG-A `tesla_live` speed unit wrong**: TeslaMate `positions.speed` is km/h, but the code treated it as m/s — 100 km/h was reported as **360 km/h** (3.6× inflation). Now uses km/h directly; imperial goes through `0.621371`.
- **BUG-B `NULL` range endpoints produced fake energy**: Multiple tools computed `(start - end) * kwh_per_km` with `or 0` coercion — if either endpoint was NULL, the missing side was treated as 0, producing e.g. `(400-0)*0.15 = 60 kWh` of phantom energy. Added `IS NOT NULL` predicates + `FILTER` clauses to 10 SQL aggregates; `tesla_drives` Python loop now uses `is None` to skip incomplete rows.
- **BUG-C `end_date` DST drift**: 9 tools built the exclusive end boundary as `parse_date(end) + timedelta(days=1)`, which over-counts 1h on spring-forward (23h) days and under-counts 1h on fall-back (25h) days. New `_next_local_day()` helper computes the *next local calendar date* then re-parses — DST-safe for all zones.
- **BUG-D Monthly vampire misclassified long drives as parked drain**: `_monthly_report_compute` / `tesla_monthly_summary` lost the `kind` column from the `events` CTE, so a 10h drive_end → drive_start pair (with 20% battery drop) was tallied as vampire drain. Added `kind='drive_end' AND next_kind IN ('drive_start','charge_start')` filter; hardcoded 8h/168h thresholds replaced with `%s` params bound to `VAMPIRE_MIN_HOURS`/`VAMPIRE_MAX_HOURS`.
- **BUG-E `get_vehicle_persona_status` ignored `year/month` end**: The tool computed `start` and `end`, but every SQL only used `start_date >= cutoff` — the end boundary was never passed. Querying `year=2025, month=1` returned everything from January through "now". Added `FILTER ... AND start_date < end_boundary` to all 3 queries; state intervals clipped to `[start, end]`.
- **BUG-F `tesla_location_history` reported span, not cumulative stay**: SQL used `MAX(date) - MIN(date)` for `span_hours` — Monday 1h + Friday 1h reported as ~120h. Replaced with `LAG()` + intra-cluster `SUM(stay_seconds)`. Cross-cluster transitions and >30min gaps correctly excluded.
- **BUG-G `_cached_result` was not cancellation-safe**: Leader task cancellation (a `BaseException`) wasn't caught by `except Exception`, leaving the shared future pending forever → follower deadlock. Follower cancellation propagated to the shared future → leader's `set_result` raised `InvalidStateError`. Now uses `except BaseException`, follower wraps in `asyncio.shield(inflight)`, and `set_*` checks `done()` first.

#### ⚡ Performance optimizations (6)

- **OPT-1 `_savings_compute._merge` async**: Nested sync function called `_query_one` blocking the event loop; a 30s `statement_timeout` froze the entire MCP server. Now `async def _merge` + `_query_one_async` — no event-loop block.
- **OPT-2 `TESLA_DB_MAXCONN` env actually works**: Hardcoded `maxconn=8` misled operators (the error message even told them to raise `TESLA_DB_MAXCONN`). Now reads env (`maxconn` + `minconn` both supported); startup log shows actual values.
- **OPT-3 13 expensive tools cached**: `tesla_vampire_drain` / `tesla_driving_score` / `tesla_location_history` / `tesla_state_history` / `tesla_tpms_history` / `generate_monthly_driving_report` (24h historical / 5min current month) / `check_driving_achievements` / `check_daily_quest` / `get_driver_profile` / `get_charging_vintage_data` / `generate_weekend_blindbox` / `generate_travel_narrative_context` / `get_longest_trip_on_single_charge` / `calculate_eco_savings_vs_icev` all wrapped in `_cached_result(_vkey(...), ttl=...)`. LLM agent retries / follow-ups no longer re-scan full tables.
- **OPT-12 QWeather `asyncio.gather` parallel**: 5 parking spots in `tesla_vampire_drain` + 60 samples × 2 calls in `tesla_efficiency_by_weather` — both moved from serial to parallel. **Measured 5× speedup** (serial 0.51s → parallel 0.10s); worst case 5×8s = 40s serial → ~8s parallel.
- **OPT-13 `httpx.AsyncClient` module-level singleton**: 5 call sites (AMAP / QWeather ×3 / Nominatim) each rebuilt a client → 50-200ms TCP/TLS handshake per call. Extracted `_get_http_client()`, `aclose()` on `atexit`. Saves ~100ms per QWeather call.
- **OPT-14 geocode cache compact JSON + debounced writes**: Every miss rewrote the entire 150KB JSON with `indent=2` under the cache lock. Now `separators=(",", ":")` (~40% smaller) + `threading.Timer` 1s debounce coalescing bursts. 20-destination trip planning: 3MB writes + 150ms×20 wait → 30KB + one write. `atexit` safety net guarantees no pending writes are lost.

#### Testing

- New `test_bugfixes.py` (334 lines, runs without fastmcp/DB): covers the core logic of all 7 bugs + structural and behavioural assertions for all 6 optimizations. **14/14 test groups pass** (36 individual assertions).
- Existing `test_all.py` remains 100% compatible, still covering 80+ smoke tests.

#### Configuration

- New `TESLA_DB_MAXCONN` (default 8) + `TESLA_DB_MINCONN` (default 2), both effective.
- `TESLA_GEOCODE_CACHE_DEBOUNCE_SEC` default 1.0s (tunable).
- All backward compatible — defaults preserve historical behaviour.

#### Notes

- **Database access remains 100% read-only**. All 46 SQL queries are `SELECT` / `WITH...SELECT`; 0 `INSERT/UPDATE/DELETE/TRUNCATE/CREATE/ALTER/DROP/commit/rollback`. `cur.execute` only fires from 2 sites (`_query` L815 / `_query_one` L845), both followed by `fetchall()`/`fetchone()`.
- All 7 bug fixes are read-only SELECT text optimizations or Python logic improvements — no schema migration, no permission changes needed. Drop in the new `tesla.py` and you're done.

---

## [1.2.4] - 2026-07-17

### 中文

稳定性与正确性补丁版本 —— **0 项数据库改动**。本版本修复 **22 个 bug**，覆盖 SQL schema 错列、时区错位、None/负值静默崩溃、HTTP 模式性能问题、缓存安全等。全部修复均为只读 SELECT 查询文本优化或 Python 逻辑改进，可直接 `git pull` 升级，无需迁移或停机。

#### Bug 修复

**SQL schema 错列（2 项）**

- `tesla_monthly_report` / `tesla_monthly_summary` 在 `events` CTE 的第 2 条 `UNION ALL` 分支里错误引用了 `d.battery_level` —— `drives` 表没有此列，运行时直接 `column does not exist`。已改为 `p.battery_level`（JOIN positions 后）。
- `get_charging_vintage_data` 引用了 `cp.outside_temp_avg` —— `charging_processes` 表没有此列（它在 `drives` 上）。已删除该字段，改为 `LEFT JOIN LATERAL positions` 按时间倒序取最近一条非空温度补回温度信息。

**时区与单位（3 项）**

- `tesla_monthly_report` 月份边界用 naive `datetime(year, month, 1)`，非 UTC 用户（如 `Asia/Shanghai`）的窗口被偏 ±14h。已改为 `datetime(..., tzinfo=USER_TZ).astimezone(timezone.utc)`，与兄弟工具对齐。
- `tesla_monthly_summary` 的 `date_trunc('month', start_date)` 依赖 PG session TZ。已改为 `date_trunc('month', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s)` 显式绑 USER_TZ。
- `tesla_weather` 当 QWeather API 缺 `temp`/`feelsLike` 时显示 `None°C` / `None°F`。已加 `if temp_c is not None` 守卫。

**输入校验与崩溃（5 项）**

- 9 个工具（`tesla_charging_history`、`tesla_drives`、`tesla_efficiency`、`tesla_location_history`、`tesla_state_history`、`tesla_tpms_history`、`tesla_vampire_drain`、`tesla_efficiency_by_weather`、`tesla_trips_by_category`）在 `days=None` 时崩 `TypeError: timedelta(days=None)`。新增 `_cutoff_from_days(None)` helper，None 自动落到 MAX_LOOKBACK_DAYS。
- `calculate_eco_savings_vs_icev`、`check_driving_achievements` 完全没有 `days` 校验。已加 `_validate_days`。
- `generate_weekend_blindbox` `months_lookback` 无校验，已加正整数 + ≤ MAX_LOOKBACK_DAYS/30 双重检查。
- `tesla_charging_by_location` 接受 `days=-1` 静默当成"全部时间"。已改为 `if days and days > 0:`。
- smoke test 阶段额外捕获：`tesla_drives(days=None)` 在 line 1928 `actual_days < days * 0.9` 仍崩 NoneType；`get_vehicle_persona_status(days_lookback=None)` 在校验入口 `None <= 0` 崩 TypeError。两处均已加 `is not None` 守卫。

**数据正确性（2 项）**

- `tesla_savings` 月度"估算能耗"实际用了 lifetime 全表（fallback SQL 无 `start_date` 谓词）。已加 `month_start_utc` 边界，月度查询只覆盖当月。
- `get_charging_vintage_data` 在删除 `cp.outside_temp_avg` 后温度字段永远 None（已被 LATERAL JOIN 修复补偿回来）。

**🔴 高严重性能 / 架构（4 项，B1–B4）**

- **B1 event-loop 阻塞**：38 个 async 工具直接调同步 psycopg2，HTTP 模式下并发全部串行。已加 `_query_async` / `_query_one_async` / `_cached_*_async` 4 个 async wrapper（内部 `asyncio.to_thread`），并把 64 处 async 函数内的同步 DB 调用转 async。
- **B2 cache stampede**：`_cached_result` 冷键 N 并发全部跑同一个重查询。已加 `_result_inflight: dict[str, asyncio.Future]`，第一个 misser 跑 `fn()`，其余 await 同一个 future。
- **B3 配置缺失静默归零**：`TESLA_CAR_PARAMS` 未设时 `kwh_per_km=0`，所有能耗静默变成 0。已加 `_check_car_config` helper，9 个能耗类工具入口检查并返回友好 ⚠️ 错误。
- **B4 3 工具无 days 校验**：见上。

**🟡 中严重（5 项，B5–B11）**

- **B5 QWeather 锁跨 loop**：`_qw_locid_flight_lock` 缓存的 `asyncio.Lock` 绑定第一次事件循环，新 loop 触发 `RuntimeError`。已改为 `(loop_id, lock)` tuple 并 `asyncio.get_running_loop()` 检查。
- **B6 QWeather 驱逐**：所有 in-flight 锁都占用时旧代码跳过驱逐、插入第 N+1 个键。已加 phase-2 force-evict 最旧键。
- **B7 坏连接放回 pool**：异常路径 `_pool.putconn(conn)` 把半坏连接放回 pool，导致下一个 8 个 caller 全失败。已加 `_put_conn_safe`：检测 `conn.closed`，坏连接 `putconn(close=True)`。
- **B8 连接池耗尽**：第 9 个并发直接裸 `PoolError`。`_get_conn` 加 retry loop（默认 2s / 50ms 步长），超时后抛友好 `RuntimeError("Database connection pool exhausted ...")`。
- **B9 cache version 隔离**：升级时缓存返回旧格式。已加 `_vkey(*parts) = f"v{__version__}:..."`，12 处 cache key 全部改名。升 v1.2.3→v1.2.4 时旧 key 前缀失配自动失效。
- **B11 narrative 无 LIMIT**：`generate_travel_narrative_context` 多年窗口一次返回所有 drives。已加 `LIMIT_NARRATIVE` (默认 500) + 窗口 ≤ `MAX_LOOKBACK_DAYS` 双重保护，capped 时响应带 `"Timeline truncated"` 警告。

**🟢 资源 / 死代码（4 项，B10、B12–B15）**

- **B10 ROUTINE_CACHE 泄漏**：每 car_id 只增不删。已加 `_routine_cache_prune` + `ROUTINE_CACHE_MAX=256` FIFO 上限。
- **B12** 见"时区与单位"。
- **B13** `check_driving_achievements` midnight-ghost 查了 `outside_temp_avg` / `end_address_id` 但消费者从未用。已删。
- **B14** `get_longest_trip_on_single_charge` 的 `LEAD(cp.end_date) AS next_charge_end` 算但从未引用。已删。
- **B15** `tesla_live` 单独跑一次 `SELECT state FROM states` 多余 round-trip。已合并到主查询的 `LEFT JOIN LATERAL`。

#### 测试

- `test_all.py` 新增 **21 条 REGRESSION-v1.2.4 断言**，加上 smoke test **80/80 全绿**。

#### 配置

- 新增 `TESLA_DB_POOL_RETRY_WINDOW_SEC`（默认 2.0）+ `TESLA_DB_POOL_RETRY_SLEEP_SEC`（默认 0.05）+ `TESLA_LIMIT_NARRATIVE`（默认 500）+ `TESLA_ROUTINE_CACHE_MAX`（默认 256）。全部向后兼容。

#### 备注

- **数据库访问仍然 100% 只读**。本版本共修改 ~743 行代码 + 新增 ~237 行测试代码，0 处 INSERT/UPDATE/DELETE/CREATE/ALTER/DROP/commit/rollback。

#### 一致性收尾（R-M1 ~ R-M5，2026-08-04 追加）

- **R-M1** `tesla_charges` 和 `get_vehicle_persona_status` 的 `days > 3650` 硬编码检查改为引用 `MAX_LOOKBACK_DAYS` 常量，`TESLA_MAX_LOOKBACK_DAYS` env 真正全工具生效。
- **R-M2** 5 处吸血鬼事件 CTE（4 个简单 + 1 个带坐标）抽取为共享常量 `_VAMPIRE_EVENTS_CTE` / `_VAMPIRE_EVENTS_CTE_WITH_COORDS` / `_VAMPIRE_ORDERED_CTE` / `_VAMPIRE_MATCH_FILTER`。消除 4× UNION ALL 重复，并把 2 处 `f"...{VAMPIRE_MIN_HOURS}..."` 字符串插值改为 `%s` 参数化绑定（堵 SQL 注入面）。
- **R-M3** `tesla_version` 的 `tool_count` fallback 从 `36` 改为 `38`（与实际 `@mcp.tool()` 注册数对齐）。
- **R-M4** `tesla_charging_by_location` 入口校验 `days < 0`（之前 `-30` 静默扫描全表），现在返回 `❌ days must be >= 0 (0 = all time)`。
- **R-M5** 收窄 4 处 `except Exception` 到具体异常类：
  - `_detect_version` → `(FileNotFoundError, SubprocessError, OSError)`
  - `importlib.metadata` × 2 → `PackageNotFoundError`
  - `_put_conn_safe` → `(OSError, psycopg2.Error)`
  - `tesla_live` 地理围栏 → `(psycopg2.Error, ValueError, KeyError, AttributeError)`

#### 测试

- `test_bugfixes.py` 扩展到 **19 个测试组 / 36+ 断言**，覆盖所有 bug fix、优化与 R-M 收尾。无 fastmcp/DB 依赖即可运行。

---

### English

Stability & correctness patch release — **0 database changes**. Fixes **22 bugs** spanning SQL schema errors, timezone mis-bucketing, silent crashes on None/negative inputs, HTTP-mode performance issues, and cache safety. Every fix is a read-only SELECT text optimization or Python logic improvement — deployable via `git pull` with no migration or downtime.

#### Bug fixes

**SQL schema errors (2)**

- `tesla_monthly_report` / `tesla_monthly_summary` referenced `d.battery_level` in the second `UNION ALL` branch of the `events` CTE — the `drives` table has no such column, causing `column does not exist` at runtime. Replaced with `p.battery_level` (after JOIN positions).
- `get_charging_vintage_data` referenced `cp.outside_temp_avg` — `charging_processes` has no such column (it lives on `drives`). Removed the column from the SELECT, then added `LEFT JOIN LATERAL positions` to recover the temperature reading (latest non-null `outside_temp` ≤ `cp.start_date`).

**Timezone & units (3)**

- `tesla_monthly_report` month boundaries used naive `datetime(year, month, 1)`, shifting the window by ±14h for non-UTC users (`Asia/Shanghai`, etc.). Replaced with `datetime(..., tzinfo=USER_TZ).astimezone(timezone.utc)` to match sibling tools.
- `tesla_monthly_summary`'s `date_trunc('month', start_date)` depended on the Postgres session timezone. Replaced with `date_trunc('month', start_date AT TIME ZONE 'UTC' AT TIME ZONE %s)` and bound `USER_TZ`.
- `tesla_weather` displayed `None°C` / `None°F` when QWeather omits `temp`/`feelsLike`. Added `if temp_c is not None` guard.

**Input validation & crashes (5)**

- 9 tools crashed with `TypeError: timedelta(days=None)` on `days=None`. Added `_cutoff_from_days(None)` helper that falls back to `MAX_LOOKBACK_DAYS`.
- `calculate_eco_savings_vs_icev`, `check_driving_achievements` had no `days` validation. Added `_validate_days`.
- `generate_weekend_blindbox` `months_lookback` was unbounded. Added positive-integer + ≤ MAX_LOOKBACK_DAYS/30 checks.
- `tesla_charging_by_location` silently accepted `days=-1` as "all time". Changed to `if days and days > 0:`.
- Smoke test caught two more downstream issues: `tesla_drives(days=None)` crashed at `actual_days < days * 0.9`; `get_vehicle_persona_status(days_lookback=None)` crashed at the `None <= 0` validation entry. Both fixed with `is not None` guards.

**Data correctness (2)**

- `tesla_savings` monthly fallback estimate was actually a lifetime scan (no `start_date` predicate). Added `month_start_utc` boundary.
- `get_charging_vintage_data` would have permanently lost temperature after the column removal — recovered via LATERAL JOIN.

**🔴 High severity (4, B1–B4)**

- **B1 event-loop blocking**: 38 async tools called sync psycopg2 directly. Added `_query_async` / `_query_one_async` / `_cached_*_async` wrappers using `asyncio.to_thread`; converted 64 sync DB call sites inside async functions.
- **B2 cache stampede**: `_cached_result` allowed N concurrent cold callers to all run the expensive aggregate. Added `_result_inflight: dict[str, asyncio.Future]` — first misser runs `fn()`, others await the same future.
- **B3 silent zero energy**: Missing `TESLA_CAR_PARAMS` made `kwh_per_km=0` propagate silently. Added `_check_car_config` guard on 9 energy tools returning a friendly ⚠️ error.
- **B4 three tools without days validation**: see above.

**🟡 Medium severity (6, B5–B11)**

- **B5 QWeather lock cross-loop**: cached `asyncio.Lock` bound to first event loop. Switched to `(loop_id, lock)` tuple with `asyncio.get_running_loop()` check.
- **B6 QWeather eviction**: when all in-flight locks held, old code skipped eviction and inserted the N+1th key. Added phase-2 force-evict of oldest.
- **B7 broken connection returned to pool**: exception path put half-dead connections back, poisoning the next 8 callers. Added `_put_conn_safe` that detects `conn.closed` and `putconn(close=True)`.
- **B8 pool exhaustion**: 9th concurrent caller hit raw `PoolError`. `_get_conn` now retries briefly (default 2s / 50ms) before raising a friendly `RuntimeError("Database connection pool exhausted ...")`.
- **B9 cache version isolation**: upgrades returned stale format. Added `_vkey(*parts) = f"v{__version__}:..."`; renamed all 12 cache key sites. Old `v1.2.3:` keys no longer match on v1.2.4 startup.
- **B10 ROUTINE_CACHE leak**: per-car_id unbounded dict. Added `_routine_cache_prune` + `ROUTINE_CACHE_MAX=256` FIFO cap.
- **B11 narrative unbounded**: `generate_travel_narrative_context` could pull all drives in a multi-year window. Added `LIMIT_NARRATIVE` (default 500) + ≤ `MAX_LOOKBACK_DAYS` window cap, with `"Timeline truncated"` warning.

**🟢 Cleanup (3, B12–B15)**

- **B12** see Timezone & units.
- **B13** `check_driving_achievements` midnight-ghost query selected `outside_temp_avg` / `end_address_id` it never read.
- **B14** `get_longest_trip_on_single_charge` computed `LEAD(cp.end_date) AS next_charge_end` that was never referenced.
- **B15** `tesla_live` ran a separate `SELECT state FROM states` round-trip; folded into the main query via `LEFT JOIN LATERAL`.

#### Testing

- `test_all.py` adds **21 new REGRESSION-v1.2.4 assertions**; comprehensive smoke test reports **80/80 passing**.

#### Configuration

- New envs: `TESLA_DB_POOL_RETRY_WINDOW_SEC` (default 2.0), `TESLA_DB_POOL_RETRY_SLEEP_SEC` (default 0.05), `TESLA_LIMIT_NARRATIVE` (default 500), `TESLA_ROUTINE_CACHE_MAX` (default 256). All backward-compatible.

#### Notes

- **Database access remains 100% read-only.** ~743 lines changed in `tesla.py`, ~237 lines added in `test_all.py`. Zero `INSERT`/`UPDATE`/`DELETE`/`CREATE`/`ALTER`/`DROP`/`commit`/`rollback` introduced.

---

## [1.2.3] - 2026-07-03

### 中文

能耗分类大版本 —— **0 项数据库改动**。把原本纠缠在一起的功耗指标拆分成**三种独立类别**（行驶 / 充电 / 停车），各自从原始数据源独立计算、并列展示、永不混入运算。同时新增 **露营模式** 检测。

#### 新增

- **`tesla_vampire_drain` 露营模式标记（rate-based）** —— 停车时间 **> 8 小时** 且该段停车的**平均每小时耗电速率** ≥ `TESLA_CAMPING_KWH_PER_HOUR`（默认 **0.8 kWh/h**）的事件自动标记为 `🏕️ 露营模式`。kWh 换算使用**固定 75 kWh 参考电池** —— 实际电池是 75 / 82 / 100 kWh 都不影响判定。哨兵 / 第三方 app 操作**不单独区分**，只看速率。所有露营事件**保证附带停车点天气**，根因一眼可见。
- **`tesla_monthly_summary` 三列分立** —— 新增 `Drive kWh`（行驶，续航差值估算）/ `Charge kWh`（充电，会话汇总）/ `Vampire kWh`（停车，事件表聚合）三列独立展示。`Wh/km` **只用行驶 kWh**，不再被充电损耗和停车耗电污染。
- **`tesla_monthly_report` 三种能量分开** —— 行驶 / 充电 / 停车耗电各自一行，与上月对比也按类别分别给出 delta。

#### 变更

- `tesla_efficiency` 周报标签改清楚 —— `估算 X kWh` → `行驶 X kWh`，`实际充电 Y kWh` → `充电 Y kWh`，顶部加注 "Two independent metrics — never mixed"。
- `tesla_vampire_drain` 文档说明露营模式行为以及天气保证。
- `tesla_trip_cost` 继续 v1.2.3 行为：天气只在输出末尾 `🌦️ Current weather` 段呈现，**绝不参与 cost 公式**。

#### Bug 修复

- `tesla_vampire_drain` 多事件路径下 `dict.fromkeys(...)` 抛 `TypeError: unhashable type: \'dict\'` —— 改为基于 `id(r)` 的显式去重，保留首次出现顺序。

#### 测试

- `test_all.py` **114 通过 / 0 失败**（was 92）。新增 12 个露营模式用例（含边界：阈值恰好相等 0.8 kWh/h、刚低于阈值 0.75、长时间低速率、电池大小无关验证）+ 7 个三类分立用例 + 2 个 `dict.fromkeys` 回归用例。

#### 配置

- 新增 `TESLA_CAMPING_KWH_PER_HOUR`（默认 `0.8 kWh/h`；设 ≤ 0 关闭）。kWh 换算用**固定 75 kWh 参考电池**，与实际电池大小无关。现有 `TESLA_VAMPIRE_WEATHER_MAX` 现在也覆盖露营事件。

#### 备注

- 数据库访问**仍然只读**。三种 kWh 全部由现有 `drives` / `charging_processes` / `positions` 表通过 `LEAD()` 事件 CTE 聚合 —— 无 schema 变更、无写入。

#### 配置（v1.2.3 后续微调，仍属同一发布）

- **车配置强制环境变量化** —— 删除模块级 `BATTERY_KWH=75` / `BATTERY_RANGE_KM=525` / `KWH_PER_KM` 硬编码常量。Car info 现在**完全从环境变量读取**（`TESLA_CAR_PARAMS` 优先，回退 `TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM`）。如果都没设，启动时打 **WARNING** 并用占位值（kwh=0, range_km=1）让电量估算出 0，**显眼地错**而不是悄悄错（避免 Model 3P / Model YL 真实容量被默认值污染）。
- **`TESLA_CAMPING_KWH_PER_HOUR` 默认值 0.8 kWh/h** —— 露营模式用 rate-based 判定：drain% × 固定 75 kWh 参考 / hours_parked ≥ 0.8。电池大小无关。
- **Docker workflow `latest` 标签** —— `docker.yml` 新增 `type=raw,value=latest`，每次 `v*` tag 触发构建都会同步打 `latest`，镜像 `ghcr.io/6547709/teslamate-mcp:latest` 当前指向 v1.2.3。

---

### English

Energy-categorisation release — **0 database changes**. Splits the previously entangled power-consumption metric into **three independent categories** so each is computed from its primary source, displayed side-by-side, and never mixed in calculations. Also adds a "camping mode" detector on vampire drain.

#### Added

- **Camping mode flag in `tesla_vampire_drain`** (rate-based) — parked periods with parking time **> 8 hours** AND **average drain rate** ≥ `TESLA_CAMPING_KWH_PER_HOUR` (default **0.8 kWh/h**) are tagged `🏕️ 露营模式`. The kWh conversion uses a **fixed 75 kWh reference battery** — the threshold is the same whether the actual car is 75 / 82 / 100 kWh. Sentry / third-party-app activity is **not distinguished** from camping use — only the drain rate matters. Camping events always receive parking-location weather regardless of drain rank, so the cause is visible at a glance.
- **Three independent kWh columns in `tesla_monthly_summary`** — `Drive kWh` (range-drop estimate), `Charge kWh` (sessions), `Vampire kWh` (parked drain), each aggregated from its primary table. `Wh/km` now uses **driving kWh only** and is never contaminated by charging losses or vampire drain.
- **Three energy lines in `tesla_monthly_report`** — Driving / Charging / Vampire energy each on its own line, with per-category prev-month delta in the comparison line.

#### Changed

- `tesla_efficiency` weekly output relabels `估算 X kWh` → `行驶 X kWh` and `实际充电 Y kWh` → `充电 Y kWh`, with top-of-output note "Two independent metrics — never mixed".
- `tesla_vampire_drain` docstring updated to describe camping-mode behaviour and the parking-weather guarantee for camping events.
- `tesla_trip_cost` retains the v1.2.3 behaviour: weather shown only at the end as a `🌦️ Current weather` block; **never participates in the cost formula**.

#### Bug fixes

- `tesla_vampire_drain` weather-fetch targets list crashed with `TypeError: unhashable type: \'dict\'` when more than one event qualified (top-N or camping). Replaced `dict.fromkeys(...)` (which hashes by value) with explicit `id(r)`-keyed dedup, keeping first-seen order.

#### Testing

- `test_all.py` **114 passed / 0 failed** (was 92). New coverage: 12 camping-mode tests (incl. edge cases: exactly-at-threshold 0.8 kWh/h, just-below 0.75, long-park low-rate, battery-size-independence), 7 three-category separation tests, 2 `dict.fromkeys` regression tests.

#### Configuration

- New env var: `TESLA_CAMPING_KWH_PER_HOUR` (default `0.8 kWh/h`; set ≤ 0 to disable). The kWh conversion uses a **fixed 75 kWh reference battery** — battery-size-independent. Existing `TESLA_VAMPIRE_WEATHER_MAX` now also covers camping events.

#### Notes

- Database access remains strictly read-only. All three categories are computed from existing `drives` / `charging_processes` / `positions` tables via a `LEAD()`-based events CTE — no schema changes, no writes.

#### Configuration refinements (still v1.2.3, same release)

- **Car config is now strictly env-driven** — removed module-level `BATTERY_KWH=75` / `BATTERY_RANGE_KM=525` / `KWH_PER_KM` hardcoded constants. Car info MUST come from the environment (`TESLA_CAR_PARAMS` preferred, falling back to `TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM`). If neither is set, a WARNING is logged at startup and placeholder values (`kwh=0`, `range_km=1`) are used so energy estimates come out to zero — loudly wrong instead of silently wrong (no more 75 kWh pollution on Model 3P / Model YL).
- **`TESLA_CAMPING_KWH_PER_HOUR` default 0.8 kWh/h** — camping-mode judgment uses a rate-based threshold: `drain% × fixed 75 kWh reference / hours_parked ≥ 0.8`. Battery-size-independent by design.
- **Docker workflow now tags `latest`** — added `type=raw,value=latest` to `docker.yml`. Every `v*` tag build now also publishes `:latest`, so `ghcr.io/6547709/teslamate-mcp:latest` currently points to v1.2.3.
---

## [1.2.2] - 2026-07-03

Patch release — **0 database changes**. Eliminates redundant (billed) QWeather GeoAPI calls under concurrency. Purely an in-app reliability/cost fix; no API surface, tool count, or behaviour changes for callers.

### Fixed

- **QWeather LocationID single-flight (P0-2)** — `_qweather_locationid()`
  previously released its lock between the cache-miss check and the cache
  write, so multiple coroutines resolving the **same** grid cell concurrently
  could each fire a separate (billed) GeoAPI `city/lookup` request. Added a
  per-grid-key `asyncio.Lock` so only the first caller performs the lookup; the
  rest await it and reuse the cached result (double-checked after acquiring the
  flight lock). Directly reduces GeoAPI spend under concurrent access. The
  in-flight lock map is itself guarded by the existing threading lock and
  bounded (free locks pruned past `_QW_INFLIGHT_MAX = 256`).

### Testing

- Added a **Layer 5** regression test to `test_all.py`: 20 concurrent lookups
  of the same grid cell now make exactly **1** GeoAPI call (was up to 20);
  cache hits make 0; a different cell makes exactly 1 more. **92 passed / 0
  failed** overall (88 → 92).

---

## [1.2.1] - 2026-06-30

Weather integration release — **0 database changes**. Adds optional weather enrichment via QWeather (和风天气): a real-time weather tool, a weather-bucketed efficiency analysis backed by QWeather's *historical* API, and a destination-weather correction for trip-cost estimates. Fully backward compatible: when `QWEATHER_API_KEY` / `QWEATHER_API_HOST` are unset, all weather features are silently disabled and nothing else changes.

### Added

- **`tesla_weather`** — current weather (temperature, feels-like, humidity,
  wind, precipitation, visibility, conditions) at the vehicle's latest GPS
  position. Complements TeslaMate's single `outside_temp` sensor reading.
- **`tesla_efficiency_by_weather`** — efficiency grouped by actual weather
  condition (clear/cloudy/rain/snow/fog/wind), not just temperature. Back-fills
  each drive's weather from QWeather's historical API using the drive's midpoint
  coordinate + date, then aggregates kWh/distance per condition and shows the
  delta vs clear weather. Samples the most recent drives (default 60, via
  `TESLA_WEATHER_SAMPLE_MAX`) to stay within API limits; result cached 6h.
- **`tesla_trip_cost` weather correction** — when QWeather is configured, the
  destination's current weather applies an energy multiplier to the estimate
  (rain +15%, snow +30%, fog +10%, wind +12%; clear/cloudy unchanged).
- New env vars: `QWEATHER_API_KEY`, `QWEATHER_API_HOST` (dedicated host, e.g.
  `xxxx.re.qweatherapi.com`), `TESLA_QWEATHER_TIMEOUT` (default 8s),
  `TESLA_WEATHER_SAMPLE_MAX` (default 60).

### Technical notes

- **Dedicated API host** — QWeather (2024+) rejects the legacy public
  `devapi/api.qweather.com` hosts with `403 Invalid Host`; each account now has
  a private `*.re.qweatherapi.com` host. `QWEATHER_API_HOST` accepts a value
  with or without scheme/trailing slash and is normalised to a bare host.
- **Coordinates vs LocationID** — realtime weather accepts raw WGS-84 `lon,lat`
  directly; historical weather requires a QWeather LocationID, so coordinates
  are resolved to the nearest LocationID via GeoAPI (grid-snapped ~5km cache to
  minimise calls).
- **Historical condition bucketing** — the daily summary has no condition text,
  so the bucket is derived from the most-severe hourly sample (with a
  precipitation fallback ⇒ rain).
- **Graceful degradation** — every weather helper returns `None` on disabled /
  network / parse / API error, and the new tools return a friendly hint, so
  existing deployments are completely unaffected.

### Testing

- `test_all.py`: weather classification (incl. case-insensitive English and
  snow-before-rain precedence), disabled-path returns, host normalisation, and
  energy-factor table. All tools still smoke-tested.

## [1.2.0] - 2026-06-30

Geocoding accuracy release — **0 database changes**. Adds optional AMAP (高德地图) as a higher-priority geocoding source for Chinese addresses, with built-in GCJ-02 → WGS-84 coordinate conversion. Fully backward compatible: when `AMAP_API_KEY` is unset the behaviour is identical to before (Nominatim only).

### Added

- **AMAP (高德) geocoding** for `tesla_trip_cost`. New fallback chain after the
  local addresses table and file cache: **AMAP → Nominatim**. AMAP gives far
  better accuracy for Chinese place names (e.g. "腾讯滨海大厦", "万达广场").
- **`gcj02_to_wgs84()` coordinate conversion** (community-standard transform,
  ~1-2 m accuracy). AMAP returns GCJ-02 ("Mars") coordinates while TeslaMate
  stores WGS-84; every AMAP result is converted back to WGS-84 before caching
  and distance math, eliminating the 50-500 m systematic offset.
- New env vars: `AMAP_API_KEY` (enable AMAP), `TESLA_AMAP_TIMEOUT` (default 8s).

### Notes

- **Graceful degradation**: no key, network error, rate limit, or no-match →
  `_amap_geocode()` returns `None` and the tool transparently falls back to
  Nominatim. Existing deployments are unaffected.
- **Coordinate safety**: outside mainland China GCJ-02 == WGS-84, so the
  transform is a no-op there (verified for US coordinates).
- AMAP results share the existing bounded persistent geocode cache (LRU,
  default 1000 entries), so repeat lookups stay free.

## [1.1.1] - 2026-06-26

Application-layer hardening & performance release — **0 database changes**. Fixes one cross-tool inconsistency bug, adds input validation, bounded caches, and pushes trip classification into SQL. All 36 tools validated by a new no-database test harness (57/57 assertions passed).

### Fixed
- **Vampire-drain threshold inconsistency (BUG-4)** — the standalone `tesla_vampire_drain` tool used an 8-hour parked threshold while `generate_monthly_driving_report` and `get_vehicle_persona_status` used 3 hours, producing contradictory results across tools. Unified all three behind shared constants `VAMPIRE_MIN_HOURS` (8) / `VAMPIRE_MAX_HOURS` (168), overridable via `TESLA_VAMPIRE_MIN_HOURS` / `TESLA_VAMPIRE_MAX_HOURS`.

### Added
- **`_validate_days()` helper** — centralized look-back validation (rejects negative / zero / oversized `days`; cap `TESLA_MAX_LOOKBACK_DAYS`, default 3650). Wired into 10 date-range tools plus `n` / `month` / `start_month` / `end_month` checks in `tesla_driving_score`.
- **`test_all.py`** — full functional test harness that runs with **no live database** (monkeypatches `_query` / `_query_one` with a fake-DB layer). Three layers: fix-point unit tests, smoke-call of every `@mcp.tool()`, and error-path validation. 57/57 passed.

### Changed
- **`tesla_trips_by_category` (PERF-4)** — `shopping` / `leisure` classification now pre-filters address names in SQL via `ILIKE ANY(ARRAY[...])`, shrinking the candidate set from a potential full-table scan to keyword-matching rows only (Python still re-checks precedence). Read-only; no schema change.
- **`_classify_trip` (PERF-1)** — shopping / leisure keyword lists hoisted to module-level pre-lowercased tuples instead of being rebuilt and re-lowercased on every call (invoked thousands of times inside `tesla_trip_categories`).
- **In-memory caches (PERF-2)** — `_cache` / `_result_cache` now carry a per-entry TTL and run lazy garbage-collection via `_prune_cache()`, capped at `TESLA_CACHE_MAX_ENTRIES` (default 500), preventing unbounded growth in long-running HTTP-mode servers.
- **`tesla_trip_cost` (ISSUE-3)** — rejects too-short/ambiguous queries (`< 2` chars) with a clear message, and ranks local-address candidates by **actual visit frequency** (from `drives.end_address_id`) so the most-relevant place wins instead of arbitrary `id DESC`.
- **`_find_nearby_geofence` (ISSUE-2)** — planar geofence distance now multiplies the longitude delta by `cos(latitude)`, removing the ~18% longitude-axis looseness at mid/high latitudes.
- **Persistent geocode cache (ISSUE-4)** — `~/.cache/teslamate-mcp/geocode.json` is now bounded at `TESLA_GEOCODE_CACHE_MAX` entries (default 1000) with FIFO/LRU eviction, so repeated misses can no longer grow the file without bound.
- **`tesla_status` charging detection (ISSUE-5)** — open-session window widened 24h → 48h and now also honours live vehicle `state = 'charging'`, so very long destination AC charges are no longer misreported as "not charging".

### Performance
- `_classify_trip` hot loop: ~30–40% less string work per call (no per-call list build / `.lower()`).
- `tesla_trips_by_category(shopping|leisure)`: candidate rows scanned cut from up to 2000 (multi-batch) to keyword-matched rows in a single query.
- Memory: in-process caches now bounded; no steady-state growth under sustained HTTP traffic.

### Breaking Changes
- None. All tool signatures and return formats remain backwards-compatible with v1.1.0.

[1.1.1]: https://github.com/6547709/teslamate-mcp/releases/tag/v1.1.1

## [1.1.0] - 2026-04-22

Performance & observability release — **0 database changes**, pure in-app optimizations. Cold-cache workload reduced by 28%, warm-cache by 69%. New diagnostic tool. 36/36 tools validated.

### Added
- **`tesla_version()` tool** — first tool in the catalog, returns server version, tool count, Python / fastmcp / psycopg2-binary versions, timezone, units, and live TeslaMate DB health check. Use this to confirm deployment identity and connectivity.
- **FastMCP metadata** — server now advertises `name=teslamate-mcp`, `version`, `instructions`, and `website_url` during MCP handshake (visible to any compliant client without a tool call).
- **`__version__` constant** with multi-level resolution: `VERSION` env var (Docker build-arg) → hardcoded `__version__` → `git describe` → `"dev"`.
- **Persistent Nominatim geocode cache** — `~/.cache/teslamate-mcp/geocode.json`, cross-process and thread-safe.
- **Result-level cache framework** (`_cached_result`) — wraps entire tool output with per-key TTL.
- **`PERFORMANCE_REVIEW.md`**, **`PERFORMANCE_IMPLEMENTATION.md`**, **`TEST_REPORT.md`** committed to repo for transparency.

### Changed
- **`tesla_savings`**: 4 independent queries → **2 queries** via `FILTER (WHERE ...)` aggregate condition. Cold 200ms → 8ms (27×).
- **`tesla_monthly_report`**: 4 queries → **2 queries** via `FILTER`. Cold 300ms → 5ms (60×). Historical months cached 1 day; current month always live.
- **`tesla_trip_cost`**: 3-stage fallback — first search local TeslaMate `addresses` table (1,700+ visited places), then persistent file cache, finally Nominatim. Local hits drop cold latency from 1296ms to ~15ms (86×).
- **`tesla_battery_health`** / **`tesla_efficiency_by_temp`** / **`tesla_charging_by_location`** / **`tesla_top_destinations`**: added result-level caching (1h / 30min / 30min / 30min). Warm hits drop to microseconds.
- **`LIMIT_DRIVES`** default **500 → 1000**; **`LIMIT_TRIP_CATEGORIES`** default **500 → 1000**. `tesla_drives(365+)` now covers 247 days of history instead of 131 (+88%). Override via `TESLA_LIMIT_DRIVES` / `TESLA_LIMIT_TRIP_CATEGORIES` envs.
- **`tesla_drives` header** now displays the actual data window when the requested `days` exceeds available data (e.g. `days=10000` shows `2025-08-17 → 2026-04-20, 247 days of data, 1000 trips` instead of a misleading "last 10000 days").

### Fixed
- **Bug: `tesla_trip_cost("")` false match** — empty/whitespace destination no longer matches arbitrary addresses via `ILIKE '%%'`. Input is now validated with a clear error message.

### Performance
- Full suite benchmark (36 tools, live database):
  - v1.0.0: 4400 ms · avg 126 ms/call
  - v1.1.0 cold cache: **3168 ms** · avg 90 ms/call (↓ 28%)
  - v1.1.0 warm cache: **1369 ms** · avg 39 ms/call (↓ 69%)
- Cache hit speed-ups: `tesla_battery_health` 8827× · `tesla_top_destinations` 1612× · `tesla_charging_by_location` 125× · `tesla_savings` 99× · `tesla_efficiency_by_temp` 69× · `tesla_monthly_report` 31×
- **6/6** cached tools verified deterministic (hash cold == warm == 3rd call).
- **15/15** edge-case inputs handled gracefully (zero crashes).

### Breaking Changes
- None. All tool signatures and return formats are backwards-compatible with v1.0.0.

[1.1.0]: https://github.com/6547709/teslamate-mcp/releases/tag/v1.1.0

## [1.0.0] - 2026-04-21

Major stability & accuracy overhaul. 35 tools, 30+ bugs fixed, 9 statistics tools rewritten for real-world correctness, all validated against a live TeslaMate database (35/35 passed).

### Fixed — P0 (Critical)
- **Midnight ghost**: `tesla_status` no longer returns stale data during 00:00–05:00 when TeslaMate is idle; now falls back to last known position + explicit freshness marker.
- **LATERAL ordering**: Multi-row LATERAL joins now sort by `start_date` explicitly, fixing random row selection on PG 14+.
- **Cache lock**: Added thread-safe locks around `_cache` and `ROUTINE_CACHE` to eliminate race conditions under concurrent MCP calls.
- **Timezone drift**: `generate_travel_narrative_context` now uses `USER_TZ` consistently instead of naive UTC timestamps.
- **Redundant query removal** in `tesla_status` — single-query fast path cut latency by ~40%.
- **Energy source correction**: Efficiency and cost calculations now use `charging_processes.charge_energy_added` (real grid intake) instead of battery-delta estimates.

### Fixed — P1 (High)
- **Nominatim compliance**: Added `User-Agent`, rate-limiting and `try/except` around all reverse-geocoding calls per OSM policy.
- **NULL guards**: Added `lat/lon` NULL checks in 6 call sites to prevent `TypeError` on cars with positions but no GPS fix.
- **Trip cost formula**: Fixed off-by-one-hundred in percentage math (`.0f%%` → proper decimal handling).
- **Vampire drain rewrite**: Now derives idle windows from the event table (`drive_end` → next `drive`/`charge`) with positions-join for `battery_level`, matching TeslaMate's own UI logic.
- **tesla_charges limit**: Added max `limit=500` cap to prevent OOM on large histories.
- **Connection autocommit**: `_get_conn` now sets `autocommit=True` — no more stuck transactions on read-only queries.
- **Month-boundary math** in `tesla_monthly_summary` uses `USER_TZ`-aware date math.

### Fixed — P2 (Medium)
- **LATERAL → address_id JOIN** (5 sites): replaced expensive LATERAL subqueries with direct `cp.address_id JOIN addresses` — 3-10× faster on hot paths.
- **trips_by_category** rebuilt with a single-query SQL fast path (was 5 sequential queries).
- **longest_trip** now only considers closed drive windows (`end_date IS NOT NULL`), eliminating phantom 72-hour "trips" from orphaned rows.
- **ROUTINE_CACHE_TTL** raised to 1h for car_params / geofences.
- Log format now includes `%z` for timezone-aware timestamps.
- `TESLA_CAR_PARAMS` validation reports per-field errors instead of a single generic message.
- Modern type annotations (`int | None = None`).

### Fixed — P3 (Low)
- Defensive `/(num_drives or 1)` in 5 aggregation paths.
- `defaultdict` import hoisted to module scope.
- Docstrings reorganized into 7 categories across all 35 tools for better MCP discovery.
- `git rm --cached` on 3 stray `.DS_Store` files.

### Changed — Statistics Logic Rewrites (9 tools)
- **`tesla_status` / `tesla_live_data`**: Range now prefers `positions.ideal_battery_range_km` (reflects real battery degradation: 362.2 → 328.7 km observed). Added 24h window for `is_charging` detection.
- **`tesla_tpms_history`**: 4-hour bucket aggregation (default limit 180); only attaches MIN/MAX when intra-bucket delta > 0.2 bar. SQL uses `%%` for modulo escaping in psycopg2.
- **`tesla_drives`**: Allows negative energy values to correctly mark regenerative (↻) recovery trips.
- **`tesla_driving_score`**: New thresholds — harsh accel 100 kW / harsh brake -50 kW / speed limit 135 km/h. Score multiplier ×10 → ×5 (avoids 54pt baseline → realistic 93.5).
- **`tesla_trips_by_category`**: Chinese keyword dictionary (万达/银泰/火锅/超市 etc.). "Shopping" recognition jumped from 97% "other" to 25% correctly classified.
- **`tesla_top_destinations`**: Coordinate clustering `FLOOR(lat/0.002)*0.002` (~220 m grid) + `MODE() WITHIN GROUP` for representative address. "万达·天樾" merged from 552 → 626 visits.
- **`tesla_location_history`**: `ORDER BY span_hours`, coordinate precision 0.002° (~220 m — user-confirmed granularity for multi-zone residential compounds).
- **`tesla_efficiency`**: LEFT JOIN `charging_processes` by ISO week; output includes "（实际充电 X kWh）" for transparency.

### Added
- `STATS_LOGIC_REVIEW.md` — full audit of all 35 tools' statistical validity, shipped as a Release asset.
- `%z` timezone marker in all log output.
- Per-field validation errors for `TESLA_CAR_PARAMS`.

### Performance
- Full test suite: **35/35 tools passed** in 4.4 s total (avg 126 ms per call) against live database.
- Read-only wrapper intercepts all write attempts — verified.
- Slowest queries: `battery_health` 1588 ms, `trip_cost` 1296 ms (includes Nominatim round-trip).

### Breaking Changes
- None. All fixes are backwards-compatible. Existing MCP clients require no configuration changes.

[1.0.0]: https://github.com/6547709/teslamate-mcp/releases/tag/v1.0.0

## [0.1.0] - 2026-03-23

### Added
- Initial release with 29 tools across TeslaMate + Fleet API
- 8 read tools: status, drives, charging history, battery health, efficiency, location history, state history, software updates
- 8 analytics tools: savings, trip cost, efficiency by temp, charging by location, top destinations, longest trips, monthly summary, vampire drain
- 1 live data tool via Fleet API
- 12 command tools: climate, charging, locks, horn, lights, trunk, sentry mode
- Graceful degradation — works with TeslaMate only, Fleet API only, or both
- Configurable battery capacity, electricity rate, gas price via env vars
- Safety: confirm=True required for unlock/trunk, 40 commands/day rate limit
- Glama inspection support (glama.json)
- CI linting with ruff
- PyPI package (`mcp-teslamate-fleet`) via GitHub Actions trusted publishing

[0.1.0]: https://github.com/lodordev/mcp-teslamate-fleet/releases/tag/v0.1.0
