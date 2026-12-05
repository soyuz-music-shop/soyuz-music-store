"""M362 inbox and disabled-by-design synthetic event qualification.
No external ingestion, catalog writes or mail dispatch. Caller owns transaction.
"""
import hashlib,json,uuid
from datetime import datetime,timezone
from app.basket_service import q,_lock
from app.notification_service import PreferenceError,clean_text
from app.catalog import artist_rows
from app.catalog_names import artist_key

PAGE=50

def notification_id(value):
    if not isinstance(value,str): raise PreferenceError('invalid_notification_id')
    try: u=uuid.UUID(value)
    except ValueError: raise PreferenceError('invalid_notification_id') from None
    if str(u)!=value: raise PreferenceError('invalid_notification_id')
    return u

def page_offset(value):
    if not isinstance(value,str) or not value.isascii() or not value.isdecimal() or len(value)>5 or int(value)>10000: raise PreferenceError('invalid_offset')
    return int(value)

def inbox(c,aid,offset=0):
    rows=q(c,'''SELECT n.id,n.created_at,n.read_at,e.kind,e.ean,e.order_id,e.occurred_at,p.card->>'name' AS name
        FROM store.customer_notifications n JOIN store.customer_notification_events e ON e.id=n.event_id
        LEFT JOIN store.catalog_effective_v1 p ON p.ean=e.ean WHERE n.account_id=:a
        ORDER BY n.created_at DESC,n.id DESC LIMIT 51 OFFSET :o''',a=aid,o=offset).mappings().all()
    count=q(c,'SELECT count(*) FROM store.customer_notifications WHERE account_id=:a AND read_at IS NULL',a=aid).scalar_one()
    items=[dict(id=str(r['id']),kind=r['kind'],ean=r['ean'],order_id=r['order_id'],name=r['name'],occurred_at=r['occurred_at'].isoformat(),created_at=r['created_at'].isoformat(),read_at=r['read_at'].isoformat() if r['read_at'] else None) for r in rows[:PAGE]]
    return dict(items=items,unread_count=count,next_offset=offset+PAGE if len(rows)>PAGE and offset+PAGE<=10000 else None,delivery_enabled=False)

def mark_read(c,aid,value):
    nid=notification_id(value);_lock(c,aid)
    row=q(c,'''UPDATE store.customer_notifications SET read_at=coalesce(read_at,greatest(clock_timestamp(),created_at))
        WHERE account_id=:a AND id=:n RETURNING id''',a=aid,n=nid).scalar_one_or_none()
    if row is None: raise PreferenceError('unknown_notification')


def synthetic_event(c,*,event_key,kind,ean,occurred_at,previous_quantity,new_quantity,classification,account_ids):
    """Private qualification only; explicit synthetic recipients, never a public route.
    Classification is a test fixture, NOT an authoritative country source.
    A6 must implement authenticated source, event ordering and production fanout separately.
    """
    key=clean_text(event_key,'invalid_event'); e=clean_text(ean,'invalid_ean')
    if not isinstance(occurred_at,datetime) or occurred_at.utcoffset() is None: raise PreferenceError('invalid_event')
    if kind=='restock':
        if type(previous_quantity) is not int or previous_quantity!=0 or type(new_quantity) is not int or not 1<=new_quantity<=2147483647 or classification is not None: raise PreferenceError('invalid_event')
    elif kind=='new_product':
        if previous_quantity is not None or new_quantity is not None or classification not in (None,'import','russian'): raise PreferenceError('invalid_event')
    else: raise PreferenceError('invalid_event')
    if not isinstance(account_ids,(list,tuple)) or not 1<=len(account_ids)<=20 or any(not isinstance(a,uuid.UUID) for a in account_ids) or len(set(account_ids))!=len(account_ids): raise PreferenceError('invalid_recipients')
    ids=sorted(account_ids)
    for aid in ids:
        _lock(c,aid)
        if not q(c,"SELECT 1 FROM store.customer_accounts WHERE id=:a AND email LIKE '%@example.invalid' AND display_name='M362 synthetic'",a=aid).scalar_one_or_none(): raise PreferenceError('invalid_recipients')
    if not q(c,'SELECT 1 FROM store.catalog_effective_v1 WHERE ean=:e',e=e).scalar_one_or_none(): raise PreferenceError('unknown_product')
    at=occurred_at.astimezone(timezone.utc)
    digest=hashlib.sha256(json.dumps([kind,e,at.isoformat(),previous_quantity,new_quantity,classification,[str(a) for a in ids]],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    eid=uuid.uuid4()
    inserted=q(c,'''INSERT INTO store.customer_notification_events(id,source,event_key,payload_digest,kind,ean,previous_quantity,new_quantity,occurred_at)
        VALUES (:id,'synthetic',:k,:d,:t,:e,:p,:n,:at) ON CONFLICT(source,event_key) DO NOTHING RETURNING id''',id=eid,k=key,d=digest,t=kind,e=e,p=previous_quantity,n=new_quantity,at=at).scalar_one_or_none()
    if inserted is None:
        old=q(c,"SELECT id,payload_digest FROM store.customer_notification_events WHERE source='synthetic' AND event_key=:k",k=key).one()
        if old.payload_digest!=digest: raise PreferenceError('event_conflict')
        return old.id,True
    ak=next((artist_key(name) for item,name in artist_rows(c) if item==e),None) if kind=='new_product' else None
    for aid in ids:
        if kind=='restock':
            row=q(c,'SELECT email_enabled FROM store.customer_waitlist_items WHERE account_id=:a AND ean=:e AND updated_at<=:at',a=aid,e=e,at=at).one_or_none()
            eligible=row is not None; mail=eligible and row.email_enabled
        else:
            row=q(c,'SELECT scope,artist_key FROM store.customer_newsletter_preferences WHERE account_id=:a AND enabled AND consent_at<=:at',a=aid,at=at).one_or_none()
            eligible=row is not None and (row.scope=='all' or (classification is not None and row.scope==classification) or (row.scope=='artist' and ak is not None and row.artist_key==ak));mail=eligible
        if eligible:
            nid=uuid.uuid4();q(c,'INSERT INTO store.customer_notifications(id,account_id,event_id) VALUES (:n,:a,:e)',n=nid,a=aid,e=eid)
            if mail:q(c,"INSERT INTO store.customer_notification_mail_jobs(notification_id,state) VALUES (:n,'held')",n=nid)
    return eid,False
