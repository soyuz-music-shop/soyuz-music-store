"""Integration tests with synthetic Shadow data, isolated cluster, restricted login."""
import unittest
from pathlib import Path
from uuid import uuid4
import os

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from pay199.shadow import Shadow, ShadowError

HERE = Path(__file__).resolve().parents[1] / "pay199"
DDL = """
CREATE SCHEMA core;
CREATE SCHEMA ops;
CREATE SCHEMA admin;
CREATE TABLE admin.settings(key text, value_json jsonb);
CREATE TABLE ops.inventory_bootstrap_runs(id int, status text, experiment_id int, created_at timestamptz);
CREATE TABLE ops.inventory_bootstrap_items(bootstrap_run_id int, ean text, mapping_status text);
CREATE TABLE core.catalog_snapshots(id int, marketplace text, status text, is_active bool,
    is_anomalous bool, finished_at timestamptz, items_count int);
CREATE TABLE core.catalog_snapshot_items(snapshot_id int, ean text, platform_code text,
    secondary_code text, metadata_json jsonb, has_valid_ean bool, item_status text);
CREATE TABLE core.inventory_platform_states(ean text, marketplace text, platform_code text,
    observed_quantity int, observed_at timestamptz, metadata_json jsonb, sync_status text, desired_quantity int);
CREATE TABLE core.inventory_pool_states(ean text, pool_key text, quantity int, version int);
CREATE TABLE ops.inventory_sync_intents(ean text, marketplace text, pool_key text, status text,
    target_quantity int, last_observed_quantity int, pool_version int, verified_at timestamptz);
CREATE TABLE core.inventory_order_allocations(ean text, marketplace text, pool_key text,
    desired_effect_quantity int, applied_effect_quantity int);
CREATE TABLE core.orders(id uuid, marketplace text, order_id text, raw_json jsonb);
CREATE TABLE core.order_items(order_id_fk uuid, ean text, external_item_id text, quantity int, metadata_json jsonb);
CREATE ROLE pay199_tester LOGIN;
"""
RESET = """
TRUNCATE admin.settings, ops.inventory_bootstrap_runs, ops.inventory_bootstrap_items,
    core.catalog_snapshots, core.catalog_snapshot_items, core.inventory_platform_states,
    core.inventory_pool_states, ops.inventory_sync_intents, core.inventory_order_allocations,
    core.orders, core.order_items;
INSERT INTO admin.settings VALUES ('inventory_operating_mode','{"value":"AUTOMATIC"}');
INSERT INTO ops.inventory_bootstrap_runs VALUES (1,'ACTIVE',7,now());
INSERT INTO ops.inventory_bootstrap_items VALUES (1,'00123','ELIGIBLE');
INSERT INTO core.catalog_snapshots VALUES (1,'ozon','ACTIVE',true,false,now(),1);
INSERT INTO core.catalog_snapshot_items VALUES (1,'00123','offer-a','12345','{"sku":555}',true,'ACTIVE');
INSERT INTO core.inventory_platform_states VALUES ('00123','ozon','offer-a',1,now(),
    '{"stock_source":"stocks-by-warehouse-fbs","warehouse_id":9,"source":"ozon_stocks_poll",
      "raw":{"offer_id":"offer-a","warehouse_id":9,"free_stock":1},"free_stock":1}'::jsonb
      || jsonb_build_object('fetched_at',now()), 'SYNCED',NULL);
INSERT INTO core.inventory_pool_states VALUES ('00123','shared',1,4);
INSERT INTO ops.inventory_sync_intents VALUES ('00123','ozon','shared','VERIFIED',1,1,4,now());
"""


class TestShadow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test = os.environ.get("PAY_TEST_DSN", "").replace("postgresql+psycopg://", "postgresql://")
        if not test:
            raise unittest.SkipTest("PAY_TEST_DSN must point to a disposable local PostgreSQL cluster")
        opts = conninfo_to_dict(test)
        if opts.get("host") != "127.0.0.1" or opts.get("dbname") != "pay_test" or opts.get("hostaddr"):
            raise RuntimeError("Only a local throwaway pay_test cluster is allowed")
        control = psycopg.connect(test, autocommit=True)
        cls.addClassCleanup(control.close)
        dbname = "shadow_test_" + uuid4().hex
        control.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
        cls.addClassCleanup(control.execute, sql.SQL("DROP DATABASE {}").format(sql.Identifier(dbname)))
        cls.db = psycopg.connect(make_conninfo(test, dbname=dbname), autocommit=True)
        cls.addClassCleanup(cls.db.close)
        cls.db.execute(DDL)
        cls.db.execute((HERE / "shadow_up.sql").read_text())
        cls.db.execute("GRANT pay199_reader TO pay199_tester")
        cls.dsn = make_conninfo(test, dbname=dbname, user="pay199_tester")
        cls.shadow = Shadow(cls.dsn, "9", "test-store")

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("REVOKE pay199_reader FROM pay199_tester")
        cls.db.execute((HERE / "shadow_down.sql").read_text())
        cls.db.execute("DROP ROLE pay199_tester")

    def setUp(self):
        self.db.execute(RESET)

    def test_grants_and_connection(self):
        with psycopg.connect(self.dsn, autocommit=True) as db:
            for query in ("SELECT raw_json FROM core.orders", "SELECT * FROM admin.settings",
                          "CREATE TABLE pay199_read.extra(x int)"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute(query)
        self.assertEqual(self.shadow._read("SHOW transaction_read_only", ())[0]["transaction_read_only"], "on")
        with self.assertRaisesRegex(ShadowError, "^unavailable$"):
            Shadow("invalid_dsn", "9", "test-store").edition("00123", None)

    def test_edition(self):
        self.assertEqual(self.shadow.edition("00123", None),
                         dict(ean="00123", offer_id="offer-a", sku="555", available=1))
        self.assertEqual(self.shadow.edition("00123", "offer-a", seller=False)["ean"], "00123")
        self.db.execute("UPDATE core.inventory_platform_states SET metadata_json = "
                        "jsonb_set(metadata_json,'{raw}',"
                        """'{"offer_id":"offer-a","warehouse_id":9,"present":3,"reserved":2}')""")
        self.assertEqual(self.shadow.edition("00123", "offer-a")["available"], 1)
        for args in [(None, None), ("00123", "offer-b"), ("123", None), (None, "offer-a"), (123, None)]:
            with self.assertRaisesRegex(ShadowError, "^conflict$"):
                self.shadow.edition(*args)
        with self.assertRaisesRegex(ShadowError, "^conflict$"):
            Shadow(self.dsn, "8", "test-store").edition("00123", None)

    def test_ambiguous_or_incomplete_catalog(self):
        self.db.execute("UPDATE core.catalog_snapshots SET items_count=2")
        with self.assertRaises(ShadowError):
            self.shadow.edition("00123", None)
        self.db.execute("INSERT INTO core.catalog_snapshot_items VALUES "
                        "(1,'00123','other','456','{}',true,'ARCHIVED')")
        with self.assertRaises(ShadowError):
            self.shadow.edition("00123", "offer-a", seller=False)

    def test_seller_fences_do_not_turn_shared_into_fbs(self):
        for statement in [
            "UPDATE ops.inventory_sync_intents SET status='PENDING',target_quantity=0",
            "UPDATE ops.inventory_sync_intents SET status='FAILED'",
            "UPDATE ops.inventory_sync_intents SET pool_version=3",
            "UPDATE core.inventory_pool_states SET quantity=0",
            "INSERT INTO core.inventory_order_allocations VALUES ('00123','avito','shared',-1,0)",
            "INSERT INTO admin.settings VALUES ('inventory_writes_paused','{\"value\":true}')",
            "UPDATE ops.inventory_bootstrap_items SET mapping_status='JOINING'",
            "UPDATE core.inventory_platform_states SET desired_quantity=0",
            """UPDATE core.inventory_platform_states SET metadata_json =
                metadata_json || '{"stock_source":"product_info_list_fallback"}'""",
        ]:
            with self.subTest(sql=statement):
                self.db.execute(RESET)
                self.db.execute(statement)
                with self.assertRaisesRegex(ShadowError, "^conflict$"):
                    self.shadow.edition("00123", None)
                self.assertIsNone(self.shadow.edition("00123", None, seller=False)["available"])

    def test_stale_and_sold_out(self):
        self.db.execute("UPDATE core.inventory_platform_states SET metadata_json = metadata_json ||"
                        " jsonb_build_object('fetched_at',now()-interval '10 minutes')")
        with self.assertRaisesRegex(ShadowError, "^stale_stock$"):
            self.shadow.edition("00123", None)
        self.db.execute("UPDATE core.inventory_platform_states SET observed_quantity=0, metadata_json ="
                        " jsonb_set(metadata_json,'{raw,free_stock}','0') ||"
                        " jsonb_build_object('fetched_at',now(),'free_stock',0)")
        with self.assertRaisesRegex(ShadowError, "^insufficient_stock$"):
            self.shadow.edition("00123", None)

    def test_split_group_link_and_rejections(self):
        ids = {"A-1": uuid4(), "A-2": uuid4()}
        for number, oid in ids.items():
            self.db.execute("""INSERT INTO core.orders VALUES (%s,'ozon',%s,
                '{"order_number":"A","delivery_method":{"warehouse_id":9},
                  "external_order":{"is_external":true,"platform_name":"test-store"},
                  "products":[{"offer_id":"offer-a","sku":555,"quantity":1}]}'::jsonb
                || jsonb_build_object('posting_number',%s::text))""", (oid, number, number))
            self.db.execute("""INSERT INTO core.order_items VALUES
                (%s,'00123','offer-a',1,'{"offer_id":"offer-a","sku":555}')""", (oid,))
        lines = [dict(ean="00123", offer_id="offer-a", sku="555", quantity=2)]
        self.assertEqual(self.shadow.link("A", list(ids), lines), {p: str(i) for p, i in ids.items()})
        self.db.execute("""UPDATE core.orders SET raw_json=raw_json ||
                            jsonb_build_object('tracking_number',CASE WHEN order_id='A-2' THEN 'TR-001' ELSE 'https://bad' END,
                                               'pickup_code','private')""")
        tracking = {}
        self.shadow.link("A", list(ids), lines, tracking=tracking)
        self.assertEqual(tracking, {"A-2": "TR-001"})
        for group, posts, submitted in [
            ("B", list(ids), lines), ("A", ["A-1"], [dict(lines[0], quantity=1)]),
            ("A", ["A-1", "A-1"], lines), ("A", list(ids), [dict(lines[0], sku="556")]),
            ("A", list(ids), [dict(lines[0], quantity=1)]),
        ]:
            with self.assertRaisesRegex(ShadowError, "^unlinked$"):
                self.shadow.link(group, posts, submitted)
        self.db.execute("CREATE TABLE orig AS SELECT raw_json FROM core.orders WHERE order_id='A-2'")
        for patch in ('{"external_order":{"is_external":false,"platform_name":"test-store"}}',
                      '{"external_order":{"is_external":"true","platform_name":"test-store"}}',
                      '{"external_order":{"is_external":true,"platform_name":"other"}}',
                      '{"external_order":null}', '{"posting_number":"unknown"}',
                      '{"substatus":"posting_split_pending"}', '{"products":[]}'):
            self.db.execute("UPDATE core.orders SET raw_json=(SELECT raw_json FROM orig) || %s::jsonb WHERE order_id='A-2'", (patch,))
            with self.assertRaisesRegex(ShadowError, "^unlinked$"):
                self.shadow.link("A", list(ids), lines)
