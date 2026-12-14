"""Cancel an unapplied immutable DELTA request by consuming its sequence.
Caller owns authenticated, epoch-bound singleton lock and transaction.
No quantity, reserve, received_at or notification changes.
"""
import hashlib,json,re
from sqlalchemy import update
from app import shadow_protocol as p
from app import stock_delta_display as display
CAPABILITY='stock_delta_fence_v1'

def valid_digest(v):
    return type(v) is str and re.fullmatch('[a-f0-9]{64}',v) is not None

def fence_digest(data):
    return hashlib.sha256(json.dumps({'contract':CAPABILITY,**data},sort_keys=True,separators=(',',':')).encode()).hexdigest()

def cancel(c,s,data):
    p.require(type(data) is dict and set(data)=={'epoch','sequence','previous_digest','pending_digest'},'invalid_fence')
    p.check_epoch(s,data['epoch']);p.require(display.mode(c,s) is not None,'delta_display_disabled')
    seq=p.integer(data['sequence'],1,2**63-1)
    prev=data['previous_digest'];pending=data['pending_digest'];d=fence_digest(data)
    p.require((prev is None if seq==1 else valid_digest(prev)) and valid_digest(pending),'invalid_fence_digest')
    if s['stock_seq']==seq:
        p.require(s['stock_digest'] in (pending,d),'fence_watermark_conflict')
        return {'ok':True,'outcome':'applied' if s['stock_digest']==pending else 'cancelled'}
    p.require(s['stock_seq']==seq-1 and s['stock_digest']==prev,'fence_watermark_conflict')
    c.execute(update(p.control).where(p.control.c.id==1).values(stock_seq=seq,stock_digest=d))
    return {'ok':True,'outcome':'cancelled'}
