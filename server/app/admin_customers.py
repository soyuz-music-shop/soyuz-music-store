"""M422A: bounded owner-facing customer projection. Caller supplies read-only transaction.
Never log input searches or returned records. HTTP authorization is a separate stage.
"""
import uuid
from sqlalchemy import text

FIELDS='a.id,a.display_name,a.email,a.phone,a.email_verified_at,a.phone_verified_at,a.created_at,a.updated_at,a.disabled_at'
STATUS="CASE WHEN a.disabled_at IS NOT NULL THEN 'blocked' WHEN a.email_verified_at IS NULL THEN 'pending' ELSE 'active' END"
STATS="""(SELECT count(*) FROM store.customer_cart_items x WHERE x.account_id=a.id) AS cart_lines,
(SELECT coalesce(sum(x.quantity),0) FROM store.customer_cart_items x WHERE x.account_id=a.id) AS cart_units,
(SELECT count(*) FROM store.customer_favorite_items x WHERE x.account_id=a.id) AS favorites,
(SELECT count(*) FROM store.customer_waitlist_items x WHERE x.account_id=a.id) AS waitlist,
(SELECT count(*) FROM store.customer_notifications x WHERE x.account_id=a.id AND x.read_at IS NULL) AS unread_notifications,
(SELECT max(x.last_seen_at) FROM store.customer_sessions x WHERE x.account_id=a.id) AS last_seen_at"""
SORTS={'new':'a.created_at DESC,a.id','old':'a.created_at ASC,a.id','name':'lower(a.display_name),a.id'}

def args(q='',status='all',sort='new',limit=50,offset=0):
    if type(q) is not str or len(q)>160 or any(ord(x)<32 or ord(x)==127 for x in q): raise ValueError('invalid_search')
    if type(status) is not str or status not in ('all','active','pending','blocked'): raise ValueError('invalid_status')
    if type(sort) is not str or sort not in SORTS: raise ValueError('invalid_sort')
    if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=100000: raise ValueError('invalid_page')
    return dict(q=q.strip(),status=status,sort=sort,limit=limit,offset=offset)

def query(q='',status='all',sort='new',limit=50,offset=0):
    p=args(q,status,sort,limit,offset)
    base=" FROM store.customer_accounts a WHERE (:status='all' OR ("+STATUS+")=:status) AND (:q='' OR strpos(lower(a.display_name),lower(:q))>0 OR strpos(lower(a.email),lower(:q))>0 OR strpos(coalesce(a.phone,''),:q)>0)"
    return ('SELECT count(*)'+base,'SELECT '+FIELDS+','+STATUS+' AS status'+base+' ORDER BY '+SORTS[p.pop('sort')]+' LIMIT :limit OFFSET :offset',p)

def customers(c,**kwargs):
    count,select,p=query(**kwargs)
    total=c.execute(text(count),{k:p[k] for k in ('q','status')}).scalar_one()
    items=[dict(r) for r in c.execute(text(select),p).mappings()]
    return {'total':total,'items':items,'limit':p['limit'],'offset':p['offset']}

def detail(c,account_id):
    if type(account_id) is not str: raise ValueError('invalid_id')
    try: aid=uuid.UUID(account_id)
    except (ValueError,TypeError): raise ValueError('invalid_id') from None
    if str(aid)!=account_id: raise ValueError('invalid_id')
    row=c.execute(text('SELECT '+FIELDS+','+STATUS+' AS status,'+STATS+",n.enabled AS newsletter_enabled,n.scope AS newsletter_scope,n.artist_key AS newsletter_artist FROM store.customer_accounts a LEFT JOIN store.customer_newsletter_preferences n ON n.account_id=a.id WHERE a.id=:id"),{'id':aid}).mappings().one_or_none()
    if row is None:return None
    result=dict(row)
    # Never present pre-commerce as a confirmed zero order history.
    result['orders']={'availability':'not_integrated','total':None,'purchased':None,'cancelled':None,'refused':None,'returned':None,'gross_minor':None,'paid_minor':None,'refunded_minor':None,'currency':'RUB'}
    return result
