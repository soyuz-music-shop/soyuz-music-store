"""Read-only published content; no access to admin drafts through app role."""
from sqlalchemy import text
from app.stock_display import CONFIRMATION_SQL
from app.content_api import BASELINE, LEGACY, ROOT
from app.content_model import public_content, validate, product_refs
from app.own_media import display_response,valid_sha
from fastapi import HTTPException

def published(conn):
    r=conn.execute(text('SELECT revision,payload FROM store.content_public_v1')).mappings().one_or_none()
    rev=r['revision'] if r else 0
    data=validate(r['payload'] if r else BASELINE,LEGACY)
    stocks={row['ean']:row for row in conn.execute(text('SELECT p.ean,s.quantity,'+CONFIRMATION_SQL+' AS stock_confirmation_required FROM store.catalog_effective_v1 p LEFT JOIN store.storefront_shared_stock_v1 s USING(ean) WHERE p.ean=ANY(CAST(:ids AS text[]))'),{'ids':list(product_refs(data))}).mappings()}
    data=public_content(data,set(stocks))
    # Upgrade only the original paragraph. Keep all custom publications and drafts intact.
    previous = 'Уже более 25 лет СОЮЗ МЬЮЗИК – эксклюзивный представитель ведущих независимых западных рекорд-компаний на территории России и СНГ. Через наши руки прошли редкие тиражи, первые релизы культовых групп, эксклюзивы, которые люди искали годами. А ещё - десятки тысяч заказов, сотни благодарностей и бесконечно тёплая связь с теми, кто ценит музыку так же, как и мы.'
    about = data['about']
    if previous in about['paragraphs']:
        data = {**data, 'about': {**about, 'paragraphs': [
            BASELINE['about']['paragraphs'][2] if p == previous else p for p in about['paragraphs']
        ]}}
    for row in data['carousel']['slides']+data['banners']:
        if row['ean']:
            stock=stocks[row['ean']]
            qty=stock['quantity']
            row['stock_status']='unknown' if qty is None else 'in_stock' if qty>0 else 'out_of_stock'
            row['stock_confirmation_required']=qty is not None and qty>0 and bool(stock['stock_confirmation_required'])
        ref=row['image'];row['image']='/api/v1/catalog/content-media/'+ref[4:] if ref.startswith('own:') else '/assets/'+ref
    return {'revision':rev,**data}

def media(conn,sha):
    if not valid_sha(sha):raise HTTPException(404,'Image not found')
    row=conn.execute(text('SELECT metadata FROM store.content_media_public_v1 WHERE sha=:sha'),{'sha':sha}).mappings().one_or_none()
    return display_response(ROOT,sha,row['metadata'] if row else None)
