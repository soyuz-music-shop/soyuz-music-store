"""Operator-only candidate. Caller must supply a privileged connection, never HTTP runtime."""
import uuid
from psycopg.types.json import Jsonb
from app.admin_policy import networks

def add_permanent_ip(conn,value):
    n=networks([value])[0]
    p=conn.execute('SELECT revision,entries FROM admin.ip_policy WHERE singleton FOR UPDATE').fetchone()
    if not p: raise RuntimeError('policy_missing')
    entries=[x for x in p['entries'] if x['network']!=n]+[{'network':n,'until':None}]
    if len(entries)>128: raise ValueError('allowlist_full')
    conn.execute('UPDATE admin.ip_policy SET enabled=true,revision=revision+1,entries=%s,pending_id=NULL,pending_enabled=NULL,pending_entries=NULL,pending_until=NULL WHERE singleton',(Jsonb(entries),))
    conn.execute('INSERT INTO admin.audit(id,actor,event,revision) VALUES (%s,NULL,%s,%s)',(uuid.uuid4(),'ssh_recovery_add_ip',p['revision']+1))
    return p['revision']+1
