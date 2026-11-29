"""M396 qualification primitives, not yet integrated into HTTP runtime."""
import ipaddress, hashlib, hmac, struct, re
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import secrets

def address(value):
    if not isinstance(value,str) or not value or len(value)>64 or value.strip()!=value or '%' in value: raise ValueError('address')
    a=ipaddress.ip_address(value)
    if isinstance(a,ipaddress.IPv6Address) and a.ipv4_mapped: return a.ipv4_mapped
    return a

def networks(values):
    if not isinstance(values,list) or not 1<=len(values)<=128: raise ValueError('allowlist')
    out=set()
    for value in values:
        if not isinstance(value,str) or not value or len(value)>80 or value.strip()!=value or '%' in value: raise ValueError('network')
        n=ipaddress.ip_network(value,strict=True)
        if n.version==6 and n.overlaps(ipaddress.ip_network('::ffff:0:0/96')): raise ValueError('mapped network')
        if n.prefixlen < (24 if n.version==4 else 64): raise ValueError('range too broad')
        out.add(n)
    return sorted(map(str,out))

def client_ip(peer, headers, trusted):
    # Requires raw socket peer (disable Uvicorn proxy-header rewriting). Exact peers only.
    a=address(peer)
    if a not in {address(x) for x in trusted}: raise ValueError('untrusted peer')
    v=[v for k,v in headers if k.lower()==b'x-real-ip']
    if len(v)!=1: raise ValueError('header count')
    return str(address(v[0].decode('ascii')))

def allowed(ip, enabled, entries, now):
    a=address(ip)
    if enabled is False: return True
    if enabled is not True: return False
    for item in entries:
        if item['until'] is not None and item['until']<=now: continue
        n=ipaddress.ip_network(networks([item['network']])[0])
        if a.version==n.version and a in n: return True
    return False

def hotp(key, step, digits=6):
    digest=hmac.new(key,struct.pack('>Q',step),hashlib.sha1).digest()
    o=digest[-1]&15
    return str((struct.unpack('>I',digest[o:o+4])[0]&0x7fffffff)%10**digits).zfill(digits)

def totp_step(key,code,epoch,last_step):
    if not isinstance(code,str) or not re.fullmatch(r'[0-9]{6}',code): return None
    step=int(epoch)//30
    matches=[s for s in (step-1,step,step+1) if s>=0 and s>last_step and hmac.compare_digest(hotp(key,s),code)]
    return max(matches) if matches else None

def seal(key,secret,account_id):
    nonce=secrets.token_bytes(12)
    return nonce+AESGCM(key).encrypt(nonce,secret,('admin-totp-v1:'+str(account_id)).encode())

def unseal(key,blob,account_id):
    return AESGCM(key).decrypt(blob[:12],blob[12:],('admin-totp-v1:'+str(account_id)).encode())

def recovery_digest(code):
    if not isinstance(code,str) or not re.fullmatch(r'[0-9a-f]{32}',code): raise ValueError('recovery code')
    return hashlib.sha256(('admin-recovery-v1:'+code).encode()).hexdigest()
