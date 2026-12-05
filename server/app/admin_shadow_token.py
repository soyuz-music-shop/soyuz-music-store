"""Owner-only token management, invoked inside existing authenticated admin transaction."""
import hashlib
import secrets

class TokenError(Exception): pass

def _get(c,lock=False):
    row=c.execute('SELECT token_hash IS NOT NULL AS configured, enabled, checkout_enabled, token_revision FROM store.shadow_bridge_control_v1 WHERE id=1'+(' FOR UPDATE' if lock else '')).fetchone()
    if row is None: raise TokenError('not_initialized')
    return {'configured':bool(row['configured']),'enabled':bool(row['enabled']),'checkout_enabled':bool(row['checkout_enabled']),'revision':str(row['token_revision'])}

def status(c): return _get(c)

def change(c, payload, audit):
    if type(payload) is not dict or set(payload)!={'op','revision'} or payload['op'] not in ('issue','revoke') or type(payload['revision']) is not str: raise TokenError('invalid_request')
    old=_get(c,True)
    if old['revision']!=payload['revision']: raise TokenError('revision_conflict')
    token=secrets.token_urlsafe(48) if payload['op']=='issue' else None
    digest=hashlib.sha256(token.encode('ascii')).hexdigest() if token else None
    c.execute('UPDATE store.shadow_bridge_control_v1 SET token_hash=%s,enabled=%s,checkout_enabled=false,token_revision=token_revision+1 WHERE id=1',(digest,token is not None))
    result=_get(c)
    audit('shadow_token_issued' if token else 'shadow_token_revoked',None)
    if token: result['token']=token
    return result
