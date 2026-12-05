"""Basket service. Caller must supply the account from a verified session and commit atomically.
No writes to catalog, stock, price, or Shadow. Snapshot is not a reservation.
"""
from sqlalchemy import text
from app import account_service as auth

MAX_LINES = 300
MAX_QUANTITY = 99

class BasketError(ValueError):
    pass

def q(c,sql,**p): return c.execute(text(sql),p)

def ean_value(ean):
    if not isinstance(ean,str) or not 1<=len(ean)<=240 or '\x00' in ean: raise BasketError('invalid_ean')
    return ean

def qty_value(n,zero=False):
    if type(n) is not int or not (0 if zero else 1)<=n<=MAX_QUANTITY: raise BasketError('invalid_quantity')
    return n

def actor(c,raw,csrf):
    a=auth.locked_session(c,raw,csrf)
    if not a: raise BasketError('forbidden')
    return a['id']

def _lock(c,aid):
    # Serialize every mutation, including merge and account deletion, on the account row.
    if not q(c,'SELECT 1 FROM store.customer_accounts WHERE id=:a AND disabled_at IS NULL AND email_verified_at IS NOT NULL FOR UPDATE',a=aid).scalar_one_or_none(): raise BasketError('forbidden')

def _product(c,e):
    return q(c,'''SELECT p.ean,p.card->>'name' AS name,s.quantity AS stock,pr.amount_minor,pr.status AS price_status
      FROM store.catalog_effective_v1 p LEFT JOIN store.storefront_shared_stock_v1 s USING(ean)
      LEFT JOIN store.catalog_prices pr USING(ean) WHERE p.ean=:e''',e=e).mappings().one_or_none()

def _count(c,aid,kind):
    table={'cart':'customer_cart_items','favorite':'customer_favorite_items'}[kind]
    return q(c,'SELECT count(*) FROM store.'+table+' WHERE account_id=:a',a=aid).scalar_one()

def _current(c,aid,e):
    return q(c,'SELECT quantity FROM store.customer_cart_items WHERE account_id=:a AND ean=:e',a=aid,e=e).scalar_one_or_none() or 0

def _put(c,aid,e,n):
    q(c,'''INSERT INTO store.customer_cart_items(account_id,ean,quantity) VALUES (:a,:e,:n)
      ON CONFLICT(account_id,ean) DO UPDATE SET quantity=excluded.quantity,updated_at=clock_timestamp()
      WHERE customer_cart_items.quantity IS DISTINCT FROM excluded.quantity''',a=aid,e=e,n=n)

def set_cart(c,aid,ean,quantity):
    e=ean_value(ean); n=qty_value(quantity,True); _lock(c,aid); old=_current(c,aid,e)
    if n==0:
        q(c,'DELETE FROM store.customer_cart_items WHERE account_id=:a AND ean=:e',a=aid,e=e); return
    if n>old:
        p=_product(c,e)
        if p is None: raise BasketError('unknown_product')
        if p['stock'] is None or p['stock']<n: raise BasketError('insufficient_snapshot_stock')
        if p['price_status']!='MATCH' or p['amount_minor'] is None: raise BasketError('price_unavailable')
        if not old and _count(c,aid,'cart')>=MAX_LINES: raise BasketError('cart_limit')
    _put(c,aid,e,n)

def set_favorite(c,aid,ean,enabled):
    e=ean_value(ean)
    if type(enabled) is not bool: raise BasketError('invalid_favorite')
    _lock(c,aid)
    if not enabled:
        q(c,'DELETE FROM store.customer_favorite_items WHERE account_id=:a AND ean=:e',a=aid,e=e);return
    if q(c,'SELECT 1 FROM store.customer_favorite_items WHERE account_id=:a AND ean=:e',a=aid,e=e).scalar_one_or_none():return
    if not _product(c,e):raise BasketError('unknown_product')
    if _count(c,aid,'favorite')>=MAX_LINES:raise BasketError('favorite_limit')
    q(c,'INSERT INTO store.customer_favorite_items(account_id,ean) VALUES (:a,:e)',a=aid,e=e)

def merge_guest(c,aid,cart,favorites):
    # Repeating the same merge is safe while the resulting basket remains unchanged.
    # Future HTTP layer needs a durable merge id to guard replay after later edits.
    if not isinstance(cart,list) or not isinstance(favorites,list) or len(cart)>MAX_LINES or len(favorites)>MAX_LINES:raise BasketError('invalid_merge')
    wants={}
    for item in cart:
        if not isinstance(item,dict) or set(item)!={'ean','quantity'}:raise BasketError('invalid_merge')
        e=ean_value(item['ean']);n=qty_value(item['quantity']);wants[e]=max(wants.get(e,0),n)
    favs=set(ean_value(e) for e in favorites)
    _lock(c,aid); skipped=[]
    for e,n in sorted(wants.items()):
        old=_current(c,aid,e)
        if n<=old:continue
        p=_product(c,e)
        if not p:skipped.append({'kind':'cart','ean':e,'reason':'unknown_product'});continue
        if not old and _count(c,aid,'cart')>=MAX_LINES:skipped.append({'kind':'cart','ean':e,'reason':'cart_limit'});continue
        # Preserve a known guest product even if stock/price changed; mark unavailable at read.
        _put(c,aid,e,n)
    for e in sorted(favs):
        try:set_favorite(c,aid,e,True)
        except BasketError as ex:skipped.append({'kind':'favorite','ean':e,'reason':str(ex)})
    return skipped

def view(c,aid):
    # Single SQL statement, a consistent read of both lists and their current prices.
    rows=q(c,'''WITH items AS (
        SELECT 'cart' AS kind,ean,quantity,created_at FROM store.customer_cart_items WHERE account_id=:a
        UNION ALL SELECT 'favorite',ean,CAST(NULL AS integer),created_at FROM store.customer_favorite_items WHERE account_id=:a)
      SELECT i.kind,i.ean,i.quantity,p.card->>'name' AS name,p.ean IS NOT NULL AS known,
        s.quantity AS stock,pr.amount_minor,pr.status AS price_status
      FROM items i LEFT JOIN store.catalog_effective_v1 p USING(ean) LEFT JOIN store.storefront_shared_stock_v1 s USING(ean)
      LEFT JOIN store.catalog_prices pr USING(ean) ORDER BY i.kind,i.created_at,i.ean''',a=aid).mappings().all()
    result={'cart':[],'favorites':[],'cart_quantity':0,'cart_total_minor':0,'sales_enabled':False,'stock_mode':'shared'}
    for r in rows:
        n=r['quantity']; price=r['amount_minor'] if r['price_status']=='MATCH' else None
        if not r['known']: status='unknown_product'
        elif r['stock'] is None:status='stock_unknown'
        elif r['stock']==0:status='out_of_stock'
        elif n is not None and r['stock']<n:status='insufficient_snapshot_stock'
        elif price is None:status='price_unavailable'
        else:status='available_at_snapshot'
        item={'ean':r['ean'],'name':r['name'],'amount_minor':price,'status':status}
        if n is not None:
            item['quantity']=n;item['line_total_minor']=price*n if price is not None else None
            result['cart'].append(item);result['cart_quantity']+=n
            if status=='available_at_snapshot':result['cart_total_minor']+=price*n
        else:result['favorites'].append(item)
    return result
