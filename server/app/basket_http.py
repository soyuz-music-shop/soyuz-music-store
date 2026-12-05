"""M354 candidate: authenticated basket HTTP API. No checkout or stock writes."""
import hashlib,hmac,json,uuid
from fastapi import APIRouter,Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from app import basket_service as b
from app import account_service as auth
from app import checkout_service as checkout, shadow_protocol as protocol, customer_orders as orders
from app.auth_security import SESSION_COOKIE,csrf_matches

MAX_BODY=512*1024
MAX_RECEIPTS=4096

class Reject(Exception):
    def __init__(self,status,reason): self.status=status;self.reason=reason

def response(data,status=200):
    return JSONResponse(data,status_code=status,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'})

def unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result: raise ValueError('duplicate key')
        result[key]=value
    return result

def reject_constant(value): raise ValueError('invalid JSON constant')

async def payload(req,origin,fields):
    if req.headers.get('origin')!=origin: raise Reject(403,'forbidden')
    if req.headers.get('content-type','').split(';',1)[0].strip().lower()!='application/json': raise Reject(415,'unsupported_media')
    body=bytearray()
    async for chunk in req.stream():
        if len(body)+len(chunk)>MAX_BODY: raise Reject(413,'request_too_large')
        body.extend(chunk)
    try:
        d=json.loads(body.decode('utf-8'),object_pairs_hook=unique_pairs,parse_constant=reject_constant)
    except (ValueError,RecursionError): raise Reject(400,'invalid_request') from None
    if not isinstance(d,dict) or set(d)!=set(fields): raise Reject(400,'invalid_request')
    return d

def merge_once(c,aid,d):
    if not isinstance(d['merge_id'],str): raise b.BasketError('invalid_merge_id')
    try: mid=uuid.UUID(d['merge_id'])
    except ValueError: raise b.BasketError('invalid_merge_id') from None
    if mid.version!=4 or str(mid)!=d['merge_id']: raise b.BasketError('invalid_merge_id')
    # Validate canonical JSON encoding and bind ID to exact payload, not current cart state.
    raw=json.dumps({'cart':d['cart'],'favorites':d['favorites']},sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')
    digest=hashlib.sha256(raw).hexdigest()
    b._lock(c,aid)
    old=b.q(c,'SELECT payload_digest,skipped FROM store.customer_basket_merge_receipts WHERE account_id=:a AND merge_id=:m',a=aid,m=mid).mappings().one_or_none()
    if old:
        if not hmac.compare_digest(old['payload_digest'],digest): raise b.BasketError('merge_id_conflict')
        return {'replayed':True,'skipped':old['skipped']}
    if b.q(c,'SELECT count(*) FROM store.customer_basket_merge_receipts WHERE account_id=:a',a=aid).scalar_one()>=MAX_RECEIPTS: raise b.BasketError('merge_receipt_limit')
    skipped=b.merge_guest(c,aid,d['cart'],d['favorites'])
    b.q(c,'INSERT INTO store.customer_basket_merge_receipts(account_id,merge_id,payload_digest,skipped) VALUES (:a,:m,:d,CAST(:s AS jsonb))',a=aid,m=mid,d=digest,s=json.dumps(skipped,ensure_ascii=False))
    return {'replayed':False,'skipped':skipped}

def create_router(db,origin,rate_key):
    if origin!='https://shop.soyuz-music.ru' or not isinstance(rate_key,bytes) or len(rate_key)<32: raise ValueError('configuration')
    router=APIRouter(prefix='/api/v1/basket')
    def authorize(req,mutate):
        raw=req.cookies.get(SESSION_COOKIE);csrf=req.headers.get('x-csrf-token')
        with db.begin() as c:
            s=auth.session(c,raw)
            if not s: raise Reject(401,'unauthenticated')
            if mutate and not csrf_matches(csrf,s['csrf_digest']): raise Reject(403,'forbidden')
            aid=s['id']
            # Independent namespace; existing mail/auth contract remains unchanged.
            key=hmac.new(rate_key,('basket-v1\0'+('write' if mutate else 'read')+'\0'+str(aid)).encode(),hashlib.sha256).hexdigest()
            n=b.q(c,'''INSERT INTO store.customer_auth_rate_limits(bucket_digest,attempts,window_until)
              VALUES (:d,1,now()+interval '60 seconds') ON CONFLICT(bucket_digest) DO UPDATE SET
              attempts=CASE WHEN customer_auth_rate_limits.window_until<=now() THEN 1 ELSE least(customer_auth_rate_limits.attempts+1,1000000) END,
              window_until=CASE WHEN customer_auth_rate_limits.window_until<=now() THEN now()+interval '60 seconds' ELSE customer_auth_rate_limits.window_until END RETURNING attempts''',d=key).scalar_one()
        if n>(60 if mutate else 120): raise Reject(429,'too_many_requests')
        return raw,csrf,aid
    def work(req,kind,d):
        raw,csrf,aid=authorize(req,kind not in ('view','orders'))
        with db.begin() as c:
            extra={}
            if kind in ('view','orders'):
                s=auth.session(c,raw)
                if not s or s['id']!=aid: raise Reject(401,'unauthenticated')
                if kind=='orders': return orders.history(c,aid,req.query_params.get('after'),20)
            else:
                if b.actor(c,raw,csrf)!=aid: raise Reject(403,'forbidden')
                if kind=='cart': b.set_cart(c,aid,d['ean'],d['quantity'])
                elif kind=='favorite': b.set_favorite(c,aid,d['ean'],d['enabled'])
                elif kind=='merge': extra=merge_once(c,aid,d)
                elif kind=='checkout': return checkout.checkout(c,aid,d['checkout_key'],d['lines'])
                elif kind=='cancel': return orders.cancel(c,aid,d['order_id'])
            return {'ok':True,**b.view(c,aid),**extra}
    async def dispatch(req,kind,fields=None):
        try:
            d=await payload(req,origin,fields) if fields is not None else None
            return response(await run_in_threadpool(work,req,kind,d))
        except Reject as e: return response({'ok':False,'error':e.reason},e.status)
        except protocol.Reject as e:
            reason=str(e); status=404 if reason=='unknown_order' else 409 if reason in ('invalid_transition','checkout_disabled','checkout_conflict','cart_or_price_conflict','product_unavailable','price_unavailable','stale_stock','stock_withdrawn','insufficient_stock','invalid_cart_size') else 503 if reason=='not_initialized' else 400
            return response({'ok':False,'error':reason},status)
        except b.BasketError as e:
            reason=str(e);status=403 if reason=='forbidden' else 404 if reason=='unknown_product' else 409 if reason in ('insufficient_snapshot_stock','price_unavailable','cart_limit','favorite_limit','merge_id_conflict','merge_receipt_limit') else 400
            return response({'ok':False,'error':reason},status)
        except (ValueError,RecursionError): return response({'ok':False,'error':'invalid_request'},400)
        except SQLAlchemyError: return response({'ok':False,'error':'unavailable'},503)
    @router.get('')
    async def view(req:Request): return await dispatch(req,'view')
    @router.post('/cart')
    async def cart(req:Request): return await dispatch(req,'cart',('ean','quantity'))
    @router.post('/favorite')
    async def favorite(req:Request): return await dispatch(req,'favorite',('ean','enabled'))
    @router.post('/merge')
    async def merge(req:Request): return await dispatch(req,'merge',('merge_id','cart','favorites'))
    @router.post('/checkout')
    async def place_order(req:Request): return await dispatch(req,'checkout',('checkout_key','lines'))
    @router.get('/orders')
    async def order_history(req:Request): return await dispatch(req,'orders')
    @router.post('/orders/cancel')
    async def cancel_order(req:Request): return await dispatch(req,'cancel',('order_id',))
    return router
