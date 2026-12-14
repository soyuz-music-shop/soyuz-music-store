-- Candidate only. R7 must run as schema owner and qualify grants/dependencies.
-- No mode row is inserted here: R7 activates for exact epoch after cutover preflight.
BEGIN;
CREATE TABLE store.shadow_delta_display_v1 (
 id integer PRIMARY KEY CHECK(id=1), epoch varchar(36) NOT NULL,
 activated_at bigint NOT NULL CHECK(activated_at>=0),
 verified_at bigint CHECK(verified_at>=activated_at)
);
GRANT SELECT, UPDATE (verified_at) ON store.shadow_delta_display_v1 TO soyuz_app;
CREATE OR REPLACE VIEW store.storefront_shared_stock_v1 AS
WITH held AS (
 SELECT ean,sum(quantity) AS quantity FROM store.shadow_bridge_holds_v1 GROUP BY ean
), clock AS (
 SELECT floor(extract(epoch FROM statement_timestamp()))::bigint AS now_epoch
), valid AS (
 SELECT s.ean,s.quantity,s.received_at
 FROM store.shadow_bridge_stock_v1 s
 JOIN store.shadow_bridge_control_v1 c ON c.id=1 AND c.enabled
 LEFT JOIN store.shadow_delta_display_v1 d ON d.id=1 AND d.epoch=c.epoch
 CROSS JOIN clock
 WHERE NOT s.withdrawn AND clock.now_epoch>=s.received_at
 AND (d.id IS NOT NULL OR clock.now_epoch-s.received_at<=30)
)
SELECT p.ean,CASE WHEN s.ean IS NULL THEN NULL::bigint
 ELSE greatest(0::bigint,s.quantity-coalesce(h.quantity,0::bigint)) END AS quantity,
 to_timestamp(s.received_at::double precision) AS source_updated_at
FROM store.catalog_products p LEFT JOIN valid s ON s.ean::text=p.ean
LEFT JOIN held h ON h.ean::text=p.ean;
COMMIT;
