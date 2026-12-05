"""Read-only published content; no access to admin drafts through app role."""
from sqlalchemy import text
from app.content_api import BASELINE, LEGACY, ROOT
from app.content_model import public_content, validate, product_refs
from app.own_media import display_response,valid_sha
from fastapi import HTTPException

def published(conn):
    r=conn.execute(text('SELECT revision,payload FROM store.content_public_v1')).mappings().one_or_none()
    rev=r['revision'] if r else 0
    data=validate(r['payload'] if r else BASELINE,LEGACY)
    stocks={row['ean']:row['quantity'] for row in conn.execute(text('SELECT p.ean,s.quantity FROM store.catalog_effective_v1 p LEFT JOIN store.storefront_shared_stock_v1 s USING(ean) WHERE p.ean=ANY(CAST(:ids AS text[]))'),{'ids':list(product_refs(data))}).mappings()}
    data=public_content(data,set(stocks))
    for row in data['carousel']['slides']+data['banners']:
        if row['ean']:
            qty=stocks[row['ean']]
            row['stock_status']='unknown' if qty is None else 'in_stock' if qty>0 else 'out_of_stock'
        ref=row['image'];row['image']='/api/v1/catalog/content-media/'+ref[4:] if ref.startswith('own:') else '/assets/'+ref
    return {'revision':rev,**data}

def media(conn,sha):
    if not valid_sha(sha):raise HTTPException(404,'Image not found')
    row=conn.execute(text('SELECT metadata FROM store.content_media_public_v1 WHERE sha=:sha'),{'sha':sha}).mappings().one_or_none()
    return display_response(ROOT,sha,row['metadata'] if row else None)
