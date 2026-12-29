"""One-way public catalog snapshot. Never calls Seller or writes to Shadow."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .shadow import _stock, ShadowError

# Shadow config.catalog_stale_seconds, Store publication TTL and exact FBS guard.
SOURCE_TTL = 5400
PUBLISH_TTL = 180
QUERY = """
SELECT c.*, statement_timestamp() AS db_time, s.available, s.observed_at, s.fetched_at,
       s.warehouse_id, s.free_stock, s.raw_offer, s.raw_warehouse, s.raw_free,
       s.present, s.reserved, s.exact, s.settled
FROM pay199_read.catalog c
LEFT JOIN pay199_read.stock s ON s.ean=c.ean AND s.offer_id=c.offer_id
ORDER BY c.offer_id
"""


class CatalogError(RuntimeError):
    pass


def _barcode(value):
    # No normalizing, trimming, padding, article fallback or numeric conversion.
    return value if isinstance(value, str) and re.fullmatch('[0-9]{1,80}', value) else None


def _formula_minor(code, raw):
    # Shadow cards/avito_feed/transfer.py price_group + firm_price.
    # Barcode normalization is deliberately not applied to identity matching.
    if (not code or code.startswith(('46','2000')) or not re.fullmatch('[0-9]{4,40}', code)
            or not isinstance(raw, str)):
        return None
    try:
        price = Decimal(raw.replace('\u00a0','').replace(' ','').replace('₽','').replace(',','.'))
    except InvalidOperation:
        return None
    if not price.is_finite() or not 0 < price <= 100000000:
        return None
    units = (price * Decimal('0.55') / Decimal('10')).to_integral_value(rounding=ROUND_CEILING)
    minor = int(units)*1000
    return minor if 0 < minor <= 10**9 else None


def _images(value):
    if isinstance(value, list):
        for entry in value:
            yield from _images(entry)
    elif isinstance(value, str) and 0 < len(value) <= 2048 and not re.search(r'[\s\\\x00-\x1f]', value):
        try:
            u = urlsplit(value)
        except ValueError:
            return
        if u.scheme == 'https' and u.netloc == 'ir.ozone.ru' and u.path.startswith('/') and not u.query and not u.fragment:
            yield value


def _fresh(date, now):
    return date is not None and 0 <= (now-date).total_seconds() < SOURCE_TTL


def _public_row(r, warehouse, priced):
    code = _barcode(r['ean'])
    name = r['title'].strip() if isinstance(r['title'], str) else ''
    images = list(dict.fromkeys(_images([r['primary_image'], r['images']])))[:30]
    sku = r['sku']
    price = source = None
    qty, observed = 0, None
    if (priced and code and r['verified_edition'] is True and r['active'] is True
            and name and r['offer_id'].isprintable() and r['offer_id'] == r['offer_id'].strip()
            and r['product_id'] and r['product_id'].strip() == r['product_id']
            and (sku is None or (re.fullmatch('[0-9]{1,20}', sku) and int(sku)>0))):
        if type(r['avito_minor']) is int and 0 < r['avito_minor'] <= 10**9:
            price, source = r['avito_minor'], 'avito'
        elif r['missing_price'] is True:
            price = _formula_minor(code, r['firm_raw'])
            source = 'formula' if price else None
    if price is not None:
        try:
            qty = _stock(r, warehouse)
            fetched = datetime.fromisoformat(r['fetched_at'].replace('Z', '+00:00'))
            observed = min(fetched, r['observed_at'], r['db_time']).isoformat()
        except ShadowError:
            qty = 0
    return dict(ean=code, offer_id=r['offer_id'], product_id=r['product_id'], sku=sku,
                title=name or None, images=images, image=images[0] if images else None,
                active=r['active'] is True, price_minor=price, price_source=source, available=qty, observed_at=observed)


def snapshot(dsn, warehouse):
    if not dsn or not warehouse:
        raise CatalogError('configuration_missing')
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5,
                         options='-c default_transaction_read_only=on -c statement_timeout=30000 '
                                 '-c search_path=pg_catalog -c timezone=UTC') as db:
        db.read_only = True
        # The window-filtered editions view underestimates its output on a full
        # scan. Avoid a per-item scan of all stock rows. Transaction-local only.
        db.execute("SET LOCAL enable_nestloop=off")
        db.execute("SET LOCAL jit=off")
        rows = db.execute(QUERY).fetchall()
    if (not rows or len(rows) != rows[0]['ozon_count'] or
            len({r['offer_id'] for r in rows if r['offer_id']}) != len(rows)):
        raise CatalogError('ozon_incomplete')
    first = rows[0]
    now = first['db_time']
    avito_id = first['avito_snapshot_id'] if _fresh(first['avito_finished'], now) else None
    priced = bool(avito_id) and _fresh(first['ozon_finished'], now)
    expires = now + timedelta(seconds=PUBLISH_TTL)
    if priced:
        expires = min(expires, min(first['ozon_finished'], first['avito_finished']) + timedelta(seconds=SOURCE_TTL))
    items = [_public_row(r, warehouse, priced) for r in rows]
    return dict(version=1, complete=True, currency='RUB', price_source='avito',
                generated_at=now.isoformat(), expires_at=expires.isoformat(),
                ozon_snapshot_id=first['ozon_snapshot_id'], avito_snapshot_id=avito_id,
                items_count=len(items), items=items)


# Never use a public JSON file as input to Store. The same private read supplies
# both destinations. A newer batch always wins even when two exporters overlap.
_BATCH = """
INSERT INTO store.pay_catalog_batch AS old
    (id,generated_at,expires_at,ozon_snapshot_id,avito_snapshot_id,items_count)
SELECT 1,%(generated_at)s::timestamptz,%(expires_at)s::timestamptz,
       %(ozon_snapshot_id)s,%(avito_snapshot_id)s,%(items_count)s
WHERE statement_timestamp() >= %(generated_at)s::timestamptz - interval '30 seconds'
  AND statement_timestamp() < %(expires_at)s::timestamptz
ON CONFLICT(id) DO UPDATE SET generated_at=excluded.generated_at,expires_at=excluded.expires_at,
    ozon_snapshot_id=excluded.ozon_snapshot_id,avito_snapshot_id=excluded.avito_snapshot_id,
    items_count=excluded.items_count
WHERE old.generated_at < excluded.generated_at
RETURNING id
"""
_ROWS = """
INSERT INTO store.pay_catalog_rows AS old
    (ean,offer_id,product_id,sku,price_minor,price_source,available,observed_at,card)
SELECT ean,offer_id,product_id,sku,price_minor,price_source,available,observed_at,
       jsonb_build_object('name',coalesce(title,'EAN '||ean),'primary_image',image,'images',images)
FROM jsonb_to_recordset(%s::jsonb) AS x(ean text,offer_id text,product_id text,sku text,
    price_minor bigint,price_source text,available integer,observed_at timestamptz,title text,image text,images jsonb)
ON CONFLICT(ean) DO UPDATE SET offer_id=excluded.offer_id,product_id=excluded.product_id,
    sku=excluded.sku,price_minor=excluded.price_minor,price_source=excluded.price_source,available=excluded.available,
    observed_at=excluded.observed_at,card=excluded.card
WHERE old IS DISTINCT FROM excluded
"""


def publish_store(dsn, data):
    if not dsn:
        raise CatalogError('store_configuration_missing')
    count = Counter(item['ean'] for item in data['items'])
    rows = [item for item in data['items'] if item['ean'] and count[item['ean']] == 1]
    with psycopg.connect(dsn, connect_timeout=5,
                         options='-c statement_timeout=30000 -c lock_timeout=5000 -c search_path=pg_catalog') as db:
        if not db.execute(_BATCH, data).fetchone():
            raise CatalogError('stale_batch')
        db.execute(_ROWS, (Jsonb(rows),))
        db.execute('DELETE FROM store.pay_catalog_rows WHERE NOT (ean=ANY(%s::text[]))',
                   ([r['ean'] for r in rows],))
        db.execute("""INSERT INTO store.pay_catalog_bindings(ean,offer_id,product_id,sku)
                      SELECT ean,offer_id,product_id,sku FROM store.pay_catalog_rows
                      WHERE price_minor IS NOT NULL ON CONFLICT DO NOTHING""")
    return len(rows)


def publish_json(path, data, *, array=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        if path.exists() and not array:
            prior = json.loads(path.read_bytes())
            if datetime.fromisoformat(prior['generated_at']) >= datetime.fromisoformat(data['generated_at']):
                raise CatalogError('stale_batch')
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as f:
            tmp = Path(f.name)
            try:
                json.dump(data['items'] if array else data, f, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                f.flush()
                os.fsync(f.fileno())
                f.close()
                tmp.chmod(0o644)  # Only the public projection is readable by the web server.
                tmp.replace(path)
                os.fsync(directory)
            finally:
                tmp.unlink(missing_ok=True)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', action='store_true', help='update the Store projection')
    parser.add_argument('--output', type=Path, help='atomically replace a public catalog JSON file')
    parser.add_argument('--array', action='store_true', help='export a standalone item array, without metadata')
    args = parser.parse_args()
    if not args.store and not args.output:
        parser.error('specify --store or --output')
    try:
        data = snapshot(os.getenv('PAY_SHADOW_DSN'), os.getenv('PAY_WAREHOUSE_ID'))
        written = publish_store(os.getenv('PAY_CATALOG_STORE_DSN'), data) if args.store else None
        if args.output:
            publish_json(args.output, data, array=args.array)
        print(json.dumps(dict(total=data['items_count'], store_rows=written,
                              source_avito=sum(x['price_source']=='avito' for x in data['items']),
                              source_formula=sum(x['price_source']=='formula' for x in data['items']),
                              source_available=sum(x['available'] > 0 for x in data['items']))))
    except Exception as exc:
        # Never log connection strings, URLs or the failing row.
        print(str(exc) if isinstance(exc,CatalogError) else 'catalog_publish_failed', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
