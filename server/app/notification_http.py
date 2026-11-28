"""M360 preferences HTTP API; no dispatch or sending."""
import hashlib,hmac
from fastapi import APIRouter,Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from app import basket_service as b, notification_service as n, account_service as auth
from app.basket_http import Reject,response,payload
from app.auth_security import SESSION_COOKIE,csrf_matches

def create_router(db,origin,rate_key):
    if origin!='https://shop.soyuz-music.ru' or not isinstance(rate_key,bytes) or len(rate_key)<32: raise ValueError('configuration')
    router=APIRouter(prefix='/api/v1/notifications')
    def authorize(req,mutate):
        raw=req.cookies.get(SESSION_COOKIE);csrf=req.headers.get('x-csrf-token')
        with db.begin() as c:
            s=auth.session(c,raw)
            if not s: raise Reject(401,'unauthenticated')
            if mutate and not csrf_matches(csrf,s['csrf_digest']): raise Reject(403,'forbidden')
            aid=s['id']
            # Independent namespace; existing mail/auth contract remains unchanged.
            key=hmac.new(rate_key,('notification-preferences-v1\0'+('write' if mutate else 'read')+'\0'+str(aid)).encode(),hashlib.sha256).hexdigest()
            n=b.q(c,'''INSERT INTO store.customer_auth_rate_limits(bucket_digest,attempts,window_until)
              VALUES (:d,1,now()+interval '60 seconds') ON CONFLICT(bucket_digest) DO UPDATE SET
              attempts=CASE WHEN customer_auth_rate_limits.window_until<=now() THEN 1 ELSE least(customer_auth_rate_limits.attempts+1,1000000) END,
              window_until=CASE WHEN customer_auth_rate_limits.window_until<=now() THEN now()+interval '60 seconds' ELSE customer_auth_rate_limits.window_until END RETURNING attempts''',d=key).scalar_one()
        if n>(60 if mutate else 120): raise Reject(429,'too_many_requests')
        return raw,csrf,aid
    def work(req,kind,d):
        raw,csrf,aid=authorize(req,kind!='view')
        with db.begin() as c:
            if kind=='view':
                s=auth.session(c,raw)
                if not s or s['id']!=aid: raise Reject(401,'unauthenticated')
            else:
                if b.actor(c,raw,csrf)!=aid: raise Reject(403,'forbidden')
                if kind=='waitlist': n.set_waitlist(c,aid,d['ean'],d['enabled'],d['email_enabled'])
                elif kind=='newsletter': n.set_newsletter(c,aid,d['enabled'],d['scope'],d['artist_key'])
            return {'ok':True,**n.view(c,aid)}
    async def dispatch(req,kind,fields=None):
        try:
            d=await payload(req,origin,fields) if fields is not None else None
            return response(await run_in_threadpool(work,req,kind,d))
        except Reject as e: return response({'ok':False,'error':e.reason},e.status)
        except (b.BasketError,n.PreferenceError) as e:
            reason=str(e);status=403 if reason=='forbidden' else 404 if reason in ('unknown_product','unknown_artist') else 409 if reason in ('stock_unknown','already_in_stock','waitlist_limit') else 400
            return response({'ok':False,'error':reason},status)
        except (ValueError,RecursionError): return response({'ok':False,'error':'invalid_request'},400)
        except SQLAlchemyError: return response({'ok':False,'error':'unavailable'},503)
    @router.get('')
    async def view(req:Request): return await dispatch(req,'view')
    @router.post('/waitlist')
    async def waitlist(req:Request): return await dispatch(req,'waitlist',('ean','enabled','email_enabled'))
    @router.post('/newsletter')
    async def newsletter(req:Request): return await dispatch(req,'newsletter',('enabled','scope','artist_key'))
    return router
