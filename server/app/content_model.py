"""M417 content contract, no HTTP or filesystem side effects."""
import re, json, copy
class ContentError(ValueError): pass
def require(ok,code):
    if not ok: raise ContentError(code)
def text(v,limit,required=False):
    require(type(v) is str and len(v)<=limit and not any((ord(c)<32 and c not in '\n\t') or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF for c in v) and '<' not in v and '>' not in v,'invalid_text')
    require(not required or bool(v.strip()),'required_text');return v

def keys(v,k): require(type(v) is dict and set(v)==set(k.split()),'invalid_shape')
def integer(v,a,b): require(type(v) is int and a<=v<=b,'invalid_number');return v
def flag(v):require(type(v) is bool,'invalid_boolean');return v

def image(v,legacy):
    require(type(v) is str and (v in legacy or re.fullmatch(r'own:[a-f0-9]{64}',v)),'invalid_media_reference');return v

def validate(value,legacy):
    keys(value,'about carousel banners');a=value['about'];c=value['carousel'];b=value['banners']
    keys(a,'eyebrow title paragraphs signature heading_px body_px');text(a['eyebrow'],80,True);text(a['title'],300,True);text(a['signature'],400)
    require(type(a['paragraphs']) is list and 1<=len(a['paragraphs'])<=20,'invalid_paragraphs')
    for p in a['paragraphs']:text(p,3000,True)
    integer(a['heading_px'],28,88);integer(a['body_px'],14,28)
    keys(c,'enabled title text autoplay intervalSeconds slides');flag(c['enabled']);flag(c['autoplay']);text(c['title'],200,True);text(c['text'],2000)
    require(type(c['intervalSeconds']) is int and c['intervalSeconds'] in (4,5,7,10),'invalid_interval')
    require(type(c['slides']) is list and len(c['slides'])<=8,'slide_limit')
    seen=set()
    for s in c['slides']:
        keys(s,'ean image artist title text');text(s['ean'],240,True);require(s['ean'] not in seen,'duplicate_ean');seen.add(s['ean']);image(s['image'],legacy);text(s['artist'],500);text(s['title'],500,True);text(s['text'],1000)
    require(type(b) is list and len(b)<=4,'banner_limit')
    for s in b:
        keys(s,'enabled title text image ean');flag(s['enabled']);text(s['title'],200,True);text(s['text'],1000);image(s['image'],legacy);text(s['ean'],240)
    require(len(json.dumps(value,ensure_ascii=False).encode())<=100000,'content_size');return copy.deepcopy(value)

def media_refs(value):return {s['image'][4:] for s in value['carousel']['slides']+value['banners'] if s['image'].startswith('own:')}
def product_refs(value):return {s['ean'] for s in value['carousel']['slides']+value['banners'] if s['ean']}

def public_content(value,visible):
    v=copy.deepcopy(value);v['carousel']['slides']=[s for s in v['carousel']['slides'] if s['ean'] in visible] if v['carousel']['enabled'] else []
    v['banners']=[s for s in v['banners'] if s['enabled'] and (not s['ean'] or s['ean'] in visible)];return v
