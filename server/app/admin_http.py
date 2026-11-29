"""M397 isolated candidate. Not mounted in production. Requires raw ASGI peer."""
import datetime as dt
import base64, hashlib, hmac, json, secrets, uuid
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from app.admin_policy import client_ip, allowed, networks, totp_step, unseal, recovery_digest
from app.auth_security import normalize_email, verify_password, hash_password, new_token, token_digest, csrf_matches, AuthBusy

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
    def session(r,c,mutate=False,fresh=False):
        try: digest=token_digest(r.cookies.get(COOKIE))
        except ValueError: raise Denied(401,'unauthenticated')
        s=c.execute('SELECT s.*,a.role,a.enabled FROM admin.sessions s JOIN admin.accounts a ON a.id=s.account_id WHERE s.digest=%s AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND a.enabled FOR UPDATE OF s,a',(digest,)).fetchone()
        require(s and s['role']=='owner',401,'unauthenticated')
        if mutate: require(csrf_matches(r.headers.get('x-csrf-token'),s['csrf_digest']))
        if fresh: require(dbnow(c)-s['mfa_at']<=dt.timedelta(minutes=5),403,'fresh_mfa_required')
        return s
    async def payload(r):
        require(r.headers.get('origin')==ORIGIN)
        require(r.headers.get('content-type','').split(';')[0].strip().lower()=='application/json',415,'json_required')
        buf=bytearray()
        async for part in r.stream():
            buf.extend(part);require(len(buf)<=32768,413,'body_too_large')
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
    @app.post('/api/v1/admin/login')
    async def login(r:Request):
        p=await payload(r);ip=r.state.admin_ip;limit('login_ip',ip,20)
        try: email=normalize_email(p.get('email'))
        except ValueError: raise Denied(401,'invalid_credentials')
        limit('login_email',email,10)
        with db() as c:
            a=c.execute('SELECT * FROM admin.accounts WHERE email=%s FOR UPDATE',(email,)).fetchone()
            require(verify_password(a['password_hash'] if a else dummy,p.get('password')) and a and a['enabled'],401,'invalid_credentials')
            now=dbnow(c);code=p.get('code'); mode=p.get('mode','totp')
            if mode=='totp':
                step=totp_step(unseal(key,a['mfa_cipher'],a['id']),code,now.timestamp(),a['last_totp_step'])
                require(step is not None,401,'invalid_credentials')
                c.execute('UPDATE admin.accounts SET last_totp_step=%s WHERE id=%s',(step,a['id']));mfa_at=now
            elif mode=='recovery':
                try: dig=recovery_digest(code)
                except ValueError: raise Denied(401,'invalid_credentials')
                require(c.execute('UPDATE admin.recovery_codes SET used_at=clock_timestamp() WHERE account_id=%s AND digest=%s AND used_at IS NULL',(a['id'],dig)).rowcount==1,401,'invalid_credentials')
                # Recovery login permits basic access, not security mutations until fresh TOTP.
                mfa_at=now-dt.timedelta(days=1)
            else: raise Denied(401,'invalid_credentials')
            require(permits(ip,read_policy(c,True),dbnow(c)))
            token=new_token();csrf=csrf_for(token)
            c.execute('INSERT INTO admin.sessions(digest,account_id,csrf_digest,expires_at,mfa_at) VALUES (%s,%s,%s,%s,%s)',(token_digest(token),a['id'],token_digest(csrf),now+dt.timedelta(hours=8),mfa_at));audit(c,a['id'],'login_'+mode)
        out=response({'csrf':csrf,'role':'owner'});out.set_cookie(COOKIE,token,secure=True,httponly=True,samesite='strict',path='/');return out
    @app.get('/api/v1/admin/session')
    def me(r:Request):
        with db() as c: session(r,c)
        return response({'role':'owner','csrf':csrf_for(r.cookies[COOKIE])})
    @app.post('/api/v1/admin/logout')
    async def logout(r:Request):
        await payload(r)
        with db() as c:
            s=session(r,c,True);c.execute('UPDATE admin.sessions SET revoked_at=clock_timestamp() WHERE digest=%s',(s['digest'],));audit(c,s['account_id'],'logout')
        out=response({'ok':True});out.delete_cookie(COOKIE,secure=True,httponly=True,samesite='strict',path='/');return out
    @app.get('/api/v1/admin/ip')
    def get_policy(r:Request):
        with db() as c:
            session(r,c);p=read_policy(c);enabled,entries,pending=effective(p,dbnow(c))
        return response({'revision':p['revision'],'enabled':enabled,'entries':entries,'pending_id':str(pending) if pending else None,'ip':r.state.admin_ip})
    @app.post('/api/v1/admin/ip/stage')
    async def stage(r:Request):
        body=await payload(r)
        with db() as c:
            s=session(r,c,True,True);p=read_policy(c,True);now=dbnow(c)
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
            s=session(r,c,True,True);p=read_policy(c,True);now=dbnow(c);enabled,entries,pid=effective(p,now)
            require(pid is not None and str(pid)==body.get('pending_id'),409,'pending_expired_or_changed');require(permits(r.state.admin_ip,p,now))
            c.execute('UPDATE admin.ip_policy SET revision=revision+1,enabled=%s,entries=%s,pending_id=NULL,pending_enabled=NULL,pending_entries=NULL,pending_until=NULL WHERE singleton',(enabled,Jsonb(entries)));audit(c,s['account_id'],'ip_confirm',p['revision']+1)
        return response({'revision':p['revision']+1})
    ui=Path(__file__).resolve().parent/'admin_ui'
    headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'}
    @app.get('/admin/')
    def page(): return FileResponse(ui/'index.html',headers=headers,media_type='text/html')
    @app.get('/admin/admin.js')
    def js(): return FileResponse(ui/'admin.js',headers=headers,media_type='application/javascript')
    @app.get('/admin/admin.css')
    def css(): return FileResponse(ui/'admin.css',headers=headers,media_type='text/css')
    return app
