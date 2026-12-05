"""M360: preferences only. No event processing, mail or catalog writes."""
from app.basket_service import q, _lock
from app.catalog import artist_rows
from app.catalog_names import artist_key

MAX_WAITLIST = 300
SCOPES = ('all', 'import', 'russian', 'artist')

class PreferenceError(ValueError):
    pass

def clean_text(value, error):
    if not isinstance(value, str) or not 1 <= len(value) <= 240 or '\x00' in value or any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        raise PreferenceError(error)
    return value

def set_waitlist(c, aid, ean, enabled, email_enabled):
    e = clean_text(ean, 'invalid_ean')
    if type(enabled) is not bool or type(email_enabled) is not bool or (not enabled and email_enabled):
        raise PreferenceError('invalid_preference')
    _lock(c, aid)
    if not enabled:
        q(c, 'DELETE FROM store.customer_waitlist_items WHERE account_id=:a AND ean=:e', a=aid,e=e)
        return
    old = q(c, 'SELECT email_enabled FROM store.customer_waitlist_items WHERE account_id=:a AND ean=:e',a=aid,e=e).scalar_one_or_none()
    if old is not None:
        if old != email_enabled:
            q(c, 'UPDATE store.customer_waitlist_items SET email_enabled=:m,updated_at=clock_timestamp() WHERE account_id=:a AND ean=:e',a=aid,e=e,m=email_enabled)
        return
    product = q(c, 'SELECT p.ean,s.quantity FROM store.catalog_effective_v1 p LEFT JOIN store.storefront_shared_stock_v1 s USING(ean) WHERE p.ean=:e',e=e).one_or_none()
    if product is None: raise PreferenceError('unknown_product')
    if product.quantity is None: raise PreferenceError('stock_unknown')
    if product.quantity != 0: raise PreferenceError('already_in_stock')
    if q(c,'SELECT count(*) FROM store.customer_waitlist_items WHERE account_id=:a',a=aid).scalar_one() >= MAX_WAITLIST:
        raise PreferenceError('waitlist_limit')
    q(c,'INSERT INTO store.customer_waitlist_items(account_id,ean,email_enabled) VALUES (:a,:e,:m)',a=aid,e=e,m=email_enabled)

def set_newsletter(c,aid,enabled,scope,key):
    if type(enabled) is not bool or not isinstance(scope,str) or scope not in SCOPES:
        raise PreferenceError('invalid_preference')
    if not enabled and (scope!='all' or key is not None): raise PreferenceError('invalid_preference')
    if scope=='artist':
        key=clean_text(key,'invalid_artist')
        if artist_key(key)!=key: raise PreferenceError('invalid_artist')
    elif key is not None: raise PreferenceError('invalid_artist')
    _lock(c,aid)
    old=q(c,'SELECT enabled,scope,artist_key FROM store.customer_newsletter_preferences WHERE account_id=:a',a=aid).one_or_none()
    if old is not None and tuple(old)==(enabled,scope,key): return
    if enabled and scope=='artist' and not any(artist_key(name)==key for _,name in artist_rows(c)):
        raise PreferenceError('unknown_artist')
    if not enabled and old is None: return
    q(c,'''INSERT INTO store.customer_newsletter_preferences(account_id,enabled,scope,artist_key,consent_at)
        VALUES (:a,:v,:s,:k,CASE WHEN :v THEN clock_timestamp() ELSE NULL END)
        ON CONFLICT(account_id) DO UPDATE SET enabled=excluded.enabled,scope=excluded.scope,
        artist_key=excluded.artist_key,consent_at=excluded.consent_at,updated_at=clock_timestamp()''',a=aid,v=enabled,s=scope,k=key)

def view(c,aid):
    rows=q(c,'''SELECT w.ean,w.email_enabled,p.card->>'name' AS name,p.ean IS NOT NULL AS known,s.quantity
        FROM store.customer_waitlist_items w LEFT JOIN store.catalog_effective_v1 p USING(ean)
        LEFT JOIN store.storefront_shared_stock_v1 s USING(ean) WHERE w.account_id=:a ORDER BY w.created_at,w.ean''',a=aid).mappings()
    waitlist=[]
    for r in rows:
        status='unknown_product' if not r['known'] else 'stock_unknown' if r['quantity'] is None else 'out_of_stock' if r['quantity']==0 else 'available_at_snapshot'
        waitlist.append(dict(ean=r['ean'],name=r['name'],email_enabled=r['email_enabled'],status=status))
    pref=q(c,'SELECT enabled,scope,artist_key,consent_at FROM store.customer_newsletter_preferences WHERE account_id=:a',a=aid).mappings().one_or_none()
    newsletter=dict(enabled=False,scope='all',artist_key=None,consent_at=None) if pref is None else dict(pref)
    if newsletter['consent_at'] is not None: newsletter['consent_at']=newsletter['consent_at'].isoformat()
    return dict(waitlist=waitlist,newsletter=newsletter,delivery_enabled=False,stock_mode='shared')
