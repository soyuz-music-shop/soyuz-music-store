"""Integration with the generated 199 tree, using test_checkout's private local PostgreSQL DB."""
from app.pay199 import admin
from app import admin_reports, basket_service, catalog
from test_checkout import database as database


def test_catalog_avito_formula_missing_and_expiry(database):
    with database.begin() as conn:
        sql = conn.connection.driver_connection.execute
        sql("""
        CREATE TABLE store.catalog_search_schema_revision(revision text,ddl_digest text);
        INSERT INTO store.catalog_search_schema_revision VALUES
          ('search_v1','338d73345e70a7cd2fe789b1940661e504eaf0310bfc9fd47e79d476f6e97616');
        CREATE TABLE store.catalog_effective_search_v1 (ean text PRIMARY KEY,search_text text);
        CREATE TABLE store.catalog_effective_search_all_v1 (ean text PRIMARY KEY,search_text text);
        INSERT INTO store.pay_catalog_batch VALUES (1,now(),now()+interval '180 seconds','a','b',4);
        INSERT INTO store.pay_catalog_rows VALUES
          ('00001','a','1','21',111000,'formula',1,now(),'{"name":"new record (LP)"}'),
          ('00002','b','2','22',NULL,NULL,0,NULL,'{"name":"unpriced (CD)"}'),
          ('00003','c','3','23',120045,'avito',2,now(),'{"name":"priced (CD)"}'),
          ('00004','d','4','24',150000,'avito',2,now(),'{"name":"hidden (CD)"}');
        INSERT INTO store.pay_catalog_bindings SELECT ean,offer_id,product_id,sku FROM store.pay_catalog_rows;
        INSERT INTO store.catalog_products VALUES
          ('00003','3','c','{"name":"store edition (CD)"}',false,15),
          ('00004','4','d','{"name":"hidden (CD)"}',true,1);
        INSERT INTO store.storefront_shared_stock_v1 VALUES('00002',42,now());
        """)

        def items(query='', in_stock=False, admin=False):
            where, args = catalog.filters(query, 'all', in_stock, None)
            total, rows = catalog.catalog_page(conn, where, args, 'new', 48, 0,
                                               include_hidden=admin, counts={})
            assert total == len(rows)
            return {row['ean']:catalog.public_item(row, detail=True) for row in rows}

        assert set(items()) == {'00001','00002','00003'}
        assert set(items(in_stock=True)) == {'00001','00003'}
        assert set(items('record',admin=True)) == {'00001'}
        assert items('new record')['00001']['price_minor'] == 111000
        assert items('00003')['00003']['name'] == 'store edition (CD)'
        assert items()['00003']['price_minor'] == 120045
        assert items()['00002']['price_minor'] is None
        assert not items()['00002']['in_stock_at_snapshot']
        assert basket_service._product(conn,'00002')['stock'] == 0
        assert basket_service._product(conn,'00001')['amount_minor'] == 111000
        assert basket_service._product(conn,'00004') is None
        report = admin.dashboard(conn, None)['catalog']
        assert tuple(report[x] for x in ('source_count','total','available','avito','formula','missing')) == (4,3,2,1,1,1)
        assert admin_reports.price_summary(conn)['priced'] == 2
        assert admin_reports.integrations(conn)['stock_snapshot']['in_stock_rows'] == 2
        assert admin_reports.price_issues(conn,'unpriced')['items'][0]['ean'] == '00002'
        sql("UPDATE store.pay_catalog_rows SET product_id='5' WHERE ean='00003'")
        assert set(items(in_stock=True)) == {'00001'}
        sql("UPDATE store.pay_settings SET mode='b2c'")
        assert items(in_stock=True) == {}  # old stock without Avito or formula cannot be sold
        sql("UPDATE store.pay_catalog_batch SET generated_at=now()-interval '180 seconds',expires_at=now()")
        assert all(item['price_minor'] is None for item in items().values())
