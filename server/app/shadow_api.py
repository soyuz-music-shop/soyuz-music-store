"""Integration-only API factory; mount only on a verified private listener.
No public checkout endpoint or outbound Shadow client is defined here.
"""
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
import json
from app import shadow_protocol as p
from app import shadow_catalog, stock_delta_display as display, stock_delta_fence as fence

def create_router(engine, *, restock_capture=None):
    r=APIRouter(prefix='/api/v1/integrations/shadow')
    def reply(data,status=200):return JSONResponse(data,status_code=status,headers={'Cache-Control':'no-store'})
    def token(req):
        h=req.headers.getlist('authorization');return h[0][7:] if len(h)==1 and h[0].startswith('Bearer ') else None
    async def dispatch(req,op):
        try:
            if req.method=='POST':
                p.require(req.headers.get('content-type','').split(';')[0]=='application/json','invalid_request')
                parts=[];n=0
                async for chunk in req.stream():
                    n+=len(chunk);p.require(n<=262144,'payload_too_large');parts.append(chunk)
                data=json.loads(b''.join(parts));p.require(type(data) is dict,'invalid_request')
            else:data=None
            def work():
                with engine.begin() as c:
                    s=p.authorize(c,token(req))
                    if op=='health':
                        p.require(not req.query_params,'invalid_query')
                        return {'contract':1,'epoch':s['epoch'],'checkout_enabled':s['checkout_enabled'],'capabilities':['orders_changes','stock_snapshot','orders_decisions','orders_reconcile','stock_state','stock_historical_replay','stock_withdrawal_v1','catalog_identity_v1','catalog_projection_v1']+([display.CAPABILITY,fence.CAPABILITY,'stock_delta_restock_v1'] if display.mode(c,s) is not None else [])}
                    if op=='projection':
                        p.require(not req.query_params,'invalid_query')
                        return shadow_catalog.projection(c,s)
                    if op=='catalog':
                        p.require(not req.query_params,'invalid_query')
                        return shadow_catalog.snapshot(c,s)
                    if op in ('reconcile','stock_state'):
                        q=req.query_params;keys=set(q);required={'after','limit'};allowed=required|({'head','epoch'} if op=='reconcile' else {'head','sequence','epoch'})
                        p.require(required<=keys<=allowed and len(q.multi_items())==len(keys),'invalid_query')
                        head=int(q['head']) if 'head' in q else None
                        p.require(('epoch' in q)==(head is not None),'missing_epoch')
                        if 'epoch' in q:p.check_epoch(s,q['epoch'])
                        if op=='reconcile':return p.reconcile_orders(c,s,q['after'],int(q['limit']),head)
                        sequence=int(q['sequence']) if 'sequence' in q else None
                        return p.stock_state(c,s,q['after'],int(q['limit']),sequence,head)
                    if op=='changes':
                        p.require(set(req.query_params)=={'after','limit'} and len(req.query_params.multi_items())==2,'invalid_query')
                        return p.changes(c,s,int(req.query_params['after']),int(req.query_params['limit']))
                    p.require(not req.query_params,'invalid_query')
                    if op=='fence':return fence.cancel(c,s,data)
                    if op=='verified':return display.verify(c,s,data)
                    if op=='stock':
                        p.require(set(data) in ({'epoch','items','sequence','issued_at'},{'epoch','items','sequence','issued_at','historical'}),'invalid_request');return p.apply_stock(c,s,restock_capture=restock_capture,**data)
                    p.require(set(data)=={'epoch','order_id','revision','result','versions'},'invalid_request');return p.decide(c,s,**data)
            return reply(await run_in_threadpool(work))
        except p.Reject as e:
            reason=str(e);return reply({'error':reason},401 if reason=='unauthorized' else 409 if reason.endswith(('conflict','mismatch')) else 400)
        except (ValueError,TypeError,RecursionError):return reply({'error':'invalid_request'},400)
        except SQLAlchemyError:return reply({'error':'unavailable'},503)
    @r.get('/health')
    async def health(req:Request):return await dispatch(req,'health')
    @r.get('/catalog/projection/v1')
    async def projection(req:Request):return await dispatch(req,'projection')
    @r.get('/catalog/identity')
    async def catalog(req:Request):return await dispatch(req,'catalog')
    @r.get('/orders/changes')
    async def changes(req:Request):return await dispatch(req,'changes')
    @r.post('/stock/fence/v1')
    async def cancel_pending(req:Request):return await dispatch(req,'fence')
    @r.post('/stock/verified/v1')
    async def verified(req:Request):return await dispatch(req,'verified')
    @r.post('/stock/snapshot')
    async def stock(req:Request):return await dispatch(req,'stock')
    @r.post('/orders/decisions')
    async def decisions(req:Request):return await dispatch(req,'decisions')
    @r.get('/orders/reconcile')
    async def reconcile(req:Request):return await dispatch(req,'reconcile')
    @r.get('/stock/state')
    async def stock_state(req:Request):return await dispatch(req,'stock_state')
    return r
