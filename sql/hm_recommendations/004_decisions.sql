-- Refresh after 002_analytics.sql in hm_retail_dw. Only aggregates are stored.
CREATE TABLE IF NOT EXISTS dws_fashion_month
(
    purchase_month DATE NOT NULL,
    product_type_name VARCHAR(64) NOT NULL,
    product_code INT NOT NULL,
    graphical_appearance_name VARCHAR(64) NOT NULL,
    age_band VARCHAR(8) NOT NULL,
    item_count BIGINT NOT NULL
)
DUPLICATE KEY(purchase_month, product_type_name, product_code)
DISTRIBUTED BY HASH(product_code) BUCKETS 4
PROPERTIES ("replication_num" = "1");

INSERT OVERWRITE TABLE dws_fashion_month
SELECT CAST(DATE_TRUNC(f.t_dat, 'month') AS DATE), a.product_type_name, a.product_code,
       a.graphical_appearance_name,
       CASE WHEN c.age_years BETWEEN 18 AND 24 THEN '18-24'
            WHEN c.age_years BETWEEN 25 AND 34 THEN '25-34'
            WHEN c.age_years >= 35 THEN '35+'
            ELSE 'other' END AS age_band,
       COUNT(*)
FROM fact_purchase_item f
JOIN dim_article a ON a.article_id = f.article_id
JOIN dim_customer c ON c.customer_id = f.customer_id
WHERE f.t_dat >= '2018-10-01' AND f.t_dat < '2020-09-01'
GROUP BY 1,2,3,4,5;

CREATE TABLE IF NOT EXISTS ads_type_pair
(
    channel_scope TINYINT NOT NULL COMMENT "0 全部、1 线下、2 线上",
    main_type VARCHAR(64) NOT NULL,
    paired_type VARCHAR(64) NOT NULL,
    all_days BIGINT NOT NULL,
    main_days BIGINT NOT NULL,
    paired_days BIGINT NOT NULL,
    joint_days BIGINT NOT NULL
)
DUPLICATE KEY(channel_scope, main_type, paired_type)
DISTRIBUTED BY HASH(main_type) BUCKETS 1
PROPERTIES ("replication_num" = "1");

-- Each customer-day belongs to exactly one month. Refresh one partition at a
-- time so constructing all the type sets fits on the single course BE.
CREATE TABLE IF NOT EXISTS dws_monthly_type_pair
(
    purchase_month DATE NOT NULL,
    channel_scope TINYINT NOT NULL,
    main_type VARCHAR(64) NOT NULL,
    paired_type VARCHAR(64) NOT NULL,
    joint_days BIGINT NOT NULL
)
DUPLICATE KEY(purchase_month, channel_scope, main_type, paired_type)
PARTITION BY RANGE(purchase_month)
(
    FROM ("2018-09-01") TO ("2020-10-01") INTERVAL 1 MONTH
)
DISTRIBUTED BY HASH(main_type) BUCKETS 1
PROPERTIES ("replication_num" = "1");

-- A type name can span multiple source codes. Assign one compact id per name
-- and keep channel in the last digit until after grouping by customer and day.
INSERT OVERWRITE TABLE dws_monthly_type_pair PARTITION ({month_partition})
WITH types AS (
    SELECT article_id, product_type_name,
           CAST(DENSE_RANK() OVER (ORDER BY product_type_name) AS INT) AS type_id
    FROM dim_article
), labels AS (
    SELECT DISTINCT type_id, product_type_name FROM types
), days AS (
    SELECT UNHEX(f.customer_id) AS customer_key, f.t_dat,
           COLLECT_LIST(CAST(t.type_id * 10 + f.sales_channel_id AS INT)) AS entries
    FROM fact_purchase_item f JOIN types t ON f.article_id = t.article_id
    WHERE f.t_dat >= DATE '{month_start}' AND f.t_dat < DATE '{month_end}'
    GROUP BY customer_key, f.t_dat
), scopes AS (
    SELECT 0 AS channel_scope UNION ALL SELECT 1 UNION ALL SELECT 2
), day_types AS (
    SELECT channel_scope, ARRAY_DISTINCT(ARRAY_MAP(x -> CAST(x DIV 10 AS INT),
               ARRAY_FILTER(x -> channel_scope = 0 OR x % 10 = channel_scope, entries))) AS members
    FROM days CROSS JOIN scopes
), counts AS (
    SELECT channel_scope, a, b, COUNT(*) AS joint_days
    FROM day_types
    LATERAL VIEW EXPLODE(members) m AS a
    LATERAL VIEW EXPLODE(members) p AS b
    GROUP BY channel_scope, a, b
)
SELECT DATE '{month_start}', c.channel_scope, l.product_type_name, r.product_type_name, c.joint_days
FROM counts c
JOIN labels l ON l.type_id=c.a
JOIN labels r ON r.type_id=c.b;

-- Diagonal pairs count days when a single type was present, even if no
-- other type was purchased. Retain them until the two marginals are known.
INSERT OVERWRITE TABLE ads_type_pair
WITH scopes AS (
    SELECT 0 AS channel_scope UNION ALL SELECT 1 UNION ALL SELECT 2
), counts AS (
    SELECT channel_scope, main_type, paired_type, SUM(joint_days) AS joint_days
    FROM dws_monthly_type_pair GROUP BY channel_scope, main_type, paired_type
), frequencies AS (
    SELECT channel_scope, main_type, paired_type, joint_days,
           MAX(IF(main_type=paired_type, joint_days, 0)) OVER (PARTITION BY channel_scope, main_type) AS main_days,
           MAX(IF(main_type=paired_type, joint_days, 0)) OVER (PARTITION BY channel_scope, paired_type) AS paired_days
    FROM counts
), totals AS (
    SELECT channel_scope, SUM(day_count) AS all_days
    FROM ads_channel_day_profile CROSS JOIN scopes
    WHERE channel_scope=0 OR channel_group='1+2' OR channel_group=CAST(channel_scope AS STRING)
    GROUP BY channel_scope
)
SELECT f.channel_scope, f.main_type, f.paired_type,
       s.all_days, f.main_days, f.paired_days, f.joint_days
FROM frequencies f
JOIN totals s ON s.channel_scope=f.channel_scope
WHERE f.main_type<>f.paired_type;
