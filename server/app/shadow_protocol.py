"""M423A candidate: durable Store-side protocol. No outbound network calls.
Not mounted in production. All mutators must use an externally committed
transaction; the singleton row serializes cursors, stock and order transitions.
"""
from datetime import datetime, timezone
from app.stock_delta_safety import stock_fresh
import hashlib, hmac, json, re, secrets, uuid
from sqlalchemy import (MetaData, Table, Column, String, Integer, BigInteger, Boolean,
                        JSON, select, insert, update, func, and_, bindparam, case)

metadata = MetaData(schema='store')
control = Table('shadow_bridge_control_v1', metadata,
    Column('id', Integer, primary_key=True), Column('epoch', String(36), nullable=False),
    Column('cursor', BigInteger, nullable=False), Column('stock_seq', BigInteger, nullable=False), Column('stock_digest', String(64)), Column('token_hash', String(64)),
    Column('enabled', Boolean, nullable=False), Column('checkout_enabled', Boolean, nullable=False))
stock = Table('shadow_bridge_stock_v1', metadata,
    Column('ean', String(80), primary_key=True), Column('version', BigInteger, nullable=False),
    Column('quantity', Integer, nullable=False), Column('received_at', BigInteger, nullable=False),
    Column('withdrawn', Boolean, nullable=False, default=False, server_default="0"))
orders = Table('shadow_bridge_orders_v1', metadata,
    Column('id', String(36), primary_key=True), Column('account_id', String(36), nullable=False),
    Column('checkout_key', String(36), nullable=False, unique=True),
    Column('revision', Integer, nullable=False), Column('state', String(32), nullable=False),
    Column('lines', JSON, nullable=False), Column('decision', JSON), Column('created_at', BigInteger, nullable=False),
    Column('cancel_requested', Boolean, nullable=False, default=False))
events = Table('shadow_bridge_events_v1', metadata,
    Column('seq', BigInteger, primary_key=True), Column('order_id', String(36), nullable=False),
    Column('revision', Integer, nullable=False), Column('body', JSON, nullable=False))
holds = Table('shadow_bridge_holds_v1', metadata,
    Column('order_id', String(36), primary_key=True), Column('ean', String(80), primary_key=True),
    Column('quantity', Integer, nullable=False), Column('release_version', BigInteger))
class Reject(Exception):
    pass

def require(ok, reason):
    if not ok: raise Reject(reason)

def integer(v, low, high):
    require(type(v) is int and low <= v <= high, 'invalid_integer'); return v

def ident(v):
    try: require(type(v) is str and str(uuid.UUID(v)) == v, 'invalid_id')
    except (ValueError, TypeError, AttributeError): raise Reject('invalid_id') from None
    return v

def ean(v):
    require(type(v) is str and re.fullmatch(r'[0-9A-Za-z_-]{1,80}',v) is not None, 'invalid_ean'); return v

def now(): return int(datetime.now(timezone.utc).timestamp())

def row(c, query): return c.execute(query).mappings().one_or_none()

def lock(c):
    s=row(c,select(control).where(control.c.id==1).with_for_update()); require(s is not None,'not_initialized'); return s

def initialize(c, epoch):
    c.execute(insert(control).values(id=1, epoch=ident(epoch), cursor=0, stock_seq=0, enabled=False, checkout_enabled=False))

def issue_token(c):
    lock(c); token=secrets.token_urlsafe(48)
    c.execute(update(control).where(control.c.id==1).values(token_hash=hashlib.sha256(token.encode()).hexdigest())); return token

def revoke_token(c):
    lock(c); c.execute(update(control).where(control.c.id==1).values(token_hash=None,enabled=False,checkout_enabled=False))

def authorize(c,token):
    s=lock(c); require(s['enabled'] and isinstance(token,str) and 40<=len(token)<=128 and s['token_hash'] and hmac.compare_digest(s['token_hash'],hashlib.sha256(token.encode()).hexdigest()),'unauthorized');return s

def check_epoch(s, epoch): require(s['epoch']==ident(epoch),'epoch_mismatch')

def canonical_lines(lines):
    require(type(lines) is list and 1<=len(lines)<=100,'invalid_lines'); result={}
    for v in lines:
        require(type(v) is dict and set(v)=={'ean','quantity','unit_price_minor'},'invalid_line')
        k=ean(v['ean']);require(k not in result,'duplicate_ean');result[k]={'ean':k,'quantity':integer(v['quantity'],1,100),'unit_price_minor':integer(v['unit_price_minor'],1,1000000000)}
    return [result[k] for k in sorted(result)]

def append_event(c,s,o):
    seq=s['cursor']+1
    body={k:o[k] for k in ('id','revision','state','lines','created_at')}
    body['epoch']=s['epoch'];body['seq']=seq
    c.execute(insert(events).values(seq=seq,order_id=o['id'],revision=o['revision'],body=body))
    c.execute(update(control).where(control.c.id==1).values(cursor=seq))
    return body

def create_pending(c,account_id,checkout_key,lines,*,fresh_seconds=30,clock=None):
    # Internal primitive only: caller must authenticate buyer, derive prices from
    # authoritative Store catalog, verify account state and sales policy.
    s=lock(c); require(s['enabled'] and s['checkout_enabled'],'checkout_disabled')
    aid=ident(account_id);key=ident(checkout_key);lines=canonical_lines(lines);t=now() if clock is None else clock
    old=row(c,select(orders).where(orders.c.checkout_key==key))
    if old:
        require(old['account_id']==aid and old['lines']==lines,'checkout_conflict');return old['id']
    for v in lines:
        k=v['ean'];st=row(c,select(stock).where(stock.c.ean==k));require(st is not None and stock_fresh(c,s,st['received_at'],t,fresh_seconds),'stale_stock')
        require(not st['withdrawn'],'stock_withdrawn')
        held=c.execute(select(func.coalesce(func.sum(holds.c.quantity),0)).where(holds.c.ean==k)).scalar_one()
        require(st['quantity']-held>=v['quantity'],'insufficient_stock')
    o=dict(id=str(uuid.uuid4()),account_id=aid,checkout_key=key,revision=1,state='pending_inventory',lines=lines,created_at=t,decision=None)
    c.execute(insert(orders).values(**o))
    for v in lines:c.execute(insert(holds).values(order_id=o['id'],ean=v['ean'],quantity=v['quantity']))
    append_event(c,s,o);return o['id']

def changes(c,s,after,limit):
    integer(after,0,2**63-1);integer(limit,1,100);require(after<=s['cursor'],'cursor_ahead')
    data=c.execute(select(events.c.body).where(events.c.seq>after).order_by(events.c.seq).limit(limit)).scalars().all()
    return {'epoch':s['epoch'],'events':data,'next_cursor':data[-1]['seq'] if data else after,'head':s['cursor']}

def release_ready(c,k,version):
    c.execute(holds.delete().where(holds.c.ean==k,holds.c.release_version.is_not(None),holds.c.release_version<=version))

def _historical_batch(c, checked, t, issued_at, *, epoch, sequence, restock_capture):
    # The real restock hook is a no-op on historical input. Still call it for
    # each accepted row, in original order, with exactly the original values.
    # An arbitrary callback retains the legacy per-row path (see caller).
    new=[]; changed=[]; withdrawals=[]; accepted=[]
    for k,n,q,old,withdrawn in checked:
        if withdrawn:
            withdrawals.append(k);continue
        if old and n<old['version']:continue
        received=min(t,issued_at)
        if old and n==old['version'] and not old['withdrawn']:
            received=max(old['received_at'],received)
        if old:
            changed.append(dict(target_ean=k,new_version=n,new_quantity=q,new_received=received))
        else:
            new.append(dict(ean=k,version=n,quantity=q,received_at=received,withdrawn=False))
        accepted.append((k,n,q,old))
    if withdrawals:
        c.execute(update(stock).where(stock.c.ean.in_(withdrawals)).values(withdrawn=True))
    if new:c.execute(insert(stock),new)
    if changed:
        c.execute(update(stock).where(stock.c.ean==bindparam('target_ean')).values(
            version=bindparam('new_version'),quantity=bindparam('new_quantity'),
            received_at=bindparam('new_received'),withdrawn=False),changed)
    if accepted:
        versions={k:n for k,n,q,old in accepted}
        c.execute(holds.delete().where(holds.c.ean.in_(versions),holds.c.release_version.is_not(None),
            holds.c.release_version<=case(versions,value=holds.c.ean)))
    if restock_capture is not None:
        for k,n,q,old in accepted:
            restock_capture(c,epoch=epoch,sequence=sequence,ean=k,version=n,issued_at=issued_at,old=old,quantity=q,clock=t,historical=True)


def _batch_hook_safe(hook):
    if hook is None:return True
    # Only the actual historical-no-op hook is eligible. All other hooks
    # retain legacy ordering and per-row visibility.
    if getattr(hook,"__module__",None)!="app.notification_bridge":return False
    from app import notification_bridge
    from pathlib import Path
    return (hook is notification_bridge.capture_restock and
            hashlib.sha256(Path(notification_bridge.__file__).read_bytes()).hexdigest()==
            "f58af187775f57d80cf7765634ba62a3a1c8b44b9e6741fcceb0dfd098031c40")

def apply_stock(c,s,epoch,items,sequence,issued_at,*,clock=None,historical=False,restock_capture=None):
    check_epoch(s,epoch);require(type(items) is list and 1<=len(items)<=500,'invalid_batch');seen=set();t=now() if clock is None else clock
    integer(sequence,1,2**63-1);integer(issued_at,0,2**63-1)
    require(type(historical) is bool,'invalid_historical')
    payload={'items':items,'issued_at':issued_at}
    if historical:payload['historical']=True
    digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if sequence<s['stock_seq']:return {'ok':True,'stale':True}
    if sequence==s['stock_seq']:
        require(digest==s['stock_digest'],'snapshot_conflict');return {'ok':True,'replayed':True}
    require(sequence==s['stock_seq']+1,'snapshot_gap')
    require(-5<=t-issued_at and (historical or t-issued_at<=30),'stale_snapshot')
    if historical and _batch_hook_safe(restock_capture):
        checked=[]
        for v in items:
            require(type(v) is dict and set(v) in ({'ean','version','quantity'},{'ean','version','quantity','withdrawn'}),'invalid_stock')
            require(type(v.get('withdrawn',False)) is bool,'invalid_withdrawal')
            k=ean(v['ean']);require(k not in seen,'duplicate_ean');seen.add(k)
            n=integer(v['version'],1,2**63-1);q=integer(v['quantity'],0,2**31-1)
            checked.append((k,n,q,v.get('withdrawn',False)))
        previous={r['ean']:r for r in c.execute(select(stock).where(stock.c.ean.in_(seen))).mappings()}
        verified=[]
        for k,n,q,withdrawn in checked:
            old=previous.get(k)
            require(not old or n!=old['version'] or q==old['quantity'],'version_conflict')
            if withdrawn:require(old is not None and n==old['version'] and q==old['quantity'],'withdrawal_conflict')
            verified.append((k,n,q,old,withdrawn))
        _historical_batch(c,verified,t,issued_at,epoch=epoch,sequence=sequence,restock_capture=restock_capture)
        c.execute(update(control).where(control.c.id==1).values(stock_seq=sequence,stock_digest=digest))
        return {'ok':True}
    checked=[]
    for v in items:
        require(type(v) is dict and set(v) in ({'ean','version','quantity'},{'ean','version','quantity','withdrawn'}),'invalid_stock')
        require(type(v.get('withdrawn',False)) is bool,'invalid_withdrawal')
        k=ean(v['ean']);require(k not in seen,'duplicate_ean');seen.add(k)
        n=integer(v['version'],1,2**63-1);q=integer(v['quantity'],0,2**31-1);old=row(c,select(stock).where(stock.c.ean==k))
        require(not old or n!=old['version'] or q==old['quantity'],'version_conflict')
        withdrawn=v.get('withdrawn',False)
        if withdrawn:require(old is not None and n==old['version'] and q==old['quantity'],'withdrawal_conflict')
        checked.append((k,n,q,old,withdrawn))
    for k,n,q,old,withdrawn in checked:
        if withdrawn:
            c.execute(update(stock).where(stock.c.ean==k).values(withdrawn=True));continue
        if old and n<old['version']:continue # stale requests cannot refresh freshness
        if old:c.execute(update(stock).where(stock.c.ean==k).values(version=n,quantity=q,withdrawn=False,received_at=max(old['received_at'],min(t,issued_at)) if n==old['version'] and not old['withdrawn'] else min(t,issued_at)))
        else:c.execute(insert(stock).values(ean=k,version=n,quantity=q,received_at=min(t,issued_at)))
        release_ready(c,k,n)
        if restock_capture is not None:
            restock_capture(c,epoch=epoch,sequence=sequence,ean=k,version=n,issued_at=issued_at,old=old,quantity=q,clock=t,historical=historical)
    c.execute(update(control).where(control.c.id==1).values(stock_seq=sequence,stock_digest=digest))
    return {'ok':True}

def decide(c,s,epoch,order_id,revision,result,versions):
    check_epoch(s,epoch);ident(order_id);integer(revision,1,2**31-1)
    require(result in ('accepted','rejected') and type(versions) is dict,'invalid_decision')
    o=row(c,select(orders).where(orders.c.id==order_id));require(o is not None,'unknown_order')
    require(set(versions)=={v['ean'] for v in o['lines']},'invalid_versions')
    for k,n in versions.items():ean(k);integer(n,1,2**63-1)
    payload={'revision':revision,'result':result,'versions':versions}
    if o['decision'] is not None:
        require(o['decision']==payload,'decision_conflict');return {'ok':True,'replayed':True}
    require(o['revision']==revision and o['state']=='pending_inventory','stale_decision')
    state='inventory_confirmed' if result=='accepted' else 'inventory_rejected'
    c.execute(update(orders).where(orders.c.id==order_id).values(decision=payload,state=state,revision=revision+1))
    for k,n in versions.items():
        c.execute(update(holds).where(holds.c.order_id==order_id,holds.c.ean==k).values(release_version=n))
        st=row(c,select(stock).where(stock.c.ean==k))
        if st:release_ready(c,k,st['version'])
    append_event(c,s,{**o,'state':state,'revision':revision+1})
    if result=='accepted' and o['cancel_requested']:
        advance_lifecycle(c,order_id,'cancelled')
    return {'ok':True,'replayed':False}

# Internal Store service only. Caller must enforce buyer ownership or operator
# permission and payment/fulfilment rules in the same transaction. No public API.
def advance_lifecycle(c,order_id,target):
    s=lock(c);ident(order_id)
    o=row(c,select(orders).where(orders.c.id==order_id));require(o is not None,'unknown_order')
    require(target in ('cancelled','handed_off','return_requested'),'invalid_transition')
    if o['state']==target:return 'replayed'
    if target=='cancelled' and o['state']=='pending_inventory':
        if o['cancel_requested']:return 'replayed'
        # Do not release a local hold or race an in-flight admission. Record the
        # intent durably; acceptance and cancellation events commit together.
        c.execute(update(orders).where(orders.c.id==order_id).values(cancel_requested=True))
        return 'queued'
    require((o['state'],target) in {('inventory_confirmed','cancelled'),('inventory_confirmed','handed_off'),('handed_off','return_requested')},'invalid_transition')
    require(target!='handed_off' or not o['cancel_requested'],'cancellation_pending')
    rev=o['revision']+1
    c.execute(update(orders).where(orders.c.id==order_id).values(state=target,revision=rev))
    append_event(c,s,{**o,'state':target,'revision':rev})
    # Never increase local availability on cancellation/return by ourselves.
    return 'applied'


def reconcile_orders(c,s,after,limit,head=None):
    """Bounded current-order view, pinned to event head across pages.
    Caller must restart the scan if its head changes; no implicit repairs.
    """
    integer(limit,1,100)
    if after!='': ident(after)
    if head is not None:
        integer(head,0,2**63-1);require(head==s['cursor'],'reconcile_head_conflict')
    else:require(after=='','missing_reconcile_head')
    fields=[orders.c[k] for k in ('id','revision','state','lines','created_at','decision')]
    query=select(*fields).order_by(orders.c.id).limit(limit+1)
    if after:query=query.where(orders.c.id>after)
    rows=[dict(v) for v in c.execute(query).mappings()]
    more=len(rows)>limit;rows=rows[:limit]
    return {'epoch':s['epoch'],'head':s['cursor'],'items':rows,'next_after':rows[-1]['id'] if more else None}

def stock_state(c,s,after,limit,sequence=None,head=None):
    """Applied stock plus local reservations. Both watermarks are required
    for continuation because orders can change holds without a stock update.
    """
    integer(limit,1,500)
    if after!='':ean(after)
    require((sequence is None)==(head is None),'missing_stock_watermark')
    if sequence is not None:
        integer(sequence,0,2**63-1);integer(head,0,2**63-1)
        require(sequence==s['stock_seq'] and head==s['cursor'],'stock_watermark_conflict')
    else:require(after=='','missing_stock_watermark')
    held=select(holds.c.ean,func.sum(holds.c.quantity).label('held')).group_by(holds.c.ean).subquery()
    query=select(stock.c.ean,stock.c.version,stock.c.quantity,stock.c.received_at,stock.c.withdrawn,func.coalesce(held.c.held,0).label('held')).outerjoin(held,held.c.ean==stock.c.ean).order_by(stock.c.ean).limit(limit+1)
    if after:query=query.where(stock.c.ean>after)
    rows=[dict(v) for v in c.execute(query).mappings()];more=len(rows)>limit;rows=rows[:limit]
    for v in rows:v['available_before_freshness_check']=0 if v['withdrawn'] else max(0,v['quantity']-v['held'])
    return {'epoch':s['epoch'],'sequence':s['stock_seq'],'head':s['cursor'],'last_batch_digest':s['stock_digest'],'items':rows,'next_after':rows[-1]['ean'] if more else None}
