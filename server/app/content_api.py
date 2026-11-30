"""Owner content endpoints. Caller supplies authenticated, CSRF-checked transaction."""
import json
from pathlib import Path
from app import content_service as svc, own_media
from app.content_model import require
BASELINE=json.loads(Path(__file__).with_name('baseline.json').read_text(encoding='utf-8'))
LEGACY={s['image'] for s in BASELINE['carousel']['slides']}
ROOT=Path('/app/own-media')

def execute(c,actor,p):
    op=p.get('op'); keys={'content_inspect':{'op'},'content_save':{'op','payload','revision','token'},'content_publish':{'op','token'},'content_restore':{'op','old_revision','revision','token'}}
    require(isinstance(op,str) and op in keys and set(p)==keys[op],'invalid_request')
    if op=='content_inspect':
        cur,d=svc.load(c,BASELINE)
        versions=c.execute('SELECT revision,published_at FROM admin.content_versions_v1 ORDER BY revision DESC LIMIT 50').fetchall()
        return {'current':cur,'draft':d,'versions':versions,'legacy':sorted(LEGACY)}
    token=p['token'];require(token is None or isinstance(token,str) and len(token)==36,'invalid_token')
    if op=='content_save':return {'token':svc.save(c,BASELINE,LEGACY,p['payload'],p['revision'],token,actor)}
    if op=='content_publish':return {'revision':svc.publish(c,BASELINE,LEGACY,token,actor)}
    return {'token':svc.restore(c,BASELINE,LEGACY,p['old_revision'],p['revision'],token,actor)}

def upload(c,actor,data):
    rec=own_media.store(ROOT,data);svc.register(c,rec,actor);return rec

def preview(c,sha):
    require(own_media.valid_sha(sha),'invalid_image')
    r=c.execute('SELECT metadata FROM admin.own_media_v1 WHERE sha=%s',(sha,)).fetchone()
    return own_media.display_response(ROOT,sha,r['metadata'] if r else None)
