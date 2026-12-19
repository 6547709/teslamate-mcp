#!/usr/bin/env bash
# 只读审计：统计 charging_processes 中没有 end_date 的充电记录
# 在群晖 NAS 上运行（需要 docker 权限）：
#   bash audit_unclosed_charges.sh
# 可选环境变量：
#   DB_CONTAINER=teslamate-database-1 DB_USER=teslamate DB_NAME=teslamate
# 带 --detail 输出全部明细行：
#   bash audit_unclosed_charges.sh --detail
set -euo pipefail

DB_CONTAINER="${DB_CONTAINER:-teslamate-database-1}"
DB_USER="${DB_USER:-teslamate}"
DB_NAME="${DB_NAME:-teslamate}"
DOCKER_BIN="${DOCKER_BIN:-/usr/local/bin/docker}"
DETAIL=0
[ "${1:-}" = "--detail" ] && DETAIL=1

if [ "$(id -u)" -eq 0 ]; then
  DOCKER=("$DOCKER_BIN")
else
  DOCKER=(sudo -n "$DOCKER_BIN")
fi

run_sql() {
  "${DOCKER[@]}" exec -i "$DB_CONTAINER" \
    psql -U "$DB_USER" -d "$DB_NAME" -P pager=off -v ON_ERROR_STOP=1
}

run_sql <<'SQL'
\echo '=== 1. 总览 ==='
SELECT
  COUNT(*) AS total_processes,
  COUNT(*) FILTER (WHERE cp.end_date IS NULL) AS unclosed,
  COUNT(*) FILTER (WHERE cp.end_date IS NULL
                     AND EXISTS (SELECT 1 FROM charges c WHERE c.charging_process_id = cp.id)) AS unclosed_with_samples,
  COUNT(*) FILTER (WHERE cp.end_date IS NULL
                     AND NOT EXISTS (SELECT 1 FROM charges c WHERE c.charging_process_id = cp.id)) AS unclosed_no_samples,
  MIN((cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai') FILTER (WHERE cp.end_date IS NULL) AS first_unclosed_local,
  MAX((cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai') FILTER (WHERE cp.end_date IS NULL) AS last_unclosed_local
FROM charging_processes cp;

\echo ''
\echo '=== 2. 按年份 ==='
SELECT
  EXTRACT(YEAR FROM (cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai')::int AS year,
  COUNT(*) AS sessions,
  COUNT(*) FILTER (WHERE c.samples > 0) AS with_samples
FROM charging_processes cp
LEFT JOIN (
  SELECT charging_process_id, COUNT(*) AS samples
  FROM charges GROUP BY 1
) c ON c.charging_process_id = cp.id
WHERE cp.end_date IS NULL
GROUP BY 1 ORDER BY 1;

\echo ''
\echo '=== 3. 按开始小时（北京时间）==='
SELECT
  EXTRACT(HOUR FROM (cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai')::int AS start_hour_local,
  COUNT(*) AS sessions
FROM charging_processes cp
WHERE cp.end_date IS NULL
GROUP BY 1 ORDER BY 2 DESC, 1;

\echo ''
\echo '=== 4. 按最后采样小时（北京时间）==='
SELECT
  EXTRACT(HOUR FROM (s.last_sample AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai')::int AS end_hour_local,
  COUNT(*) AS sessions
FROM (
  SELECT charging_process_id, MAX(date) AS last_sample
  FROM charges GROUP BY 1
) s
JOIN charging_processes cp ON cp.id = s.charging_process_id
WHERE cp.end_date IS NULL
GROUP BY 1 ORDER BY 2 DESC, 1;

\echo ''
\echo '=== 5. 按最后采样分钟（北京时间）==='
SELECT
  EXTRACT(MINUTE FROM (s.last_sample AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai')::int AS end_minute_local,
  COUNT(*) AS sessions
FROM (
  SELECT charging_process_id, MAX(date) AS last_sample
  FROM charges GROUP BY 1
) s
JOIN charging_processes cp ON cp.id = s.charging_process_id
WHERE cp.end_date IS NULL
GROUP BY 1 ORDER BY 2 DESC, 1;

\echo ''
\echo '=== 6. 按地点 ==='
SELECT COALESCE(gf.name, a.display_name, 'unknown') AS location, COUNT(*) AS sessions
FROM charging_processes cp
LEFT JOIN geofences gf ON gf.id = cp.geofence_id
LEFT JOIN addresses a ON a.id = cp.address_id
WHERE cp.end_date IS NULL
GROUP BY 1 ORDER BY 2 DESC;

\echo ''
\echo '=== 7. 时长 / 电量 / 异常项 ==='
WITH s AS (
  SELECT
    c.charging_process_id,
    COUNT(*) AS samples,
    MAX(c.date) AS last_sample,
    (ARRAY_AGG(c.charge_energy_added ORDER BY c.date DESC))[1] AS energy_added
  FROM charges c
  GROUP BY 1
)
SELECT
  COUNT(*) AS total,
  ROUND(percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (s.last_sample - cp.start_date)) / 60)) AS median_min,
  ROUND(MIN(EXTRACT(EPOCH FROM (s.last_sample - cp.start_date)) / 60)) AS min_min,
  ROUND(MAX(EXTRACT(EPOCH FROM (s.last_sample - cp.start_date)) / 60)) AS max_min,
  COUNT(*) FILTER (WHERE s.last_sample <= cp.start_date) AS bad_time,
  COUNT(*) FILTER (WHERE s.samples = 1) AS one_sample,
  COUNT(*) FILTER (WHERE s.energy_added IS NULL OR s.energy_added = 0) AS zero_energy,
  ROUND(SUM(s.energy_added)::numeric, 1) AS total_kwh
FROM charging_processes cp
JOIN s ON s.charging_process_id = cp.id
WHERE cp.end_date IS NULL;
SQL

if [ "$DETAIL" -eq 1 ]; then
  run_sql <<'SQL'
\echo ''
\echo '=== 明细（全部未结束记录）==='
WITH s AS (
  SELECT
    c.charging_process_id,
    COUNT(*) AS samples,
    MAX(c.date) AS last_sample,
    (ARRAY_AGG(c.battery_level ORDER BY c.date))[1] AS first_soc,
    (ARRAY_AGG(c.battery_level ORDER BY c.date DESC))[1] AS last_soc,
    (ARRAY_AGG(c.charge_energy_added ORDER BY c.date DESC))[1] AS energy_added
  FROM charges c
  GROUP BY 1
)
SELECT
  cp.id,
  (cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai' AS start_local,
  (s.last_sample AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai' AS end_local,
  ROUND(EXTRACT(EPOCH FROM (s.last_sample - cp.start_date)) / 60)::int AS duration_min,
  s.samples,
  s.first_soc,
  s.last_soc,
  s.energy_added
FROM charging_processes cp
JOIN s ON s.charging_process_id = cp.id
WHERE cp.end_date IS NULL
ORDER BY cp.start_date DESC;
SQL
fi
