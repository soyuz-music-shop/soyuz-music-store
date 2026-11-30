"""Own media candidate: immutable pair in a dedicated directory, not the Ozon cache."""
import hashlib,io,os,pathlib,re,stat,tempfile,warnings,fcntl
from PIL import Image,ImageFile,ImageOps
from app.content_model import require
MAX_BYTES=12*1024*1024;MAX_PIXELS=16_000_000
FORMATS={'PNG':'png','WEBP':'webp','JPEG':'jpg'}

def encode(data):
    require(type(data) is bytes and 0<len(data)<=MAX_BYTES,'image_size')
    Image.MAX_IMAGE_PIXELS=MAX_PIXELS;ImageFile.LOAD_TRUNCATED_IMAGES=False
    with warnings.catch_warnings():
        warnings.simplefilter('error',Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data),formats=list(FORMATS)) as im:
            fmt=im.format;require(fmt in FORMATS and 0<im.width*im.height<=MAX_PIXELS and getattr(im,'n_frames',1)==1,'image_geometry');im.verify()
        with Image.open(io.BytesIO(data),formats=[fmt]) as im:
            im.load();im=ImageOps.exif_transpose(im);w,h=im.size
            # Explicitly drop metadata from display derivative; preserve original separately.
            im=im.convert('RGBA' if ('A' in im.getbands() or 'transparency' in im.info) else 'RGB');im.thumbnail((1200,1200),Image.Resampling.LANCZOS)
            b=io.BytesIO();im.save(b,format='WEBP',quality=91,method=4);der=b.getvalue()
    # Always serve a decoded/re-encoded derivative, never metadata-bearing original.
    display,ext=der,'webp'
    return {'sha':hashlib.sha256(data).hexdigest(),'original_ext':FORMATS[fmt],'display_ext':ext,'display_sha':hashlib.sha256(display).hexdigest(),'original_bytes':len(data),'display_bytes':len(display),'width':w,'height':h},display

def safe_root(root):
    root=pathlib.Path(root);s=root.lstat();require(root.is_absolute() and root.resolve()==root and stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)&0o022==0,'unsafe_root');return root

def write_once(root,name,data):
    require(re.fullmatch(r'[a-f0-9]{64}\.(original|display)\.(png|webp|jpg)',name),'invalid_file');p=root/name
    fd,tmp=tempfile.mkstemp(prefix='.upload-',dir=root)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        try:os.link(tmp,p,follow_symlinks=False)
        except FileExistsError:pass
        with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
            s=os.fstat(f.fileno());require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o600 and s.st_size==len(data) and f.read(len(data)+1)==data,'media_conflict')
    finally:os.unlink(tmp)
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

MAX_STORAGE=1024*1024*1024

def valid_sha(sha):return type(sha) is str and re.fullmatch(r'[a-f0-9]{64}',sha) is not None

def store(root,data):
    root=safe_root(root);rec,display=encode(data)
    lock=os.open(root/'.quota.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        s=os.fstat(lock);require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o600,'unsafe_lock')
        fcntl.flock(lock,fcntl.LOCK_EX)
        names={rec['sha']+'.original.'+rec['original_ext']:data,rec['sha']+'.display.'+rec['display_ext']:display}
        used=0;existing=set()
        for p in root.iterdir():
            if p.name=='.quota.lock':continue
            s=p.lstat();require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o600,'unsafe_storage_entry');used+=s.st_size;existing.add(p.name)
        require(used+sum(len(v) for n,v in names.items() if n not in existing)<=MAX_STORAGE,'media_quota')
        for n,v in names.items():write_once(root,n,v)
    finally:os.close(lock)
    return rec

def display_response(root,sha,metadata):
    from fastapi import HTTPException,Response
    if not valid_sha(sha) or not isinstance(metadata,dict) or metadata.get('sha')!=sha or metadata.get('display_ext')!='webp':raise HTTPException(404,'Image not found')
    try:
        root=safe_root(root);size=metadata['display_bytes'];digest=metadata['display_sha']
        require(type(size) is int and 0<size<=MAX_BYTES and valid_sha(digest),'invalid_metadata')
        with os.fdopen(os.open(root/(sha+'.display.webp'),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
            s=os.fstat(f.fileno());require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o600 and s.st_size==size,'invalid_file');data=f.read(size+1)
        require(len(data)==size and hashlib.sha256(data).hexdigest()==digest,'media_conflict')
    except (OSError,ValueError,KeyError):raise HTTPException(404,'Image not found') from None
    return Response(data,media_type='image/webp',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'"})
