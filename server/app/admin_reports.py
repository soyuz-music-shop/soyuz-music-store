"""M418A candidate: bounded, read-only Store reports. No customer identities or secrets.
Caller owns read-only repeatable-read transaction. Not exposed as HTTP yet.
"""
from sqlalchemy import text

PRICE_STATES=('MATCH','NO_MATCH','DUPLICATE_ID','DUPLICATE_GTIN','INCONSISTENT_ROW','CONFLICT','GTIN_CONFLICT','ARCHIVED_XML','INVALID_PRICE','MISSING_ROW')

def rows(c,sql,**params):
    return [dict(r) for r in c.execute(text(sql),params).mappings()]

def one(c,sql,**params):
    return dict(c.execute(text(sql),params).mappings().one())

def customers(c):
    return one(c,"""SELECT count(*) AS total,
      count(*) FILTER (WHERE email_verified_at IS NOT NULL AND disabled_at IS NULL) AS verified_active,
      count(*) FILTER (WHERE email_verified_at IS NULL AND disabled_at IS NULL) AS pending,
      count(*) FILTER (WHERE disabled_at IS NOT NULL) AS disabled,
      count(*) FILTER (WHERE created_at >= CURRENT_TIMESTAMP - interval '30 days') AS registered_30d
      FROM store.customer_accounts""")

def engagement(c):
    return one(c,"""SELECT
      (SELECT count(DISTINCT account_id) FROM store.customer_cart_items) AS carts,
      (SELECT count(*) FROM store.customer_cart_items) AS cart_lines,
      (SELECT count(*) FROM store.customer_favorite_items) AS favorites,
      (SELECT count(*) FROM store.customer_waitlist_items) AS waitlist,
      (SELECT count(*) FROM store.customer_waitlist_items WHERE email_enabled) AS waitlist_email,
      (SELECT count(*) FROM store.customer_newsletter_preferences WHERE enabled) AS newsletter,
      (SELECT count(*) FROM store.customer_notifications WHERE read_at IS NULL) AS unread_notifications""")

def price_summary(c):
    result=rows(c,"""SELECT coalesce(r.status,'MISSING_ROW') AS status,count(*) AS count
      FROM store.catalog_products p LEFT JOIN store.catalog_prices r USING(ean)
      GROUP BY 1 ORDER BY 1""")
    counts={k:0 for k in PRICE_STATES}
    for r in result:
        if r['status'] not in counts: raise ValueError('unknown_price_state')
        counts[r['status']]=r['count']
    return {'total':sum(counts.values()),'priced':counts['MATCH'],'unpriced':sum(v for k,v in counts.items() if k!='MATCH'),'states':counts}

def filter_args(q,status,limit,offset):
    if type(q) is not str or len(q)>160 or any(ord(x)<32 or ord(x)==127 for x in q): raise ValueError('invalid_search')
    if status not in ('all',*PRICE_STATES[1:]): raise ValueError('invalid_status')
    if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=100000: raise ValueError('invalid_page')
    return {'q':q.strip(),'status':status,'limit':limit,'offset':offset}

def price_issues(c,q='',status='all',limit=50,offset=0):
    p=filter_args(q,status,limit,offset)
    base=""" FROM store.catalog_effective_all_v1 p LEFT JOIN store.catalog_prices r USING(ean)
      WHERE r.status IS DISTINCT FROM 'MATCH'
      AND (:status='all' OR coalesce(r.status,'MISSING_ROW')=:status)
      AND (:q='' OR strpos(lower(p.ean),lower(:q))>0 OR strpos(lower(coalesce(p.card->>'name','')),lower(:q))>0 OR strpos(lower(coalesce(p.card->>'artist','')),lower(:q))>0)"""
    total=one(c,'SELECT count(*) AS total'+base,**{k:p[k] for k in ('q','status')})['total']
    data=rows(c,"SELECT p.ean,p.card->>'name' AS name,p.card->>'artist' AS artist,p.hidden,coalesce(r.status,'MISSING_ROW') AS status"+base+' ORDER BY p.ean LIMIT :limit OFFSET :offset',**p)
    return {'total':total,'items':data,'limit':limit,'offset':offset}

def subscription_modes(c):
    result=rows(c,"SELECT scope,count(*) AS count FROM store.customer_newsletter_preferences WHERE enabled GROUP BY scope")
    counts={k:0 for k in ('all','import','russian','artist')}
    for r in result:
        if r['scope'] not in counts: raise ValueError('unknown_subscription_scope')
        counts[r['scope']]=r['count']
    return counts

def integrations(c):
    stock=one(c,"""SELECT count(quantity) AS rows, count(*) AS catalog_rows, count(*) FILTER (WHERE quantity IS NULL) AS unknown_rows, count(*) FILTER (WHERE quantity = 0) AS out_of_stock_rows, count(*) FILTER (WHERE quantity > 0) AS in_stock_rows, min(source_updated_at) AS oldest_source_update,max(source_updated_at) AS newest_source_update FROM store.storefront_shared_stock_v1""")
    price=one(c,"SELECT count(*) AS rows,count(DISTINCT etag) AS feed_versions FROM store.catalog_prices")
    present=one(c,"SELECT to_regclass('store.catalog_price_refreshes') IS NOT NULL AS present")['present']
    latest=rows(c,'SELECT applied_at,item_count,changed_count FROM store.catalog_price_refreshes ORDER BY id DESC LIMIT 1') if present else []
    return {'stock_snapshot':stock,'price_snapshot':price,'last_price_refresh':latest[0] if latest else None,'sales_enabled':False,'order_integration':'sales_disabled','payment':'not_enabled','delivery':'not_enabled'}

def snapshot(c):
    return {'customers':customers(c),'engagement':engagement(c),'subscription_modes':subscription_modes(c),'prices':price_summary(c),'integrations':integrations(c)}
