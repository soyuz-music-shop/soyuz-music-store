-- Store only, after catalog_up and the existing Store-199 migrations.
BEGIN;
CREATE TABLE store.pay_settings (
  id smallint PRIMARY KEY CHECK(id=1),
  mode text NOT NULL DEFAULT 'seller' CHECK(mode IN ('seller','b2c')),
  payer text NOT NULL DEFAULT 'shop' CHECK(payer IN ('shop','buyer','split')),
  limit_minor bigint NOT NULL DEFAULT 0 CHECK(limit_minor>=0),
  ttl_minutes int NOT NULL DEFAULT 30 CHECK(ttl_minutes BETWEEN 5 AND 1440),
  enabled boolean NOT NULL DEFAULT false, version integer NOT NULL DEFAULT 1,
  CHECK ((payer='split')=(limit_minor>0))
);
INSERT INTO store.pay_settings(id) VALUES(1);
-- Confirmed per-edition fulfilment and receipt settings. No default tax rate.
CREATE TABLE store.pay_products (
  ean text PRIMARY KEY, eligible boolean NOT NULL DEFAULT false,
  vat text NOT NULL, marked boolean NOT NULL, dimensions jsonb
);
CREATE TABLE store.pay_quotes (
  id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES store.customer_accounts(id) ON DELETE CASCADE,
  expires bigint NOT NULL, body jsonb NOT NULL
);
CREATE INDEX pay_quotes_expiration ON store.pay_quotes(expires);
CREATE TABLE store.pay_orders (
  id uuid PRIMARY KEY, account_id varchar(36) NOT NULL, created_at bigint NOT NULL,
  active boolean NOT NULL, fingerprint text NOT NULL, body jsonb NOT NULL,
  due bigint, lease uuid, lease_until bigint, generation bigint NOT NULL DEFAULT 0,
  CHECK (body->>'order_id'=id::text)
);
CREATE UNIQUE INDEX pay_same_basket ON store.pay_orders(account_id,fingerprint) WHERE active;
CREATE INDEX pay_by_account ON store.pay_orders(account_id,created_at DESC);
CREATE INDEX pay_due ON store.pay_orders(due) WHERE due IS NOT NULL;
CREATE TABLE store.pay_attempts (
  ext_id uuid PRIMARY KEY, order_id uuid NOT NULL REFERENCES store.pay_orders,
  shadow_id varchar(36) UNIQUE, pay_id text UNIQUE
);
CREATE TABLE store.pay_events (
  seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  order_id uuid REFERENCES store.pay_orders, at bigint NOT NULL,
  source text NOT NULL, kind text NOT NULL, error text, receipt text UNIQUE
);
CREATE INDEX pay_log ON store.pay_events(order_id,seq DESC);
CREATE TABLE store.pay_commands (
  id uuid PRIMARY KEY, order_id uuid NOT NULL REFERENCES store.pay_orders,
  body jsonb NOT NULL, state text NOT NULL CHECK(state IN ('queued','sent','confirmed','review'))
);
CREATE UNIQUE INDEX pay_pending_command ON store.pay_commands(order_id) WHERE state <> 'confirmed';
CREATE VIEW store.pay_prices_v1 AS
SELECT p.ean,CASE WHEN v.ok THEN a.price_minor END AS amount_minor,
       CASE WHEN v.ok THEN 'MATCH' ELSE 'NO_MATCH' END AS status,'RUB'::text AS currency,
       (SELECT generated_at::text FROM store.pay_catalog_batch WHERE id=1) AS etag
FROM store.pay_effective_v1 p LEFT JOIN store.pay_catalog a USING(ean)
CROSS JOIN LATERAL (SELECT a.price_minor BETWEEN 1 AND 1000000000
    AS ok) v;
CREATE VIEW store.pay_stock_v1 AS
SELECT p.ean, CASE WHEN p.status<>'MATCH' THEN 0
                   WHEN cfg.mode='seller' THEN coalesce(a.available,0)
                   WHEN EXISTS (SELECT 1 FROM store.catalog_products b WHERE b.ean=p.ean)
                     THEN coalesce(s.quantity,0) ELSE 0 END AS quantity,
       CASE WHEN cfg.mode='seller' THEN a.observed_at ELSE s.source_updated_at END AS source_updated_at
FROM store.pay_prices_v1 p CROSS JOIN store.pay_settings cfg
LEFT JOIN store.pay_catalog a USING(ean)
LEFT JOIN store.storefront_shared_stock_v1 s USING(ean);
COMMIT;
