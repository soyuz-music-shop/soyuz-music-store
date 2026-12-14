"""Read-only DELTA restock baseline / dispatch check; no notification sending."""
from sqlalchemy import text
from app.stock_delta_safety import display_mode,stock_fresh

def bridge(c):
    return c.execute(text('SELECT epoch,enabled FROM store.shadow_bridge_control_v1 WHERE id=1')).mappings().one_or_none()

def notice_baseline(c,epoch,old,version,clock):
    s=bridge(c)
    if not s or s['epoch']!=epoch:return False
    mode=display_mode(c)
    if mode is not None and version!=old['version']+1:return False
    return stock_fresh(c,s,old['received_at'],clock)

def mail_stock_fresh(c,st,clock):
    return stock_fresh(c,bridge(c),st['received_at'],clock)


def fanout_action(c,event,clock):
    """DELTA inbox fanout: defer on stale proof; drop obsolete notices.
    Legacy mode retains original fanout policy. No inventory mutation.
    Caller holds the event lock; no additional account/bridge lock acquired.
    """
    from datetime import datetime,timezone
    if display_mode(c) is None:return 'ok'
    at=event['occurred_at']
    if isinstance(at,str):at=datetime.fromisoformat(at)
    if not isinstance(at,datetime) or at.tzinfo is None:return 'defer'
    age=clock-int(at.timestamp())
    if age>3600:return 'drop'
    if age<0:return 'defer'
    s=bridge(c)
    row=c.execute(text('SELECT quantity,withdrawn,received_at FROM store.shadow_bridge_stock_v1 WHERE ean=:e'),{'e':event['ean']}).mappings().one_or_none()
    if not row:
        return 'drop' if stock_fresh(c,s,0,clock) else 'defer'
    if not stock_fresh(c,s,row['received_at'],clock):return 'defer'
    if row['withdrawn'] or row['quantity']<=0:return 'drop'
    if not c.execute(text('SELECT 1 FROM store.catalog_effective_v1 WHERE ean=:e'),{'e':event['ean']}).scalar_one_or_none():return 'drop'
    held=c.execute(text('SELECT coalesce(sum(quantity),0) FROM store.shadow_bridge_holds_v1 WHERE ean=:e'),{'e':event['ean']}).scalar_one()
    return 'ok' if row['quantity']>held else 'drop'
