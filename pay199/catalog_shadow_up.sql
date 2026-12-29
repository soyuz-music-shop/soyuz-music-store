-- Shadow only. Install after shadow_up.sql, as the same DBA.
BEGIN;
CREATE VIEW pay199_read.catalog WITH (security_barrier = true) AS
WITH heads AS (
    SELECT id, marketplace, status, is_anomalous, finished_at, items_count,
           count(*) OVER (PARTITION BY marketplace) AS active_count
      FROM core.catalog_snapshots
     WHERE marketplace IN ('ozon','avito') AND is_active
), complete AS (
    SELECT h.* FROM heads h
     WHERE active_count=1 AND status='ACTIVE' AND NOT is_anomalous
       AND finished_at IS NOT NULL AND items_count>0
       AND items_count=(SELECT count(*) FROM core.catalog_snapshot_items i WHERE i.snapshot_id=h.id)
), ozon AS (
    SELECT i.ean, i.platform_code AS offer_id, i.secondary_code AS product_id,
           i.metadata_json->>'sku' AS sku, i.title, i.item_status='ACTIVE' AS active,
           i.metadata_json->'primary_image' AS primary_image, i.metadata_json->'images' AS images,
           CASE WHEN i.metadata_json->>'price_source'='v5-product-info-prices'
             AND jsonb_typeof(i.metadata_json->'price_raw')='object'
             AND coalesce(nullif(i.metadata_json#>>'{price_raw,currency_code}',''),'RUB')='RUB'
             THEN i.metadata_json#>>'{price_raw,price}' END AS firm_raw,
           h.id::text AS ozon_snapshot_id, h.finished_at AS ozon_finished,
           h.items_count AS ozon_count
      FROM complete h JOIN core.catalog_snapshot_items i ON i.snapshot_id=h.id
     WHERE h.marketplace='ozon'
), avito AS (
    SELECT i.ean, i.observed_price,
           (i.item_status='ACTIVE' AND i.secondary_code=i.ean
             AND i.metadata_json->>'autoload_item_id'=i.ean
             AND i.platform_code<>i.ean AND nullif(btrim(i.platform_code),'') IS NOT NULL
             AND coalesce(i.metadata_json->'ambiguous_mapping','false'::jsonb)='false'::jsonb
             AND coalesce(i.metadata_json->'duplicate_platform_code','false'::jsonb)='false'::jsonb) AS linked,
           count(*) OVER (PARTITION BY i.ean) AS occurrences,
           row_number() OVER (PARTITION BY i.ean ORDER BY i.platform_code) AS seq
      FROM complete h JOIN core.catalog_snapshot_items i ON i.snapshot_id=h.id
     WHERE h.marketplace='avito'
)
SELECT o.*, a.id::text AS avito_snapshot_id, a.finished_at AS avito_finished,
       e.active AS verified_edition,
       (a.id IS NOT NULL AND (v.occurrences IS NULL OR
            (v.occurrences=1 AND v.linked AND v.observed_price IS NULL))) AS missing_price,
       CASE WHEN v.occurrences=1 AND v.linked
             AND v.observed_price>0 AND v.observed_price<=10000000
            THEN (v.observed_price*100)::bigint END AS avito_minor
  FROM ozon o
  LEFT JOIN complete a ON a.marketplace='avito'
  -- Only the barcode crosses marketplaces. No title, article, SKU or ID fallback.
  LEFT JOIN avito v ON v.ean=o.ean AND v.seq=1
  LEFT JOIN pay199_read.editions e ON e.ean=o.ean AND e.offer_id=o.offer_id;
REVOKE ALL ON pay199_read.catalog FROM PUBLIC;
GRANT SELECT ON pay199_read.catalog TO pay199_reader;
COMMIT;
