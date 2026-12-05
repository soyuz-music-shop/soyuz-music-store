"""Buyer-owned history and pre-payment cancellation (A6 candidate)."""
from sqlalchemy import select, and_, or_
from app import shadow_protocol as p


def public_order(o):
    return dict(order_id=o['id'], state=o['state'], created_at=o['created_at'],
                cancel_requested=bool(o['cancel_requested']),
                can_cancel=o['state'] in ('pending_inventory','inventory_confirmed') and not o['cancel_requested'],
                currency='RUB', total_minor=sum(x['quantity']*x['unit_price_minor'] for x in o['lines']), lines=o['lines'])


def history(c, aid, after=None, limit=20):
    aid=p.ident(str(aid)); p.integer(limit,1,50)
    t=p.orders.c
    q=select(p.orders).where(t.account_id==aid)
    if after is not None:
        anchor=p.row(c,q.where(t.id==p.ident(after)))
        p.require(anchor is not None,'unknown_order')
        q=q.where(or_(t.created_at<anchor['created_at'],and_(t.created_at==anchor['created_at'],t.id<anchor['id'])))
    rows=c.execute(q.order_by(t.created_at.desc(),t.id.desc()).limit(limit+1)).mappings().all()
    return {'ok':True,'orders':[public_order(o) for o in rows[:limit]],'next_after':rows[limit-1]['id'] if len(rows)>limit else None}


def cancel(c,aid,oid):
    aid=p.ident(str(aid));oid=p.ident(oid)
    p.lock(c)
    q=select(p.orders).where(p.orders.c.id==oid,p.orders.c.account_id==aid)
    o=p.row(c,q);p.require(o is not None,'unknown_order')
    # No payment/fulfilment integration yet. A7 must add payment-state guard.
    if o['state']!='inventory_rejected':p.advance_lifecycle(c,oid,'cancelled')
    return {'ok':True,'order':public_order(p.row(c,q))}
