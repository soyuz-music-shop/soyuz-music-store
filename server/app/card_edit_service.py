"""Candidate repository. Call only in a dedicated authenticated owner transaction.
Caller owns transaction, uses dict_row, REPEATABLE READ; rollback on any exception.
No commits, no source changes, no credentials. HTTP/CSRF binding is separate.
"""
import uuid
from psycopg.types.json import Jsonb
from app.card_overrides import require, draft, publish, preview, image_refs

def verify_media(c,fields):
    refs=image_refs(fields)
    if refs:
        require({r["sha"] for r in c.execute("SELECT sha FROM admin.own_media_v1 WHERE sha=ANY(%s)",(list(refs),)).fetchall()}==refs,"missing_media")

def load(c, ean):
    require(isinstance(ean,str) and 1<=len(ean)<=240,'invalid_ean')
    # Serialize all saves/publishes by EAN, including the first revision.
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('soyuz:store:card:v1:' || %s,0))",(ean,))
    source=c.execute('SELECT card FROM admin.card_source_v1 WHERE ean=%s',(ean,)).fetchone()
    require(source is not None,'not_found')
    cur=c.execute('SELECT revision,fields,hidden FROM admin.card_current_v1 WHERE ean=%s',(ean,)).fetchone()
    saved=c.execute('SELECT * FROM admin.card_drafts_v1 WHERE ean=%s',(ean,)).fetchone()
    return source['card'],cur or {'revision':0,'fields':{},'hidden':False},saved

def check_token(saved,expected):
    require(expected == (str(saved['token']) if saved else None),'draft_conflict')

def save(c,ean,actor,fields,hidden,expected_revision,expected_token):
    source,cur,saved=load(c,ean);check_token(saved,expected_token)
    d=draft(source,fields,hidden,expected_revision,cur['revision']);verify_media(c,d['fields']);token=uuid.uuid4()
    c.execute('''INSERT INTO admin.card_drafts_v1(ean,token,base_revision,fields,hidden,source_digest,actor) VALUES(%s,%s,%s,%s,%s,%s,%s)
       ON CONFLICT(ean) DO UPDATE SET token=excluded.token,base_revision=excluded.base_revision,fields=excluded.fields,hidden=excluded.hidden,source_digest=excluded.source_digest,actor=excluded.actor,updated_at=clock_timestamp()''',(ean,token,d['base_revision'],Jsonb(d['fields']),d['hidden'],d['source_digest'],actor))
    return {'token':str(token),'base_revision':d['base_revision'],**preview(source,d['fields'],d['hidden'])}

def publish_saved(c,ean,actor,expected_token):
    source,cur,saved=load(c,ean);require(saved is not None,'draft_missing');check_token(saved,expected_token)
    result=publish(source,{k:saved[k] for k in ('base_revision','fields','hidden','source_digest')},cur['revision'])
    verify_media(c,result['fields'])
    c.execute('INSERT INTO admin.card_versions_v1(ean,revision,fields,hidden,actor) VALUES(%s,%s,%s,%s,%s)',(ean,result['revision'],Jsonb(result['fields']),result['hidden'],actor))
    require(c.execute('DELETE FROM admin.card_drafts_v1 WHERE ean=%s AND token=%s',(ean,saved['token'])).rowcount==1,'draft_conflict')
    return result

def inspect_card(c,ean):
    source,cur,saved=load(c,ean)
    versions=c.execute('SELECT revision,hidden,published_at FROM admin.card_versions_v1 WHERE ean=%s ORDER BY revision DESC LIMIT 50',(ean,)).fetchall()
    return {'ean':ean,'source':source,'current':cur,'draft':saved,'versions':versions}

def restore(c,ean,actor,revision,expected_revision,expected_token):
    require(type(revision) is int and revision>=0,'invalid_revision')
    source,cur,saved=load(c,ean)
    check_token(saved,expected_token)
    old={'fields':{},'hidden':False} if revision==0 else c.execute('SELECT fields,hidden FROM admin.card_versions_v1 WHERE ean=%s AND revision=%s',(ean,revision)).fetchone()
    require(old is not None,'not_found')
    return save(c,ean,actor,old['fields'],old['hidden'],expected_revision,expected_token)
