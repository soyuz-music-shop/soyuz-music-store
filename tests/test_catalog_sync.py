"""Offline cross-database test for Shadow and Store. No credentials or external API calls."""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from pay199.catalog_sync import _formula_minor, CatalogError, publish_json, publish_store, snapshot

HERE = Path(__file__).resolve().parents[1] / 'pay199'
SHADOW = runpy.run_path(str(Path(__file__).with_name('test_shadow.py')))
STORE = """
CREATE SCHEMA store;
CREATE TABLE store.catalog_products(ean text PRIMARY KEY,ozon_product_id text,ozon_offer_id text,
                                    card jsonb,hidden boolean,revision bigint);
CREATE VIEW store.catalog_effective_v1 AS SELECT ean,card FROM store.catalog_products WHERE NOT hidden;
CREATE VIEW store.catalog_effective_all_v1 AS SELECT ean,card,hidden,revision FROM store.catalog_products;
CREATE ROLE catalog_writer LOGIN;
CREATE ROLE catalog_display LOGIN;
"""
AVITO = """
UPDATE core.catalog_snapshot_items SET title='Ozon LP',observed_price=9900.99,
 metadata_json=metadata_json||'{"primary_image":["https://ir.ozone.ru/item.png"],
    "images":["https://evil.invalid/foo","https://ir.ozone.ru/foo.png?credential=secret"]}'::jsonb;
INSERT INTO core.catalog_snapshots VALUES(2,'avito','ACTIVE',true,false,now(),1);
INSERT INTO core.catalog_snapshot_items VALUES
    (2,'00123','7654321','00123','{"autoload_item_id":"00123","address":"private"}',false,'ACTIVE','Other',1200.34);
"""


class TestCatalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test = os.environ.get('PAY_TEST_DSN','').replace('postgresql+psycopg://','postgresql://')
        if not test:
            raise unittest.SkipTest('Use a disposable local PostgreSQL cluster')
        opts = conninfo_to_dict(test)
        if opts.get('host')!='127.0.0.1' or opts.get('dbname')!='pay_test' or opts.get('hostaddr'):
            raise RuntimeError('Only a local throwaway pay_test cluster is allowed')
        control = psycopg.connect(test, autocommit=True)
        cls.addClassCleanup(control.close)
        for prefix, role in [('origin','pay199_tester'),('dest','catalog_writer')]:
            name = prefix + '_' + uuid4().hex
            control.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            cls.addClassCleanup(control.execute,sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
            db = psycopg.connect(make_conninfo(test, dbname=name),autocommit=True)
            cls.addClassCleanup(db.close)
            setattr(cls,prefix,db)
            setattr(cls,prefix+'_dsn',make_conninfo(test,dbname=name,user=role))
        cls.origin.execute(SHADOW['DDL'])
        cls.origin.execute('ALTER TABLE core.catalog_snapshot_items ADD title text, ADD observed_price numeric(14,2)')
        cls.origin.execute((HERE/'shadow_up.sql').read_text())
        cls.origin.execute((HERE/'catalog_shadow_up.sql').read_text())
        # A catalog-only process does not need the checkout role or access to orders.
        cls.origin.execute("""GRANT USAGE ON SCHEMA pay199_read TO pay199_tester;
            GRANT SELECT ON pay199_read.catalog, pay199_read.stock TO pay199_tester;""")
        cls.dest.execute(STORE)
        cls.dest.execute((HERE/'catalog_up.sql').read_text())
        cls.dest.execute("""GRANT USAGE ON SCHEMA store TO catalog_writer;
            GRANT SELECT, INSERT, UPDATE ON store.pay_catalog_batch TO catalog_writer;
            GRANT SELECT, INSERT, UPDATE, DELETE ON store.pay_catalog_rows TO catalog_writer;
            GRANT INSERT ON store.pay_catalog_bindings TO catalog_writer;
            GRANT USAGE ON SCHEMA store TO catalog_display;
            GRANT SELECT ON store.pay_catalog_batch, store.pay_catalog,
                store.pay_effective_v1, store.pay_effective_all_v1 TO catalog_display;""")

    @classmethod
    def tearDownClass(cls):
        cls.dest.execute((HERE/'catalog_down.sql').read_text())
        cls.dest.execute('REVOKE USAGE ON SCHEMA store FROM catalog_writer,catalog_display; DROP ROLE catalog_writer,catalog_display')
        cls.origin.execute((HERE/'catalog_shadow_down.sql').read_text())
        cls.origin.execute((HERE/'shadow_down.sql').read_text())
        cls.origin.execute('DROP ROLE pay199_tester')

    def setUp(self):
        self.origin.execute(SHADOW['RESET'])
        self.origin.execute(AVITO)
        self.dest.execute("TRUNCATE store.catalog_products,store.pay_catalog_rows,store.pay_catalog_batch,store.pay_catalog_bindings")

    def read(self):
        return snapshot(self.origin_dsn,'9')

    def product(self):
        return self.dest.execute('SELECT ean,price_minor,available FROM store.pay_catalog').fetchone()

    def test_cli_destinations_and_minute_refresh_with_restricted_roles(self):
        def cli(*args):
            env = {**os.environ, 'PAY_SHADOW_DSN':self.origin_dsn, 'PAY_WAREHOUSE_ID':'9'}
            env.pop('PAY_CATALOG_STORE_DSN',None)
            if '--store' in args:
                env['PAY_CATALOG_STORE_DSN'] = self.dest_dsn
            result = subprocess.run([sys.executable,'-m','pay199.catalog_sync',*args],
                                    cwd=HERE.parent, env=env, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)

        with psycopg.connect(self.origin_dsn,autocommit=True) as db:
            for table in ('core.catalog_snapshot_items','pay199_read.postings','pay199_read.editions'):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute('SELECT * FROM '+table)
        with tempfile.TemporaryDirectory() as d:
            output = Path(d)/'data/shadow-catalog-v1.json'
            self.assertIsNone(cli('--output',output)['store_rows'])
            self.assertIsNone(self.product())
            self.assertEqual(output.stat().st_mode & 0o777,0o644)
            first = output.read_bytes()
            self.assertEqual(cli('--store')['store_rows'],1)
            self.assertEqual(output.read_bytes(),first)
            self.assertEqual(self.product(),('00123',120034,1))
            # Simulate the next 60-second run without sleeping or changing the server clock.
            previous = json.loads(first)
            for key in ('generated_at','expires_at'):
                previous[key] = (datetime.fromisoformat(previous[key])-timedelta(seconds=60)).isoformat()
            output.write_text(json.dumps(previous))
            self.dest.execute("""UPDATE store.pay_catalog_batch SET
                generated_at=generated_at-interval '60 seconds', expires_at=expires_at-interval '60 seconds'""")
            self.origin.execute('UPDATE core.catalog_snapshot_items SET observed_price=200 WHERE snapshot_id=2')
            self.assertEqual(cli('--store','--output',output)['store_rows'],1)
            current = json.loads(output.read_bytes())
            self.assertEqual(current['items'][0]['price_minor'],20000)
            start = datetime.fromisoformat(current['generated_at'])
            self.assertEqual(datetime.fromisoformat(current['expires_at'])-start,timedelta(seconds=180))
            with psycopg.connect(make_conninfo(self.dest_dsn,user='catalog_display'),autocommit=True) as db:
                self.assertEqual(db.execute('SELECT max(generated_at) FROM store.pay_catalog_batch').fetchone(),(start,))
                self.assertEqual(db.execute('''SELECT ean,price_minor,available,revision
                    FROM store.pay_effective_v1 JOIN store.pay_effective_all_v1 USING(ean)
                    JOIN store.pay_catalog USING(ean)''').fetchone(),('00123',20000,1,None))
                for table in ('store.pay_catalog_rows','store.pay_catalog_bindings'):
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        db.execute('SELECT * FROM '+table)

    def test_exact_barcode_prices_atomic_file_and_new_read_only_card(self):
        data = self.read()
        row, = data['items']
        self.assertEqual((row['ean'],row['price_minor'],row['available']),('00123',120034,1))
        self.assertEqual(row['images'],['https://ir.ozone.ru/item.png'])
        self.assertNotIn('private',json.dumps(data))
        self.assertNotIn('credential',json.dumps(data))
        with tempfile.TemporaryDirectory() as d:
            output = Path(d)/'data/shadow-catalog-v1.json'
            publish_json(output,data)
            self.assertEqual(json.loads(output.read_text()),data)
            from scripts.sync_ozon import shadow_products
            product, = shadow_products([],output)
            self.assertEqual((product['ean'],product['price'],product['stock']),('00123',1200.34,1))
            self.origin.execute("UPDATE core.catalog_snapshot_items SET observed_price=NULL WHERE snapshot_id=2")
            publish_json(output,self.read())
            updated, = shadow_products([product],output)
            self.assertEqual((updated['ean'],updated['price'],updated['available']),('00123',0,False))
            with self.assertRaises(CatalogError):
                publish_json(output,data)
            publish_json(Path(d)/'items.json',data,array=True)
            self.assertEqual(json.loads((Path(d)/'items.json').read_text()),[row])
        self.assertEqual(publish_store(self.dest_dsn,data),1)
        self.assertEqual(self.product(),('00123',120034,1))
        self.assertEqual(self.dest.execute("SELECT card->>'name' FROM store.pay_effective_v1").fetchone(),('Ozon LP',))
        self.assertFalse(self.dest.execute("SELECT * FROM store.catalog_products").fetchall())
        with self.assertRaises(CatalogError):
            publish_store(self.dest_dsn,data)
        publish_store(self.dest_dsn,self.read())
        self.assertEqual(self.product(),('00123',None,0))
        self.origin.execute("UPDATE core.catalog_snapshot_items SET observed_price=1200.34 WHERE snapshot_id=2")
        publish_store(self.dest_dsn,self.read())
        self.assertEqual(self.product(),('00123',120034,1))

    def test_no_fallback_to_ozon_or_title_or_offer(self):
        for clause in ["ean='123',title='Ozon LP',platform_code='offer-a'",
                       "secondary_code='123'","metadata_json='{}'","observed_price=NULL","observed_price=0",
                       "observed_price=-1","item_status='REMOVED'","ean='00123 '","ean='abc'"]:
            with self.subTest(clause=clause):
                self.setUp()
                self.origin.execute('UPDATE core.catalog_snapshot_items SET '+clause+' WHERE snapshot_id=2')
                publish_store(self.dest_dsn,self.read())
                self.assertEqual(self.product(),('00123',None,0))
                self.assertTrue(self.dest.execute("SELECT * FROM store.pay_effective_v1").fetchall())

    def _firm_price(self):
        self.origin.execute("""UPDATE core.catalog_snapshot_items SET metadata_json=metadata_json||
            '{"price_source":"v5-product-info-prices",
              "price_raw":{"currency_code":"RUB","price":"2000.01","marketing_seller_price":"77"}}'::jsonb
            WHERE snapshot_id=1;""")

    def test_shadow_formula_priority_and_precision(self):
        self._firm_price()
        row, = self.read()['items']
        self.assertEqual((row['price_minor'],row['price_source']),(120034,'avito'))
        self.origin.execute("UPDATE core.catalog_snapshot_items SET observed_price=NULL WHERE snapshot_id=2")
        data = self.read()
        row, = data['items']
        self.assertEqual((row['price_minor'],row['price_source'],row['available']),(111000,'formula',1))
        self.assertNotIn('2000.01',json.dumps(data))
        with tempfile.TemporaryDirectory() as d:
            from scripts.sync_ozon import shadow_products
            output = Path(d)/'shadow-catalog-v1.json'
            publish_json(output,data)
            item, = shadow_products([],output)
            self.assertEqual((item['priceSource'],item['price'],item['available']),('formula',1110,True))
        publish_store(self.dest_dsn,data)
        self.assertEqual(self.dest.execute("SELECT price_source,price_minor FROM store.pay_catalog").fetchone(),('formula',111000))
        self.origin.execute("UPDATE core.catalog_snapshot_items SET ean='78900' WHERE snapshot_id=2")
        self.assertEqual(self.read()['items'][0]['price_minor'],111000)
        self.origin.execute("""UPDATE core.catalog_snapshot_items
            SET metadata_json=metadata_json #- '{price_raw,currency_code}' WHERE snapshot_id=1""")
        self.assertEqual(self.read()['items'][0]['price_source'],'formula')
        for raw, expected in [('2000',110000), ('2 000,01 ₽',111000), ('0',None), ('NaN',None), ('-10',None),
                              ('Infinity',None), ('100000001',None), ('1',1000), ('1.27',1000)]:
            self.assertEqual(_formula_minor('00123',raw),expected)

    def test_no_formula_for_ineligible_groups_or_ambiguous_prices(self):
        for code in ('4601234567890','2000123456789','001','X1234',None):
            self.assertIsNone(_formula_minor(code,'1000'))
        for query in [
            "UPDATE core.catalog_snapshot_items SET observed_price=0 WHERE snapshot_id=2",
            "UPDATE core.catalog_snapshot_items SET observed_price=-5 WHERE snapshot_id=2",
            "UPDATE core.catalog_snapshot_items SET item_status='ARCHIVED' WHERE snapshot_id=2",
            "UPDATE core.catalog_snapshot_items SET metadata_json='{}' WHERE snapshot_id=2",
            """UPDATE core.catalog_snapshot_items SET metadata_json=metadata_json||
               '{"ambiguous_mapping":true}'::jsonb WHERE snapshot_id=2""",
            """UPDATE core.catalog_snapshot_items SET metadata_json=metadata_json||
               '{"price_source":"product_info_list_fallback"}'::jsonb WHERE snapshot_id=1""",
            """UPDATE core.catalog_snapshot_items SET metadata_json=jsonb_set(metadata_json,
               '{price_raw,currency_code}','"USD"') WHERE snapshot_id=1""",
            "UPDATE core.catalog_snapshot_items SET metadata_json=metadata_json #- '{price_raw,price}' WHERE snapshot_id=1",
            "UPDATE core.catalog_snapshots SET finished_at=now()-interval '2 hours' WHERE id=2",
            "UPDATE core.catalog_snapshots SET finished_at=now()-interval '2 hours' WHERE id=1",
            "UPDATE core.catalog_snapshots SET items_count=9 WHERE id=2",
            """INSERT INTO core.catalog_snapshot_items VALUES
                (2,'00123','duplicate','00123','{}',true,'REMOVED','Other',100);
                UPDATE core.catalog_snapshots SET items_count=2 WHERE id=2""",
        ]:
            with self.subTest(query=query):
                self.setUp()
                self._firm_price()
                self.origin.execute("UPDATE core.catalog_snapshot_items SET observed_price=NULL WHERE snapshot_id=2")
                self.origin.execute(query)
                row, = self.read()['items']
                self.assertEqual((row['price_minor'],row['price_source'],row['available']),(None,None,0))

    def test_duplicates_and_unnumbered_rows(self):
        self.origin.execute("""INSERT INTO core.catalog_snapshot_items VALUES
            (2,'00123','other','00123','{}',true,'REMOVED','Other',100);
            UPDATE core.catalog_snapshots SET items_count=2 WHERE id=2;""")
        self.assertIsNone(self.read()['items'][0]['price_minor'])
        self.setUp()
        self.origin.execute("""INSERT INTO core.catalog_snapshot_items VALUES
            (1,'00123','other','02','{}',true,'ARCHIVED','Archived',100),
            (1,NULL,'no-code','03','{}',false,'ACTIVE','No EAN',200),
            (1,'article','letter','04','{}',false,'ACTIVE','Not EAN',250);
            UPDATE core.catalog_snapshots SET items_count=4 WHERE id=1;""")
        data = self.read()
        self.assertEqual(data['items_count'],4)
        self.assertTrue(all(i['available']==0 and i['price_minor'] is None for i in data['items']))
        self.assertEqual(sum(i['ean'] is None for i in data['items']),2)
        self.assertEqual(publish_store(self.dest_dsn,data),0)

    def test_incomplete_or_expired_sources(self):
        for clause in ["items_count=3","is_anomalous=true","finished_at=now()-interval '2 hours'"]:
            self.setUp()
            self.origin.execute('UPDATE core.catalog_snapshots SET '+clause+' WHERE id=2')
            data = self.read()
            self.assertIsNone(data['avito_snapshot_id'])
            self.assertIsNone(data['items'][0]['price_minor'])
        self.setUp()
        publish_store(self.dest_dsn,self.read())
        self.origin.execute("UPDATE core.catalog_snapshots SET items_count=9 WHERE id=1")
        with self.assertRaises(CatalogError):
            self.read()
        self.assertEqual(self.product(),('00123',120034,1))
        self.dest.execute("UPDATE store.pay_catalog_batch SET generated_at=now()-interval '5 minutes',expires_at=now()-interval '2 minutes'")
        self.assertEqual(self.product(),('00123',None,0))

    def test_stock_fence_and_changed_identity(self):
        publish_store(self.dest_dsn,self.read())
        self.dest.execute("UPDATE store.pay_catalog_rows SET observed_at=now()-interval '310 seconds'")
        self.assertEqual(self.product(),('00123',120034,0))
        self.origin.execute("UPDATE ops.inventory_sync_intents SET status='PENDING'")
        publish_store(self.dest_dsn,self.read())
        self.assertEqual(self.product(),('00123',120034,0))
        self.origin.execute("UPDATE ops.inventory_sync_intents SET status='VERIFIED'; UPDATE core.catalog_snapshot_items SET secondary_code='9999' WHERE snapshot_id=1")
        publish_store(self.dest_dsn,self.read())
        self.assertEqual(self.product(),('00123',None,0))

    def test_bulk_snapshot_counts(self):
        # Synthetic rows beyond the 100 and 1000 item API page sizes.
        self.origin.execute("""
            INSERT INTO core.catalog_snapshot_items
            SELECT 1, ('00'||g::text), ('oa'||g::text),('pa'||g::text),
              jsonb_build_object('sku',(100000+g),'price_raw',jsonb_build_object('price','2150.01'),'price_source','v5-product-info-prices'),
              true,'ACTIVE','Artist / Album '||g::text,120.00 FROM generate_series(1000,5299) AS g;
            INSERT INTO core.catalog_snapshot_items
            SELECT 2, ('00'||g::text), ('va'||g::text),('00'||g::text),
              jsonb_build_object('autoload_item_id','00'||g::text),
              false,'ACTIVE','Listing '||g::text,1150.50 FROM generate_series(1000,5299) AS g WHERE g%2=0;
            UPDATE core.catalog_snapshots SET items_count = CASE WHEN id=1 THEN 4301 ELSE 2151 END;
            INSERT INTO ops.inventory_bootstrap_items SELECT 1,('00'||g::text),'ELIGIBLE' FROM generate_series(1000,5299) AS g;
            INSERT INTO core.inventory_platform_states
            SELECT ('00'||g::text),'ozon',('oa'||g::text),1,now(),
              jsonb_build_object('stock_source','stocks-by-warehouse-fbs','warehouse_id',9,'source','ozon_stocks_poll','raw',
              jsonb_build_object('offer_id','oa'||g::text,'warehouse_id',9,'free_stock',1),'free_stock',1,'fetched_at',now()),'SYNCED',NULL
            FROM generate_series(1000,5299) AS g;
            INSERT INTO core.inventory_pool_states SELECT ('00'||g::text),'shared',1,4 FROM generate_series(1000,5299) AS g;
            INSERT INTO ops.inventory_sync_intents SELECT ('00'||g::text),'ozon','shared','VERIFIED',1,1,4,now() FROM generate_series(1000,5299) AS g;
        """)
        data = self.read()
        self.assertEqual(publish_store(self.dest_dsn,data),4301)
        self.assertEqual(self.dest.execute("""SELECT price_source,count(*),sum(available)
            FROM store.pay_catalog GROUP BY price_source ORDER BY price_source""").fetchall(),
                         [('avito',2151,2151),('formula',2150,2150)])

    def test_existing_hidden_card_preserved(self):
        self.dest.execute("""INSERT INTO store.catalog_products VALUES('00123','12345','offer-a','{"name":"Edited"}',true,4)""")
        publish_store(self.dest_dsn,self.read())
        self.assertIsNone(self.dest.execute("SELECT * FROM store.pay_effective_v1").fetchone())
        self.assertEqual(self.dest.execute("SELECT card->>'name',hidden,revision FROM store.pay_effective_all_v1").fetchone(),('Edited',True,4))
        self.dest.execute("UPDATE store.catalog_products SET hidden=false,ozon_offer_id='old'")
        self.assertEqual(self.product(),('00123',None,0))
        self.assertEqual(self.dest.execute("SELECT card->>'name' FROM store.pay_effective_v1").fetchone(),('Edited',))


if __name__ == '__main__':
    unittest.main()
