"""M397 isolated candidate. Not mounted in production. Requires raw ASGI peer."""
import datetime as dt
import base64, hashlib, hmac, json, secrets, uuid
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from app.admin_policy import client_ip, allowed, networks, totp_step, unseal, seal, recovery_digest
from app.admin_qr import enrollment_qr
from app import admin_management as management
from app.auth_security import normalize_email, verify_password, hash_admin_password as hash_password, new_token, token_digest, csrf_matches, AuthBusy

COOKIE='__Host-soyuz-admin-session'
ORIGIN='https://shop.soyuz-music.ru'
class Denied(Exception):
    def __init__(self,status,reason): self.status=status; self.reason=reason

def require(ok,status=403,reason='forbidden'):
    if not ok: raise Denied(status,reason)

def audit(c,actor,event,revision=None):
    c.execute('INSERT INTO admin.audit(id,actor,event,revision) VALUES (%s,%s,%s,%s)',(uuid.uuid4(),actor,event,revision))

def dbnow(c): return c.execute('SELECT clock_timestamp() AS now').fetchone()['now']

def read_policy(c, lock=False):
    p=c.execute('SELECT * FROM admin.ip_policy WHERE singleton'+(' FOR UPDATE' if lock else '')).fetchone()
    require(p is not None,503,'unavailable'); return p

def effective(p,now):
    if p['pending_until'] is not None and p['pending_until']>now:
        return p['pending_enabled'],p['pending_entries'],p['pending_id']
    return p['enabled'],p['entries'],None

def permits(ip,p,now):
    enabled,entries,_=effective(p,now)
    converted=[]
    for e in entries:
        until=e['until']; t=dt.datetime.fromisoformat(until) if until is not None else None
        converted.append({'network':e['network'],'until':t})
    return allowed(ip,enabled,converted,now)

def validate_entries(value,now):
    require(isinstance(value,list) and 1<=len(value)<=128,400,'invalid_policy')
    out=[]; seen=set()
    for e in value:
        require(isinstance(e,dict) and set(e)=={'network','until'},400,'invalid_policy')
        n=networks([e['network']])[0]; require(n not in seen,400,'invalid_policy');seen.add(n)
        until=e['until']
        if until is not None:
            require(isinstance(until,str),400,'invalid_policy'); t=dt.datetime.fromisoformat(until)
            require(t.tzinfo is not None and now<t<=now+dt.timedelta(days=30),400,'invalid_policy');until=t.astimezone(dt.timezone.utc).isoformat()
        out.append({'network':n,'until':until})
    require(any(e['until'] is None for e in out),400,'permanent_entry_required'); return out

def create_app(dsn,key,rate_key,trusted):
    assert len(key)==32 and len(rate_key)==32 and key!=rate_key and trusted
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    dummy=hash_password(secrets.token_urlsafe(32))
    def csrf_for(token):
        return base64.urlsafe_b64encode(hmac.digest(rate_key,b"admin-csrf-v1:"+token.encode("ascii"),"sha256")).decode().rstrip("=")
    def response(data,status=200): return JSONResponse(data,status_code=status,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'})
    def db(): return psycopg.connect(dsn,row_factory=dict_row,connect_timeout=3,options='-c statement_timeout=5000 -c lock_timeout=3000')
    def check_ip(request,c):
        try: ip=client_ip(request.scope['client'][0],request.scope['headers'],trusted)
        except (ValueError,TypeError,KeyError,IndexError,UnicodeError): raise Denied(403,'forbidden')
        require(permits(ip,read_policy(c),dbnow(c))); return ip
    def limit(kind,ident,maximum):
        bucket=hmac.new(rate_key,(kind+'\0'+ident).encode(),hashlib.sha256).hexdigest()
        with db() as c:
            row=c.execute("INSERT INTO admin.rate_limits(bucket,attempts,until_at) VALUES (%s,1,clock_timestamp()+interval '60 seconds') ON CONFLICT(bucket) DO UPDATE SET attempts=CASE WHEN admin.rate_limits.until_at<=clock_timestamp() THEN 1 ELSE LEAST(admin.rate_limits.attempts+1,1000000) END,until_at=CASE WHEN admin.rate_limits.until_at<=clock_timestamp() THEN clock_timestamp()+interval '60 seconds' ELSE admin.rate_limits.until_at END RETURNING attempts",(bucket,)).fetchone()
        require(row['attempts']<=maximum,429,'rate_limited')
    def session(r,c,mutate=False,fresh=False,allow_pending=False):
        try: digest=token_digest(r.cookies.get(COOKIE))
        except ValueError: raise Denied(401,'unauthenticated')
        s=c.execute('SELECT s.*,a.role,a.enabled,a.permissions,a.must_change_password,a.mfa_cipher IS NOT NULL AS mfa_enabled FROM admin.sessions s JOIN admin.accounts a ON a.id=s.account_id WHERE s.digest=%s AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND a.enabled FOR UPDATE OF s,a',(digest,)).fetchone()
        require(s and s['role'] in ('owner','administrator'),401,'unauthenticated')
        require(allow_pending or not s['must_change_password'],403,'password_change_required')
        if mutate: require(csrf_matches(r.headers.get('x-csrf-token'),s['csrf_digest']))
        if fresh: require(s['strong_at'] is not None and s['strong_method']==('totp' if s['mfa_enabled'] else 'password') and dbnow(c)-s['strong_at']<=dt.timedelta(minutes=5),403,'fresh_auth_required')
        return s
    async def payload(r, maximum=32768):
        require(r.headers.get('origin')==ORIGIN)
        require(r.headers.get('content-type','').split(';')[0].strip().lower()=='application/json',415,'json_required')
        buf=bytearray()
        async for part in r.stream():
            buf.extend(part);require(len(buf)<=maximum,413,'body_too_large')
        try: p=json.loads(buf)
        except (ValueError,UnicodeError): raise Denied(400,'invalid_json')
        require(isinstance(p,dict),400,'invalid_json'); return p
    @app.middleware('http')
    async def gate(r,call_next):
        try:
            with db() as c: ip=check_ip(r,c)
            r.state.admin_ip=ip
            return await call_next(r)
        except Denied as e: return response({'error':e.reason},e.status)
        except (psycopg.Error,ValueError,KeyError,TypeError): return response({'error':'unavailable'},503)
    @app.exception_handler(Denied)
    async def rejected(r,e): return response({'error':e.reason},e.status)
    @app.exception_handler(psycopg.Error)
    async def unavailable(r,e): return response({'error':'unavailable'},503)
    @app.exception_handler(AuthBusy)
    async def busy(r,e): return response({'error':'unavailable'},503)
    def issue(c,aid,now,method):
        token=new_token();csrf=csrf_for(token)
        strong=now if method in ('password','totp') else None
        c.execute('INSERT INTO admin.sessions(digest,account_id,csrf_digest,expires_at,mfa_at,strong_at,strong_method) VALUES (%s,%s,%s,%s,%s,%s,%s)',(token_digest(token),aid,token_digest(csrf),now+dt.timedelta(hours=8),now if method=='totp' else now-dt.timedelta(days=1),strong,method))
        return token,csrf
    def cookie_response(token,csrf,extra=None):
        out=response({'csrf':csrf,**(extra or {})});out.set_cookie(COOKIE,token,secure=True,httponly=True,samesite='strict',path='/');return out
    def verify_totp(c,a,code,now):
        step=totp_step(unseal(key,a['mfa_cipher'],a['id']),code,now.timestamp(),a['last_totp_step'])
        require(step is not None,401,'invalid_credentials')
        c.execute('UPDATE admin.accounts SET last_totp_step=%s WHERE id=%s',(step,a['id']))
    def account(c,s):
        return c.execute('SELECT * FROM admin.accounts WHERE id=%s FOR UPDATE',(s['account_id'],)).fetchone()
    def secure_session(r,c,fresh=True):
        s=session(r,c,True,fresh)
        require(permits(r.state.admin_ip,read_policy(c,True),dbnow(c)))
        return s
    def rotate(c,aid,now,method):
        c.execute('UPDATE admin.sessions SET revoked_at=clock_timestamp() WHERE account_id=%s AND revoked_at IS NULL',(aid,))
        return issue(c,aid,now,method)
    def new_codes(c,aid):
        c.execute('DELETE FROM admin.recovery_codes WHERE account_id=%s',(aid,))
        codes=[secrets.token_hex(16) for _ in range(10)]
        for code in codes:c.execute('INSERT INTO admin.recovery_codes(digest,account_id) VALUES (%s,%s)',(recovery_digest(code),aid))
        return codes
    @app.post('/api/v1/admin/login')
    async def login(r:Request):
        p=await payload(r);ip=r.state.admin_ip;limit('login_ip',ip,20)
        try: email=normalize_email(p.get('email'))
        except ValueError: raise Denied(401,'invalid_credentials')
        limit('login_email',email,10)
        with db() as c:
            a=c.execute('SELECT * FROM admin.accounts WHERE email=%s FOR UPDATE',(email,)).fetchone()
            require(verify_password(a['password_hash'] if a else dummy,p.get('password')) and a and a['enabled'],401,'invalid_credentials')
            now=dbnow(c);code=p.get('code'); mode=p.get('mode','password')
            if a['mfa_cipher'] is None:
                require(mode=='password' and not code,401,'invalid_credentials');method='password'
            elif mode=='password' and not code:
                raise Denied(401,'mfa_required')
            elif mode=='totp':
                verify_totp(c,a,code,now);method='totp'
            elif mode=='recovery':
                try: dig=recovery_digest(code)
                except ValueError: raise Denied(401,'invalid_credentials')
                require(c.execute('UPDATE admin.recovery_codes SET used_at=clock_timestamp() WHERE account_id=%s AND digest=%s AND used_at IS NULL',(a['id'],dig)).rowcount==1,401,'invalid_credentials');method='recovery'
            else: raise Denied(401,'invalid_credentials')
            require(permits(ip,read_policy(c,True),dbnow(c)))
            token,csrf=issue(c,a['id'],now,method);audit(c,a['id'],'login_'+method)
        return cookie_response(token,csrf,{'role':a['role'],'must_change_password':a['must_change_password']})
    @app.get('/api/v1/admin/session')
    def me(r:Request):
        with db() as c:
            s=session(r,c,allow_pending=not r.query_params)
            if 'content_media' in r.query_params:
                require(management.permit(s,'content') or management.permit(s,'catalog'))
                from app.content_api import preview
                require(len(r.query_params.multi_items())==1,400,'invalid_query')
                from app.own_media import valid_sha
                sha=r.query_params['content_media'];require(valid_sha(sha),400,'invalid_image')
                return preview(c,sha)
            if r.query_params:
                from app.admin_catalog import workspace
                from fastapi import HTTPException
                from fastapi.encoders import jsonable_encoder
                view=r.query_params.get('view');require(view in management.VIEWS,400,'invalid_query');require(management.permit(s,management.VIEWS[view]))
                try: return response(jsonable_encoder(workspace(r.query_params.multi_items())))
                except HTTPException as e:
                    return response({'error': 'invalid_query' if e.status_code==400 else 'not_found' if e.status_code==404 else 'unavailable'}, e.status_code)
            return response({'role':s['role'],'permissions':s['permissions'],'must_change_password':s['must_change_password'],'csrf':csrf_for(r.cookies[COOKIE]),'mfa_enabled':s['mfa_enabled']})
    @app.post('/api/v1/admin/session')
    async def card_editor(r:Request):
        from app.admin_card_api import execute
        from app.card_overrides import CardError
        from fastapi.encoders import jsonable_encoder
        from app.content_model import ContentError
        from app import content_api
        if r.query_params:
            require(r.query_params.multi_items()==[('content_upload','1')],400,'invalid_query')
            require(r.headers.get('origin')==ORIGIN)
            require(r.headers.get('content-type','')=='application/octet-stream',415,'binary_required')
            with db() as c:
                ss=secure_session(r,c,False);require(management.permit(ss,'content') or management.permit(ss,'catalog'))
            from app.own_media import MAX_BYTES
            buf=bytearray()
            async for part in r.stream():
                require(len(buf)+len(part)<=MAX_BYTES,413,'body_too_large');buf.extend(part)
            from PIL import Image,UnidentifiedImageError
            from starlette.concurrency import run_in_threadpool
            def save_image():
                with db() as c:
                    ss=secure_session(r,c,False);require(management.permit(ss,'content') or management.permit(ss,'catalog'));actor=ss['account_id']
                    result=content_api.upload(c,actor,bytes(buf));audit(c,actor,'content_upload');return result
            try:return response(await run_in_threadpool(save_image))
            except (ContentError,UnidentifiedImageError,Image.DecompressionBombError,Image.DecompressionBombWarning,OSError,ValueError):return response({'error':'image_rejected'},400)
        p=await payload(r,131072)
        try:
            op=p.get('op')
            if op in ('vk_status','vk_stage'):
                from app import admin_vk
                writing=op=='vk_stage'
                limit(op,r.state.admin_ip,8 if writing else 90)
                with db() as c:
                    ss=secure_session(r,c,writing)
                    require(ss['role']=='owner')
                    if writing:
                        try:revision=admin_vk.stage(c,key,p)
                        except ValueError:raise Denied(400,'invalid_request')
                        require(revision is not None,409,'revision_conflict')
                        audit(c,ss['account_id'],'vk_token_staged',revision)
                    else:require(set(p)=={'op'},400,'invalid_request')
                    result=admin_vk.status(c)
                return response(result)
            if op=='admin_change_password':
                require(set(p)=={'op','old_password','password','code'},400,'invalid_request');limit('admin_password',r.state.admin_ip,8)
                with db() as c:
                    ss=session(r,c,True,allow_pending=True);a=account(c,ss);require(a['role']=='administrator');now=dbnow(c)
                    require(verify_password(a['password_hash'],p['old_password']) and p['old_password']!=p['password'],401,'invalid_credentials')
                    if a['mfa_cipher'] is not None: verify_totp(c,a,p['code'],now)
                    else: require(not p['code'],400,'invalid_request')
                    h=hash_password(p['password']);c.execute('UPDATE admin.accounts SET password_hash=%s,must_change_password=false WHERE id=%s',(h,a['id']));management.revoke(c,a['id']);audit(c,a['id'],'admin_password_changed')
                out=response({'ok':True});out.delete_cookie(COOKIE,secure=True,httponly=True,samesite='strict',path='/');return out
            if op in ('order_statistics','customer_order_statistics'):
                from app import admin_order_statistics as stats
                individual=op=='customer_order_statistics'
                limit('order_statistics',r.state.admin_ip,30)
                with db() as c:
                    ss=secure_session(r,c,False)
                    require(management.permit(ss,'customers_read' if individual else 'reports'))
                    stats.filters(p,individual)
                    if individual: management.run(c,ss,{'op':'customer_detail','id':p['id']})
                    try: result=stats.report(c,p,individual)
                    except stats.StatisticsError as e:
                        return response({'error':str(e)},422 if str(e)=='period_too_large' else 503)
                return response(result)
            if isinstance(op,str) and (op.startswith('customer_') or op.startswith('customers_') or op.startswith('admin_') or op in ('admins_list','management_audit')):
                reading=op in ('customers_list','customer_detail','admins_list','management_audit')
                limit('management_read' if reading else 'management_write',r.state.admin_ip,120 if reading else 12)
                with db() as c:
                    ss=secure_session(r,c,not reading);result=management.run(c,ss,p)
                return response(jsonable_encoder(result))
            if isinstance(p.get('op'),str) and p['op'].startswith('content_'):
                with db() as c:
                    ss=secure_session(r,c,False);require(management.permit(ss,'content'));actor=ss['account_id'];result=content_api.execute(c,actor,p)
                    if p['op']=='content_publish':audit(c,actor,'content_publish',result['revision'])
                return response(jsonable_encoder(result))
            with db() as c:
                c.isolation_level=psycopg.IsolationLevel.REPEATABLE_READ
                s=secure_session(r,c,False);require(management.permit(s,'catalog'))
                result=execute(c,s['account_id'],p)
                if p['op']=='publish': audit(c,s['account_id'],'card_publish',result['revision'])
            return response(jsonable_encoder(result))
        except management.ManagementError as e:
            reason=str(e);return response({'error':reason},403 if reason=='forbidden' else 404 if reason=='not_found' else 409 if reason in ('owner_protected','retention_required','admin_limit') else 400)
        except psycopg.errors.UniqueViolation:
            return response({'error':'conflict'},409)
        except (CardError,ContentError) as e:
            reason=str(e)
            return response({'error':reason},409 if reason in ('revision_conflict','draft_conflict','source_conflict','draft_missing') else 404 if reason=='not_found' else 400)
        except ValueError:
            return response({'error':'invalid_request'},400)
        except psycopg.errors.SerializationFailure:
            return response({'error':'revision_conflict'},409)
    @app.get('/api/v1/admin/shadow-token')
    def shadow_token_status(r:Request):
        from app import admin_shadow_token as bridge
        require(not r.query_params,400,'invalid_query')
        try:
            with db() as c:
                require(session(r,c)['role']=='owner')
                result=bridge.status(c)
        except bridge.TokenError:
            return response({'error':'not_initialized'},503)
        return response(result)
    @app.post('/api/v1/admin/shadow-token')
    async def shadow_token_change(r:Request):
        from app import admin_shadow_token as bridge
        require(not r.query_params,400,'invalid_query')
        p=await payload(r,1024)
        limit('shadow_token_write',r.state.admin_ip,6)
        try:
            with db() as c:
                s=secure_session(r,c,True);require(s['role']=='owner')
                result=bridge.change(c,p,lambda event,revision:audit(c,s['account_id'],event,revision))
        except bridge.TokenError as e:
            return response({'error':str(e)},409 if str(e)=='revision_conflict' else 503 if str(e)=='not_initialized' else 400)
        return response(result)
    @app.post('/api/v1/admin/reauth')
    async def reauth(r:Request):
        p=await payload(r);limit('reauth_ip',r.state.admin_ip,12)
        with db() as c:
            s=secure_session(r,c,False);a=account(c,s);now=dbnow(c)
            require(verify_password(a['password_hash'],p.get('password')),401,'invalid_credentials')
            method='password'
            if a['mfa_cipher'] is not None: verify_totp(c,a,p.get('code'),now);method='totp'
            else: require(not p.get('code'),401,'invalid_credentials')
            c.execute('UPDATE admin.sessions SET strong_at=%s,strong_method=%s,mfa_at=%s WHERE digest=%s',(now,method,now if method=='totp' else now-dt.timedelta(days=1),s['digest']));audit(c,a['id'],'reauth_'+method)
        return response({'ok':True})
    @app.get('/api/v1/admin/mfa')
    def mfa_status(r:Request):
        with db() as c:
            s=session(r,c);a=account(c,s);pending=a['pending_mfa_until'] is not None and a['pending_mfa_until']>dbnow(c)
            if a['pending_mfa_until'] is not None and not pending:
                c.execute('UPDATE admin.accounts SET pending_mfa_cipher=NULL,pending_mfa_until=NULL,pending_mfa_session=NULL WHERE id=%s',(a['id'],))
            remaining=c.execute('SELECT count(*) AS n FROM admin.recovery_codes WHERE account_id=%s AND used_at IS NULL',(a['id'],)).fetchone()['n']
        return response({'enabled':s['mfa_enabled'],'pending':pending,'recovery_remaining':remaining})
    @app.post('/api/v1/admin/mfa/begin')
    async def mfa_begin(r:Request):
        body=await payload(r);limit('mfa_begin',r.state.admin_ip,8)
        with db() as c:
            s=secure_session(r,c);a=account(c,s);now=dbnow(c);require(a['mfa_cipher'] is None,409,'already_enabled')
            require(verify_password(a['password_hash'],body.get('password')),401,'invalid_credentials')
            seed=secrets.token_bytes(20);qr=enrollment_qr(seed,a['email']);cipher=seal(key,seed,a['id'])
            c.execute('UPDATE admin.accounts SET pending_mfa_cipher=%s,pending_mfa_until=%s,pending_mfa_session=%s WHERE id=%s',(cipher,now+dt.timedelta(minutes=5),s['digest'],a['id']));audit(c,a['id'],'mfa_enrollment_started')
        return response({**qr,'expires_seconds':300})
    @app.post('/api/v1/admin/mfa/cancel')
    async def mfa_cancel(r:Request):
        await payload(r)
        with db() as c:
            s=secure_session(r,c);a=account(c,s);require(a['mfa_cipher'] is None,409,'already_enabled')
            c.execute('UPDATE admin.accounts SET pending_mfa_cipher=NULL,pending_mfa_until=NULL,pending_mfa_session=NULL WHERE id=%s',(a['id'],));audit(c,a['id'],'mfa_enrollment_cancelled')
        return response({'ok':True})
    @app.post('/api/v1/admin/mfa/confirm')
    async def mfa_confirm(r:Request):
        p=await payload(r);limit('mfa_confirm',r.state.admin_ip,10)
        with db() as c:
            s=secure_session(r,c);a=account(c,s);now=dbnow(c)
            require(a['mfa_cipher'] is None and a['pending_mfa_cipher'] is not None and a['pending_mfa_until']>now and a['pending_mfa_session']==s['digest'],409,'enrollment_expired_or_changed')
            step=totp_step(unseal(key,a['pending_mfa_cipher'],a['id']),p.get('code'),now.timestamp(),-1);require(step is not None,401,'invalid_credentials')
            c.execute('UPDATE admin.accounts SET mfa_cipher=pending_mfa_cipher,last_totp_step=%s,pending_mfa_cipher=NULL,pending_mfa_until=NULL,pending_mfa_session=NULL WHERE id=%s',(step,a['id']))
            codes=new_codes(c,a['id']);token,csrf=rotate(c,a['id'],now,'totp');audit(c,a['id'],'mfa_enabled')
        return cookie_response(token,csrf,{'recovery_codes':codes,'mfa_enabled':True,'role':a['role']})
    @app.post('/api/v1/admin/mfa/disable')
    async def mfa_disable(r:Request):
        p=await payload(r);limit('mfa_disable',r.state.admin_ip,8)
        with db() as c:
            s=secure_session(r,c,False);a=account(c,s);now=dbnow(c);require(a['mfa_cipher'] is not None,409,'already_disabled')
            require(verify_password(a['password_hash'],p.get('password')),401,'invalid_credentials');verify_totp(c,a,p.get('code'),now)
            c.execute('UPDATE admin.accounts SET mfa_cipher=NULL,last_totp_step=-1,pending_mfa_cipher=NULL,pending_mfa_until=NULL,pending_mfa_session=NULL WHERE id=%s',(a['id'],))
            c.execute('DELETE FROM admin.recovery_codes WHERE account_id=%s',(a['id'],));token,csrf=rotate(c,a['id'],now,'password');audit(c,a['id'],'mfa_disabled')
        return cookie_response(token,csrf,{'mfa_enabled':False,'role':a['role']})
    @app.post('/api/v1/admin/mfa/regenerate')
    async def mfa_regenerate(r:Request):
        p=await payload(r);limit('mfa_regenerate',r.state.admin_ip,8)
        with db() as c:
            s=secure_session(r,c,False);a=account(c,s);now=dbnow(c);require(a['mfa_cipher'] is not None,409,'mfa_disabled')
            require(verify_password(a['password_hash'],p.get('password')),401,'invalid_credentials');verify_totp(c,a,p.get('code'),now)
            codes=new_codes(c,a['id']);token,csrf=rotate(c,a['id'],now,'totp');audit(c,a['id'],'mfa_recovery_regenerated')
        return cookie_response(token,csrf,{'recovery_codes':codes,'mfa_enabled':True,'role':a['role']})
    @app.post('/api/v1/admin/logout')
    async def logout(r:Request):
        await payload(r)
        with db() as c:
            s=session(r,c,True,allow_pending=True);c.execute('UPDATE admin.sessions SET revoked_at=clock_timestamp() WHERE digest=%s',(s['digest'],));audit(c,s['account_id'],'logout')
        out=response({'ok':True});out.delete_cookie(COOKIE,secure=True,httponly=True,samesite='strict',path='/');return out
    @app.get('/api/v1/admin/ip')
    def get_policy(r:Request):
        with db() as c:
            require(session(r,c)['role']=='owner');p=read_policy(c);enabled,entries,pending=effective(p,dbnow(c))
        return response({'revision':p['revision'],'enabled':enabled,'entries':entries,'pending_id':str(pending) if pending else None,'ip':r.state.admin_ip})
    @app.post('/api/v1/admin/ip/stage')
    async def stage(r:Request):
        body=await payload(r)
        with db() as c:
            s=session(r,c,True,True);require(s['role']=='owner');p=read_policy(c,True);now=dbnow(c)
            require(permits(r.state.admin_ip,p,now));require(effective(p,now)[2] is None,409,'pending_exists')
            require(type(body.get('revision')) is int and body['revision']==p['revision'],409,'stale_revision')
            enabled=body.get('enabled');require(type(enabled) is bool,400,'invalid_policy')
            if not enabled: require(body.get('disable_confirm')=='DISABLE_IP_FILTER',400,'confirmation_required')
            try: entries=validate_entries(body.get('entries'),now)
            except (ValueError,TypeError,KeyError,OverflowError): raise Denied(400,'invalid_policy')
            pid=uuid.uuid4();c.execute('UPDATE admin.ip_policy SET pending_id=%s,pending_enabled=%s,pending_entries=%s,pending_until=%s WHERE singleton',(pid,enabled,Jsonb(entries),now+dt.timedelta(seconds=120)));audit(c,s['account_id'],'ip_stage',p['revision'])
        return response({'pending_id':str(pid),'expires_seconds':120})
    @app.post('/api/v1/admin/ip/confirm')
    async def confirm(r:Request):
        body=await payload(r)
        with db() as c:
            s=session(r,c,True,True);require(s['role']=='owner');p=read_policy(c,True);now=dbnow(c);enabled,entries,pid=effective(p,now)
            require(pid is not None and str(pid)==body.get('pending_id'),409,'pending_expired_or_changed');require(permits(r.state.admin_ip,p,now))
            c.execute('UPDATE admin.ip_policy SET revision=revision+1,enabled=%s,entries=%s,pending_id=NULL,pending_enabled=NULL,pending_entries=NULL,pending_until=NULL WHERE singleton',(enabled,Jsonb(entries)));audit(c,s['account_id'],'ip_confirm',p['revision']+1)
        return response({'revision':p['revision']+1})
    ui=Path(__file__).resolve().parent/'admin_ui'
    headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self' https://ir.ozone.ru; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'}
    @app.get('/admin/')
    def page(): return FileResponse(ui/'index.html',headers=headers,media_type='text/html')
    @app.get('/admin/admin.js')
    def js(): return FileResponse(ui/'admin.js',headers=headers,media_type='application/javascript')
    @app.get('/admin/admin.css')
    def css(): return FileResponse(ui/'admin.css',headers=headers,media_type='text/css')
    return app
