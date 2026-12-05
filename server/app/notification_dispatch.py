"""Dormant A6 notification dispatch. Only the approved host runner may eventually
call this adapter with its bounded SMTP transport. Never called by Store Worker.
A durable pessimistic failure precedes any external call; no blind retries.
"""
from datetime import datetime, timezone
from email.message import EmailMessage
import time
import uuid
from app.notification_bridge import q, restock_mail_eligible
from app.notification_news import news_mail_eligible
from app.auth_security import normalize_email

GLOBAL_INTERVAL=60
ACCOUNT_INTERVAL=3600
TTL={'restock':3600,'new_product':86400}


def _time(value):
    if type(value) is not int or value<0:raise ValueError('invalid_dispatch_clock')
    return value


def _age(row,t):
    at=row['occurred_at']
    if isinstance(at,str):at=datetime.fromisoformat(at)
    if at.tzinfo is None: # SQLite qualification only; PG timestamptz is aware.
        at=at.replace(tzinfo=timezone.utc)
    return t-at.timestamp()


def _valid(c,row,t,state):
    age=_age(row,t)
    if not 0<=age<=TTL[row['kind']]:return False
    if row['kind']=='restock':return restock_mail_eligible(c,row['notification_id'],clock=t,state=state)
    return news_mail_eligible(c,row['notification_id'],state=state)


BASE='''SELECT j.notification_id,n.account_id,e.kind,e.occurred_at
 FROM store.customer_notification_mail_jobs j
 JOIN store.customer_notifications n ON n.id=j.notification_id
 JOIN store.customer_notification_events e ON e.id=n.event_id
 WHERE ((e.kind='restock' AND e.source='shadow') OR (e.kind='new_product' AND e.source='store'))'''


def _cancel(c,nid):
    q(c,"""UPDATE store.customer_notification_mail_jobs SET state='cancelled',finished_at=CURRENT_TIMESTAMP,
       next_attempt_at=NULL,dispatch_outcome='suppressed' WHERE notification_id=:id""",id=nid)


def _reserve(db,t):
    with db.begin() as c:
        last=q(c,'SELECT last_started FROM store.notification_dispatch_gate_v1 WHERE id=1 FOR UPDATE').scalar_one()
        if last is not None and (t<last or t-last<GLOBAL_INTERVAL):return 'throttled',None
        # Skip accounts within cooldown so one customer cannot block the queue.
        row=q(c,BASE+''' AND j.state='held' AND j.dispatch_outcome IS NULL
          AND NOT EXISTS (SELECT 1 FROM store.customer_notification_mail_jobs j2
           JOIN store.customer_notifications n2 ON n2.id=j2.notification_id
           WHERE n2.account_id=n.account_id AND j2.dispatch_started_at>:cutoff)
          ORDER BY e.occurred_at,j.notification_id LIMIT 1 FOR UPDATE OF j SKIP LOCKED''',cutoff=t-ACCOUNT_INTERVAL).mappings().one_or_none()
        if row is None:return 'idle',None
        nid=row['notification_id']
        if not _valid(c,row,t,'held'):
            _cancel(c,nid);return 'suppressed',None
        # Commit before SMTP. Even SIGKILL or lost commit acknowledgement must not cause another attempt.
        r=q(c,"""UPDATE store.customer_notification_mail_jobs SET state='failed',attempts=1,
          finished_at=CURRENT_TIMESTAMP,next_attempt_at=NULL,dispatch_started_at=:t,dispatch_outcome='uncertain'
          WHERE notification_id=:id AND state='held' AND dispatch_outcome IS NULL RETURNING notification_id""",id=nid,t=t).scalar_one_or_none()
        if r is None:raise RuntimeError('dispatch_claim_conflict')
        q(c,'UPDATE store.notification_dispatch_gate_v1 SET last_started=:t WHERE id=1',t=t)
        return 'reserved',nid


def run_one(db,deliver=None,*,sender=None,enabled=False,clock=lambda:int(time.time())):
    """One attempt. `deliver` accepts EmailMessage and must raise on ambiguous SMTP outcome.
    Caller must be the qualified host runner, not a public route. No actual transport here.
    False/exception/crash after reservation conservatively consumes the attempt.
    """
    if enabled is not True:return 'disabled'
    if not callable(deliver) or not isinstance(sender,str):raise ValueError('dispatch_transport_required')
    sender=normalize_email(sender)
    status,nid=_reserve(db,_time(clock()))
    if status!='reserved':return status
    with db.begin() as c:
        row=q(c,BASE+" AND j.notification_id=:id AND j.state='failed' AND j.dispatch_outcome='uncertain' FOR UPDATE OF j",id=nid).mappings().one_or_none()
        if row is None:return 'uncertain'
        # Recheck under account lock immediately before the bounded host transport.
        if not _valid(c,row,_time(clock()),'failed'):
            _cancel(c,nid);return 'suppressed'
        recipient=q(c,'SELECT email FROM store.customer_accounts WHERE id=:a FOR UPDATE',a=row['account_id']).scalar_one_or_none()
        if recipient is None:
            _cancel(c,nid);return 'suppressed'
        msg=EmailMessage();msg['From']=sender;msg['To']=normalize_email(recipient)
        msg['Message-ID']=f'<{uuid.UUID(str(nid))}@shop.soyuz-music.ru>'
        msg['Subject']='Товар снова в наличии — SOYUZ MUSIC' if row['kind']=='restock' else 'Новинка — SOYUZ MUSIC'
        msg.set_content(str(msg['Subject'])+'\n\nПодробности и настройки подписки в личном кабинете:\nhttps://shop.soyuz-music.ru/account.html\n\nSOYUZ MUSIC')
        try:deliver(msg)
        except Exception:return 'uncertain' # Do not log recipient, SMTP text or secrets.
        q(c,"""UPDATE store.customer_notification_mail_jobs SET state='sent',finished_at=CURRENT_TIMESTAMP,
          dispatch_outcome='accepted' WHERE notification_id=:id AND dispatch_outcome='uncertain'""",id=nid)
        return 'sent'
