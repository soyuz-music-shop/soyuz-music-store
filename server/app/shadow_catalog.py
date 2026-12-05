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
