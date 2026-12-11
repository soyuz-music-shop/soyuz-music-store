"""Published editorial feed. A persistent file can be replaced without rebuilding the web image."""
import json
import re
from pathlib import Path
from fastapi import HTTPException
from fastapi.responses import FileResponse

BASELINE = Path(__file__).resolve().parent / 'storefront' / 'assets' / 'editorial-data.json'
PUBLISHED = Path('/app/own-media/editorial/feed.json')
IMAGES = PUBLISHED.parent / 'images'
MAX_BYTES = 2_000_000

def public_feed():
    path = PUBLISHED if PUBLISHED.is_file() else BASELINE
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError('oversized feed')
        value = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value, dict) or value.get('version') != 1 or not all(isinstance(value.get(k), list) for k in ('news', 'articles', 'marketplaces')):
            raise ValueError('invalid feed')
        return value
    except (OSError, ValueError, UnicodeError):
        raise HTTPException(503, 'Editorial feed unavailable') from None

def public_image(name):
    if not re.fullmatch(r'vk_-?\d+_\d+(?:_\d+)?\.(?:jpg|png|webp)', name):
        raise HTTPException(404, 'Image not found')
    path = IMAGES / name
    if not path.is_file() or path.stat().st_size > 5_000_000:
        raise HTTPException(404, 'Image not found')
    return FileResponse(path, headers={'Cache-Control':'public, max-age=3600','X-Content-Type-Options':'nosniff'})
