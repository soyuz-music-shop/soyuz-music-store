"""Authenticated checkout transaction, no outbound calls or payment.
Caller owns account-row lock and transaction; never mount before qualification.
"""
from sqlalchemy import select, text
from app import shadow_protocol as p


def checkout(c, aid, key, expected_lines, *, clock=None):
    db_aid=aid; aid=p.ident(str(aid)); key=p.ident(key); expected=p.canonical_lines(expected_lines)
    # Account lock precedes bridge lock, consistent with basket writes.
    s=p.lock(c)
    old=p.row(c,select(p.orders).where(p.orders.c.checkout_key==key))
    if old:
        p.require(old['account_id']==aid and old['lines']==expected,'checkout_conflict')
        return result(old,True)
    p.require(s['enabled'] and s['checkout_enabled'],'checkout_disabled')
    rows=c.execute(text('''SELECT i.ean,i.quantity,p.ean AS visible_ean,pr.amount_minor,
        pr.status AS price_status,pr.currency FROM store.customer_cart_items i
        LEFT JOIN store.catalog_effective_v1 p ON p.ean=i.ean
        LEFT JOIN store.catalog_prices pr ON pr.ean=i.ean
        WHERE i.account_id=:a ORDER BY i.ean'''),{'a':db_aid}).mappings().all()
    p.require(1<=len(rows)<=100,'invalid_cart_size')
    actual=[]
    for r in rows:
        p.require(r['visible_ean']==r['ean'],'product_unavailable')
        p.require(r['price_status']=='MATCH' and r['currency']=='RUB' and type(r['amount_minor']) is int and r['amount_minor']>0,'price_unavailable')
        actual.append({'ean':r['ean'],'quantity':r['quantity'],'unit_price_minor':r['amount_minor']})
    actual=p.canonical_lines(actual)
    p.require(actual==expected,'cart_or_price_conflict')
    oid=p.create_pending(c,aid,key,actual,clock=clock)
    c.execute(text('DELETE FROM store.customer_cart_items WHERE account_id=:a'),{'a':db_aid})
    return result(p.row(c,select(p.orders).where(p.orders.c.id==oid)),False)


def result(o,replayed):
    return {'ok':True,'order_id':o['id'],'state':o['state'],'replayed':replayed,
            'currency':'RUB','total_minor':sum(x['quantity']*x['unit_price_minor'] for x in o['lines']),
            'lines':o['lines']}
