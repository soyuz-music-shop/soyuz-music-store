from fastapi import FastAPI
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from sqlalchemy import text
from app.db import engine
from app.catalog import router as catalog_router
from app.account_runtime import account_app, rate
from app.basket_http import create_router as create_basket_router
from app.notification_http import create_router as create_notification_router

from app.admin_runtime import AdminDispatch

app = FastAPI(title='SOYUZ Store foundation', docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(AdminDispatch)
REVISION = '0001_foundation'
app.include_router(catalog_router)
app.mount('/api/v1/account', account_app)
app.include_router(create_basket_router(engine(), 'https://shop.soyuz-music.ru', rate))
app.include_router(create_notification_router(engine(), 'https://shop.soyuz-music.ru', rate))

def readiness():
    db = engine()
    try:
        with db.connect() as conn:
            revision = conn.execute(text('SELECT version_num FROM store.alembic_version')).scalar_one()
            if revision != REVISION:
                raise RuntimeError('schema mismatch')
            if conn.execute(text("SELECT revision FROM store.customer_schema_revision")).scalars().all()!=['accounts_v1'] or conn.execute(text("SELECT revision FROM store.customer_mail_schema_revision")).scalars().all()!=['mail_v1']:
                raise RuntimeError('account schema mismatch')
            if conn.execute(text("SELECT revision,ddl_digest FROM store.customer_basket_schema_revision")).all()!=[('basket_v1','9dde0772c8b0ef0beb449d4623388a30c0b3be082e970cac7f3efc02273fbccf')] or conn.execute(text("SELECT revision,ddl_digest FROM store.customer_basket_merge_schema_revision")).all()!=[('basket_merge_v1','1f4244200e23b4585b862524a95ae22f149952efae61e332e92cdc694c937bc4')]:
                raise RuntimeError('basket schema mismatch')
            if conn.execute(text("SELECT revision,ddl_digest FROM store.customer_notification_preferences_schema_revision")).all()!=[('notification_preferences_v1','f36368188330fabb66d51b14fcfd22a6a4c0be88e908959edae1cf63bf378bab')]:
                raise RuntimeError('notification schema mismatch')
            if conn.execute(text("SELECT revision,ddl_digest FROM store.customer_notification_events_schema_revision")).all()!=[('notification_events_v1','8b6bd59b303b664e025f71e3593a8208a661ac2f5cf16e4402eaf07bc5d643d1')]:
                raise RuntimeError('notification events schema mismatch')
        return True
    except Exception:
        return False
    finally:
        db.dispose()

@app.get('/health/live')
def live():
    return {'status': 'ok', 'release': 'M426', 'sales_enabled': False}

@app.get('/health/ready')
def ready():
    ok = readiness()
    return JSONResponse({'status': 'ok' if ok else 'unavailable', 'release': 'M426', 'sales_enabled': False}, status_code=200 if ok else 503)

STOREFRONT = Path(__file__).resolve().parent / 'storefront'
app.mount('/assets', StaticFiles(directory=STOREFRONT / 'assets'), name='storefront-assets')

@app.get('/')
def index():
    return FileResponse(STOREFRONT / 'index.html', media_type='text/html', headers={'Cache-Control': 'no-store', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https://ir.ozone.ru; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'", 'X-Content-Type-Options': 'nosniff'})

@app.get('/account.html')
def account_page():
    return FileResponse(STOREFRONT / 'account.html', media_type='text/html', headers={'Cache-Control': 'no-store', 'Referrer-Policy':'no-referrer', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'", 'X-Content-Type-Options':'nosniff'})

@app.get('/offer.html')
def offer_page():
    return FileResponse(STOREFRONT / 'offer.html', media_type='text/html', headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'", 'X-Content-Type-Options': 'nosniff'})

@app.get('/privacy.html')
def privacy_page():
    return FileResponse(STOREFRONT / 'privacy.html', media_type='text/html', headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'", 'X-Content-Type-Options': 'nosniff'})

@app.get('/consent.html')
def consent_page():
    return FileResponse(STOREFRONT / 'consent.html', media_type='text/html', headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'", 'X-Content-Type-Options': 'nosniff'})

from app.editorial import public_feed, public_image

app.get('/api/v1/editorial')(public_feed)
app.get('/api/v1/editorial/images/{name}')(public_image)

def editorial_page(name):
    def page():
        return FileResponse(STOREFRONT / name, media_type='text/html', headers={
            'Cache-Control':'no-store','Referrer-Policy':'no-referrer',
            'Content-Security-Policy':"default-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
            'X-Content-Type-Options':'nosniff'})
    return page

for filename in ('news.html','articles.html','publication.html'):
    app.add_api_route('/'+filename, editorial_page(filename), methods=['GET'], name=filename)
