"""Conservative first-observed catalog notices, using the existing inbox/held jobs.
No mail sender. All callers own the transaction. Requires qualified complete catalog.
"""
import hashlib,json,uuid
from datetime import datetime,timezone
from app.notification_bridge import q

MAX_CATALOG=20000
MAX_GAP=300

def classification(value):
    # No inference from artist, barcode, language or an arbitrary country string.
    if not isinstance(value,str):return None
    value=' '.join(value.lower().split())
    if value in ('россия','российская федерация','russia','russian federation','российское','российское издание'):return 'russian'
    if value in ('импорт','импортное','импортное издание','import','imported'):return 'import'
    return None

def artist_identity(card):
    from app.catalog_names import artist_key,display_name,filter_artist
    name=card.get('name'); artist=card.get('artist')
    if not isinstance(name,str) or (artist is not None and not isinstance(artist,str)):return None
    return artist_key(filter_artist(display_name(name,artist))) or None

def decode_card(value):
    if isinstance(value,str):value=json.loads(value)
    if not isinstance(value,dict):raise ValueError('invalid_catalog_card')
    return value

def observe_catalog(c,*,clock=None):
    from app.shadow_protocol import now
    t=now() if clock is None else clock
    if type(t) is not int or t<0:raise ValueError('invalid_clock')
    last=q(c,'SELECT last_scan FROM store.notification_catalog_cursor_v1 WHERE id=1 FOR UPDATE').scalar_one()
    if last is not None and t<last:raise ValueError('catalog_clock_rollback')
    rows=q(c,'''SELECT p.ean,p.ozon_product_id,v.card FROM store.catalog_products p
        LEFT JOIN store.catalog_effective_v1 v ON v.ean=p.ean ORDER BY p.ean LIMIT :n''',n=MAX_CATALOG+1).mappings().all()
    if not rows or len(rows)>MAX_CATALOG:raise ValueError('catalog_scan_incomplete')
    keys=set(); candidates=[]
    for r in rows:
        e,o=r['ean'],r['ozon_product_id']
        if not isinstance(e,str) or not 1<=len(e)<=240 or not isinstance(o,str) or not 1<=len(o)<=240 or not o.isascii() or not o.isdecimal():raise ValueError('invalid_catalog_identity')
        pair=(('ean',e),('ozon',o))
        if any(k in keys for k in pair):raise ValueError('duplicate_catalog_identity')
        keys.update(pair);candidates.append((e,pair,decode_card(r['card']) if r['card'] is not None else None))
    # Existing registry is monotonic. No deletion, no rejoin notification.
    seen=set(tuple(r) for r in q(c,'SELECT kind,value FROM store.notification_catalog_seen_v1').all())
    new=0; observed=0; suppressed=last is None or t-last>MAX_GAP
    at=datetime.fromtimestamp(t,timezone.utc)
    for e,pair,card in candidates:
        known=any(k in seen for k in pair)
        for k in pair:
            if k not in seen:
                q(c,'INSERT INTO store.notification_catalog_seen_v1(kind,value) VALUES (:k,:v)',k=k[0],v=k[1]);seen.add(k)
        if known:continue
        observed+=1
        if suppressed or card is None:continue
        country=classification(card.get('country'));artist=artist_identity(card)
        key='new:'+hashlib.sha256(e.encode()).hexdigest()
        digest=hashlib.sha256(json.dumps([e,pair,country,artist,t],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        eid=str(uuid.uuid5(uuid.NAMESPACE_URL,'soyuz-store:'+key))
        q(c,'''INSERT INTO store.customer_notification_events(id,source,event_key,payload_digest,kind,ean,occurred_at,news_classification,news_artist_key)
            VALUES (:id,'store',:k,:d,'new_product',:e,:at,:cl,:ak)''',id=eid,k=key,d=digest,e=e,at=at,cl=country,ak=artist)
        new+=1
    q(c,'UPDATE store.notification_catalog_cursor_v1 SET last_scan=:t WHERE id=1',t=t)
    return dict(scanned=len(rows),observed=observed,created=new,suppressed=suppressed)

def matches(pref,ev):
    return bool(pref and pref['enabled'] and (pref['scope']=='all' or
        (ev['news_classification'] is not None and pref['scope']==ev['news_classification']) or
        (pref['scope']=='artist' and ev['news_artist_key'] is not None and pref['artist_key']==ev['news_artist_key'])))

def eligible(c,aid,ev):
    account=q(c,'SELECT disabled_at,email_verified_at FROM store.customer_accounts WHERE id=:a FOR UPDATE',a=aid).mappings().one_or_none()
    if not account or account['disabled_at'] is not None or account['email_verified_at'] is None:return False
    pref=q(c,'''SELECT enabled,scope,artist_key FROM store.customer_newsletter_preferences
        WHERE account_id=:a AND consent_at<=:at''',a=aid,at=ev['occurred_at']).mappings().one_or_none()
    if not matches(pref,ev):return False
    return bool(q(c,'SELECT 1 FROM store.catalog_effective_v1 WHERE ean=:e',e=ev['ean']).scalar_one_or_none())

def fanout_news_page(c,limit=100):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('invalid_limit')
    ev=q(c,'''SELECT id,ean,occurred_at,fanout_after,news_classification,news_artist_key FROM store.customer_notification_events
        WHERE source='store' AND kind='new_product' AND fanout_completed_at IS NULL
        ORDER BY occurred_at,id LIMIT 1 FOR UPDATE SKIP LOCKED''').mappings().one_or_none()
    if ev is None:return None
    rows=q(c,'''SELECT account_id FROM store.customer_newsletter_preferences WHERE enabled
        AND CAST(account_id AS text)>:a ORDER BY CAST(account_id AS text) LIMIT :n''',a=ev['fanout_after'] or '',n=limit+1).scalars().all()
    count=0
    for aid in rows[:limit]:
        if not eligible(c,aid,ev):continue
        nid=str(uuid.uuid5(uuid.NAMESPACE_URL,f"soyuz-store:{ev['id']}:{aid}"))
        new=q(c,'''INSERT INTO store.customer_notifications(id,account_id,event_id) VALUES (:id,:a,:e)
            ON CONFLICT(account_id,event_id) DO NOTHING RETURNING id''',id=nid,a=aid,e=ev['id']).scalar_one_or_none()
        if new is not None:
            count+=1
            q(c,"INSERT INTO store.customer_notification_mail_jobs(notification_id,state) VALUES (:id,'held') ON CONFLICT(notification_id) DO NOTHING",id=new)
    if len(rows)>limit:q(c,'UPDATE store.customer_notification_events SET fanout_after=:a WHERE id=:id',a=str(rows[limit-1]),id=ev['id'])
    else:q(c,'UPDATE store.customer_notification_events SET fanout_completed_at=CURRENT_TIMESTAMP WHERE id=:id',id=ev['id'])
    return dict(created=count,complete=len(rows)<=limit)

def news_mail_eligible(c,notification_id,*,state="held"):
    ev=q(c,'''SELECT n.account_id,e.ean,e.occurred_at,e.news_classification,e.news_artist_key FROM store.customer_notification_mail_jobs j
        JOIN store.customer_notifications n ON n.id=j.notification_id JOIN store.customer_notification_events e ON e.id=n.event_id
        WHERE CAST(j.notification_id AS text)=:id AND j.state=:state AND e.kind='new_product' AND e.source='store' ''',id=str(notification_id),state=state).mappings().one_or_none()
    return bool(ev and eligible(c,ev['account_id'],ev))
