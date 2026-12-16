"""Owner-only VK editorial control. No plaintext in responses, audit or SQL."""
import hashlib, hmac, os, re
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CONTEXT=b'soyuz-store/vk/editorial/token/v1'
TABLE='admin.vk_editorial_v1'

def cipher(key):
    if len(key)!=32: raise ValueError('key')
    return AESGCM(hmac.digest(key,CONTEXT,hashlib.sha256))

def encrypt(key,value):
    if not isinstance(value,str) or not re.fullmatch(r'[!-~]{12,4096}',value):
        raise ValueError('invalid token')
    nonce=os.urandom(12)
    return nonce+cipher(key).encrypt(nonce,value.encode('ascii'),CONTEXT)

def decrypt(key,value):
    data=bytes(value)
    return cipher(key).decrypt(data[:12],data[12:],CONTEXT).decode('ascii')

def status(c):
    row=c.execute(f"""SELECT revision, active IS NOT NULL AS configured,
        pending IS NOT NULL AS pending, result, last_success, last_attempt
        FROM {TABLE} WHERE singleton""").fetchone()
    if not row:raise ValueError('not initialized')
    return dict(revision=str(row['revision']),configured=row['configured'],pending=row['pending'],
                result=row['result'],last_success=row['last_success'].isoformat() if row['last_success'] else None,
                last_attempt=row['last_attempt'].isoformat() if row['last_attempt'] else None)

def stage(c,key,body):
    if set(body)!={'op','token','revision'} or body['op']!='vk_stage': raise ValueError('invalid request')
    sealed=encrypt(key,body['token'])
    row=c.execute(f"""UPDATE {TABLE} SET pending=%s, revision=revision+1,result='checking'
                    WHERE singleton AND revision::text=%s RETURNING revision""",
                  (sealed,body['revision'])).fetchone() if isinstance(body['revision'],str) else None
    return row and row['revision']

# Provisioned once by the database operator before activation. Never run by HTTP.
PROVISION_SQL="""
CREATE TABLE admin.vk_editorial_v1 (
    singleton boolean PRIMARY KEY CHECK (singleton),
    active bytea, pending bytea,
    revision bigint NOT NULL DEFAULT 0 CHECK (revision>=0),
    result text NOT NULL DEFAULT 'empty'
        CHECK(result IN ('empty','checking','ok','rejected','retry','failed')),
    last_success timestamptz, last_attempt timestamptz
);
REVOKE ALL ON admin.vk_editorial_v1 FROM PUBLIC, soyuz_app, soyuz_admin_runtime;
GRANT SELECT,UPDATE ON admin.vk_editorial_v1 TO soyuz_admin_runtime;
INSERT INTO admin.vk_editorial_v1(singleton) VALUES(true);
"""
