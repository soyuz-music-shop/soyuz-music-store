"""Validate a prepared SOYUZ editorial export, then publish it atomically.

Usage: python3 server/scripts/import_editorial.py input.json [destination.json]
Default destination is the Store's persistent own-media volume. No VK token is needed
for this step; the VK API adapter can produce the same input once access is supplied.
"""
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT = Path('/app/own-media/editorial/feed.json')
ALLOWED_SHOPS = {'www.ozon.ru','ozon.ru','www.wildberries.ru','wildberries.ru','market.yandex.ru','www.avito.ru','avito.ru'}
LOCAL_IMAGE = re.compile(r'^/assets/editorial-images/[a-zA-Z0-9._-]+\.(?:webp|png|jpg|jpeg)$|^/api/v1/catalog/content-media/[a-f0-9]{64}$|^/api/v1/editorial/images/vk_-?\d+_\d+(?:_\d+)?\.(?:jpg|png|webp)$')
IDENTIFIER = re.compile(r'^[a-zA-Z0-9_-]{1,100}$')

def https_url(value, hosts):
    if not isinstance(value, str):
        raise ValueError('URL must be text')
    url = urlsplit(value)
    if url.scheme != 'https' or url.hostname not in hosts or url.username or url.password or not url.netloc:
        raise ValueError('Unapproved URL')
    return value

def clean_text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(c) < 32 and c not in '\n\t' for c in value):
        raise ValueError('Invalid text')
    return value.strip()

def validate(value):
    if not isinstance(value, dict) or set(value) != {'version','news','articles','marketplaces'} or value['version'] != 1:
        raise ValueError('Invalid feed structure')
    for kind in ('news','articles'):
        entries = value[kind]
        if not isinstance(entries, list) or len(entries) > 500:
            raise ValueError('Too many entries')
        seen = set()
        for item in entries:
            required={'id','title','excerpt','body','published_at','source_url','image','external_only'}
            if not isinstance(item, dict) or not required.issubset(item) or set(item)-required not in (set(),{'images'}):
                raise ValueError('Invalid publication')
            if not isinstance(item['id'], str) or not IDENTIFIER.fullmatch(item['id']) or item['id'] in seen:
                raise ValueError('Duplicate or invalid publication ID')
            seen.add(item['id'])
            clean_text(item['title'], 240)
            for field, limit in [('excerpt',500),('body',30000)]:
                if not isinstance(item[field], str) or len(item[field]) > limit:
                    raise ValueError('Invalid publication '+field)
            if not item['excerpt'].strip() and not item['body'].strip():
                raise ValueError('Empty publication')
            datetime.fromisoformat(clean_text(item['published_at'], 40).replace('Z','+00:00'))
            https_url(item['source_url'], {'vk.com','www.vk.com','vk.ru','www.vk.ru'})
            if type(item['external_only']) is not bool: raise ValueError('Invalid article mode')
            if item['image'] is not None and (not isinstance(item['image'],str) or not LOCAL_IMAGE.fullmatch(item['image'])):
                raise ValueError('Invalid publication image')
            if 'images' in item:
                images=item['images']
                if not isinstance(images,list) or not 1<=len(images)<=100 or any(not isinstance(path,str) or not LOCAL_IMAGE.fullmatch(path) for path in images) or len(set(images))!=len(images) or item['image']!=images[0]:
                    raise ValueError('Invalid publication gallery')
        entries.sort(key=lambda item: item['published_at'], reverse=True)
    markets = value['marketplaces']
    if not isinstance(markets,list) or len(markets) > 4:
        raise ValueError('Invalid marketplaces')
    seen = set()
    for item in markets:
        if not isinstance(item,dict) or set(item) != {'name','url'}:
            raise ValueError('Invalid marketplace')
        name = clean_text(item['name'],40)
        if name in seen: raise ValueError('Duplicate marketplace')
        seen.add(name)
        https_url(item['url'],ALLOWED_SHOPS)
    encoded = json.dumps(value,ensure_ascii=False,indent=2).encode('utf-8') + b'\n'
    if len(encoded)>2_000_000:raise ValueError('Feed too large')
    return encoded

def publish(source,destination=DEFAULT):
    data=validate(json.loads(Path(source).read_text(encoding='utf-8')))
    destination=Path(destination);destination.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.feed-',suffix='.json',dir=destination.parent)
    try:
        with os.fdopen(fd,'wb') as out:
            out.write(data);out.flush();os.fsync(out.fileno())
        os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return destination

if __name__=='__main__':
    if len(sys.argv) not in (2,3):raise SystemExit('Usage: import_editorial.py input.json [destination.json]')
    print(publish(sys.argv[1],Path(sys.argv[2]) if len(sys.argv)==3 else DEFAULT))
