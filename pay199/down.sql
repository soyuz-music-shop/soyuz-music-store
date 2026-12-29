-- Back up the journal and stop web/worker first. Never drop payment history on rollback.
BEGIN;
LOCK TABLE store.pay_settings,store.pay_orders IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
 IF EXISTS(SELECT FROM store.pay_settings WHERE enabled) OR EXISTS(SELECT FROM store.pay_orders)
    OR EXISTS(SELECT FROM store.pay_events) OR EXISTS(SELECT FROM store.pay_products)
 THEN RAISE EXCEPTION 'Non-empty release: disable checkout and retain the journal'; END IF;
END $$;
DROP VIEW store.pay_stock_v1,store.pay_prices_v1;
DROP TABLE store.pay_commands,store.pay_events,store.pay_attempts,store.pay_orders,
           store.pay_quotes,store.pay_products,store.pay_settings;
COMMIT;
