-- On the Shadow database only. Run as the DBA, never as the Store application.
-- Deliberately fail if the schema or the role already exists.
BEGIN;
CREATE ROLE pay199_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE SCHEMA pay199_read;
REVOKE ALL ON SCHEMA pay199_read FROM PUBLIC;

-- Same identity rules as Shadow's store_catalog.exact_ozon_keys. Count duplicates
-- before filtering, including inactive rows. A product_id is not an Ozon SKU.
CREATE VIEW pay199_read.editions WITH (security_barrier = true) AS
WITH active AS (
    SELECT id, status, is_anomalous, finished_at, items_count, count(*) OVER () AS snapshots
    FROM core.catalog_snapshots WHERE marketplace = 'ozon' AND is_active
), catalog AS (
    SELECT i.ean, i.platform_code AS offer_id, i.secondary_code AS product_id,
           i.metadata_json->>'sku' AS sku, i.has_valid_ean, i.item_status,
           count(*) OVER () AS total, a.items_count,
           count(*) OVER (PARTITION BY i.ean) AS by_ean,
           count(*) OVER (PARTITION BY i.secondary_code) AS by_product,
           count(*) OVER (PARTITION BY i.metadata_json->>'sku') AS by_sku
    FROM active a JOIN core.catalog_snapshot_items i ON i.snapshot_id = a.id
    WHERE a.snapshots = 1 AND a.status = 'ACTIVE' AND NOT a.is_anomalous
      AND a.finished_at IS NOT NULL
)
SELECT c.ean, c.offer_id, c.sku,
       (c.item_status = 'ACTIVE') AS active
FROM catalog c
JOIN core.inventory_platform_states s
    ON s.ean = c.ean AND s.marketplace = 'ozon' AND s.platform_code = c.offer_id
WHERE c.by_ean = 1 AND c.by_product = 1 AND (c.sku IS NULL OR c.by_sku = 1)
  AND c.total = c.items_count AND c.has_valid_ean AND c.ean ~ '^[0-9]+$'
  AND nullif(btrim(c.product_id), '') IS NOT NULL
  AND coalesce(s.metadata_json->'ambiguous_mapping', 'false'::jsonb) = 'false'::jsonb
  AND coalesce(s.metadata_json->'duplicate_platform_code', 'false'::jsonb) = 'false'::jsonb;

-- FBS alone determines availability. Shared is a safety fence, never a fallback.
CREATE VIEW pay199_read.stock WITH (security_barrier = true) AS
WITH boot AS (
    SELECT id, status FROM ops.inventory_bootstrap_runs
    WHERE status IN ('ALIGNING','CATCHING_UP','ACTIVE','PARTIAL') AND experiment_id IS NOT NULL
    ORDER BY created_at DESC LIMIT 1
), enabled AS (
    SELECT (SELECT value_json->'value' FROM admin.settings WHERE key = 'inventory_operating_mode')
            = '"AUTOMATIC"'::jsonb
        AND NOT EXISTS (SELECT 1 FROM admin.settings WHERE key = 'inventory_writes_paused'
                        AND value_json->'value' IS DISTINCT FROM 'false'::jsonb) AS ok
)
SELECT s.ean, s.platform_code AS offer_id, s.observed_quantity AS available,
       s.observed_at, s.metadata_json->>'fetched_at' AS fetched_at,
       s.metadata_json->>'warehouse_id' AS warehouse_id,
       s.metadata_json->>'free_stock' AS free_stock,
       s.metadata_json#>>'{raw,offer_id}' AS raw_offer,
       s.metadata_json#>>'{raw,warehouse_id}' AS raw_warehouse,
       s.metadata_json#>>'{raw,free_stock}' AS raw_free,
       s.metadata_json#>>'{raw,present}' AS present,
       s.metadata_json#>>'{raw,reserved}' AS reserved,
       (s.metadata_json->>'stock_source' = 'stocks-by-warehouse-fbs'
        AND s.metadata_json->>'source' IN ('ozon_stocks_poll','stock_write_verify')
        AND s.metadata_json->>'stock_api_problem' IS NULL
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_each(s.metadata_json) AS flags(k, v)
            WHERE k IN ('inactive_only','missing','is_archived','archive_blocked','ozon_rebase_conflict')
              AND v IS DISTINCT FROM 'false'::jsonb
        )) AS exact,
       ((SELECT ok FROM enabled)
        AND b.status IN ('ACTIVE','PARTIAL') AND bi.mapping_status = 'ELIGIBLE'
        AND s.sync_status = 'SYNCED' AND s.desired_quantity IS NULL
        AND s.observed_quantity = p.quantity AND i.status = 'VERIFIED'
        AND i.pool_version = p.version AND i.target_quantity = p.quantity
        AND i.last_observed_quantity = i.target_quantity AND i.verified_at IS NOT NULL
        AND NOT EXISTS (
            SELECT 1 FROM core.inventory_order_allocations a
            WHERE a.ean = s.ean AND a.pool_key = 'shared' AND a.marketplace <> 'ozon'
              AND a.desired_effect_quantity < a.applied_effect_quantity
        )) AS settled
FROM core.inventory_platform_states s
LEFT JOIN core.inventory_pool_states p ON p.ean = s.ean AND p.pool_key = 'shared'
LEFT JOIN ops.inventory_sync_intents i ON i.ean = s.ean AND i.marketplace = 'ozon' AND i.pool_key = 'shared'
LEFT JOIN boot b ON true
LEFT JOIN ops.inventory_bootstrap_items bi ON bi.bootstrap_run_id = b.id AND bi.ean = s.ean
WHERE s.marketplace = 'ozon';

-- Never expose the entire Seller payload, buyer details or collection codes.
CREATE VIEW pay199_read.postings WITH (security_barrier = true) AS
SELECT o.id AS shadow_id, o.order_id AS posting, o.raw_json->>'posting_number' AS reported_posting,
       o.raw_json->>'order_number' AS order_number,
       CASE WHEN o.raw_json->>'tracking_number' ~ '^[A-Za-z0-9][A-Za-z0-9_-]{3,79}$'
            THEN o.raw_json->>'tracking_number' END AS tracking_number,
       o.raw_json#>'{external_order,is_external}' = 'true'::jsonb AS is_external,
       o.raw_json#>>'{external_order,platform_name}' AS platform,
       o.raw_json#>>'{delivery_method,warehouse_id}' AS warehouse_id,
       o.raw_json->>'substatus' = 'posting_split_pending' AS splitting,
       l.ean, l.external_item_id AS offer_id, l.quantity, l.metadata_json->>'sku' AS sku,
       (SELECT jsonb_agg(jsonb_build_array(t->>'offer_id', t->>'sku', t->'quantity'))
        FROM jsonb_array_elements(o.raw_json->'products') AS t) AS products
FROM core.orders o LEFT JOIN core.order_items l ON l.order_id_fk = o.id
WHERE o.marketplace = 'ozon';

REVOKE ALL ON ALL TABLES IN SCHEMA pay199_read FROM PUBLIC;
GRANT USAGE ON SCHEMA pay199_read TO pay199_reader;
GRANT SELECT ON pay199_read.editions, pay199_read.stock, pay199_read.postings TO pay199_reader;
COMMIT;
