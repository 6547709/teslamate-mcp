# TeslaMate MCP 服务器

[English](README_en.md) | **中文**

基于 **TeslaMate** PostgreSQL 数据库的 MCP 服务器。仅读取数据，不包含车辆控制功能。支持 [Claude Code](https://claude.ai/code)、[OpenClaw](https://openclaw.dev) 及所有 MCP 兼容客户端。

**上游项目：** 本项目 fork 自 [loddev/mcp-teslamate-fleet](https://github.com/lodordev/mcp-teslamate-fleet)，进行了大幅定制化改造。

---

## ✨ 更新内容

| 版本 | 日期 | 工具数 | 重点 |
|------|------|--------|------|
| [v1.5.1](#v151) | 2027-01-01 | 58 → **67** | 9 个车主工具、6 个提示模板、对话内图表，以及一批性能和统计修复 |
| [v1.5.0](#v150) | 2026-12-19 | 57 → **58** | 数据质量诊断工具，以及费用和能耗口径修复 |
| [v1.4.0 及更早](#v130) | 2026-12-19 | 38 → **57** | 免费天气、19 个洞察与分享工具 |

以上版本都**不改动数据库**，拉取新镜像即可升级：

```bash
docker pull ghcr.io/6547709/teslamate-mcp:1.5.1   # 或 :latest
```

每个版本的完整记录见 [CHANGELOG.md](CHANGELOG.md)。

<a id="v151"></a>

### 🚀 v1.5.1（2027-01-01）

**新增 9 个工具**，不用记工具名，直接这样问 AI：

| 你可以这样问 | 会得到什么 | 工具 |
|------|------|------|
| 「我现在开去杭州西湖，电够吗？」 | 预测到达电量，并建议出发电量 | `tesla_trip_feasibility` |
| 「上一趟为什么这么费电？」 | 和同路线历史对比，拆分气温、车速、海拔等影响 | `tesla_energy_breakdown` |
| 「给我用过的快充站排个红黑榜」 | 在相同电量下比较各站功率，并参考每度电价格 | `tesla_charger_ranking` |
| 「最近几次车机升级后变费电了吗？」 | 升级前后在相同温度段的能耗对比 | `tesla_update_impact` |
| 「生成一份卖车报告」 | 一页车况报告，不含 VIN、地址和行程 | `generate_sale_report` |
| 「看看我的成就墙」 | 36 个成就的稀有度、解锁日期和进度 | `tesla_achievement_wall` |
| 「生成今年的轨迹海报」 | 年度轨迹发光海报（PNG），自动隐去最常去的两个地点周边 | `generate_track_poster` |
| 「用毒舌的口气写一篇爱车日记」 | 以车的口吻写日记，可选傲娇、毒舌或管家 | `get_car_diary_material` |
| 「我们来玩猜猜我的车」 | 用你的真实数据出题的问答游戏 | `generate_car_trivia` |

**新增 6 个提示模板**：每日早报、长途出发前检查、周末复盘、爱车日记、猜猜我的车、这趟为什么费电。需要客户端支持 MCP prompts。

**新增对话内图表**：热力图、充电曲线、成就墙和充电站红黑榜可以直接显示为可交互图表。需要客户端支持 MCP Apps，其他客户端仍返回文字。

**主要修复与优化**

- **更快**：多个历史类工具的重复查询现在能命中缓存；`tesla_location_history` 和 `tesla_records_book` 的查询开销更小
- **费用更准**：部分充电缺少费用时逐条估算，不再让总费用偏低；明确记录为 0 的仍按免费计算
- **充电中数据更新**：电量、续航和已充电量读取最新的充电采样
- **时间统一**：天气日期、默认报告月份、驾驶评分月份和周能耗分组都使用 `TIMEZONE`
- **统计更合理**：急刹和急加速按速度变化率判断；进行中的年度回顾只与去年同期比较
- **更稳定**：地理编码缓存不再在退出时被清空；stdio 模式的日志改写到 stderr，不再干扰 MCP 通信

**配置变化**：新增可选的 `TESLA_LIMIT_LIFE_DRIVES`、`TESLA_LIMIT_ENERGY_SAMPLES`、`TESLA_LIMIT_POSTER_POINTS`；`TESLA_LIMIT_CHARGING_STABILITY_ROWS` 默认值由 5000 改为 30000。不设置也能正常使用。

<a id="v150"></a>

### 🩺 v1.5.0（2026-12-19）

**新增 1 个工具**

| 你可以这样问 | 会得到什么 | 工具 |
|------|------|------|
| 「检查一下我的 TeslaMate 数据有没有问题」 | 未结束的充电和行程、缺失的费用（含估算影响）、采样、续航和地址，以及数据新鲜度 | `tesla_data_quality` |

**主要修复与优化**

- `tesla_annual_review`：缺失的充电费用按电价估算，并用 `cost_estimated` 标明
- `get_charging_vintage_data`：优化查询，首次调用明显更快
- `generate_monthly_driving_report`：平均能耗与年度回顾口径一致，缺失的充电费用按电价估算
- `tesla_alerts`：检查全部未结束的充电，不再只看最新一条
- `tesla_records_book`：查询并发执行，并为海拔、温度和充电纪录补充日期或充电 ID

---

<a id="v130"></a>

## v1.3.0 ~ v1.4.0 更新内容 — 受 Mytess 启发的 19 个新工具

> **0 项数据库改动**。工具数 38 → **57**，全部为只读查询，可直接 `git pull` 或拉取新镜像升级。
>
> **v1.3.1 补丁（2026-12-19）**：真实数据库验证后修复 `charges` 列名导致充电曲线/稳定性误报不可用、年度分享卡未配置能耗显示 `0.0 Wh/km`、周期对比 null 能耗显示为 `0`、SVG 长文本溢出、路线对比同地址微行程刷屏与海拔 GPS 异常值。
>
> **v1.3.2 补丁（2026-12-19）**：充电曲线过滤不合理电压占位值与 0A 电流（返回 `null`），稳定性无可用交流样本时补充说明。
>
> **v1.3.3 补丁（2026-12-19）**：微行程（<0.1 km）不再显示离谱能耗估算。
>
> **v1.3.4 补丁（2026-12-19）**：修复 `tesla_monthly_summary` 月度汇总 SQL 模板未展开导致的参数格式化报错；`tesla_savings` 本月统计改用 `TIMEZONE` 本地月边界；`get_charging_vintage_data` 指定 `charge_id` 时正确返回会话 ID。
>
> **v1.4.0 更新（2026-12-19）**：天气功能默认接入**免费 Open-Meteo**（无需 API Key 即可使用 `tesla_weather`、`tesla_efficiency_by_weather`、行程与掉电天气展示）；仍支持配置和风天气；新增 `WEATHER_PROVIDER=auto|open-meteo|qweather|off`。

### 🆕 新增 19 个工具

- **洞察与健康**：`tesla_annual_review` 年度回顾、`tesla_period_insights` 本周/本月对比洞察、`tesla_on_this_day` 那年今日、`tesla_driving_heatmap` 驾驶日历热力图、`tesla_sleep_quality` 睡眠质量评分、`tesla_alerts` 主动告警、`tesla_parking_status` 停车状态、`tesla_fleet_overview` 多车对比、`tesla_records_book` 名人堂纪录
- **充电深度**：`tesla_charging_curve` 充电功率曲线与快充对比、`tesla_charging_habits` 充电习惯评分、`tesla_charging_stability` 交流充电稳定性、`tesla_charging_cost_report` 充电费用报告（统一/峰谷/按地点费率）、`tesla_real_range` 分温度真实续航
- **行程与足迹**：`tesla_drive_detail` 单次行程深度分析、`tesla_route_compare` 相同路线对比、`tesla_trip_stitch` 连续行程拼接、`tesla_city_footprint` 城市足迹
- **分享卡片**：`generate_share_card` 生成行程/年度/月度/充电/城市/名人堂分享卡（Markdown 或 SVG，可隐藏终点）

### 🚗 多车环境支持

- 19 个新工具全部支持可选 `car_id` 参数；`tesla_fleet_overview` 按设计汇总 `cars` 表全部车辆并提供周期/终身排行
- `TESLA_CAR_PARAMS` 可为每辆车配置独立电池容量与续航，能耗按对应车辆参数计算
- `tesla_drives` / `tesla_charges` 输出新增 `#drive_id` / `#session_id`，便于配合详情工具；所有新增 SQL 均按 `car_id` 或该车会话 ID 过滤

### 🔧 修复与升级

- 修复 `calculate_eco_savings_vs_icev` 未传递 `icev_mpg` / `gas_price` / `electricity_price` 到计算函数与缓存键的问题
- 修复缺失续航行程拉低能耗均值、未配置车辆输出 `0` 而非 `null`、`tesla_alerts` 无法发现超过 48h 未结束充电、`tesla_parking_status` 将正常停放误报 `stale`、`tesla_city_footprint` 总数被 limit 截断、空月份分享卡误评 100 分
- 基础环境升级：Python ≥3.11，Docker 基础镜像 `python:3.13-slim` 并升级 pip，依赖升级至 `fastmcp>=4.2.10`、`httpx>=0.29.0`、`psycopg2-binary>=2.9.13`、`cryptography>=51.0.1`，GitHub Actions 升级至最新主版本
- 新增 `TESLA_LIMIT_*` 行上限与 `TESLA_ALERT_*` / `TESLA_SLEEP_GOOD_RATIO` 阈值环境变量（见下方配置示例）

---

## 功能特性

**67 个工具**，分为十二大类 — 多车辆支持，所有工具都支持可选的 `car_id` 参数

**多车辆支持：** 所有工具都支持可选的 `car_id` 参数来查询特定车辆。使用 `tesla_cars()` 列出所有已注册的车辆。

### 🚗 车辆状态

| 工具 | 说明 |
|------|------|
| `tesla_version` | **服务端版本与诊断信息（版本号、工具数、DB 连通状态、Python/fastmcp 版本）** |
| `tesla_cars` | 列出 TeslaMate 中已注册的所有车辆 |
| `tesla_status` | 当前车辆状态 — 电量、续航、位置、空调、里程 |
| `tesla_live` | 实时轮询状态（GPS、电池、温度、TPMS、充电） |
| `tesla_tpms_status` | 胎压监测，异常报警 |
| `tesla_tpms_history` | 近期胎压历史记录 |

### 📊 行程与驾驶

| 工具 | 说明 |
|------|------|
| `tesla_drives` | 最近行程列表，支持 date_from/date_to 筛选 |
| `tesla_driving_score` | 驾驶评分（加速/刹车/速度习惯） |
| `tesla_trips_by_category` | 按类别筛选行程（通勤/购物/休闲/长途/其他） |
| `tesla_trip_categories` | 各类别行程数量统计 |
| `tesla_longest_trips` | 最长行程排名 |
| `tesla_top_destinations` | 最常访问目的地 |
| `tesla_location_history` | 位置历史 — 各地点停留时长 |

### 🔋 电池与充电

| 工具 | 说明 |
|------|------|
| `tesla_charging_history` | 充电历史记录（支持 date_from/date_to） |
| `tesla_charges` | 详细充电记录（含地点和费用明细） |
| `tesla_charging_by_location` | 各充电地点的充电模式（支持日期过滤） |
| `tesla_battery_health` | 电池衰减趋势（100% 电量续航变化） |
| `tesla_vampire_drain` | 驻车掉电分析（过夜电池损耗） |

### ⚡ 能耗分析

| 工具 | 说明 |
|------|------|
| `tesla_efficiency` | 能耗趋势（Wh/km 每周平均） |
| `tesla_efficiency_by_temp` | 不同温度下的能耗曲线 |
| `tesla_efficiency_by_weather` | **按真实天气（晴/雨/雪/雾/大风）分组的能耗对比 · 默认免费 Open-Meteo，可选和风** |
| `tesla_monthly_report` | 月度驾驶报告（含上月对比） |
| `tesla_monthly_summary` | 月度汇总表（里程/kWh/费用/能耗） |

### 🌦️ 天气增强（默认免费 Open-Meteo，可选和风天气）

| 工具 | 说明 |
|------|------|
| `tesla_weather` | **车辆当前位置的实时天气（温度/体感/湿度/风力/降水/能见度/状况）** |
| `tesla_efficiency_by_weather` | **按真实天气分组的能效分析（回填历史天气，展示相对晴天偏差）** |

> 💡 天气功能**开箱即用**：默认使用免费、无需 API Key 的 [Open-Meteo](https://open-meteo.com/)（非商用免费，需注明数据来源），支持实时天气与历史天气回填。也可配置 `QWEATHER_API_KEY` + `QWEATHER_API_HOST` 改用和风天气（自动模式下配置后优先和风）；设置 `WEATHER_PROVIDER=off` 可完全关闭。天气信息会展示在 `tesla_trip_cost` 与 `tesla_vampire_drain` 中（仅展示，不改变能耗估算）；`tesla_efficiency_by_weather` 会额外显示相对晴天能耗偏差。

### 💰 省钱 & 环保

| 工具 | 说明 |
|------|------|
| `tesla_savings` | 油费节省 scorecard |
| `tesla_trip_cost` | 估算到某目的地的电费（kWh/费用/续航检查） |
| `calculate_eco_savings_vs_icev` | 相比燃油车的节省 + CO₂ 减排 + 种树当量 |

### 🏆 成就 & 趣味

| 工具 | 说明 |
|------|------|
| `check_driving_achievements` | 检测驾驶成就（极限续航幸存者/午夜幽灵/冰雪勇士） |
| `generate_travel_narrative_context` | 旅行叙事时间线（用于写游记/Vlog 脚本） |
| `generate_weekend_blindbox` | 周末盲盒目的地推荐（去过一次的独特记忆） |
| `generate_monthly_driving_report` | 精美 Markdown 月报（含 Emoji） |
| `get_vehicle_persona_status` | 车辆人设状态（活跃度/疲劳度/极端情况/健康度） |
| `get_charging_vintage_data` | 单次充电详细物理参数 |
| `get_driver_profile` | 驾驶者档案 — 等级、成就、彩蛋 |
| `check_daily_quest` | 今日随机驾驶挑战任务 |
| `get_longest_trip_on_single_charge` | 单次充电最长行驶距离 |

### 🔧 系统与历史

| 工具 | 说明 |
|------|------|
| `tesla_state_history` | 车辆状态转换历史（在线/睡眠/离线） |
| `tesla_software_updates` | 固件版本历史 |

### 🔍 洞察与健康（v1.3 新增）

| 工具 | 说明 |
|------|------|
| `tesla_annual_review` | 年度回顾（总量、月度趋势、极值、同比、分享卡 Markdown） |
| `tesla_period_insights` | 本周/本月与上期等长窗口对比 + 中文亮点洞察 |
| `tesla_on_this_day` | 历史「那年今日」行程与充电回忆 |
| `tesla_driving_heatmap` | 年度驾驶日历热力图（里程/行程次数，ASCII 网格） |
| `tesla_sleep_quality` | 车辆睡眠质量评分（睡眠率、唤醒次数、建议） |
| `tesla_alerts` | 主动告警：低电量、充电异常、驻车掉电、长期未移动、TPMS |
| `tesla_parking_status` | 当前停车/充电/行驶状态、停车时长与位置 |
| `tesla_fleet_overview` | 多车对比总览（周期/终身统计与排行） |
| `tesla_records_book` | 名人堂：终身或年度驾驶/充电纪录 |
| `tesla_data_quality` | 数据质量诊断：未结束记录、缺失费用/采样/续航/地址、数据新鲜度 |

### ⚡ 充电深度（v1.3 新增）

| 工具 | 说明 |
|------|------|
| `tesla_charging_curve` | 按 SOC 的充电功率曲线，可选对比近期直流快充 |
| `tesla_charging_habits` | 充电习惯评分（SOC 区间分布、浅充浅放、直流占比） |
| `tesla_charging_stability` | 交流充电稳定性（电压跌落、电流降档、采样中断） |
| `tesla_charging_cost_report` | 充电费用报告：统一/峰谷/按地点费率估算 + 记录成本对比 |
| `tesla_real_range` | 按温度区间估算真实满电续航 |

### 🧭 行程与足迹（v1.3 新增）

| 工具 | 说明 |
|------|------|
| `tesla_drive_detail` | 单次行程深度分析（速度/功率/海拔/电池曲线与事件） |
| `tesla_route_compare` | 相同起终点路线对比（季节差异、最近 vs 平均） |
| `tesla_trip_stitch` | 将短停分隔的连续行程拼成多段完整出行 |
| `tesla_city_footprint` | 点亮城市/省份/国家足迹 |

### 🚀 出行决策与玩法（v1.5.1 新增）

| 工具 | 说明 |
|------|------|
| `tesla_trip_feasibility` | 这趟能不能开到：按你自己在相似气温和车速下的能耗、天气、海拔预测到达电量，并建议出发电量 |
| `tesla_energy_breakdown` | 这趟电去哪了：和同路线历史对比，拆分气温、车速、海拔等影响 |
| `tesla_charger_ranking` | 快充站红黑榜：在相同电量下比较功率，并参考每度电价格 |
| `tesla_update_impact` | 车机升级前后在相同温度段的能耗对比 |
| `generate_sale_report` | 卖车用的一页车况报告，不含 VIN、地址和行程 |
| `tesla_achievement_wall` | 36 个成就，带稀有度、解锁日期和进度 |
| `generate_track_poster` | 年度轨迹发光海报（PNG），自动隐去最常去的两个地点周边 |
| `get_car_diary_material` | 爱车日记素材：傲娇、毒舌或管家口吻 |
| `generate_car_trivia` | 用真实数据出题的问答游戏 |

**提示模板**：支持 MCP prompts 的客户端可直接选用「每日早报」「长途出发前检查」「周末复盘」「爱车日记」「猜猜我的车」「这趟为什么费电」。

**对话内图表**：在支持 [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) 的客户端（如 Claude 网页版和桌面版）中，热力图、充电曲线、成就墙和充电站红黑榜会显示为可交互图表；其他客户端仍返回原来的文字结果。

> `tesla_trip_feasibility` 配置 `AMAP_API_KEY` 后使用高德真实路线和过路费，否则按直线距离 ×1.3 估算。海拔来自 Open-Meteo，`WEATHER_PROVIDER` 为 `off` 或 `qweather` 时不查询。

### 🎨 分享卡片（v1.3 新增）

| 工具 | 说明 |
|------|------|
| `generate_share_card` | 生成行程/年度/月度/充电/城市/名人堂分享卡（Markdown 或 SVG，可隐藏终点） |

---

## 快速开始

### 部署到群晖 NAS（Docker）

本服务设计为与现有 TeslaMate 一起运行。

**1. 追加到 TeslaMate 的 `docker-compose.yml`：**

所有配置通过环境变量完成。以下是**完整参考配置**，包含所有可用选项：

```yaml
services:
  teslamate-mcp:
    image: ghcr.io/6547709/teslamate-mcp:latest
    container_name: teslamate-mcp
    restart: always
    ports:
      - "30002:8080"              # 主机端口:容器端口
    environment:
      # ── TeslaMate 数据库（必填）─────────────────────────
      - TESLAMATE_DB_HOST=database      # PostgreSQL 主机（同一 Docker 网络下用 database）
      - TESLAMATE_DB_PORT=5432          # PostgreSQL 端口
      - TESLAMATE_DB_USER=teslamate     # 数据库用户名
      - TESLAMATE_DB_PASS=secret        # 数据库密码  ← 请修改
      - TESLAMATE_DB_NAME=teslamate     # 数据库名称

      # ── 服务模式 ───────────────────────────────────────
      - MCP_TRANSPORT=streamable-http   # stdio=命令行模式，streamable-http=容器模式
      - HTTP_HOST=0.0.0.0              # 绑定地址（⚠️ 暴露公网前请加反向代理认证）
      - HTTP_PORT=8080                 # 容器内部端口
      # - MCP_DEBUG=false              # 设为 true 开启详细日志

      # ── 数据库连接池（v1.2.5 新增）────────────────────────
      # - TESLA_DB_MAXCONN=8              # 连接池上限（默认 8，按并发调整）
      # - TESLA_DB_MINCONN=2              # 连接池下限（默认 2）
      # - TESLA_DB_POOL_RETRY_WINDOW_SEC=2.0  # 池耗尽重试窗口
      # - TESLA_DB_POOL_RETRY_SLEEP_SEC=0.05  # 重试步长

      # ── 时区 ───────────────────────────────────────────
      - TIMEZONE=Asia/Shanghai          # IANA 时区名（如 Asia/Shanghai、America/Los_Angeles）

      # ── 单位与货币 ─────────────────────────────────────
      - USE_METRIC_UNITS=true           # true=公里/摄氏度/¥/Wh/km，false=英里/华氏度/$/Wh/mi
      - TESLA_ELECTRICITY_RATE_RMB=0.6  # 电费（元/度）
      # - TESLA_ELECTRICITY_RATE_USD=0.12  # 电费（美元/度，fallback）
      # - TESLA_GAS_PRICE=3.50          # 油价（美元/加仑，用于节省计算）
      # - TESLA_GAS_MPG=28              # 燃油车油耗（MPG，用于节省计算）

      # ── 车辆参数（多车配置）────────────────────────────
      # JSON 格式：key = TeslaMate car_id，value = {kwh, range_km}
      # 所有工具均支持 car_id 参数来查询指定车辆；设置后将覆盖单车默认值
      - TESLA_CAR_PARAMS={"1":{"kwh":78.4,"range_km":675},"2":{"kwh":82,"range_km":751}}
      #   ├─ car_id=1：Model 3P 国产高性能版（改款二 / 2021.12）：78.4 kWh, 675 km CLTC
      #   └─ car_id=2：Model YL 长续航六座版（2025.08）：82.0 kWh, 751 km CLTC
      # 如只跑单车，下面的 TESLA_BATTERY_KWH + TESLA_BATTERY_RANGE_KM 仍生效
      # - TESLA_BATTERY_KWH=78.4          # 可用电池容量（kWh，单车回退）
      # - TESLA_BATTERY_RANGE_KM=675      # 满电续航（km，单车回退）
      - TESLA_CAR_ID=1                  # 默认车辆 ID（查看 TeslaMate 仪表盘）

      # ── 胎压阈值（可选）────────────────────────────────
      # - TESLA_TPMS_MIN_THRESHOLD=2.5  # 低压警告阈值（bar）
      # - TESLA_TPMS_MAX_THRESHOLD=3.5  # 高压警告阈值（bar）

      # ── 吸血鬼 / 露营阈值（可选）─────────────────────────
      # - TESLA_VAMPIRE_MIN_HOURS=8     # 最短停放判定时长（小时）
      # - TESLA_VAMPIRE_MAX_HOURS=168   # 最长停放判定时长（小时）
      # - TESLA_VAMPIRE_WEATHER_MAX=5   # 附天气查询的掉电事件数（v1.2.3+）
      # - TESLA_CAMPING_KWH_PER_HOUR=0.8 # 露营模式阈值（kWh/h，参考 75 kWh）

      # ── 性能 / 缓存（v1.2.5 新增）────────────────────────
      # - TESLA_LIMIT_NARRATIVE=500       # narrative 最多返回行程数
      # - TESLA_ROUTINE_CACHE_MAX=256     # 常规地址缓存上限
      # - TESLA_GEOCODE_CACHE_MAX=1000    # 持久化地理编码缓存条目上限
      # - TESLA_GEOCODE_CACHE_DEBOUNCE_SEC=1.0  # 写盘去抖窗口（v1.2.5）
      # - TESLA_MAX_LOOKBACK_DAYS=3650    # 全工具统一最大回溯天数

      # ── 第三方 API（可选）⚠️ 占位符，必须替换成自己申请的！────
      # 高德地图 / AMAP：提升中文地址地理编码精度（tesla_trip_cost）
      #   申请：https://lbs.amap.com → 创建应用 → 选「Web服务」类型 Key
      # - AMAP_API_KEY=xxx***                          # 你的高德 Web服务 Key
      # - TESLA_AMAP_TIMEOUT=8                          # 可选，请求超时（秒）
      # 天气：默认使用免费 Open-Meteo（无需 API Key），开箱即用
      # - WEATHER_PROVIDER=auto            # auto（默认：配了和风用和风，否则 Open-Meteo）/ open-meteo / qweather / off
      # - TESLA_OPEN_METEO_TIMEOUT=8       # 可选，Open-Meteo 请求超时（秒）
      # 可选：和风天气 / QWeather（配置后 auto 模式优先使用）
      #   申请：https://dev.qweather.com → 控制台 → 创建项目，获取 API Key + 账号专属 Host
      #   注意：必须用账号专属 Host（形如 xxxx.re.qweatherapi.com），旧公共域名返回 403
      # - QWEATHER_API_KEY=xxx***                       # 你的和风天气 API Key
      # - QWEATHER_API_HOST=xxx***.re.qweatherapi.com   # 你的专属 Host
      # - TESLA_QWEATHER_TIMEOUT=8                       # 可选，请求超时（秒）
      # - TESLA_WEATHER_SAMPLE_MAX=60                    # 可选，天气能效分析采样行程数

      # ── 查询限制（可选，设 -1 为不限制）────────────────
      # - TESLA_LIMIT_DRIVES=500             # tesla_drives 最大返回条数
      # - TESLA_LIMIT_CHARGING=500           # tesla_charging_history 最大返回条数
      # - TESLA_LIMIT_TRIP_CATEGORIES=500    # tesla_trip_categories 分析行程数
      # - TESLA_LIMIT_BATTERY_HEALTH=60      # tesla_battery_health 月度快照数
      # - TESLA_LIMIT_BATTERY_SAMPLES=30     # tesla_battery_health 回退采样数
      # - TESLA_LIMIT_LOCATION_HISTORY=50    # tesla_location_history 位置聚类数
      # - TESLA_LIMIT_STATE_HISTORY=500      # tesla_state_history 状态转换数
      # - TESLA_LIMIT_SOFTWARE_UPDATES=30    # tesla_software_updates 软件更新数
      # - TESLA_LIMIT_CHARGING_BY_LOCATION=50  # tesla_charging_by_location 充电地点数
      # - TESLA_LIMIT_TPMS_HISTORY=60        # tesla_tpms_history 胎压历史数
      # - TESLA_LIMIT_VAMPIRE_DRAIN=50       # tesla_vampire_drain 掉电事件数

      # ── v1.3 洞察限制与阈值（可选）──────────────────────
      # - TESLA_LIMIT_DRIVE_DETAIL_POINTS=200      # tesla_drive_detail 降采样点数上限
      # - TESLA_LIMIT_CURVE_ROWS=2000              # tesla_charging_curve 充电采样行上限
      # - TESLA_LIMIT_SLEEP_STATES=2000            # tesla_sleep_quality 状态行上限
      # - TESLA_LIMIT_CHARGING_STABILITY_ROWS=30000 # tesla_charging_stability 采样行上限
      # - TESLA_LIMIT_ROUTE_DRIVES=1000            # tesla_route_compare 行程行上限
      # - TESLA_LIMIT_TRIP_STITCH=1000             # tesla_trip_stitch 输入行程上限
      # - TESLA_LIMIT_LIFE_DRIVES=50000            # 成就墙等工具读取的行程上限
      # - TESLA_LIMIT_ENERGY_SAMPLES=10000         # 能耗模型读取的行程上限
      # - TESLA_LIMIT_POSTER_POINTS=200000         # 轨迹海报采样点上限
      # - TESLA_ALERT_LOW_BATTERY_PCT=15           # tesla_alerts 低电量阈值(%)
      # - TESLA_ALERT_VAMPIRE_PCT=5                # tesla_alerts 单次驻车掉电阈值(%)
      # - TESLA_ALERT_CHARGE_STUCK_HOURS=24        # tesla_alerts 充电未结束阈值(小时)
      # - TESLA_ALERT_PARKED_DAYS=7                # tesla_alerts 长期未移动阈值(天)
      # - TESLA_SLEEP_GOOD_RATIO=70                # tesla_sleep_quality 睡眠率良好阈值(%)
    depends_on:
      - database
```

> 💡 注释掉的变量（`#`）显示的是默认值，只需取消注释并修改你需要的即可。

#### 🔑 第三方 API（可选）

以下功能需要你**自行申请** API Key / Host。配置文件中的 `xxx***` 均为占位符，**必须替换成你自己的**。不配置则对应功能自动关闭，其余功能不受影响。

| 服务 | 启用的功能 | 需要的环境变量 | 申请地址 |
|------|-----------|---------------|----------|
| **高德地图 / AMAP** | 中文地址地理编码（`tesla_trip_cost` 更精准） | `AMAP_API_KEY` | [lbs.amap.com](https://lbs.amap.com) → 创建应用 → 选「**Web服务**」类型 Key |
| **Open-Meteo（默认免费）** | `tesla_weather`、`tesla_efficiency_by_weather`、行程/掉电天气展示 | 无需配置 | 无需申请（非商用免费；数据来源 [open-meteo.com](https://open-meteo.com/)，输出中已注明） |
| **和风天气 / QWeather（可选）** | 替代 Open-Meteo 提供实时与历史天气 | `QWEATHER_API_KEY` + `QWEATHER_API_HOST` | [dev.qweather.com](https://dev.qweather.com) → 控制台 → 创建项目 |

> ⚠️ **和风天气特别注意**：自 2024 年起必须使用账号**专属 API Host**（形如 `xxxx.re.qweatherapi.com`）；旧版公共域名 `devapi/api.qweather.com` 现已返回 `403 Invalid Host`。Host 可带或不带协议头 / 末尾斜杠，程序会自动归一化。

**车型参考（中国）：**

| 年份 | 车型 | 版本 | 电池（kWh） | 续航NEDC（km） | 电池类型 | 备注 |
|------|------|-------|------|------|-------|-------|
| 2014-2016 | Model S | 早期进口系列（60/75/85/90） | 60-90 | 280-440 | 早期 18650 三元锂 |
| 2016-2018 | Model S/X | 100D 系列（进口） | 100.0 | 450-510 | 松下 18650 三元锂 |
| 2019.02 | Model 3 | 进口高性能/长续后驱版 | 75.0 | 490 | 松下 2170 三元锂 |
| 2019.05 | Model 3 | 进口标准续航升级版 | 52.0 | 380 | 松下 2170 三元锂 |
| 2019.12 | Model 3 | 国产标续版（首批） | 52.5 | 445 | 宁德时代 LFP/三元锂 |
| 2020.04 | Model 3 | 国产长续航后驱版 | 75.0 | 668 | LG 三元锂 |

| 年份 | 车型 | 版本 | 电池（kWh） | 续航CLTC（km） | 电池类型 | 备注 |
|------|------|-------|------|------|-------|-------|
| 2021.01 | Model Y | 国产长续航/高性能版 | 76.8/78.4 | 594-640 | LG 三元锂 |
| 2021.02 | Model 3 | 国产高性能版（P版）改款一 | 76.8 | 605 | LG M50 (早期) |
| 2021.07 | Model Y | 国产后轮驱动版（标续） | 60.0 | 525 | 宁德时代 LFP |
| 2021.11 | Model 3 | 国产后轮驱动版（60度） | 60.0 | 556 | 宁德时代 LFP |
| 2021.12 | Model 3 | 国产高性能版（P版）改款二 | 78.4 | 675 | LG 5L (新款) | AMD Ryzen芯片
| 2023.01 | Model S/X | 新款（Plaid/双电机） | 100.0 | 664-715 | 三元锂（18650 改进版） |
| 2023.09 | Model 3 | 焕新版 后驱/长续航 | 60/78.4 | 606-713 | LFP/三元锂 |
| 2024.04 | Model 3 | 焕新版 高性能版（P版） | 78.4 | 623 | LG 三元锂 |
| 2024.10 | Model Y | 国产标续航/长续航（微改） | 60/78.4 | 554-688 | LG 三元锂 |辅助驾驶硬件 HW4.0
| 2025.01 | Model 3+ | 焕新版超长续航后驱版 | 78.4 | 713| 三元锂 (针对能效优化) |
| 2025.05 | Model Y | 焕新版 后驱/长续航 | 60/78.4 | 593-750| 三元锂 (针对能效优化) |
| 2025.08 | Model YL | 长续航六座版 | 82.0 | 751 | 三元锂 |首款6座
| 2026.03 | Model Y | 焕新版 后驱/长续航 | 60/78.4 | 593-750 | LG 三元锂 |内饰黑化、屏幕16寸


**2. 启动容器：**

```bash
docker-compose up -d teslamate-mcp
```

**3. 验证运行状态：**

```bash
docker logs teslamate-mcp
```

看到以下输出表示成功：
```
Uvicorn running on http://0.0.0.0:8080 (Press CTRL+C to quit)
```

---

### 配置 MCP 客户端

#### OpenClaw

在 OpenClaw 设置中添加新的 MCP 服务器：

```json
{
  "mcpServers": {
    "teslamate": {
      "url": "http://192.168.10.200:30002/mcp"
    }
  }
}
```

#### Claude Code（`~/.claude/settings.json` 或项目 `.mcp.json`）

```json
{
  "mcpServers": {
    "tesla": {
      "url": "http://192.168.10.200:30002/mcp"
    }
  }
}
```

> **注意：** 如果 Claude Code 运行在群晖以外的设备上，请确保 30002 端口网络可达。

---

---

## 工作原理

单文件 Python 服务器，使用 **FastMCP** 框架。直接从 TeslaMate PostgreSQL 数据库读取所有数据（可选接入高德地图做地理编码；天气默认使用免费 Open-Meteo，可选和风天气）：

```
┌─────────────┐     ┌──────────────┐     ┌───────────┐     ┌────────────┐
│  TeslaMate   │────▶│   Postgres   │────▶│ tesla.py  │────▶│ MCP 客户端  │
│  (数据记录)   │     │  (TeslaMate) │     │(HTTP/:8080)│     │(OpenClaw,   │
└─────────────┘     └──────────────┘     └───────────┘     │Claude Code) │
                                                            └────────────┘
```

**核心机制：**
- 所有数据直接来自 TeslaMate PostgreSQL 数据库，无需 Tesla Owner API
- 无需单独注册 Tesla 开发者账号或配置任何 API Token

---

## GitHub Actions 自动构建

每次打标签自动构建并推送 Docker 镜像到 GitHub Container Registry：

```bash
# 打标签发布
git tag v1.2.4
git push origin v1.2.4
```

镜像地址：

| Tag | 用途 |
|---|---|
| `ghcr.io/6547709/teslamate-mcp:latest` | 始终指向最新发布（当前 v1.2.4） |
| `ghcr.io/6547709/teslamate-mcp:v1.2.4` | 锁定当前版本 |
| `ghcr.io/6547709/teslamate-mcp:1.2` | 跟随 1.2.x 小版本 |
| `ghcr.io/6547709/teslamate-mcp:sha-<commit>` | 不可变 commit 引用 |

双架构：`linux/amd64` + `linux/arm64`（Docker buildx）。

---

## 注意事项

- **单车：** 查询使用固定的 `car_id`（多车辆用户需配置不同 ID）
- **默认英制单位：** 设置 `USE_METRIC_UNITS=true` 切换为公制
- **能耗估算：** kWh 数据由续航差值估算（准确度约 90-95%）

---

## 致谢

本项目 fork 自 [@lodordev](https://github.com/lodordev) 的 [loddev/mcp-teslamate-fleet](https://github.com/lodordev/mcp-teslamate-fleet)，感谢原作者提供了 Tesla MCP 整合的基础架构。本 fork 在此基础上移除了车辆控制功能（提升安全性）、所有数据仅从 TeslaMate 数据库读取（无需任何 Tesla API Token）、以及新增增强分析功能。

使用 [FastMCP](https://github.com/jlowin/fastmcp) 和 [TeslaMate](https://github.com/teslamate-org/teslamate) 构建。

---

## 开源许可

MIT
