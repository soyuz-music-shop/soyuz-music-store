"""M422 management candidate; caller holds authenticated admin transaction."""
import uuid
from app.auth_security import normalize_email, hash_admin_password as hash_password, verify_password
from app.admin_customers import customers, detail
from app.catalog import read_catalog

PERMISSIONS=('catalog','content','reports','customers_read','customers_block','customers_delete')
VIEWS={'overview':'catalog','catalog':'catalog','item':'catalog','reports':'reports','price_issues':'reports'}
class ManagementError(Exception): pass

def permit(s,p):
    return not s.get('must_change_password',False) and (s['role']=='owner' or (s['role']=='administrator' and p in PERMISSIONS and p in (s.get('permissions') or [])))

def check(ok,reason='invalid_request'):
    if not ok: raise ManagementError(reason)

def identifier(v):
    try:
        u=uuid.UUID(v);check(str(u)==v);return u
    except (ValueError,TypeError,AttributeError): raise ManagementError('invalid_request') from None

def permissions(v):
    check(type(v) is list and all(type(x) is str and x in PERMISSIONS for x in v) and len(set(v))==len(v))
    check(not ({'customers_block','customers_delete'} & set(v)) or 'customers_read' in v)
    return sorted(v)

def event(c,s,target,kind):
    c.execute('INSERT INTO admin.audit(id,actor,event,target_id) VALUES (%s,%s,%s,%s)',(uuid.uuid4(),s['account_id'],kind,target))

def revoke(c,aid):
    c.execute('UPDATE admin.sessions SET revoked_at=clock_timestamp() WHERE account_id=%s AND revoked_at IS NULL',(aid,))
    c.execute('UPDATE admin.accounts SET pending_mfa_cipher=NULL,pending_mfa_until=NULL,pending_mfa_session=NULL WHERE id=%s',(aid,))

def run(c,s,p):
    op=p.get('op');check(type(op) is str)
    def shape(*keys): check(set(p)=={'op',*keys})
    def access(key): check(permit(s,key),'forbidden')
    def owner(): check(s['role']=='owner' and not s['must_change_password'],'forbidden')
    if op=='customers_list':
        access('customers_read');shape('q','status','sort','limit','offset')
        with read_catalog() as db: result=customers(db,**{k:v for k,v in p.items() if k!='op'})
        event(c,s,None,'customer_list_access');return result
    if op=='customer_detail':
        access('customers_read');shape('id');aid=identifier(p['id'])
        with read_catalog() as db: result=detail(db,str(aid))
        check(result is not None,'not_found');event(c,s,aid,'customer_detail_access');return result
    if op in ('customer_block','customer_unblock','customer_delete'):
        access('customers_delete' if op=='customer_delete' else 'customers_block');shape('id','confirm');aid=identifier(p['id']);check(p['confirm']==op,'confirmation_required')
        result=c.execute('SELECT store.admin_customer_action_v1(%s,%s) AS result',(aid,op)).fetchone()['result']
        check(result=='ok',result);event(c,s,aid,op);return {'ok':True}
    if op=='admins_list':
        owner();shape();return {'items':c.execute('''SELECT a.id,a.email,a.role,a.enabled,a.deleted_at,a.created_at,a.permissions,a.must_change_password,a.mfa_cipher IS NOT NULL AS mfa_enabled,(SELECT max(occurred_at) FROM admin.audit WHERE actor=a.id AND event IN ('login_password','login_totp','login_recovery')) AS last_login FROM admin.accounts a ORDER BY a.role DESC,a.email LIMIT 100''').fetchall()}
    if op=='management_audit':
        owner();shape();return {'items':c.execute('SELECT actor,target_id,event,occurred_at FROM admin.audit WHERE target_id IS NOT NULL OR event=\'customer_list_access\' ORDER BY occurred_at DESC,id DESC LIMIT 100').fetchall()}
    if op=='admin_create':
        owner();shape('email','password','permissions');email=normalize_email(p['email']);perms=permissions(p['permissions']);h=hash_password(p['password']);aid=uuid.uuid4()
        check(c.execute('SELECT count(*) AS n FROM admin.accounts').fetchone()['n']<100,'admin_limit')
        c.execute('INSERT INTO admin.accounts(id,email,password_hash,role,enabled,permissions,must_change_password) VALUES (%s,%s,%s,\'administrator\',true,%s,true)',(aid,email,h,perms));event(c,s,aid,op);return {'ok':True}
    if op in ('admin_block','admin_unblock','admin_delete','admin_permissions','admin_reset_password'):
        owner();aid=identifier(p.get('id'));check(aid!=s['account_id'],'owner_protected')
        a=c.execute('SELECT role,deleted_at FROM admin.accounts WHERE id=%s FOR UPDATE',(aid,)).fetchone();check(a is not None,'not_found');check(a['role']=='administrator' and a['deleted_at'] is None,'owner_protected')
        if op=='admin_permissions':
            shape('id','permissions');c.execute('UPDATE admin.accounts SET permissions=%s WHERE id=%s',(permissions(p['permissions']),aid))
        elif op=='admin_reset_password':
            shape('id','password');c.execute('UPDATE admin.accounts SET password_hash=%s,must_change_password=true WHERE id=%s',(hash_password(p['password']),aid))
        else:
            shape('id','confirm');check(p['confirm']==op,'confirmation_required')
            if op=='admin_delete':
                c.execute('UPDATE admin.accounts SET enabled=false,deleted_at=clock_timestamp(),permissions=ARRAY[]::text[],password_hash=%s,must_change_password=true,mfa_cipher=NULL,last_totp_step=-1,pending_mfa_cipher=NULL,pending_mfa_until=NULL,pending_mfa_session=NULL WHERE id=%s',(hash_password(uuid.uuid4().hex+uuid.uuid4().hex),aid));c.execute('DELETE FROM admin.recovery_codes WHERE account_id=%s',(aid,))
            else: c.execute('UPDATE admin.accounts SET enabled=%s WHERE id=%s',(op=='admin_unblock',aid))
        revoke(c,aid);event(c,s,aid,op);return {'ok':True}
    raise ManagementError('invalid_request')
