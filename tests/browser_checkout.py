"""Offline DOM tests. Use Python Playwright with its Chromium, or set TEST_CHROMIUM.

Set TEST_STOREFRONT to the built server/app/storefront for the 199 integration tests.
"""
import hashlib
import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect


ROOT = Path(__file__).resolve().parents[1]
BUILD = os.getenv('TEST_STOREFRONT')
SHOP = 'https://shop.soyuz-music.ru'
PAGES = 'https://soyuz-music-shop.github.io'
PROJECT = '/soyuz-music-store/'
DEMO = PAGES + PROJECT + '?test=ozon'
HOSTED = 'https://checkout.invalid/provider'
CSRF = 'c' * 43
ORDER = 'f7ca55e3-7ae4-45ca-9c52-6deea96f2689'
QUOTE = 'b34332d2-8e43-49e1-9af7-914108cbbb0a'
PRODUCTS = [
    dict(id='LP-001', artist='Тест', title='Пластинка (LP)', category='vinyl', price=1299.50, stock=2, available=True),
    dict(id='CD-002', artist='Второй', title='Диск (CD)', category='cd', price=700, stock=1, available=True),
    dict(id='MC-003', artist='Третий', title='Кассета', category='tape', price=500, stock=0, available=False)
]
LINE = dict(ean='0000000000012', title='Тест (LP)', offer_id='LP-001', quantity=1, unit_price_minor=129950)


class CheckoutUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(executable_path=os.getenv('TEST_CHROMIUM') or os.getenv('CHROMIUM_BIN'),
                                             args=['--disable-gpu'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.ctx = self.browser.new_context(offline=True, service_workers='block', locale='ru-RU')
        self.ctx.route('**/*', self.route)
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(3000)
        self.errors = []
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))
        self.seen = []
        self.hosted = []
        self.api_attempts = []
        self.quote = dict(ok=True, quote_id=QUOTE, mode='seller', payer='shop', lines=[LINE],
                          goods_minor=129950, total_minor=129950, delivery_minor=0)
        self.order = dict(self.quote, order_id=ORDER, payment='pending', payment_url=None, can_retry=False,
                          refunded_minor=0, shipments=[])
        self.fail_once = False
        self.products = PRODUCTS
        self.overrides = None
        self.shadow = None
        self.shadow_requests = 0
        self.server = False
        self.pay_enabled = False
        self.dialog = self.page.locator('#pay-dialog')
        self.title = self.page.locator('#pay-title')

    def tearDown(self):
        self.ctx.close()
        self.assertEqual(self.errors, [])

    def route(self, route):
        req = route.request
        url = urlsplit(req.url)
        if (req.method != 'GET' or '/api/' in url.path or
                req.resource_type in ('fetch', 'xhr', 'ping', 'eventsource') and
                (url.hostname != 'soyuz-music-shop.github.io' or url.path not in {
                    PROJECT + name for name in ('products.json', 'admin-overrides.json',
                                                'site-content.json', 'editorial-data.json')
                })):
            self.api_attempts.append((req.method, url.hostname, url.path))
        if req.url == HOSTED:
            self.hosted.append(req.headers)
            return route.fulfill(content_type='text/html', body='<p>Hosted payment fixture</p>')
        if url.hostname not in ('shop.soyuz-music.ru', 'soyuz-music-shop.github.io'):
            return route.abort()
        if url.path.startswith('/api/v1/pay/'):
            endpoint = url.path.removeprefix('/api/v1/pay/')
            self.seen.append((req.method, endpoint, req.post_data_json))
            if req.method == 'POST':
                if req.headers.get('x-csrf-token') != CSRF or req.headers.get('content-type') != 'application/json':
                    return route.fulfill(status=403, json={'ok': False, 'error': 'forbidden'})
                if endpoint == 'quote':
                    return route.fulfill(status=200 if self.quote['ok'] else 409, json=self.quote)
                if self.fail_once:
                    self.fail_once = False
                    return route.abort()
                if endpoint in ('orders', f'orders/{ORDER}/retry'):
                    return route.fulfill(json=self.order)
            if req.method == 'GET':
                if endpoint == 'orders':
                    return route.fulfill(json=dict(ok=True, orders=[self.order]))
                if endpoint == f'orders/{ORDER}':
                    return route.fulfill(json=self.order)
            return route.fulfill(status=404, json=dict(ok=False, error='not_found'))
        if self.server:
            return self.server_route(route, url.path)
        # Serve identical static files under a project path, the root and a decoy path.
        path = url.path.removeprefix(PROJECT).removeprefix('/another-site/').strip('/') or 'index.html'
        if path == 'products.json':
            return route.fulfill(json=self.products)
        if path == 'admin-overrides.json' and self.overrides is not None:
            return route.fulfill(json=self.overrides)
        if path == 'data/shadow-catalog-v1.json':
            self.shadow_requests += 1
            if self.shadow is None:
                return route.fulfill(status=404, body='Not found')
            return route.fulfill(json=self.shadow)
        if path == 'editorial-data.json':
            return route.fulfill(json={'posts': []})
        if '/' not in path and path.endswith(('.html', '.css', '.js', '.json')) and (ROOT/path).is_file():
            return route.fulfill(path=ROOT/path)
        return route.abort()

    def server_route(self, route, path):
        unknown = dict(ean='0000000000005', category='cd', name='CD без цены', price_minor=None,
                       stock_as_of=None, in_stock_at_snapshot=False, can_purchase=False)
        priced = dict(unknown, ean=LINE['ean'], name='LP', price_minor=129950, in_stock_at_snapshot=True)
        shared = dict(sales_enabled=False, data_mode='shared', total=2)
        body = {
            '/api/v1/account/me': dict(account=dict(id=ORDER, name='Тест', first_name='А', last_name='Б',
                                                      email='buyer@example.invalid', phone=None, phone_verified=False)),
            '/api/v1/notifications': dict(waitlist=[], newsletter={'enabled': False, 'scope': 'all'}),
            '/api/v1/notifications/inbox': dict(items=[], unread_count=0, next_offset=None),
            '/api/v1/basket': dict(cart=[dict(name='LP', ean=LINE['ean'], amount_minor=129950,
                                             line_total_minor=129950, quantity=1, status='available_at_snapshot')],
                                   cart_total_minor=129950, cart_quantity=1, favorites=[],
                                   sales_enabled=False, pay_enabled=self.pay_enabled, stock_mode='shared'),
            '/api/v1/basket/orders': dict(orders=[], next_after=None),
            '/api/v1/catalog': dict(shared, items=[unknown, priced], next_offset=None),
            '/api/v1/catalog/summary': dict(shared, categories={'vinyl': 1, 'cd': 1}, max_price_minor=129950),
            '/api/v1/catalog/item': unknown,
            '/api/v1/catalog/labels': dict(items=[]),
            '/api/v1/catalog/content': dict(revision=0, carousel={'enabled': False})
        }.get(path)
        if body is not None:
            return route.fulfill(json=dict(ok=True, **body))
        if path == '/api/v1/basket/checkout':
            self.errors.append('legacy checkout was called')
        asset = path.strip('/') or 'index.html'
        if '..' in asset or not (asset.startswith('assets/') or asset in ('account.html', 'index.html')):
            return route.abort()
        file = Path(BUILD)/asset
        if not file.is_file():
            return route.abort()
        csp = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'"
        return route.fulfill(path=file, headers={'Content-Security-Policy': csp} if asset.endswith('.html') else {})

    def visit(self, origin=SHOP, query='', authenticated=True, legacy=False):
        if not legacy and self.products is PRODUCTS:
            row = self.snapshot()
            self.products.append(dict(self.products[0], **PRODUCTS[1], ean='002', sku='51', ozonProductId='102'))
            self.shadow['items'].append(dict(row, ean='002', offer_id='CD-002', sku='51', product_id='102',
                                             title='Диск', price_minor=70000))
            self.shadow['items_count'] = 2
        if authenticated:
            self.ctx.add_cookies([dict(url=SHOP + '/', name='__Host-soyuz-csrf', value=CSRF, secure=True)])
        self.page.goto(origin + '/' + query)
        expect(self.page.locator('[data-buy="LP-001"]').first).to_be_attached()

    def basket(self):
        self.page.locator('[data-buy="LP-001"]').first.click()
        self.page.locator('#cart-button').click()

    def check_width(self, selector):
        self.assertTrue(self.page.locator(selector).evaluate('(el) => el.scrollWidth <= el.clientWidth + 1'))

    def demo_step(self, label):
        expect(self.dialog).to_be_visible()
        expect(self.dialog).to_contain_text(re.compile('тест|пример', re.IGNORECASE))
        expect(self.dialog.locator('a, iframe, form, input, textarea, [contenteditable=true]')).to_have_count(0)
        self.check_width('#pay-dialog')
        self.dialog.get_by_role('button', name=label, exact=True).click()

    def demo_cart(self):
        self.page.set_viewport_size(dict(width=360, height=700))
        self.page.goto(DEMO)
        expect(self.page.locator('#checkout-demo')).to_be_visible()
        expect(self.page.locator('#cart-count')).to_have_text('0')
        expect(self.page.locator('#favorite-count')).to_have_text('0')
        expect(self.page.locator('#account-button')).to_be_hidden()
        self.check_width('#checkout-demo')
        self.page.locator('#demo-start').click()
        expect(self.page.locator('#cart-dialog')).to_be_visible()
        expect(self.page.locator('#cart-count')).to_have_text('1')
        self.check_width('#cart-dialog')
        expect(self.page.locator('.checkout-button')).to_have_text('Оформить тестовый заказ')

    def assert_demo_isolated(self):
        self.assertEqual(self.page.url, DEMO)
        self.assertFalse(self.seen or self.hosted)
        self.assertEqual(self.shadow_requests, 0)
        self.assertEqual(self.api_attempts, [])
        self.assertEqual(len(self.ctx.pages), 1)

    def test_pages_auto_archive_uses_fbs_stock_and_manual_stays_blocked(self):
        self.products = [
            dict(PRODUCTS[0], ean='00123', ozonArchive='auto'),
            dict(PRODUCTS[1], ean='00456', ozonArchive='manual'),
            dict(PRODUCTS[2], ean='00789', ozonArchive='archived', available=True, stock=5),
            dict(PRODUCTS[2], id='empty', ean='00000', ozonArchive='auto'),
            dict(PRODUCTS[1], id='live', ean='123')
        ]
        override = {'available': True, 'stock': 10, 'ozonArchive': None}
        self.overrides = {'items': {key: override for key in ('LP-001', 'empty', 'CD-002')}}
        self.demo_cart()
        expect(self.page.locator('#cart-items [data-offer="LP-001"]')).to_have_count(1)
        expect(self.page.locator('[data-buy]')).to_have_count(2)
        self.assertEqual(self.page.evaluate('() => products.map(cartLimit)'), [2, 0, 0, 0, 1])
        self.assert_demo_isolated()
        self.page.goto(PAGES + PROJECT)
        expect(self.page.locator('[data-buy="live"]')).to_have_count(1)
        expect(self.page.locator('[data-buy="LP-001"]')).to_have_count(1)
        expect(self.page.locator('[data-buy]')).to_have_count(2)
        self.page.evaluate("localStorage.setItem('soyuz-cart', JSON.stringify(['empty','CD-002']))")
        self.page.reload()
        self.page.locator('[data-buy="live"]').wait_for()
        self.page.locator('#cart-button').click()
        expect(self.page.locator('#cart-items .cart-warning')).to_have_count(2)
        expect(self.page.locator('.checkout-button')).to_be_disabled()

    def test_demo_barcode_cassette_id_is_not_evidence(self):
        code = '4610297811096'
        cassette = dict(PRODUCTS[2], id=code, stock=1, available=True, source='ozon-api', specs={})
        for supplied in (False, True):
            with self.subTest(supplied=supplied):
                self.products = [dict(cassette, ean=code, specs={'Штрихкод': code}) if supplied else cassette]
                self.demo_cart()
                cart = self.page.locator('#cart-items').inner_text()
                self.page.locator('.checkout-button').click()
                expect(self.dialog).to_be_visible()
                payment = self.dialog.inner_text()
                if supplied:
                    self.assertIn(code, cart)
                    self.assertIn(code, payment)
                    self.assertNotIn('Штрихкод не указан', payment)
                else:
                    self.assertNotIn(code, cart)
                    self.assertNotIn(code, payment)
                    self.assertIn('Штрихкод не указан', payment)
                self.assert_demo_isolated()

    def test_demo_barcode_ambiguous_or_numeric(self):
        code, other = '4610297811096', LINE['ean']
        cases = {
            'duplicate across cards': [dict(PRODUCTS[0], ean=code), dict(PRODUCTS[1], specs={'Штрихкод': code})],
            'duplicate reversed': [dict(PRODUCTS[1], specs={'Штрихкод': code}), dict(PRODUCTS[0], ean=code)],
            'conflicting specs': [dict(PRODUCTS[0], ean=code, specs={'Штрихкод': other})],
            'conflicting barcodes': [dict(PRODUCTS[0], ean=code, barcodes=[code, other])],
            'numeric ean': [dict(PRODUCTS[0], ean=int(code))],
            'numeric specs': [dict(PRODUCTS[0], specs={'Штрихкод': int(code)})],
            'numeric barcodes': [dict(PRODUCTS[0], barcodes=[int(code)])],
            'mixed ean and specs': [dict(PRODUCTS[0], ean=code, specs={'Штрихкод': int(code)})],
            'mixed ean and barcodes': [dict(PRODUCTS[0], ean=code, barcodes=[int(code)])]
        }
        for name, products in cases.items():
            with self.subTest(case=name):
                self.products = products
                self.demo_cart()
                self.page.locator('.checkout-button').click()
                expect(self.dialog).to_be_visible()
                payment = self.dialog.inner_text()
                self.assertIn('Штрихкод не указан', payment)
                self.assertNotIn(code, payment)
                self.assertNotIn(other, payment)
                self.assert_demo_isolated()

    def test_demo_barcode_specs_preserve_leading_zeros(self):
        code = LINE['ean']
        self.products = [dict(PRODUCTS[0], specs={'Штрихкод': code})]
        for override in (None, {'items': {'LP-001': {'specs': {}}}}):
            with self.subTest(override=override):
                self.overrides = override
                self.demo_cart()
                self.assertIn(code, self.page.locator('#cart-items').inner_text())
                self.page.locator('.checkout-button').click()
                expect(self.dialog).to_be_visible()
                self.assertIn(code, self.dialog.inner_text())
                self.assertNotIn('Штрихкод не указан', self.dialog.inner_text())
                self.assert_demo_isolated()

    def test_demo_barcode_mixed_basket(self):
        first, second = LINE['ean'], '0000000000005'
        self.products = [dict(PRODUCTS[0], ean=first), dict(PRODUCTS[1], specs={'Штрихкод': second}),
                         dict(PRODUCTS[2], stock=1, available=True)]
        self.demo_cart()
        self.page.locator('#cart-dialog .close-button').click()
        for offer in ('CD-002', 'MC-003'):
            self.page.locator(f'[data-buy="{offer}"]').first.click()
        self.page.locator('#cart-button').click()
        expect(self.page.locator('#cart-count')).to_have_text('3')
        warning = 'Штрихкод не указан'
        cart = self.page.locator('#cart-items')
        self.assertIn(first, cart.locator('[data-offer="LP-001"]').inner_text())
        self.assertIn(second, cart.locator('[data-offer="CD-002"]').inner_text())
        self.assertIn(warning, cart.locator('[data-offer="MC-003"]').inner_text())
        self.assertEqual(cart.inner_text().count(warning), 1)
        self.page.locator('.checkout-button').click()
        expect(self.dialog).to_be_visible()
        rows = self.dialog.locator('.pay-items .pay-row')
        expect(rows).to_have_count(3)
        self.assertIn(warning, self.dialog.inner_text())
        for title, expected, unexpected in (('Пластинка', first, second), ('Диск', second, first)):
            text = rows.filter(has_text=title).inner_text()
            self.assertIn(expected, text)
            self.assertNotIn(unexpected, text)
            self.assertNotIn(warning, text)
        problem = rows.filter(has_text='Кассета').inner_text()
        self.assertIn(warning, problem)
        self.assertNotIn(first, problem)
        self.assertNotIn(second, problem)
        self.demo_step('В корзину')
        self.assert_demo_isolated()

    def test_demo_pickup_decline_retry_refund_isolated(self):
        self.page.goto(PAGES + PROJECT)
        self.page.locator('[data-buy="CD-002"]').click()
        self.page.locator('[data-favorite="CD-002"]').click()
        storage = "() => ['soyuz-cart','soyuz-favorites'].map(k => localStorage.getItem(k))"
        previous = self.page.evaluate(storage)
        self.assertEqual(previous, ['["CD-002"]', '["CD-002"]'])
        self.api_attempts.clear()
        self.demo_cart()
        expect(self.page.locator('#cart-items [data-offer="LP-001"]')).to_have_count(1)
        self.page.locator('[data-step="1"]').click()
        expect(self.page.locator('#cart-total')).to_have_text('2 599 ₽')
        self.page.locator('.checkout-button').click()
        expect(self.dialog).to_contain_text('Штрихкод не указан')
        expect(self.dialog.get_by_role('button', name='Продолжить')).to_be_disabled()
        self.demo_step('Пункт выдачи Ozon')
        self.demo_step('Продолжить')
        expect(self.dialog).to_contain_text('Пункт выдачи Ozon')
        self.demo_step('Отказ')
        expect(self.title).to_contain_text('Оплата не прошла')
        self.demo_step('Повторить попытку')
        self.demo_step('Успешная оплата')
        expect(self.title).to_contain_text('Оплачено')
        self.demo_step('Показать возврат')
        expect(self.title).to_contain_text('Деньги возвращены')
        self.demo_step('В корзину')
        expect(self.dialog).to_be_hidden()
        expect(self.page.locator('#cart-dialog')).to_be_visible()
        self.assert_demo_isolated()
        self.assertEqual(self.page.evaluate(storage), previous)
        self.page.locator('#cart-dialog .close-button').click()
        self.page.get_by_role('link', name='Выйти из теста').click()
        expect(self.page).to_have_url(PAGES + PROJECT)
        expect(self.page.locator('#checkout-demo')).to_be_hidden()
        expect(self.page.locator('#favorite-count')).to_have_text('1')
        self.page.locator('#cart-button').click()
        expect(self.page.locator('#cart-items [data-offer="CD-002"]')).to_have_count(1)
        expect(self.page.locator('#cart-count')).to_have_text('1')
        expect(self.page.locator('.checkout-button')).to_be_disabled()

    def test_one_ruble_order_is_separate_and_fails_closed(self):
        target = PAGES + PROJECT + 'test-1.html'
        self.page.set_viewport_size(dict(width=320, height=660))
        self.page.goto(DEMO)
        expect(self.page.locator('#demo-start')).to_be_enabled()
        self.page.evaluate("localStorage.setItem('soyuz-cart', JSON.stringify(['CD-002']))")
        self.page.get_by_role('link', name='Тест за 1 ₽').click()
        expect(self.page).to_have_url(target)
        for url in (target, target+'?success=true&price=10000#https://pay.ozon.ru/unverified',
                    target+'#https://other.invalid'):
            self.page.goto(url)
            self.page.reload()
            expect(self.page.locator('h2')).to_have_text('Тест')
            expect(self.page.locator('.pay-total strong')).to_have_text('1 ₽')
            expect(self.page.locator('#bank')).to_be_hidden()
            expect(self.page.locator('a#bank[href], form, iframe, input')).to_have_count(0)
            expect(self.page.locator('#pending')).to_be_disabled()
            expect(self.page.locator('[role=status]')).to_contain_text('откройте личную тестовую ссылку')
            self.check_width('body')
        self.assertEqual(self.page.evaluate("localStorage.getItem('soyuz-cart')"), '["CD-002"]')
        self.assertFalse(self.api_attempts or self.seen or self.hosted or self.shadow_requests)

    def test_one_ruble_return_does_not_confirm_or_repeat_charge(self):
        target = PAGES + PROJECT + 'test-1.html'
        for result in ('success', 'fail', 'success&return=fail', 'paid'):
            self.page.goto(target + '?return=' + result + '#https://unverified.invalid')
            expect(self.page).to_have_url(target)
            expect(self.page.locator('h1')).to_have_text('Проверка платежа')
            expect(self.page.locator('[role=status]')).to_contain_text('не подтверждён')
            expect(self.page.locator('#bank')).to_be_hidden()
            expect(self.page.locator('#pending')).to_be_hidden()
            expect(self.page.locator('a#bank[href], form, iframe, input')).to_have_count(0)
            expect(self.page.locator('.pay-total strong')).to_have_text('1 ₽')
        self.assertFalse(self.api_attempts or self.seen or self.hosted or self.shadow_requests)

    def test_one_ruble_private_link_only_for_verified_test_fixture(self):
        # Offline fixture only. No provider traffic or real approval in the deployed file.
        link = 'https://test-fixture.ozon.ru/fixture'
        config = dict(sha256=hashlib.sha256(link.encode()).hexdigest(),
                      host='test-fixture.ozon.ru', amountMinor=100, currency='643', delivery=False,
                      quantity=1, name='Тест', test=True,
                      until=int((datetime.now(timezone.utc).timestamp()+120)*1000))
        template = (ROOT / 'test-1.js').read_text()
        active = {}
        def script(route):
            source = re.sub(r'const approved = [^;]*;', lambda m: 'const approved = '+json.dumps(active)+';', template, count=1)
            route.fulfill(content_type='application/javascript', body=source)
        self.page.route('**/test-1.js*', script)
        for override in ({}, {'test': False}, {'amountMinor': 1000}, {'delivery': True}, {'quantity': 2},
                         {'until': 1}, {'sha256': 'wrong'}, {'host': 'other.invalid'}):
            active = dict(config, **override)
            self.page.goto('about:blank')
            self.page.goto(PAGES + PROJECT + 'test-1.html#' + link)
            expect(self.page).to_have_url(PAGES + PROJECT + 'test-1.html')
            if override:
                expect(self.page.locator('#bank')).to_be_hidden()
                expect(self.page.locator('a#bank[href]')).to_have_count(0)
            else:
                expect(self.page.locator('#bank')).to_be_visible()
                expect(self.page.locator('#bank')).to_have_attribute('href', link)
        self.assertFalse(self.api_attempts or self.seen or self.hosted or self.shadow_requests)

    def test_demo_warehouse_pickup_zero_fee(self):
        self.products = [dict(PRODUCTS[0], ean=LINE['ean'])]
        self.demo_cart()
        self.page.set_viewport_size(dict(width=320, height=660))
        self.page.locator('[data-step="1"]').click()
        self.page.locator('.checkout-button').click()
        method = 'Забрать у нас'
        option = self.dialog.get_by_role('button', name=method, exact=True)
        expect(option).to_contain_text('0 ₽')
        expect(option).to_contain_text('100% предоплата')
        expect(option).to_contain_text('Склад «Союз Мьюзик»')
        expect(option).to_have_accessible_description('Склад «Союз Мьюзик». Бесплатно. 100% предоплата.')
        expect(self.dialog.locator('.demo-method-note')).to_contain_text('«Самовывоз» означает получение в пункте выдачи Ozon')
        expect(self.dialog.get_by_role('button', name=re.compile('Самовывоз', re.I))).to_have_count(0)
        self.check_width('.demo-warehouse')
        expect(option).to_have_attribute('aria-pressed', 'false')
        expect(self.dialog.get_by_role('button', name='Продолжить')).to_be_disabled()
        self.demo_step(method)
        expect(option).to_have_attribute('aria-pressed', 'true')
        for action in ('Продолжить', 'Успешная оплата', 'Показать возврат', 'В корзину'):
            expect(self.dialog).to_contain_text('Склад «Союз Мьюзик»')
            expect(self.dialog).to_contain_text('100% предоплата')
            expect(self.dialog).to_contain_text('Согласуйте время выдачи заранее')
            expect(self.dialog).to_contain_text('банк подтвердит полную оплату')
            expect(self.dialog).not_to_contain_text('Самовывоз')
            expect(self.dialog).not_to_contain_text('Ozon Pay')
            expect(self.dialog).to_contain_text(LINE['ean'])
            summary = self.dialog.locator('.pay-summary')
            expect(summary.locator('.pay-row').filter(has_text='Доставка').locator('strong')).to_have_text('0,00 ₽')
            expect(summary.locator('.pay-row').filter(has_text='Товары').locator('strong')).to_have_text('2 599,00 ₽')
            expect(summary.locator('.pay-total strong')).to_have_text('2 599,00 ₽')
            self.demo_step(action)
        expect(self.dialog).to_be_hidden()
        expect(self.page.locator('#cart-count')).to_have_text('2')
        self.assert_demo_isolated()

    def test_demo_warehouse_never_authorizes_release(self):
        self.demo_cart()
        self.page.set_viewport_size(dict(width=320, height=660))
        self.page.locator('.checkout-button').click()
        self.demo_step('Забрать у нас')
        self.demo_step('Продолжить')
        for action, title in (('Отказ', 'Оплата не прошла'), ('Ожидание', 'Ожидаем подтверждение'),
                              ('Показать подтверждение', 'Оплачено'),
                              ('Показать возврат', 'Деньги возвращены')):
            self.demo_step(action)
            expect(self.title).to_contain_text(title)
            preview = self.dialog.locator('.pay-row').filter(has_text='Пример для сотрудника')
            expect(preview.locator('strong')).to_have_text('Можно выдавать' if title == 'Оплачено' else 'Не выдавать')
            expect(self.dialog).to_contain_text('Тест без списания')
            expect(self.dialog).to_contain_text('Реального платежа и резерва товара нет')
            expect(self.dialog).to_contain_text('100% предоплата')
            expect(self.dialog.get_by_role('button', name=re.compile('выдать|при получении', re.I))).to_have_count(0)
            if action == 'Отказ':
                self.demo_step('Повторить попытку')
        self.demo_step('В корзину')
        self.assert_demo_isolated()

    def test_demo_warehouse_change_delivery(self):
        self.demo_cart()
        self.page.set_viewport_size(dict(width=320, height=660))
        self.page.locator('.checkout-button').click()
        self.demo_step('Забрать у нас')
        self.demo_step('Продолжить')
        self.demo_step('Изменить способ получения')
        warehouse = self.dialog.get_by_role('button', name='Забрать у нас', exact=True)
        expect(warehouse).to_have_attribute('aria-pressed', 'true')
        for method in ('Курьер Ozon', 'Пункт выдачи Ozon'):
            self.demo_step(method)
            expect(warehouse).to_have_attribute('aria-pressed', 'false')
            expect(self.dialog.locator('[aria-pressed=true]')).to_have_count(1)
            expect(self.dialog).not_to_contain_text('Согласуйте время выдачи заранее')
            guide = self.dialog.locator('.demo-method-note')
            pickup = method == 'Пункт выдачи Ozon'
            expect(guide).to_contain_text('«Самовывоз»' if pickup else '«Курьером»')
            expect(guide).not_to_contain_text('«Курьером»' if pickup else '«Самовывоз»')
            expect(self.dialog.locator('.pay-summary')).to_contain_text('За счёт магазина')
            expect(self.dialog.locator('.pay-items .pay-row')).to_have_count(1)
            expect(self.dialog.locator('.cart-warning')).to_have_count(1)
            self.demo_step('Продолжить')
            expect(self.dialog).to_contain_text(method)
            expect(self.dialog).not_to_contain_text('Забрать у нас')
            expect(self.dialog).not_to_contain_text('Склад «Союз Мьюзик»')
            expect(self.dialog).not_to_contain_text('100% предоплата')
            expect(self.dialog).not_to_contain_text('Оплатить на месте нельзя')
            self.demo_step('Изменить способ получения')
        self.demo_step('Забрать у нас')
        expect(self.dialog).to_contain_text('банк подтвердит полную оплату')
        expect(self.dialog.locator('.pay-summary')).not_to_contain_text('За счёт магазина')
        self.demo_step('В корзину')
        self.assert_demo_isolated()

    def test_demo_courier_pending(self):
        self.products = [PRODUCTS[2], dict(PRODUCTS[0], ean=LINE['ean'])]
        # An expired regular session must not trigger token refresh or logout during the preview.
        self.page.add_init_script("""localStorage.setItem('soyuz-auth-session',
            JSON.stringify({refresh_token: 'fixture', expires_at: 1}))""")
        self.demo_cart()
        self.page.locator('.checkout-button').click()
        expect(self.dialog).to_contain_text(LINE['ean'])
        self.demo_step('Курьер Ozon')
        self.demo_step('Продолжить')
        expect(self.dialog).to_contain_text('Курьер Ozon')
        self.demo_step('Ожидание')
        expect(self.title).to_contain_text('Ожидаем подтверждение')
        self.demo_step('Показать подтверждение')
        expect(self.title).to_contain_text('Оплачено')
        self.demo_step('В корзину')
        expect(self.dialog).to_be_hidden()
        expect(self.page.locator('#cart-dialog')).to_be_visible()
        self.assert_demo_isolated()
        self.assertEqual(self.page.evaluate("JSON.parse(localStorage.getItem('soyuz-auth-session'))"),
                         {'refresh_token': 'fixture', 'expires_at': 1})

    def test_demo_only_on_explicit_pages_url(self):
        for url in (PAGES + PROJECT, PAGES + PROJECT + '?test=other', DEMO + '&extra=x',
                    PAGES + '/another-site/?test=ozon', SHOP + PROJECT + '?test=ozon'):
            with self.subTest(url=url):
                self.page.goto(url)
                expect(self.page.locator('[data-buy="LP-001"]').first).to_be_attached()
                expect(self.page.locator('#checkout-demo')).to_be_hidden()
                self.page.locator('#cart-button').click()
                expect(self.page.locator('.checkout-button')).to_be_disabled()
                expect(self.page.locator('.checkout-button')).not_to_have_text('Оформить тестовый заказ')
        self.assertFalse(self.seen or self.hosted)

    def test_real_catalog_count_on_pages(self):
        for size, expected in [(1,'1 товар'),(3,'3 товара'),(11,'11 товаров'),(21,'21 товар')]:
            self.products = [dict(PRODUCTS[0],id='LP-001' if i == 0 else str(i)) for i in range(size)]
            self.visit(origin=PAGES,legacy=True)
            expect(self.page.locator('#catalog-total')).to_have_text(expected)
            expect(self.page.locator('[data-count="all"]')).to_have_text(str(size))

    def test_mobile_cart_on_pages_is_offline(self):
        self.page.set_viewport_size(dict(width=320, height=660))
        self.visit(origin=PAGES, legacy=True)
        self.page.locator('[data-favorite="LP-001"]').click()
        self.page.locator('[data-buy="CD-002"]').click()
        self.basket()
        plus = self.page.locator('[data-offer="LP-001"] [data-step="1"]')
        plus.click()
        expect(plus).to_be_disabled()
        expect(self.page.locator('[data-offer="CD-002"] [data-step="1"]')).to_be_disabled()
        expect(self.page.locator('#cart-count')).to_have_text('3')
        expect(self.page.locator('#cart-total')).to_have_text('3 299 ₽')
        expect(self.page.locator('.checkout-button')).to_be_disabled()
        self.check_width('#cart-dialog')
        self.page.locator('[data-step="-1"]').last.click()
        self.page.locator('[data-offer="CD-002"] [data-remove]').click()
        expect(self.page.locator('#cart-count')).to_have_text('1')
        expect(self.page.locator('#favorite-count')).to_have_text('1')
        self.page.reload()
        expect(self.page.locator('#cart-count')).to_have_text('1')
        self.assertFalse(self.seen)
        self.assertEqual(self.shadow_requests, 0)

    def test_exact_barcode_required_for_checkout_and_pages_cutover(self):
        self.visit(legacy=True)
        self.basket()
        expect(self.page.locator('.checkout-button')).to_be_disabled()
        self.assertFalse(self.seen)
        self.assertEqual(self.shadow_requests, 1)
        self.snapshot()
        self.shadow = None
        self.page.goto(PAGES + '/')
        expect(self.page.locator('.product-card .price')).to_have_text('—')
        expect(self.page.locator('[data-buy]')).to_have_count(0)
        self.assertEqual(self.shadow_requests, 2)

    def test_missing_session_and_disabled(self):
        self.visit(authenticated=False)
        self.basket()
        self.page.locator('.checkout-button').click()
        expect(self.dialog.locator('a')).to_have_attribute('href', '/account.html')
        self.assertFalse(self.seen)
        self.quote = dict(ok=False, error='disabled')
        self.visit()
        self.page.locator('#cart-button').click()
        self.page.locator('.checkout-button').click()
        expect(self.dialog).to_contain_text('недоступна')
        self.assertEqual(len(self.seen), 1)

    def test_quote_double_click_and_hosted_redirect(self):
        self.page.set_viewport_size(dict(width=360, height=640))
        self.page.emulate_media(color_scheme='dark')
        self.visit()
        self.basket()
        self.quote.update(payer='split', delivery_minor=None, total_minor=None)
        self.page.locator('.checkout-button').click()
        expect(self.title).to_have_text('Проверьте заказ')
        expect(self.dialog.locator('.pay-total')).to_contain_text('На форме Ozon Pay')
        expect(self.dialog).to_contain_text('«Самовывоз» для получения в пункте выдачи Ozon')
        expect(self.dialog).to_contain_text('«Курьером» для доставки по адресу')
        self.check_width('#pay-dialog')
        self.order.update(payment_url=HOSTED)
        self.dialog.locator('button.primary-button').evaluate('(b) => {b.click(); b.click()}')
        self.page.wait_for_url(HOSTED)
        self.assertEqual(self.seen, [
            ('POST', 'quote', {'lines': [{'ean': LINE['ean'], 'quantity': 1, 'unit_price_minor': 129950}]}),
            ('POST', 'orders', {'quote_id': QUOTE})])
        self.assertNotIn('referer', self.hosted[0])
        self.assertNotIn('x-csrf-token', self.hosted[0])

    def test_ambiguous_submission_uses_same_quote(self):
        self.visit()
        self.basket()
        self.page.locator('.checkout-button').click()
        self.fail_once = True
        self.dialog.locator('button.primary-button').click()
        self.dialog.get_by_text('Проверить ещё раз').click()
        expect(self.title).to_have_text('Ожидаем подтверждение')
        self.assertEqual(self.seen[-2:], [('POST', 'orders', {'quote_id': QUOTE})] * 2)
        self.page.reload()
        expect(self.title).to_have_text('Ожидаем подтверждение')
        self.assertEqual(self.seen[-1], ('GET', 'orders/' + ORDER, None))

    def test_async_provider_link_after_confirmation(self):
        self.visit()
        self.basket()
        self.order.update(state='created')
        self.page.locator('.checkout-button').click()
        self.dialog.locator('button.primary-button').click()
        expect(self.title).to_have_text('Готовим оплату')
        self.order.update(state='awaiting_payment', payment_url=HOSTED)
        self.page.wait_for_url(HOSTED)
        self.assertEqual(self.seen[-1], ('GET', 'orders/' + ORDER, None))
        self.visit(query='?pay_order=' + ORDER)
        expect(self.dialog.locator('a.primary-button')).to_have_attribute('href', HOSTED)
        self.assertEqual(len(self.hosted), 1)

    def test_return_and_retry_follow_server_only(self):
        self.visit(query='?pay_order=' + ORDER + '&success=true&payment=paid')
        expect(self.title).to_have_text('Ожидаем подтверждение')
        self.order.update(payment='failed', can_retry=False)
        self.dialog.get_by_text('Обновить статус').click()
        expect(self.title).to_have_text('Оплата не прошла')
        expect(self.dialog.get_by_text('Повторить оплату')).to_have_count(0)
        self.order.update(payment='expired', state='cancelled', can_retry=True)
        self.dialog.get_by_text('Обновить статус').click()
        expect(self.title).to_have_text('Срок оплаты истёк')
        self.order.update(payment='pending', state='awaiting_payment', payment_url=HOSTED, can_retry=False)
        self.dialog.get_by_text('Повторить оплату').click()
        self.page.wait_for_url(HOSTED)
        self.assertEqual(self.seen[-1], ('POST', 'orders/' + ORDER + '/retry', {}))

    def test_mismatch_and_multi_item_quote(self):
        self.visit()
        self.page.locator('[data-buy="CD-002"]').click()
        self.basket()
        self.page.locator('.checkout-button').click()
        expect(self.dialog).to_contain_text('изменились')
        expect(self.dialog.locator('.primary-button')).to_have_count(0)
        self.page.keyboard.press('Escape')
        self.quote.update(mode='b2c', lines=[LINE, dict(ean='002', offer_id='CD-002', title='Диск',
                         quantity=1, unit_price_minor=70000)], goods_minor=199950, delivery_minor=10000,
                         total_minor=200000, payer='buyer')
        self.page.locator('.checkout-button').click()
        expect(self.dialog).to_contain_text('изменились')
        self.page.keyboard.press('Escape')
        self.quote['total_minor'] = 209950
        self.page.locator('.checkout-button').click()
        expect(self.dialog.locator('.pay-items .pay-row')).to_have_count(2)
        expect(self.dialog.locator('.pay-total')).to_contain_text('2 099,50')
        self.assertTrue(all(x[1] == 'quote' for x in self.seen))

    def test_history_refunds_shipments_and_untrusted_url(self):
        self.page.set_viewport_size(dict(width=320, height=680))
        self.order.update(lines=[dict(LINE, title='<img src=x onerror=alert()>')], payment_url='javascript:alert()')
        self.visit(query='?pay_order=' + ORDER)
        expect(self.title).to_have_text('Ожидаем подтверждение')
        expect(self.dialog.locator('img, a')).to_have_count(0)
        self.check_width('#pay-dialog')
        self.order.update(payment='paid', payment_url=HOSTED, state='processing', inventory='inventory_confirmed',
                          delivery='mixed', shipments=[
            dict(status='shipped', tracking_number='TR-001', tracking_url='https://www.ozon.ru/tracking'),
            dict(status='transit', tracking_url='https://user:pass@www.ozon.ru/track'),
            dict(status='returned', tracking_url='https://www.ozon.ru.invalid/track')])
        self.dialog.get_by_text('Обновить статус').click()
        expect(self.title).to_have_text('Оплачено')
        expect(self.dialog.locator('a')).to_have_count(1)
        for label in ('TR-001', 'В обработке', 'Подтверждено', 'Несколько отправлений', 'В пути', 'Возвращено'):
            expect(self.dialog).to_contain_text(label)
        self.order.update(payment='partial_refund', refunded_minor=10050)
        self.dialog.get_by_text('Мои заказы').click()
        self.dialog.locator('.pay-order').click()
        expect(self.title).to_have_text('Частичный возврат')
        expect(self.dialog).to_contain_text('100,50')
        self.order.update(payment='refunded', refunded_minor=129950)
        self.dialog.get_by_text('Обновить статус').click()
        expect(self.title).to_have_text('Деньги возвращены')
        self.assertTrue(all(x[0] == 'GET' for x in self.seen))

    def test_account_changed_before_confirm(self):
        self.visit()
        self.basket()
        self.page.locator('.checkout-button').click()
        expect(self.title).to_have_text('Проверьте заказ')
        self.page.evaluate("window.dispatchEvent(new Event('soyuz-account-change'))")
        expect(self.dialog).to_be_hidden()
        self.assertEqual(len(self.seen), 1)

    def snapshot(self):
        now = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.shadow = dict(version=1, complete=True, currency='RUB', price_source='avito',
                           generated_at=now.isoformat(), expires_at=(now + timedelta(seconds=180)).isoformat(),
                           ozon_snapshot_id='oz', avito_snapshot_id='av', items_count=1, items=[
                               dict(ean=LINE['ean'], title='Тест', offer_id='LP-001', product_id='101', sku='50',
                                    image=None, images=[], price_minor=129950, price_source='avito', available=1,
                                    active=True, observed_at=now.isoformat())])
        self.products = [dict(PRODUCTS[0], ean=LINE['ean'], shadowCatalogVersion=1,
                           shadowGeneratedAt=self.shadow['generated_at'], shadowExpiresAt=self.shadow['expires_at'],
                           sku='50', ozonProductId='101', priceSource='avito')]
        self.overrides = dict(items={'LP-001': dict(stock=200, available=True, price=1)})
        return self.shadow['items'][0]

    def test_shadow_cart_uses_verified_ean(self):
        self.snapshot()
        self.visit()
        self.basket()
        expect(self.page.locator('#cart-total')).to_contain_text('1 299,5')
        expect(self.page.locator('[data-step="1"]')).to_be_disabled()
        self.page.locator('.checkout-button').click()
        expect(self.title).to_have_text('Проверьте заказ')
        self.assertEqual(self.seen[0][2], {'lines': [{'ean': LINE['ean'], 'quantity': 1, 'unit_price_minor': 129950}]})
        self.page.keyboard.press('Escape')
        self.page.locator('[data-remove]').click()
        expect(self.page.locator('#cart-count')).to_have_text('0')

    def test_shadow_binding_and_stale_price_guards(self):
        for case in ('no-file', 'no-price', 'no-source', 'numeric', 'lost-zero', 'offer', 'sku', 'duplicate',
                     'old', 'partial', 'quarantine', 'formula-local', 'formula-invalid', 'override'):
            with self.subTest(case=case):
                row = self.snapshot()
                if case == 'no-file':
                    self.shadow = None
                elif case == 'no-price':
                    row.update(price_minor=None, price_source=None)
                elif case == 'no-source':
                    self.shadow.update(avito_snapshot_id=None)
                elif case == 'numeric':
                    row.update(ean=int(LINE['ean']))
                elif case == 'lost-zero':
                    row.update(ean=LINE['ean'][1:])
                elif case == 'offer':
                    row.update(offer_id='another')
                elif case == 'sku':
                    row.update(sku='51')
                elif case == 'duplicate':
                    self.shadow.update(items_count=2, items=[row, dict(row, offer_id='another')])
                elif case == 'old':
                    self.shadow.update(expires_at=self.shadow['generated_at'])
                elif case == 'partial':
                    self.shadow.update(items_count=2)
                elif case == 'quarantine':
                    self.products[0]['shadowBindingConflict'] = True
                elif case == 'formula-local':
                    row.update(price_source='formula', price_minor=150000, ean='4600000000000')
                    self.products[0]['ean'] = row['ean']
                elif case == 'formula-invalid':
                    row.update(price_source='formula', price_minor=150001)
                elif case == 'override':
                    self.overrides['items']['LP-001']['ean'] = '001'
                self.page.goto(SHOP + '/')
                expect(self.page.locator('.product-card .price')).to_have_text('—')
                expect(self.page.locator('.product-card .stock')).to_have_text('Нет в наличии')
                expect(self.page.locator('[data-buy]')).to_have_count(0)
        self.assertFalse(self.seen)

    def test_shadow_formula_expiry_in_open_cart_and_detail(self):
        row = self.snapshot()
        row.update(price_source='formula', price_minor=150000)
        self.page.clock.install(time=datetime.now(timezone.utc))
        self.visit()
        expect(self.page.locator('.product-card .price')).to_have_text('1 500 ₽')
        self.page.locator('[data-buy]').click()
        self.page.locator('.product-card h3').click()
        expect(self.page.locator('.detail-price-row strong')).to_have_text('1 500 ₽')
        self.page.clock.fast_forward(185000)
        expect(self.page.locator('.detail-price-row strong')).to_have_text('—')
        expect(self.page.locator('[data-buy]')).to_have_count(0)
        self.page.keyboard.press('Escape')
        self.page.locator('#cart-button').click()
        expect(self.page.locator('#cart-total')).to_have_text('—')
        expect(self.page.locator('.checkout-button')).to_be_disabled()
        expect(self.page.locator('#cart-count')).to_have_text('1')

    def start_server(self):
        self.server = True
        self.ctx.add_cookies([dict(url=SHOP + '/', name='__Host-soyuz-csrf', value=CSRF, secure=True)])
        self.page.add_init_script("localStorage.setItem('soyuz-cookie-v1', JSON.stringify({mode:'essential', until:Date.now()+60000}))")
        self.page.goto(SHOP + '/')
        expect(self.page.locator('#cart-count')).to_have_text('1')

    @unittest.skipUnless(BUILD, 'Set TEST_STOREFRONT to the built 199 storefront')
    def test_server199_unpriced_disabled_and_history(self):
        self.start_server()
        row = self.page.locator('[data-product="0000000000005"]')
        expect(row.locator('.price')).to_have_text('—')
        expect(row.locator('.stock')).to_have_text('Нет в наличии')
        expect(row.locator('[data-basket-buy]')).to_have_count(0)
        expect(row.locator('[data-waitlist-ean]')).to_have_count(1)
        row.locator('h3').click()
        expect(self.page.locator('#product-dialog .detail-price-row strong')).to_have_text('—')
        expect(self.page.locator('#product-dialog .stock')).to_have_text('Нет в наличии')
        expect(self.page.locator('#product-dialog [data-basket-buy]')).to_have_count(0)
        self.page.keyboard.press('Escape')
        self.page.locator('#cart-button').click()
        expect(self.page.locator('#checkout-button')).to_be_disabled()
        self.assertFalse(self.seen)
        self.page.goto(SHOP + '/account.html?section=orders')
        self.page.locator('#pay-history').click()
        expect(self.title).to_have_text('Мои заказы')
        self.assertEqual(self.seen, [('GET', 'orders', None)])

    @unittest.skipUnless(BUILD, 'Set TEST_STOREFRONT to the built 199 storefront')
    def test_server199_cookie_cart_and_ean(self):
        self.pay_enabled = True
        self.start_server()
        self.page.locator('#cart-button').click()
        self.page.locator('#checkout-button').click()
        expect(self.title).to_have_text('Проверьте заказ')
        expect(self.dialog).to_contain_text(LINE['ean'])
        self.assertEqual(self.seen, [('POST', 'quote', {
            'lines': [{'ean': LINE['ean'], 'quantity': 1, 'unit_price_minor': 129950}]
        })])


if __name__ == '__main__':
    unittest.main(verbosity=2)
