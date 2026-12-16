"""Internal one-shot import. Called via a private pipe between the Store containers."""
import json, os, sys
from pathlib import Path
from app import admin_vk as vault

def connection():
    import psycopg
    from psycopg.rows import dict_row
    if os.environ.get('STORE_ADMIN_ENABLED')!='1':raise RuntimeError('admin disabled')
    return psycopg.connect(host=os.environ['DB_HOST'],dbname=os.environ['DB_NAME'],
        user='soyuz_admin_runtime',password=os.environ['STORE_ADMIN_DB_PASSWORD'],
        connect_timeout=4,row_factory=dict_row,options='-c statement_timeout=5000 -c lock_timeout=2000')

def key():
    return bytes.fromhex(os.environ['STORE_ADMIN_MFA_KEY'])

def export():
    channel=sys.stdin.buffer.read(33)
    if len(channel)!=32:raise ValueError('channel')
    with connection() as c:
        row=c.execute('SELECT revision,active,pending FROM admin.vk_editorial_v1 WHERE singleton').fetchone()
    payload={'revision':row['revision']}
    for field in ('active','pending'):
        if row[field] is not None:payload[field]=vault.decrypt(key(),row[field])
    nonce=os.urandom(12)
    sys.stdout.buffer.write(nonce+vault.cipher(channel).encrypt(nonce,json.dumps(payload).encode(),b'job'))

def import_posts(payload,destination):
    from app import vk_editorial as vk
    result=dict(revision=payload['revision'],candidate='none',ok=False)
    token=payload.get('active')
    if payload.get('pending'):
        try:
            for domain in vk.SOURCES.values():
                if not vk.wall_page(domain,0,payload['pending']):raise ValueError('empty group')
        except ValueError as ex:
            result['candidate']='rejected' if str(ex) in ('VK API error code 5','VK API error code 7','VK API error code 15') else 'retry'
        except Exception:
            result['candidate']='retry'
        else:
            token=payload['pending']
            result['candidate']='valid'
    if token:
        try:
            vk.synchronize(token,destination)
            result['ok']=True
        except Exception:
            if result['candidate']=='valid' and payload.get('active'):
                result['candidate']='retry'
                try:
                    vk.synchronize(payload['active'],destination)
                    result['ok']=True
                except Exception:pass
    return result

def record(c,r):
    state=r['candidate']
    if state not in ('valid','none','rejected','retry') or type(r['ok']) is not bool:raise ValueError('result')
    result={'valid':'ok','rejected':'rejected','retry':'retry','none':'ok'}[state] if r['ok'] else 'failed'
    if state=='valid' and not r['ok']:state='retry'
    row=c.execute("""UPDATE admin.vk_editorial_v1
        SET active=CASE WHEN %s THEN pending ELSE active END,
            pending=CASE WHEN %s THEN NULL ELSE pending END,
            revision=revision+CASE WHEN %s THEN 1 ELSE 0 END,
            result=CASE WHEN result='rejected' AND %s THEN 'rejected' ELSE %s END,
            last_attempt=clock_timestamp(),last_success=CASE WHEN %s THEN clock_timestamp() ELSE last_success END
        WHERE singleton AND revision=%s AND (pending IS NOT NULL)=%s RETURNING revision""",
        (state=='valid',state in ('valid','rejected'),state in ('valid','rejected'),
         state=='none' and r['ok'],result,r['ok'],r['revision'],state!='none')).fetchone()
    if not row:raise ValueError('stale result')

def main(mode):
    if mode=='export':return export()
    data=sys.stdin.buffer.read(32768)
    if mode=='sync':
        import signal
        signal.alarm(235)
        payload=json.loads(vault.cipher(data[:32]).decrypt(data[32:44],data[44:],b'job'))
        os.umask(0o022)
        print(json.dumps(import_posts(payload,Path('/app/media/editorial/feed.json'))))
    elif mode=='record':
        payload=json.loads(data)
        with connection() as c:record(c,payload)
        print('VK_SYNC_OK' if payload['ok'] else 'VK_SYNC_HOLD')
    else:raise ValueError('mode')

if __name__=='__main__':
    try:main(sys.argv[1])
    except Exception:raise SystemExit(1) from None
