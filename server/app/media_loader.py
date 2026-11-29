#!/usr/bin/env python3
"""Store Worker media cache. Explicit invocation only; no automatic download on startup."""
import pathlib as P, json, re, socket, time, hashlib, ssl, http.client, ipaddress, shutil
from urllib.parse import urlsplit
from collections import Counter
HOST='ir.ozone.ru'; MAX_BYTES=12*1024*1024; SAMPLE=24; GROUP=1000
ROOT=P.Path('/app/media')
def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def safe_url(value):
    if not isinstance(value,str) or not 1<=len(value)<=2048 or any(ord(x)<33 or ord(x)>126 for x in value) or '\\' in value: return False
    try:
        u=urlsplit(value)
        return u.scheme=='https' and u.netloc==HOST and u.path.startswith('/') and not u.fragment
    except ValueError: return False

def inventory(rows):
    primary=set(); extra=set(); invalid=0; missing=0; references=0; shapes=0
    for media,p,images in rows:
        if not isinstance(images,list): shapes+=1; images=[]
        refs=[p]+images
        valid={v for v in refs if safe_url(v)}
        invalid+=sum(v is not None and v!='' and not safe_url(v) for v in refs)
        missing+=not valid; references+=sum(safe_url(v) for v in refs)
        if safe_url(p): primary.add(p)
        extra.update(v for v in images if safe_url(v))
    return primary,extra,dict(products=len(rows),primary_unique=len(primary),gallery_unique=len(extra),unique_urls=len(primary|extra),valid_references=references,invalid_references=invalid,products_without_valid_url=missing,invalid_gallery_shape=shapes)

def sample_urls(primary,extra):
    key=lambda u:hashlib.sha256(u.encode()).digest()
    a=sorted(primary,key=key)[:SAMPLE//2]; b=sorted(extra-primary,key=key)[:SAMPLE-len(a)]
    return (a+b+sorted((primary|extra)-set(a+b),key=key))[:SAMPLE]

def public_ips():
    ips=sorted({x[4][0] for x in socket.getaddrinfo(HOST,443,family=socket.AF_INET,type=socket.SOCK_STREAM)})
    require(bool(ips) and all(ipaddress.ip_address(x).is_global and not ipaddress.ip_address(x).is_multicast for x in ips),'nonpublic_dns')
    return ips

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,ip):
        super().__init__(HOST,443,timeout=12,context=ssl.create_default_context()); self.ip=ip
    def connect(self):
        raw=socket.create_connection((self.ip,443),self.timeout)
        try: self.sock=self._context.wrap_socket(raw,server_hostname=HOST)
        except BaseException: raw.close(); raise

def signature(data):
    if len(data)>=4 and data[:3]==b'\xff\xd8\xff' and data[-2:]==b'\xff\xd9': return 'jpeg'
    if len(data)>=20 and data[:8]==b'\x89PNG\r\n\x1a\n' and data[-12:]==b'\x00\x00\x00\x00IEND\xaeB`\x82': return 'png'
    if len(data)>=16 and data[:4]==b'RIFF' and data[8:12]==b'WEBP' and int.from_bytes(data[4:8],'little')+8==len(data): return 'webp'
    return None

def fetch(url,ips):
    require(safe_url(url),'invalid_url'); u=urlsplit(url); target=u.path+('?' +u.query if u.query else '')
    conn=PinnedHTTPS(ips[0]); start=time.monotonic()
    try:
        conn.request('GET',target,headers={'Accept':'image/jpeg,image/png,image/webp','Accept-Encoding':'identity','User-Agent':'SOYUZ-Store-M374/1.0','Connection':'close'})
        r=conn.getresponse()
        if r.status!=200: return {'status':'http_'+str(r.status)}
        if r.getheader('Content-Encoding','identity').lower()!='identity': return {'status':'content_encoding'}
        length=r.getheader('Content-Length')
        if length is not None and (not length.isdecimal() or not 0<int(length)<=MAX_BYTES): return {'status':'size_limit'}
        parts=[]; total=0
        while True:
            if time.monotonic()-start>35: return {'status':'deadline'}
            part=r.read(min(65536,MAX_BYTES+1-total))
            if not part: break
            parts.append(part);total+=len(part)
            if total>MAX_BYTES: return {'status':'size_limit'}
        data=b''.join(parts); kind=signature(data); mime=r.getheader('Content-Type','').split(';',1)[0].strip().lower()
        if length is not None and len(data)!=int(length): return {'status':'length_mismatch'}
        if kind is None or mime!={'jpeg':'image/jpeg','png':'image/png','webp':'image/webp'}.get(kind): return {'status':'format_mismatch'}
        return {'status':'ok','bytes':len(data),'format':kind,'sha256':hashlib.sha256(data).hexdigest(),'data':data}
    except (OSError,http.client.HTTPException,ValueError) as e: return {'status':'transport_'+type(e).__name__}
    finally: conn.close()


import os, stat, tempfile, fcntl, io, warnings
from contextlib import contextmanager
MIN_FREE=15*1024**3
EXT={'jpeg':'jpg','png':'png','webp':'webp'}

def decoder():
    try:
        from PIL import Image, ImageFile
    except ImportError:
        raise RuntimeError('pillow_missing') from None
    Image.MAX_IMAGE_PIXELS=16_000_000
    ImageFile.LOAD_TRUNCATED_IMAGES=False
    return Image

def decode(data,kind):
    Image=decoder()
    with warnings.catch_warnings():
        warnings.simplefilter('error',Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data),formats=[kind.upper()]) as im:
            require(im.format==kind.upper() and 0<im.width*im.height<=16_000_000 and getattr(im,'n_frames',1)==1,'invalid_image_geometry')
            size=im.size; im.verify()
        with Image.open(io.BytesIO(data),formats=[kind.upper()]) as im:
            im.load(); require(im.size==size,'decode_size_mismatch')
    return list(size)

def private_dir(path):
    try:
        path.mkdir(mode=0o2770)
        path.chmod(0o2770)
        syncdir(path.parent)
    except FileExistsError: pass
    st=path.lstat(); require(stat.S_ISDIR(st.st_mode) and st.st_gid==GROUP and stat.S_IMODE(st.st_mode)==0o2770 and path.resolve()==path,'unsafe_media_dir')
    return path

def regular(path):
    st=path.lstat(); require(stat.S_ISREG(st.st_mode) and st.st_gid==GROUP and stat.S_IMODE(st.st_mode)==0o660 and st.st_nlink==1,'unsafe_media_file'); return st

def read_file(path,limit):
    st=regular(path); require(0<st.st_size<=limit,'bad_file_size'); return path.read_bytes()

def syncdir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY); 
    try: os.fsync(fd)
    finally: os.close(fd)

def atomic_new(path,data):
    fd,tmp=tempfile.mkstemp(prefix='.m373-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: os.fchmod(f.fileno(),0o660); f.write(data); f.flush(); os.fsync(f.fileno())
        require(not path.exists() and not path.is_symlink(),'target_exists'); os.replace(tmp,path); syncdir(path.parent)
    finally:
        if os.path.exists(tmp): os.unlink(tmp); syncdir(path.parent)

def object_path(root,sha,kind):
    require(isinstance(sha,str) and re.fullmatch('[a-f0-9]{64}',sha) and kind in EXT,'invalid_object_identity')
    return private_dir(private_dir(root/'objects')/sha[:2])/(sha+'.'+EXT[kind])

def mapping_path(root,url):
    key=hashlib.sha256(url.encode()).hexdigest()
    return private_dir(private_dir(root/'index')/key[:2])/(key+'.json')

def validate_record(root,url,record):
    require(isinstance(record,dict) and set(record)=={'version','url','sha256','format','bytes','dimensions'} and record['version']==1 and record['url']==url,'invalid_mapping')
    data=read_file(object_path(root,record['sha256'],record['format']),MAX_BYTES)
    require(len(data)==record['bytes'] and hashlib.sha256(data).hexdigest()==record['sha256'] and signature(data)==record['format'],'stored_object_mismatch')
    require(decode(data,record['format'])==record['dimensions'],'stored_dimensions_mismatch')
    return record

def save(root,url,result):
    data=result['data']; kind=result['format']; sha=hashlib.sha256(data).hexdigest(); require(sha==result['sha256'] and signature(data)==kind,'download_integrity')
    dims=decode(data,kind); obj=object_path(root,sha,kind)
    if obj.exists() or obj.is_symlink(): require(read_file(obj,MAX_BYTES)==data,'object_conflict')
    else: atomic_new(obj,data)
    rec=dict(version=1,url=url,sha256=sha,format=kind,bytes=len(data),dimensions=dims)
    mp=mapping_path(root,url); atomic_new(mp,json.dumps(rec,sort_keys=True,ensure_ascii=True).encode()+b'\n')
    return validate_record(root,url,rec)

def get_or_fetch(root,url,ips):
    require(safe_url(url),'invalid_url'); mp=mapping_path(root,url)
    if mp.exists() or mp.is_symlink(): return 'reused',validate_record(root,url,json.loads(read_file(mp,8192)))
    require(shutil.disk_usage(root).free>=MIN_FREE+MAX_BYTES,'disk_reserve')
    result=fetch(url,ips)
    if result['status']!='ok': return result['status'],None
    try: return 'stored',save(root,url,result)
    except (OSError,ValueError,RuntimeError,Warning): raise RuntimeError('decode_or_storage_failed') from None

@contextmanager
def lock(root):
    path=root/'.writer.lock'; fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o660)
    try:
        regular(path); fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB); yield
    finally: os.close(fd)


def run_pilot():
    from sqlalchemy import text
    from app.db import engine
    require(os.getuid()==10001 and GROUP in os.getgroups(),'worker_identity')
    require(ROOT.is_dir() and ROOT.resolve()==ROOT and any(line.split()[4]==str(ROOT) for line in P.Path('/proc/self/mountinfo').read_text().splitlines()),'media_mount_missing')
    os.umask(0o007)
    root=private_dir(ROOT)
    db=engine()
    try:
        with db.connect() as c:
            c.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
            c.execute(text('SET LOCAL statement_timeout = 15000'))
            c.execute(text('SET LOCAL lock_timeout = 1000'))
            require(c.execute(text("SELECT current_database(),current_user,current_setting('transaction_read_only')")).one()==('soyuz_store','soyuz_app','on'),'db_identity')
            rows=c.execute(text("SELECT card->>'media',card->'primary_image',card->'images' FROM store.catalog_products ORDER BY ean LIMIT 50001")).all()
            require(0<len(rows)<=50000,'catalog_size')
    finally: db.dispose()
    primary,extra,report=inventory(rows)
    require(not any(report[k] for k in ('invalid_references','products_without_valid_url','invalid_gallery_shape')),'inventory_invalid')
    urls=sample_urls(primary,extra); require(len(urls)==SAMPLE,'sample_size')
    counts=Counter(); records=[]
    with lock(root):
        ips=public_ips()
        for i,url in enumerate(urls,1):
            status,rec=get_or_fetch(root,url,ips); counts[status]+=1
            print('M374_MEDIA_SAMPLE',i,status,flush=True)
            if rec: records.append(rec)
            if status!='reused': time.sleep(.5)
        require(len(records)==SAMPLE,'incomplete_sample')
        for url in urls:
            status,_=get_or_fetch(root,url,[]); require(status=='reused','resume_failed')
    print('M374_MEDIA_PILOT_PASS',json.dumps({'verified_urls':len(records),'outcomes':dict(counts),'unique_objects':len({r['sha256'] for r in records})}),flush=True)

if __name__=='__main__':
    import sys
    require(sys.argv[1:]==['--pilot'],'explicit_pilot_required')
    try: run_pilot()
    except Exception as e:
        print('M374_MEDIA_PILOT_HOLD',type(e).__name__,flush=True); sys.exit(1)
