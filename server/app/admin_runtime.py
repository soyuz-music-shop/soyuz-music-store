"""Route only the administrative surface; disabled by default, never trust rewritten peers."""
import os,re
from fastapi.responses import JSONResponse
from app.admin_policy import address
from app.admin_http import create_app
from psycopg.conninfo import make_conninfo

def admin_path(path):
    return any(path==x or path.startswith(x+'/') for x in ('/admin','/api/v1/admin'))

class AdminDispatch:
    def __init__(self, app):
        self.app=app; self.admin=None
        flag=os.environ.get('STORE_ADMIN_ENABLED','0')
        if flag not in ('0','1'): raise RuntimeError('invalid admin flag')
        if flag=='1':
            def key(n):
                s=os.environ.get(n,'')
                if not re.fullmatch('[a-f0-9]{64}',s): raise RuntimeError('admin key invalid')
                return bytes.fromhex(s)
            trusted=[str(address(v)) for v in os.environ['STORE_ADMIN_TRUSTED_PEERS'].split(',')]
            # Deployment must launch Uvicorn with --no-proxy-headers; qualification checks raw peer.
            password=os.environ['STORE_ADMIN_DB_PASSWORD']
            if len(password)<32: raise RuntimeError('admin db credential invalid')
            dsn=make_conninfo(host=os.environ['DB_HOST'],dbname=os.environ['DB_NAME'],user='soyuz_admin_runtime',password=password)
            self.admin=create_app(dsn,key('STORE_ADMIN_MFA_KEY'),key('STORE_ADMIN_RATE_KEY'),trusted)
    async def __call__(self,scope,receive,send):
        if scope['type']=='http' and admin_path(scope['path']):
            if self.admin is None:
                await JSONResponse({'error':'unavailable'},status_code=503,headers={'Cache-Control':'no-store'})(scope,receive,send)
            else: await self.admin(scope,receive,send)
        else: await self.app(scope,receive,send)
