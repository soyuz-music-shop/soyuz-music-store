"""Private integration catalog identity snapshot; never returns card/customer data."""
import hashlib
import json
from sqlalchemy import text
from app import shadow_protocol as p

MAX_ROWS = 10000


def snapshot(conn, state):
    # One SQL statement: one consistent MVCC statement snapshot in PostgreSQL.
    # The source identity is immutable under Store's manual card overrides.
    rows = conn.execute(text('''SELECT ean, ozon_product_id, ozon_offer_id
        FROM store.catalog_products ORDER BY ean LIMIT 10001''')).mappings().all()
    p.require(0 < len(rows) <= MAX_ROWS, 'catalog_size_hold')
    items = [dict(row) for row in rows]
    body = {'epoch': state['epoch'], 'items': items}
    encoded = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()
    p.require(len(encoded) <= 4*1024*1024-1024, 'catalog_payload_hold')
    body['digest'] = hashlib.sha256(encoded).hexdigest()
    return body


def projection(conn, state):
    """One MVCC statement; only explicitly granted view, no customer fields."""
    from app import store_projection_contract as c
    rows=conn.execute(text("SELECT ean,ozon_product_id,ozon_offer_id,title,artist,media,visible,price_minor,quantity,stock_as_of FROM store.shadow_catalog_projection_v1 ORDER BY ean LIMIT 10001")).mappings().all()
    items=[]
    for row in rows:
        r=dict(row)
        r['stock_as_of']=r['stock_as_of'].isoformat() if r['stock_as_of'] is not None else None
        r['url']=c.url(r['ean']) if r['visible'] else None
        items.append(r)
    return c.seal(state['epoch'],items)
