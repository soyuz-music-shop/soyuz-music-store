-- Store only, before up.sql. No write to catalog_products, prices or stock.
BEGIN;
CREATE TABLE store.pay_catalog_batch (
    id smallint PRIMARY KEY CHECK(id=1),
    generated_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK(expires_at>=generated_at
        AND expires_at<=generated_at+interval '180 seconds'),
    ozon_snapshot_id text NOT NULL,
    avito_snapshot_id text,
    items_count integer NOT NULL CHECK(items_count>0)
);
-- One public card per unambiguous EAN. Quarantined rows remain in the full JSON.
CREATE TABLE store.pay_catalog_rows (
    ean text PRIMARY KEY CHECK(ean ~ '^[0-9]{1,80}$'),
    offer_id text NOT NULL,
    product_id text,
    sku text,
    price_minor bigint CHECK(price_minor BETWEEN 1 AND 1000000000),
    price_source text CHECK(price_source IN ('avito','formula')),
    CHECK ((price_source IS NULL) = (price_minor IS NULL)),
    CHECK (price_source<>'formula' OR (ean ~ '^[0-9]{4,40}$'
        AND ean !~ '^(46|2000)' AND price_minor%1000=0)),
    available integer NOT NULL CHECK(available>=0),
    observed_at timestamptz,
    card jsonb NOT NULL,
    CHECK(available=0 OR (observed_at IS NOT NULL AND price_minor IS NOT NULL))
);
-- Pin the first verified Ozon identity for newly added barcodes as well.
-- Reassignments require verification; the exporter has no UPDATE/DELETE grant here.
CREATE TABLE store.pay_catalog_bindings (
    ean text PRIMARY KEY,
    offer_id text NOT NULL,
    product_id text NOT NULL,
    sku text
);
CREATE VIEW store.pay_catalog AS
WITH checked AS (
    SELECT r.*,
        (b.avito_snapshot_id IS NOT NULL AND statement_timestamp()>=b.generated_at
         AND statement_timestamp()<b.expires_at
         AND k.offer_id=r.offer_id AND k.product_id=r.product_id
         AND (k.sku IS NULL OR k.sku=r.sku)
         AND (p.ean IS NULL OR (p.ozon_offer_id::text=r.offer_id AND p.ozon_product_id::text=r.product_id))) AS ok
    FROM store.pay_catalog_rows r
    CROSS JOIN store.pay_catalog_batch b
    LEFT JOIN store.pay_catalog_bindings k USING(ean)
    LEFT JOIN store.catalog_products p USING(ean)
)
SELECT ean,offer_id,product_id,sku,
       CASE WHEN ok THEN price_minor END AS price_minor,
       CASE WHEN ok THEN price_source END AS price_source,
       CASE WHEN ok AND price_minor>0 AND observed_at BETWEEN
                    statement_timestamp()-interval '300 seconds' AND statement_timestamp()
            THEN available ELSE 0 END AS available,
       observed_at,card
FROM checked;

-- Keep Store's descriptions, edits and manual visibility. New cards are read-only.
CREATE VIEW store.pay_effective_v1 AS
SELECT ean,card FROM store.catalog_effective_v1
UNION ALL
SELECT r.ean,r.card FROM store.pay_catalog_rows r
WHERE NOT EXISTS (SELECT 1 FROM store.catalog_products p WHERE p.ean=r.ean);

CREATE VIEW store.pay_effective_all_v1 AS
SELECT ean,card,hidden,revision FROM store.catalog_effective_all_v1
UNION ALL
SELECT r.ean,r.card,false,NULL FROM store.pay_catalog_rows r
WHERE NOT EXISTS (SELECT 1 FROM store.catalog_products p WHERE p.ean=r.ean);
REVOKE ALL ON store.pay_catalog_batch, store.pay_catalog_rows, store.pay_catalog_bindings,
              store.pay_catalog, store.pay_effective_v1, store.pay_effective_all_v1 FROM PUBLIC;
COMMIT;
