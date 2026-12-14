"""Display-only verification receipt. Caller holds existing bridge singleton lock.
Never updates stock versions, per-EAN received_at, holds or order authority.
"""
from sqlalchemy import text
from app import shadow_protocol as p

CAPABILITY='stock_display_delta_v1'

def mode(c,s):
    return c.execute(text('SELECT epoch,activated_at,verified_at FROM store.shadow_delta_display_v1 WHERE id=1 AND epoch=:e'),{'e':s['epoch']}).mappings().one_or_none()

def verify(c,s,data,*,clock=None):
    p.require(set(data)=={'epoch','sequence','digest','head','verified_at'},'invalid_verification')
    p.check_epoch(s,data['epoch'])
    p.integer(data['sequence'],0,2**63-1);p.integer(data['head'],0,2**63-1)
    t=p.now() if clock is None else clock
    at=p.integer(data['verified_at'],0,2**63-1)
    p.require(0<=t-at<=120,'verification_stale')
    p.require(data['sequence']==s['stock_seq'] and data['digest']==s['stock_digest'] and data['head']==s['cursor'],'verification_watermark_conflict')
    old=mode(c,s);p.require(old is not None,'delta_display_disabled')
    p.require(at>=old['activated_at'] and (old['verified_at'] is None or at>=old['verified_at']),'verification_clock_conflict')
    c.execute(text('UPDATE store.shadow_delta_display_v1 SET verified_at=:a WHERE id=1 AND epoch=:e'),{'a':at,'e':s['epoch']})
    return {'ok':True,'verified_at':at}
