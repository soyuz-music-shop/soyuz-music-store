"""M426 catalog projection wire contract; independent from legacy identity."""
import hashlib
import json
import re
from datetime import datetime
from urllib.parse import quote

MAX_ROWS = 10000
MAX_BYTES = 4 * 1024 * 1024 - 1024
FIELDS = {'ean','ozon_product_id','ozon_offer_id','title','artist','media','visible','price_minor','quantity','stock_as_of','url'}

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def url(ean):
    return 'https://shop.soyuz-music.ru/?ean=' + quote(ean, safe='')

def canonical(body):
    return json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()

def string(v, n):
    return type(v) is str and 0 < len(v) <= n and v == v.strip() and not any(ord(c)<32 or ord(c)==127 for c in v)

def timestamp(v):
    if v is None:
        return True
    if not isinstance(v, str) or len(v)>40:
        return False
    try:
        return datetime.fromisoformat(v).utcoffset() is not None
    except ValueError:
        return False

def verify(payload, epoch):
    require(type(payload) is dict and set(payload)=={'contract','epoch','items','digest'}, 'projection_shape')
    require(type(payload['contract']) is int and payload['contract']==1 and payload['epoch']==epoch, 'projection_epoch')
    rows=payload['items']
    require(type(rows) is list and 0<len(rows)<=MAX_ROWS, 'projection_size')
    raw=canonical({k:payload[k] for k in ('contract','epoch','items')})
    require(len(raw)<=MAX_BYTES and hashlib.sha256(raw).hexdigest()==payload['digest'], 'projection_digest')
    seen=set()
    for r in rows:
        require(type(r) is dict and set(r)==FIELDS, 'projection_row_shape')
        ean=r['ean']
        require(type(ean) is str and re.fullmatch(r'[0-9A-Za-z_-]{1,80}',ean) is not None and ean not in seen,'projection_ean')
        seen.add(ean)
        require(all(string(r[k],120) for k in ('ozon_product_id','ozon_offer_id')), 'projection_identity')
        require(type(r['visible']) is bool, 'projection_visibility')
        require(all(r[k] is None or string(r[k],1024) for k in ('title','artist','media')), 'projection_text')
        require(not r['visible'] or r['title'] is not None, 'projection_visible_title')
        require(all(r[k] is None or type(r[k]) is int and 0<=r[k]<=limit for k,limit in (('price_minor',10**10),('quantity',2**31-1))), 'projection_numeric')
        require(timestamp(r['stock_as_of']) and (r['quantity'] is None or r['stock_as_of'] is not None), 'projection_stock_time')
        require(r['url']==(url(ean) if r['visible'] else None), 'projection_url')
        require(r['visible'] or all(r[k] is None for k in ('title','artist','media','price_minor','quantity','stock_as_of')), 'projection_hidden_data')
    return rows

def seal(epoch, rows):
    body={'contract':1,'epoch':epoch,'items':rows}
    body['digest']=hashlib.sha256(canonical(body)).hexdigest()
    verify(body,epoch)
    return body
