"""M412 candidate domain model. No database or HTTP mutations in this module."""
import hashlib
import json
from urllib.parse import urlsplit

TEXT_LIMITS = {'name': 500, 'artist': 500, 'description': 20000,
               'genre': 250, 'publisher': 500, 'country': 120, 'year': 40,
               'media_qty': 80, 'packaging': 250, 'vinyl_color': 120,
               'catalog_number': 250, 'edition': 120}
MEDIA = {'Виниловая пластинка', 'Компакт-диск', 'Аудиокассета', 'DVD', 'Blu-ray', ''}
FIELDS = frozenset(TEXT_LIMITS) | {'media', 'primary_image', 'images'}

class CardError(ValueError):
    pass

def require(ok, code):
    if not ok:
        raise CardError(code)

OWN_PREFIX = "/api/v1/catalog/content-media/"

def own_sha(value):
    import re
    return value[len(OWN_PREFIX):] if isinstance(value,str) and re.fullmatch(re.escape(OWN_PREFIX)+r"[a-f0-9]{64}",value) else None

def image_refs(fields):
    return {s for v in [fields.get("primary_image"), *fields.get("images",[])] if (s := own_sha(v))}

def url(value):
    if own_sha(value): return value
    require(isinstance(value, str) and 0 < len(value) <= 2048 and not any(ord(c) < 33 or ord(c) == 127 for c in value), 'invalid_image')
    try:
        p = urlsplit(value)
        require(p.scheme == 'https' and p.netloc == 'ir.ozone.ru' and p.path.startswith('/') and not p.fragment, 'invalid_image')
    except ValueError:
        raise CardError('invalid_image') from None
    return value

def validate(fields):
    require(type(fields) is dict and fields.keys() <= FIELDS, 'unsupported_field')
    result = {}
    for key, value in fields.items():
        if key in TEXT_LIMITS:
            require(type(value) is str and len(value) <= TEXT_LIMITS[key] and not any(ord(c) < 32 and (key != 'description' or c not in '\n\r\t') or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value), 'invalid_text')
            value = value.strip()
            require(key != 'name' or bool(value), 'name_required')
            # Plain text input. Existing upstream HTML is inherited, not rewritten.
            require('<' not in value and '>' not in value, 'markup_not_allowed')
        elif key == 'media':
            require(type(value) is str and value in MEDIA, 'invalid_media')
        elif key == 'images':
            require(type(value) is list and len(value) <= 30, 'invalid_images')
            value = [url(v) for v in value]
            require(len(set(value)) == len(value), 'duplicate_image')
        else:
            value = '' if value == '' else url(value)
        result[key] = value
    require(len(json.dumps(result, ensure_ascii=False).encode('utf-8')) <= 100000, 'override_too_large')
    return result

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()

def source_digest(card, fields):
    # Missing and explicit null are distinct; unrelated source changes do not conflict.
    return digest({key: [key in card, card.get(key)] for key in sorted(fields)})

def preview(card, fields, hidden=False):
    require(type(card) is dict and isinstance(card.get('name'), str) and type(hidden) is bool, 'invalid_source')
    return {'card': {**card, **validate(fields)}, 'hidden': hidden}

def draft(card, fields, hidden, expected_revision, current_revision):
    require(type(expected_revision) is int and type(current_revision) is int and expected_revision >= 0 and expected_revision == current_revision, 'revision_conflict')
    result = preview(card, fields, hidden)
    normalized = validate(fields)
    return {'base_revision': current_revision, 'fields': normalized, 'hidden': result['hidden'], 'source_digest': source_digest(card, normalized)}

def publish(card, staged, current_revision):
    require(type(staged) is dict and set(staged) == {'base_revision','fields','hidden','source_digest'}, 'invalid_draft')
    require(type(current_revision) is int and current_revision >= 0 and type(staged['base_revision']) is int and current_revision == staged['base_revision'], 'revision_conflict')
    normalized = validate(staged['fields'])
    require(source_digest(card, normalized) == staged['source_digest'], 'source_conflict')
    preview(card, normalized, staged['hidden'])
    return {'revision': current_revision+1, 'fields': normalized, 'hidden': staged['hidden']}
