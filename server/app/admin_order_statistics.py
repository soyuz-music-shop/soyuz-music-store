"""Read-only A6 statistics. Current state of orders created in UTC period, not cash flow."""
from datetime import date, datetime, time, timedelta, timezone
from app import shadow_protocol as protocol

STATES=('pending_inventory','inventory_confirmed','inventory_rejected','cancelled','handed_off','return_requested')
MAX_ORDERS=10000

class StatisticsError(Exception):
    pass

def boundary(value, end=False):
    if value=='': return None
    if type(value) is not str: raise ValueError('invalid_date')
    d=date.fromisoformat(value)
    if d.isoformat()!=value or not 2000<=d.year<=2099: raise ValueError('invalid_date')
    if end: d+=timedelta(days=1)
    return int(datetime.combine(d,time.min,timezone.utc).timestamp())

def filters(payload, individual=False):
    if set(payload)!=({'op','from','to','state','id'} if individual else {'op','from','to','state'}): raise ValueError('invalid_request')
    lo,hi=boundary(payload['from']),boundary(payload['to'],True)
    if lo is not None and hi is not None and lo>=hi: raise ValueError('invalid_period')
    state=payload['state']
    if state not in ('all',*STATES): raise ValueError('invalid_state')
    try: aid=protocol.ident(payload['id']) if individual else None
    except protocol.Reject: raise ValueError('invalid_id') from None
    return lo,hi,state,aid

def empty(): return {'orders':0,'units':0,'amount_minor':0}

def report(c, payload, individual=False):
    lo,hi,state,aid=filters(payload,individual)
    where=[]; args=[]
    for value,clause in ((lo,'created_at >= %s'),(hi,'created_at < %s'),(aid,'account_id = %s'),(None if state=='all' else state,'state = %s')):
        if value is not None: where.append(clause);args.append(value)
    sql='SELECT state, lines, cancel_requested FROM store.shadow_bridge_orders_v1'+(' WHERE '+' AND '.join(where) if where else '')+' LIMIT %s'
    args.append(MAX_ORDERS+1)
    totals=empty(); buckets={s:empty() for s in STATES}; cancellation_pending=0
    # Server cursor bounds transfer and memory. One statement = one consistent snapshot.
    with c.cursor(name='soyuz_order_statistics_v1') as cur:
        cur.execute(sql,tuple(args))
        while batch:=cur.fetchmany(128):
            for row in batch:
                if totals['orders']>=MAX_ORDERS: raise StatisticsError('period_too_large')
                try:
                    lines=protocol.canonical_lines(row['lines']); bucket=buckets[row['state']]
                    if type(row['cancel_requested']) is not bool: raise ValueError('invalid_flag')
                except (protocol.Reject,KeyError,TypeError,ValueError): raise StatisticsError('invalid_order_data') from None
                units=sum(x['quantity'] for x in lines); amount=sum(x['quantity']*x['unit_price_minor'] for x in lines)
                for target in (totals,bucket):
                    target['orders']+=1;target['units']+=units;target['amount_minor']+=amount
                if row['state']=='pending_inventory' and row['cancel_requested']: cancellation_pending+=1
    # JSON strings preserve exact kopecks beyond JavaScript Number safe integers.
    for b in (totals,*buckets.values()): b['amount_minor']=str(b['amount_minor'])
    return {'currency':'RUB','basis':'created_at_utc_current_state','total':totals,'by_state':buckets,'pending_cancel_requests':cancellation_pending,'paid_minor':None,'refunded_minor':None,'redeemed_orders':None,'returned_orders':None}
