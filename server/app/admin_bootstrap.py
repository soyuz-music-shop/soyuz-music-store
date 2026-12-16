"""Privileged operator primitive. Never called by HTTP. Caller owns transaction and secure delivery."""
import secrets,uuid
from app.admin_policy import seal,totp_step,recovery_digest
from app.auth_security import normalize_email,hash_admin_password as hash_password

def provision_owner(c,key,email,password,secret,code):
    if len(key)!=32 or len(secret)!=20: raise ValueError('invalid enrollment')
    email=normalize_email(email); encoded=hash_password(password)
    c.execute('LOCK TABLE admin.accounts IN SHARE ROW EXCLUSIVE MODE')
    if c.execute('SELECT count(*) FROM admin.accounts').fetchone()[0]!=0: raise ValueError('owner already exists')
    now=c.execute('SELECT extract(epoch from clock_timestamp())').fetchone()[0]
    step=totp_step(secret,code,float(now),-1)
    if step is None: raise ValueError('invalid enrollment code')
    aid=uuid.uuid4(); codes=[secrets.token_hex(16) for _ in range(10)]
    c.execute('INSERT INTO admin.accounts(id,email,password_hash,role,mfa_cipher,last_totp_step,enabled) VALUES (%s,%s,%s,\'owner\',%s,%s,true)',(aid,email,encoded,seal(key,secret,aid),step))
    for value in codes:c.execute('INSERT INTO admin.recovery_codes(digest,account_id) VALUES (%s,%s)',(recovery_digest(value),aid))
    c.execute('INSERT INTO admin.audit(id,actor,event) VALUES (%s,%s,\'ssh_owner_enrolled\')',(uuid.uuid4(),aid))
    return aid,codes
