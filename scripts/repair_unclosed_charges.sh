#!/usr/bin/env bash
# 修复 charging_processes 中没有 end_date、但 charges 表有采样数据的记录。
# 默认只预览，不修改数据库；确认后加 --apply 才会在事务中备份并更新。
#
# 在群晖 NAS 上运行（需要 docker 权限）：
#   bash repair_unclosed_charges.sh           # 预览
#   bash repair_unclosed_charges.sh --apply   # 备份 + 修复 + 校验
#
# 可选环境变量：
#   DB_CONTAINER=teslamate-database-1 DB_USER=teslamate DB_NAME=teslamate
set -euo pipefail

DB_CONTAINER="${DB_CONTAINER:-teslamate-database-1}"
DB_USER="${DB_USER:-teslamate}"
DB_NAME="${DB_NAME:-teslamate}"
DOCKER_BIN="${DOCKER_BIN:-/usr/local/bin/docker}"
APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1

if [ "$(id -u)" -eq 0 ]; then
  DOCKER=("$DOCKER_BIN")
else
  DOCKER=(sudo -n "$DOCKER_BIN")
fi

run_sql() {
  "${DOCKER[@]}" exec -i "$DB_CONTAINER" \
    psql -U "$DB_USER" -d "$DB_NAME" -P pager=off -v ON_ERROR_STOP=1
}

if [ "$APPLY" -ne 1 ]; then
  run_sql <<'SQL'
\echo '=== 预览：待修复记录 ==='
WITH s AS (
  SELECT
    c.charging_process_id,
    COUNT(*) AS samples,
    MAX(c.date) AS last_sample,
    MAX(c.charge_energy_added) AS energy_added
  FROM charges c
  GROUP BY 1
)
SELECT
  COUNT(*) AS to_repair,
  COUNT(*) FILTER (WHERE s.last_sample <= cp.start_date) AS bad_time,
  COUNT(*) FILTER (WHERE s.samples = 1) AS one_sample,
  ROUND(SUM(s.energy_added)::numeric, 1) AS total_kwh,
  MIN((cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai') AS first_local,
  MAX((cp.start_date AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Shanghai') AS last_local
FROM charging_processes cp
JOIN s ON s.charging_process_id = cp.id
WHERE cp.end_date IS NULL;

\echo ''
\echo '=== 预览：没有采样的未结束记录（不会自动修改） ==='
SELECT COUNT(*) AS no_sample_unclosed
FROM charging_processes cp
WHERE cp.end_date IS NULL
  AND NOT EXISTS (
    SELECT 1 FROM charges c WHERE c.charging_process_id = cp.id
  );

\echo ''
\echo '确认无误后运行：bash repair_unclosed_charges.sh --apply'
SQL
  exit 0
fi

run_sql <<'SQL'
BEGIN;

\echo '=== 1. 备份未结束记录 ==='
CREATE TABLE IF NOT EXISTS charging_processes_backup_unclosed AS
SELECT * FROM charging_processes WHERE end_date IS NULL;

\echo '=== 2. 根据 charges 采样补全 ==='
WITH s AS (
  SELECT
    c.charging_process_id,
    MAX(c.date) AS last_sample,
    (ARRAY_AGG(c.battery_level ORDER BY c.date))[1] AS first_soc,
    (ARRAY_AGG(c.battery_level ORDER BY c.date DESC))[1] AS last_soc,
    MAX(c.charge_energy_added) AS energy_added
  FROM charges c
  GROUP BY 1
)
UPDATE charging_processes cp
SET end_date = GREATEST(s.last_sample, cp.start_date),
    duration_min = GREATEST(
        0,
        FLOOR(EXTRACT(EPOCH FROM (GREATEST(s.last_sample, cp.start_date) - cp.start_date)) / 60)
    )::int,
    start_battery_level = COALESCE(cp.start_battery_level, s.first_soc),
    end_battery_level = COALESCE(cp.end_battery_level, s.last_soc),
    charge_energy_added = COALESCE(cp.charge_energy_added, s.energy_added)
FROM s
WHERE cp.id = s.charging_process_id
  AND cp.end_date IS NULL;

\echo '=== 3. 校验 ==='
SELECT COUNT(*) AS remaining_unclosed
FROM charging_processes
WHERE end_date IS NULL;

SELECT
  (SELECT COUNT(*) FROM charging_processes_backup_unclosed) AS backup_rows,
  (SELECT COUNT(*)
   FROM charging_processes_backup_unclosed b
   JOIN charging_processes cp ON cp.id = b.id
   WHERE cp.end_date IS NOT NULL) AS now_closed;

SELECT id, start_date, end_date, duration_min,
       start_battery_level, end_battery_level, charge_energy_added
FROM charging_processes
WHERE id IN (2215, 2228, 1478)
ORDER BY id;

COMMIT;
SQL
