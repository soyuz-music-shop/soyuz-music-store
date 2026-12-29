"""Offline Chromium smoke test. Set TEST_ADMIN_UI to server-199/app/admin_ui.

Run with Playwright for Python. TEST_CHROMIUM can override the browser path.
All requests are intercepted in memory. No real accounts or operations.
"""
import os
import uuid
from pathlib import Path
from urllib.parse import urlparse



def check():
    from playwright.sync_api import sync_playwright

    base = Path(os.getenv('TEST_ADMIN_UI','app/admin_ui'))
    assets = Path(__file__).resolve().parent
    csp = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self' https://ir.ozone.ru; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    settings = dict(mode='seller',payer='shop',ttl_minutes=15,enabled=False,version=2)
    order = dict(order_id='S0001',mode='seller',created_at=1700000000,state='processing',payment='paid',inventory='ozon',delivery='packing',goods_minor=20000,delivery_minor=0,total_minor=20000,refunded_minor=0,shadow_id='sh1',pay_id='pay1',lines=[
        dict(ean='0000000000034',title='<img src=x onerror=alert()>',quantity=2,unit_price_minor=10000,refunded_quantity=0)],
        shipments=[dict(id='parcel-1',status='packing',tracking_url='https://ozon.ru.malware.invalid/x'),
                   dict(id='parcel-2',status='cancelled',tracking_url='https://www.ozon.ru/tracking')],
        events=[dict(at=1700000000,source='shadow',kind='updated',error='retry')])
    draft=dict(order,order_id='B0002', mode='b2c',inventory='inventory_confirmed',delivery='draft',shipments=[dict(id='draft1',status='draft')],methods=[dict(id='method-01',name='Тестовый склад')])
    delivered=dict(order,order_id='S0003',delivery='delivered',shipments=[dict(id='parcel3',status='delivered')])
    extra = '<link rel="stylesheet" href="/admin/pay.css"><script defer src="/admin/pay.js"></script>'
    html = (base/'index.html').read_text(encoding='utf-8')
    if '/admin/pay.js' not in html: html=html.replace('</head>',extra+'</head>')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('TEST_CHROMIUM'), headless=True)
        for role, width in [('owner',1280),('owner',360),('administrator',1280),('password',360)]:
            page = browser.new_page(viewport={'width':width,'height':750})
            page.set_default_timeout(2500)
            posts, errors, gets = [], [], []
            page.on('pageerror',lambda e: errors.append(str(e)))
            page.on('console',lambda msg:errors.append(msg.text) if 'Content Security Policy' in msg.text else None)
            def handle(r):
                path=urlparse(r.request.url).path
                if path=='/admin/':return r.fulfill(body=html,content_type='text/html',headers={'Content-Security-Policy':csp})
                if path in ['/admin/admin.css','/admin/admin.js']: return r.fulfill(path=base/path.split('/')[-1])
                if path in ['/admin/pay.css','/admin/pay.js']:return r.fulfill(path=assets/('admin.'+path.split('.')[-1]))
                if path=='/api/v1/admin/session':return r.fulfill(json=dict(role=role if role!='password' else 'owner',permissions=['catalog'],must_change_password=role=='password',csrf='token',mfa_enabled=False))
                if path=='/api/v1/admin/ip':return r.fulfill(json=dict(ip='localhost',revision=2,enabled=False,entries=[]))
                if path=='/api/v1/admin/pay':
                    if r.request.method=='GET':
                        gets.append(True)
                        return r.fulfill(json=dict(settings=settings,orders=[order,draft,delivered],ready=False,catalog=dict(total=4,source_count=5,generated_at=1700000000,available=2,avito=2,formula=1,missing=1)))
                    posts.append((r.request.headers.get('x-csrf-token'),r.request.post_data_json))
                    if r.request.post_data_json['action']=='refresh':
                        return r.fulfill(status=403,json={'error':'fresh_auth_required'})
                    return r.fulfill(json={'ok':True})
                if path.startswith('/api/v1/admin/'):return r.fulfill(json={})
                r.abort()
            page.route('**/*',handle)
            try:
                page.goto('https://admin.test/admin/')
                page.wait_for_selector('#panel')
                tab=page.locator('[data-view="pay-orders"]')
                if role!='owner':
                    assert not tab.is_visible() and not gets and not errors
                    page.close()
                    continue
                def press(selector,answer='accept'):
                    page.click(selector)
                    if answer=='accept':
                        with page.expect_response(lambda r:r.url.endswith('/pay') and r.request.method=='GET'):
                            page.click('#admin-confirm-dialog [value=accept]')
                    else:
                        page.click('#admin-confirm-dialog [value=cancel]')
                    page.wait_for_selector('#view-pay summary')
                def check_size():
                    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), page.evaluate('document.documentElement.scrollWidth')
                tab.click()
                page.click('#view-pay summary >> nth=0')
                assert page.locator('#view-pay img').count()==0
                page.wait_for_selector('#view-pay a')
                assert page.locator('#view-pay a').count()==1
                assert '0000000000034' in page.inner_text('#view-pay')
                assert 'МСК' in page.inner_text('#view-pay')
                assert 'По формуле Shadow 1' in page.inner_text('#view-pay')
                assert 'retry' in page.inner_text('#view-pay')
                check_size()
                press('#view-pay button:has-text("Запросить сверку")')
                page.wait_for_selector('#view-pay p:has-text("Подтвердите личность")')
                assert posts[-1]==('token',dict(action='refresh',order_id='S0001'))
                page.click('[data-view="pay-finance"]')
                page.click('#view-pay summary >> nth=0')
                assert page.is_disabled('#view-pay input[type="checkbox"]')
                page.wait_for_selector('#view-pay p:has-text("Возврат доступен после сверки")')
                assert not page.locator('#view-pay button:has-text("Запросить возврат")').count()
                page.click('#view-pay summary >> nth=2')
                assert page.is_disabled('#view-pay button:has-text("Запросить возврат")')
                page.fill('#view-pay details input','3')
                assert page.is_disabled('#view-pay button:has-text("Запросить возврат")')
                page.fill('#view-pay details input','1')
                press('#view-pay button:has-text("Запросить возврат")','cancel')
                assert len(posts)==1
                press('#view-pay button:has-text("Запросить возврат")')
                key=posts[-1][1]['key']
                assert uuid.UUID(key).version==4 and posts[-1]==('token',dict(action='refund',expected_refunded_minor=0,order_id='S0003',items=[dict(ean='0000000000034',quantity=1)],key=key))
                page.fill('#view-pay details input','1')
                press('#view-pay button:has-text("Запросить возврат")')
                assert posts[-1][1]['key']==key
                page.click('#view-pay button:has-text("Выбрать всё")')
                press('#view-pay button:has-text("Запросить возврат")')
                assert posts[-1][1]['items'][0]['quantity']==2
                check_size()
                page.click('[data-view="pay-shipping"]')
                page.select_option('#view-pay select >> nth=0','b2c')
                page.select_option('#view-pay select >> nth=1','split')
                page.fill('#view-pay .pay-fields input[inputmode=decimal]','234,56')
                page.fill('#view-pay .pay-fields input[type=number]','20')
                press('#view-pay button:has-text("Сохранить настройки")')
                assert posts[-1]==('token',dict(action='configure',settings=dict(mode='b2c',payer='split',limit_minor=23456,ttl_minutes=20,enabled=False,version=2)))
                page.click('#view-pay summary >> nth=0')
                check_size()
                press('#view-pay button:has-text("Отменить отправление")')
                assert posts[-1][1]['action']=='cancel_shipment' and posts[-1][1]['shipment_id']=='parcel-1'
                assert not page.locator('#view-pay button:has-text("Создать отправление")').count()
                page.click('#view-pay summary >> nth=1')
                page.select_option('#view-pay details select','method-01')
                for i,value in enumerate([350,350,55,720]):
                    page.fill(f'#view-pay details .pay-fields input >> nth={i}',str(value))
                press('#view-pay button:has-text("Создать отправление")')
                pack=posts[-1][1]
                assert pack['action']=='pack' and pack['method_id']=='method-01' and pack['order_id']=='B0002'
                assert pack['dimensions']==dict(length=350,width=350,height=55,weight=720)
                check_size()
                page.click('[data-view="security"]')
                assert page.locator('#view-pay').is_hidden() and 'S0001' not in page.text_content('#view-pay')
                tab.click()
                page.wait_for_selector('#view-pay summary')
                page.click('#logout')
                page.wait_for_selector('#login')
                assert page.locator('#view-pay').is_hidden() and 'S0001' not in page.text_content('#view-pay')
                assert not errors,errors
                page.close()
            finally:
                print(role,width,len(gets),len(posts),errors)
        browser.close()


if __name__ == "__main__":
    check()
