"""A6 restock ingestion into M361 inbox/outbox. No email sender.
Capture runs in the stock transaction; fanout must run in a separate worker
transaction (never while holding the bridge singleton lock).
"""
import hashlib,json,uuid
from datetime import datetime,timezone
from sqlalchemy import text
from app.stock_delta_notice import notice_baseline, mail_stock_fresh, fanout_action


def q(c,sql,**params):
    return c.execute(text(sql),params)


def capture_restock(c, *, epoch, sequence, ean, version, issued_at, old, quantity, clock, historical):
    # Never notify on bootstrap, withdrawal/rejoin, historical replay or stale baseline.
    if (historical or old is None or old['withdrawn'] or old['quantity'] != 0
            or quantity <= 0 or version <= old['version']
            or not notice_baseline(c,epoch,old,version,clock)
            or not -5 <= clock-issued_at <= 30 or issued_at < old['received_at']):
        return False
    if not q(c,'SELECT 1 FROM store.catalog_effective_v1 WHERE ean=:e',e=ean).scalar_one_or_none():
        return False
    held=q(c,'SELECT coalesce(sum(quantity),0) FROM store.shadow_bridge_holds_v1 WHERE ean=:e',e=ean).scalar_one()
    if quantity<=held:return False
    key=f'restock:{epoch}:{sequence}:{ean}'
    digest=hashlib.sha256(json.dumps([epoch,sequence,ean,version,issued_at,quantity],separators=(',',':')).encode()).hexdigest()
    eid=str(uuid.uuid5(uuid.NAMESPACE_URL,'soyuz-store:'+key))
    at=datetime.fromtimestamp(min(clock,issued_at),timezone.utc)
    inserted=q(c,"""INSERT INTO store.customer_notification_events
        (id,source,event_key,payload_digest,kind,ean,previous_quantity,new_quantity,occurred_at)
        VALUES (:id,'shadow',:k,:d,'restock',:e,0,:n,:at)
        ON CONFLICT(source,event_key) DO NOTHING RETURNING id""",id=eid,k=key,d=digest,e=ean,n=quantity,at=at).scalar_one_or_none()
    if inserted is None:
        previous=q(c,"SELECT payload_digest FROM store.customer_notification_events WHERE source='shadow' AND event_key=:k",k=key).scalar_one()
        if previous!=digest: raise ValueError('notification_event_conflict')
    return inserted is not None


def fanout_restock_page(c,limit=100):
    """One event/page per transaction. Only held jobs; no external calls.
    Caller must commit. Event row lock serializes fanout workers in PostgreSQL.
    """
    if type(limit) is not int or not 1<=limit<=100: raise ValueError('invalid_limit')
    ev=q(c,"""SELECT id,ean,occurred_at,fanout_after FROM store.customer_notification_events
        WHERE source='shadow' AND kind='restock' AND fanout_completed_at IS NULL
        ORDER BY occurred_at,id LIMIT 1 FOR UPDATE SKIP LOCKED""").mappings().one_or_none()
    if ev is None:return None
    action=fanout_action(c,ev,int(datetime.now(timezone.utc).timestamp()))
    if action=='defer':return None
    if action=='drop':
        q(c,'UPDATE store.customer_notification_events SET fanout_completed_at=CURRENT_TIMESTAMP WHERE id=:id',id=ev['id'])
        return {'created':0,'complete':True}
    rows=q(c,"""SELECT account_id FROM store.customer_waitlist_items WHERE ean=:e
        AND CAST(account_id AS text)>:after ORDER BY CAST(account_id AS text) LIMIT :n""",e=ev['ean'],after=ev['fanout_after'] or '',n=limit+1).scalars().all()
    count=0
    for aid in rows[:limit]:
        account=q(c,'SELECT disabled_at,email_verified_at FROM store.customer_accounts WHERE id=:a FOR UPDATE',a=aid).mappings().one_or_none()
        if not account or account['disabled_at'] is not None or account['email_verified_at'] is None:continue
        pref=q(c,'SELECT email_enabled FROM store.customer_waitlist_items WHERE account_id=:a AND ean=:e AND updated_at<=:at',a=aid,e=ev['ean'],at=ev['occurred_at']).mappings().one_or_none()
        if pref is None:continue
        if not q(c,'SELECT 1 FROM store.catalog_effective_v1 WHERE ean=:e',e=ev['ean']).scalar_one_or_none():continue
        nid=str(uuid.uuid5(uuid.NAMESPACE_URL,f"soyuz-store:{ev['id']}:{aid}"))
        new=q(c,"""INSERT INTO store.customer_notifications(id,account_id,event_id) VALUES (:id,:a,:e)
            ON CONFLICT(account_id,event_id) DO NOTHING RETURNING id""",id=nid,a=aid,e=ev['id']).scalar_one_or_none()
        if new is not None:
            count+=1
            if pref['email_enabled']:
                q(c,"INSERT INTO store.customer_notification_mail_jobs(notification_id,state) VALUES (:id,'held') ON CONFLICT(notification_id) DO NOTHING",id=new)
    if len(rows)>limit:
        q(c,'UPDATE store.customer_notification_events SET fanout_after=:a WHERE id=:id',a=str(rows[limit-1]),id=ev['id'])
    else:
        q(c,'UPDATE store.customer_notification_events SET fanout_completed_at=CURRENT_TIMESTAMP WHERE id=:id',id=ev['id'])
    return {'created':count,'complete':len(rows)<=limit}

# Order notices are derived from the durable bridge event log, not emitted
# inside inventory transactions. A separate checkpoint is not a second queue.
ORDER_KINDS={'pending_inventory':'order_pending','inventory_confirmed':'order_confirmed',
             'inventory_rejected':'order_rejected','cancelled':'order_cancelled'}

def fanout_order_page(c,limit=100,*,clock=None):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('invalid_limit')
    from app import shadow_protocol as p
    cursor=q(c,'SELECT last_seq FROM store.notification_order_cursor_v1 WHERE id=1 FOR UPDATE').scalar_one()
    rows=c.execute(p.select(p.events.c.seq,p.events.c.body,p.orders.c.account_id).join(p.orders,p.events.c.order_id==p.orders.c.id).where(p.events.c.seq>cursor).order_by(p.events.c.seq).limit(limit)).mappings().all()
    at=datetime.fromtimestamp(p.now() if clock is None else clock,timezone.utc)
    count=0
    for r in rows:
        body=r['body']; seq=r['seq']
        if seq!=cursor+1 or body['seq']!=seq:raise ValueError('order_event_gap')
        cursor=seq;kind=ORDER_KINDS.get(body['state'])
        if not kind:continue
        aid=p.ident(r['account_id']);oid=p.ident(body['id']);epoch=p.ident(body['epoch'])
        account=q(c,'SELECT disabled_at,email_verified_at FROM store.customer_accounts WHERE CAST(id AS text)=:a FOR UPDATE',a=aid).mappings().one_or_none()
        if not account or account['disabled_at'] is not None or account['email_verified_at'] is None:continue
        key=f'order:{epoch}:{seq}'; digest=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        eid=uuid.uuid5(uuid.NAMESPACE_URL,'soyuz-store:'+key)
        inserted=q(c,"""INSERT INTO store.customer_notification_events(id,source,event_key,payload_digest,kind,order_id,occurred_at)
            VALUES (:id,'store',:k,:d,:kind,:o,:at) ON CONFLICT(source,event_key) DO NOTHING RETURNING id""",id=str(eid),k=key,d=digest,kind=kind,o=oid,at=at).scalar_one_or_none()
        if inserted is None:
            if q(c,"SELECT payload_digest FROM store.customer_notification_events WHERE source='store' AND event_key=:k",k=key).scalar_one()!=digest:raise ValueError('notification_event_conflict')
        nid=str(uuid.uuid5(uuid.NAMESPACE_URL,f'soyuz-store:{eid}:{aid}'))
        new=q(c,"""INSERT INTO store.customer_notifications(id,account_id,event_id) VALUES (:id,:a,:e)
            ON CONFLICT(account_id,event_id) DO NOTHING RETURNING id""",id=nid,a=aid,e=str(eid)).scalar_one_or_none()
        if new is not None:count+=1
        # Transactional order email policy not yet approved; inbox only.
    if rows:q(c,'UPDATE store.notification_order_cursor_v1 SET last_seq=:s WHERE id=1',s=cursor)
    return {'scanned':len(rows),'created':count}


def restock_mail_eligible(c,notification_id,*,clock,state="held"):
    """Read-only preflight, not authorization to send. Recheck at dispatch.
    No contact information is returned, and no mail state is modified.
    """
    r=q(c,"""SELECT n.account_id,e.ean,e.occurred_at FROM store.customer_notification_mail_jobs j
        JOIN store.customer_notifications n ON n.id=j.notification_id
        JOIN store.customer_notification_events e ON e.id=n.event_id
        WHERE CAST(j.notification_id AS text)=:id AND j.state=:state AND e.kind='restock' AND e.source='shadow'""",id=str(notification_id),state=state).mappings().one_or_none()
    if not r:return False
    aid=r['account_id'];ean=r['ean']
    a=q(c,'SELECT disabled_at,email_verified_at FROM store.customer_accounts WHERE id=:a FOR UPDATE',a=aid).mappings().one_or_none()
    if not a or a['disabled_at'] is not None or a['email_verified_at'] is None:return False
    if not q(c,'SELECT email_enabled FROM store.customer_waitlist_items WHERE account_id=:a AND ean=:e AND updated_at<=:at',a=aid,e=ean,at=r['occurred_at']).scalar_one_or_none():return False
    if not q(c,'SELECT 1 FROM store.catalog_effective_v1 WHERE ean=:e',e=ean).scalar_one_or_none():return False
    st=q(c,'SELECT quantity,withdrawn,received_at FROM store.shadow_bridge_stock_v1 WHERE ean=:e',e=ean).mappings().one_or_none()
    if not st or st['withdrawn'] or not mail_stock_fresh(c,st,clock):return False
    held=q(c,'SELECT coalesce(sum(quantity),0) FROM store.shadow_bridge_holds_v1 WHERE ean=:e',e=ean).scalar_one()
    return st['quantity']>held
