"""Direct VK feed for Store. Run only in the isolated editorial worker."""
import time, stat
import hashlib
import json
import os
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

DEFAULT = Path('/feed/feed.json')
API = 'https://api.vk.com/method/wall.get'
VK_VERSION = '5.199'
SOURCES = {'news': 'soyuz_music_shop', 'articles': 'boltendal'}
MAX_PAGES = 10
MAX_RESPONSE = 20_000_000
MAX_IMAGE = 10_000_000
MAX_PHOTOS = 100
VK_AUDIO_PLACEHOLDER_SHA256 = '77a111bbee566d07f77467e6aaf3f3a49aedafe2c7115cf0d1f1aebf698d51e1'

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Redirected image URL')

def wall_page(domain, offset, token):
    payload = urlencode({'domain': domain, 'offset': offset, 'count': 100,
                         'filter': 'all', 'v': VK_VERSION, 'access_token': token}).encode()
    req = Request(API, data=payload, headers={'User-Agent':'SOYUZ Store editorial sync/1.0'})
    with build_opener(NoRedirect()).open(req, timeout=15) as result:
        raw = result.read(MAX_RESPONSE+1)
    if len(raw) > MAX_RESPONSE: raise ValueError('VK response too large')
    data = json.loads(raw)
    if 'error' in data:
        raise ValueError('VK API error code '+str(data['error'].get('error_code','unknown')))
    response = data.get('response')
    if not isinstance(response,dict) or not isinstance(response.get('items'),list):
        raise ValueError('Invalid VK response')
    return response['items']

def post_key(post):
    owner,post_id = post.get('owner_id'),post.get('id')
    if type(owner) is not int or type(post_id) is not int or not post_id>0: raise ValueError('Invalid VK post identity')
    return f'vk_{owner}_{post_id}'

def post_text(value):
    if not isinstance(value,str):return ''
    # VK community links are UI markup, not part of the readable article.
    value=re.sub(r'\[club\d+\|([^\]]+)\]',r'\1',value)
    return value.strip()[:30000]

def article_attachment(post):
    for att in post.get('attachments',[]) or []:
        if not isinstance(att,dict):continue
        data=att.get(att.get('type')) if att.get('type') in ('article','link') else None
        if not isinstance(data,dict):continue
        url=data.get('url')
        if not isinstance(url,str):continue
        parsed=urlsplit(url)
        if parsed.scheme=='https' and parsed.hostname in ('vk.com','www.vk.com','vk.ru','www.vk.ru') and ('article' in parsed.path or parsed.path.startswith('/@')):
            return data
    return None

def photo_candidates(post):
    def candidates(photo):
        if not isinstance(photo,dict):return []
        sizes=photo.get('sizes') or []
        if isinstance(sizes,list):
            ranked=sorted((s for s in sizes if isinstance(s,dict) and isinstance(s.get('url'),str)),key=lambda s: (s.get('width') or 0)*(s.get('height') or 0),reverse=True)
            if ranked:return list(dict.fromkeys(s['url'] for s in ranked))
        return [photo['url']] if isinstance(photo.get('url'),str) else []
    groups=[]
    for source in [post]+[p for p in (post.get('copy_history') or []) if isinstance(p,dict)]:
        for att in source.get('attachments',[]) or []:
            if not isinstance(att,dict):continue
            data=att.get(att.get('type')) if att.get('type') in ('photo','link','article') else None
            if att.get('type')=='video' and isinstance(att.get('video'),dict):
                previews=att['video'].get('image') or []
                if isinstance(previews,list):
                    found=candidates({'sizes':previews})
                    if found:groups.append(found)
                continue
            if not isinstance(data,dict):continue
            photo=data if att.get('type')=='photo' else data.get('photo')
            found=candidates(photo)
            if found:groups.append(found)
    if len(groups)>MAX_PHOTOS:raise ValueError('Too many VK post images')
    return groups

def photo_urls(post):
    return [group[0] for group in photo_candidates(post)]

def download_image(url, image_dir, key, index):
    parsed=urlsplit(url)
    host=parsed.hostname or ''
    if parsed.scheme!='https' or not (host.endswith('.userapi.com') or host.endswith('.vkuser.net') or host.endswith('.vk-cdn.net') or host=='iv.okcdn.ru') or parsed.username or parsed.password:
        raise ValueError('Unapproved VK image host: '+host)
    image_dir.mkdir(parents=True,exist_ok=True)
    try:
        with build_opener(NoRedirect()).open(Request(url,headers={'User-Agent':'SOYUZ Store editorial sync/1.0'}),timeout=15) as result:
            image=result.read(MAX_IMAGE+1)
        if len(image)>MAX_IMAGE: raise ValueError('VK image too large')
        if hashlib.sha256(image).hexdigest()==VK_AUDIO_PLACEHOLDER_SHA256:
            raise ValueError('VK audio placeholder image')
        extension = 'jpg' if image.startswith(b'\xff\xd8\xff') else 'png' if image.startswith(b'\x89PNG\r\n\x1a\n') else 'webp' if image[:4]==b'RIFF' and image[8:12]==b'WEBP' else None
        if not extension: raise ValueError('Unknown VK image format')
        filename=f'{key}_{index}.{extension}'
        fd,tmp=tempfile.mkstemp(prefix='.image-',dir=image_dir)
        try:
            with os.fdopen(fd,'wb') as out:
                out.write(image);out.flush();os.fsync(out.fileno())
            os.chmod(tmp,0o644)
            os.replace(tmp,image_dir/filename)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        return 'editorial-images/'+filename
    except OSError as exc:
        code=getattr(exc,'code',None)
        raise ValueError('VK image download failed'+(': HTTP '+str(code) if code else '')) from exc

def images_for_post(post, image_dir):
    images=[]
    for index,urls in enumerate(photo_candidates(post)):
        for url in urls:
            try:
                images.append(download_image(url,image_dir,post_key(post),index))
                break
            except ValueError as exc:
                last_error=exc
        else:
            raise ValueError('incomplete gallery') from last_error
    return images

def entry(post,kind,image_dir):
    key=post_key(post)
    stamp=post.get('date')
    if type(stamp) is not int or not 1_500_000_000 <= stamp <= 4_102_444_800:
        raise ValueError('Invalid VK publication date')
    published=datetime.fromtimestamp(stamp,timezone.utc)
    text=post_text(post.get('text'))
    article=article_attachment(post) if kind=='articles' else None
    title=article.get('title') if article and isinstance(article.get('title'),str) else None
    title=(title or text.splitlines()[0] if text else title or 'Публикация от '+published.strftime('%d.%m.%Y')).strip()[:240]
    if not title:title='Публикация от '+published.strftime('%d.%m.%Y')
    excerpt=text[:500] if text else 'Фото и материалы публикации во ВКонтакте.'
    body=text if text else excerpt
    source_url=article['url'] if article else f'https://vk.com/wall{post["owner_id"]}_{post["id"]}'
    images=images_for_post(post,image_dir)
    return {'id':key,'title':title,'excerpt':excerpt,'body':body,'published_at':published.isoformat(),
            'source_url':source_url,'image':images[0] if images else None,'images':images,'external_only':bool(article)}

def synchronize(token, destination=DEFAULT, initial_limit=100):
    if not token:raise ValueError('VK_EDITORIAL_TOKEN is missing')
    current=json.loads(destination.read_text(encoding='utf-8'))
    if not isinstance(current,dict) or current.get('version') != 1 or not all(isinstance(current.get(k),list) for k in SOURCES):
        raise ValueError('Invalid editorial feed')
    upcoming={};counts={}
    for kind,domain in SOURCES.items():
        known={item['id'] for item in current[kind]}
        new=[];overlap=False
        for page in range(MAX_PAGES):
            posts=wall_page(domain,page*100,token)
            if not posts and not page:raise ValueError('empty source')
            for post in posts:
                key=post_key(post)
                # An old pinned entry may precede newer posts; do not treat it as the cursor.
                if key in known and post.get('is_pinned')==1:continue
                if key in known:overlap=True;break
                if not known and len(new)>=initial_limit:break
                new.append(post)
            if overlap or not known and len(new)>=initial_limit or len(posts)<100:break
        else:
            if known:raise ValueError('VK history gap: no known post within '+str(MAX_PAGES*100)+' recent records')
        if known and not overlap:raise ValueError('no archive overlap')
        with ThreadPoolExecutor(max_workers=4) as pool:
            additions=list(pool.map(lambda post: entry(post,kind,destination.parent/'editorial-images'),new))
        upcoming[kind]=additions+current[kind]
        counts[kind]=len(additions)
    if not any(counts.values()):return counts
    current.update(upcoming)
    for kind in SOURCES:
        ids=[item['id'] for item in current[kind]]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate VK post')
        current[kind].sort(key=lambda item:item['published_at'],reverse=True)
    encoded=(json.dumps(current,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    if len(encoded)>20_000_000:raise ValueError('Editorial feed too large')
    # One atomic replacement only after every image from both groups succeeded.
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.editorial-input-',suffix='.json',dir=destination.parent)
    try:
        with os.fdopen(fd,'wb') as out:
            out.write(encoded);out.flush();os.fsync(out.fileno())
        os.chmod(tmp,0o644)
        os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return counts

def secret(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o600 or info.st_nlink!=1:
        raise ValueError('secret permissions')
    token=path.read_text('ascii').strip()
    if not re.fullmatch(r'[!-~]{12,4096}',token):raise ValueError('secret format')
    return token

def configure(settings):
    sources=settings['sources']
    if set(sources)!=set(SOURCES) or any(not re.fullmatch('[a-zA-Z0-9_.]{2,64}',v) for v in sources.values()) or len(set(sources.values()))!=2:
        raise ValueError('invalid communities')
    interval=settings['interval_seconds']
    if type(interval)!=int or not 300<=interval<=86400:raise ValueError('interval')
    SOURCES.update(sources)
    return interval

def main():
    os.umask(0o022)
    interval=configure(json.loads(Path('/private/config.json').read_text()))
    once=sys.argv[1:]==['once']
    while True:
        try:
            result=synchronize(secret(Path('/private/vk.token')))
            print('VK_SYNC_PASS',json.dumps(result),flush=True)
        except Exception as exc:
            code=str(exc) if re.fullmatch('VK API error code [0-9]+',str(exc)) else type(exc).__name__
            print('VK_SYNC_HOLD',code,flush=True)
            if once:raise SystemExit(1)
        if once:return
        time.sleep(interval)

if __name__=='__main__':main()
