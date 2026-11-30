"""Candidate repository: caller owns authenticated owner transaction, dict_row, READ COMMITTED.
No commits here. All writes serialized before reading current version."""
import uuid
from psycopg.types.json import Jsonb
from app.content_model import require,validate,media_refs,product_refs

def load(c,baseline):
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('soyuz:store:content:v1',0))")
    cur=c.execute('SELECT revision,payload FROM admin.content_current_v1').fetchone() or {'revision':0,'payload':baseline}
    d=c.execute('SELECT token,base_revision,payload FROM admin.content_draft_v1 WHERE singleton').fetchone();return cur,d

def verify_refs(c,payload):
    refs=media_refs(payload);ids=product_refs(payload)
    require({x['sha'] for x in c.execute('SELECT sha FROM admin.own_media_v1 WHERE sha=ANY(%s)',(list(refs),)).fetchall()}==refs,'missing_media')
    require({x['ean'] for x in c.execute('SELECT ean FROM admin.content_product_refs_v1 WHERE ean=ANY(%s)',(list(ids),)).fetchall()}==ids,'missing_product')

def register(c,rec,actor):
    c.execute('INSERT INTO admin.own_media_v1(sha,metadata,actor) VALUES(%s,%s,%s) ON CONFLICT(sha) DO NOTHING',(rec['sha'],Jsonb(rec),actor))
    require(c.execute('SELECT metadata FROM admin.own_media_v1 WHERE sha=%s',(rec['sha'],)).fetchone()['metadata']==rec,'media_conflict')

def save(c,baseline,legacy,value,revision,token,actor):
    cur,d=load(c,baseline);require(type(revision) is int and revision==cur['revision'],'revision_conflict');require(token==(str(d['token']) if d else None),'draft_conflict')
    payload=validate(value,legacy);verify_refs(c,payload);t=uuid.uuid4()
    c.execute('INSERT INTO admin.content_draft_v1(singleton,token,base_revision,payload,actor) VALUES(true,%s,%s,%s,%s) ON CONFLICT(singleton) DO UPDATE SET token=excluded.token,base_revision=excluded.base_revision,payload=excluded.payload,actor=excluded.actor,updated_at=clock_timestamp()',(t,revision,Jsonb(payload),actor))
    return str(t)

def publish(c,baseline,legacy,token,actor):
    cur,d=load(c,baseline);require(d is not None and token==str(d['token']),'draft_conflict');require(d['base_revision']==cur['revision'],'revision_conflict')
    payload=validate(d['payload'],legacy);verify_refs(c,payload);rev=cur['revision']+1
    c.execute('INSERT INTO admin.content_versions_v1(revision,payload,actor) VALUES(%s,%s,%s)',(rev,Jsonb(payload),actor));require(c.execute('DELETE FROM admin.content_draft_v1 WHERE singleton AND token=%s',(d['token'],)).rowcount==1,'draft_conflict');return rev

def restore(c,baseline,legacy,old_revision,revision,token,actor):
    require(type(old_revision) is int and old_revision>=0,'invalid_revision')
    row={'payload':baseline} if old_revision==0 else c.execute('SELECT payload FROM admin.content_versions_v1 WHERE revision=%s',(old_revision,)).fetchone();require(row is not None,'missing_version')
    return save(c,baseline,legacy,row['payload'],revision,token,actor)
