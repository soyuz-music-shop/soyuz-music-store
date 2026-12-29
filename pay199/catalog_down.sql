-- Store only, after down.sql. Back up the verified bindings before uninstall.
BEGIN;
DROP VIEW store.pay_effective_all_v1, store.pay_effective_v1, store.pay_catalog;
DROP TABLE store.pay_catalog_rows, store.pay_catalog_bindings, store.pay_catalog_batch;
COMMIT;
