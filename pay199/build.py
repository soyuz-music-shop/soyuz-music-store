"""Build a new server tree from Store 199 (100a7f655255b99e8205d7d3669b9ca6707afae2).

python pay199/build.py ../audit/server ../build/server
No checkout, git operations, database access, credentials or activation are required.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import shutil
import tempfile


PACKAGE = Path(__file__).resolve().parent
ORIGIN = 'https://shop.soyuz-music.ru'
MODULES = ('__init__.py', 'acquiring.py', 'service.py', 'worker.py', 'http.py', 'catalog_sync.py',
           'shadow.py', 'admin.js', 'admin.css')
# Fingerprint every host file we edit. Never try fuzzy patching on a different release.
EXPECTED = {
    'tests/test_foundation.py': 'e6a42ee23837e8690fcc4d27df13cd74e1350746e6adc7a346673bf4b7638199',
    'requirements.txt': '8d879b898086c1a177edc53f4c74d114b33927f8b50c6a629a9d3a16efbf0ed0',
    'app/main.py': 'c20c472db6737b7eb14096bcdeb7c5f717560ec3ea08f52bca309d3f7477d176',
    'app/admin_http.py': 'b02b6519b3b228d6597e62f96c4fe9581d04227a6bc745cbf9f1b81a412c88ff',
    'app/account_service.py': '2ae063a8f62b82e7f3dc5870fbbf2448846fdf92303960ff8442be0d0e1bc8b7',
    'app/catalog.py': 'f93ed801567c1f4a3fa3660b486680f49690d68ff24687668605f6eb02eed6bf',
    'app/basket_service.py': 'ecaa844cfc1513c9e06cab80f47ff63bb7d2b74209872e7e7cc48dc1d2d60c0d',
    'app/content_public.py': '0a4ff5a0bea7bfdd198bd457dc754af55444e55306e358aa2dd39a72f9f4b307',
    'app/notification_service.py': '0a4253a883678ef9f821dfa5d0b30a60bc9c9dd258c0063ec950bbf3cb259c51',
    'app/admin_catalog.py': '0c4b1a3274711bf50a72665016d66af598ee568cbb22cdd875aedf1f5dee6c24',
    'app/admin_reports.py': '20e4dd59224dbb0aa37b7b22461a2e5259c8496c7dd6949a99ac05bbca9be8a7',
    'app/basket_http.py': 'e430909d1d1a28130c02d14e8bb04724f0db96686fcfe4b19bdf562257562edf',
    'app/admin_ui/index.html': 'fe65b9876d5f4389afa27fbed77655d8afe0d43da2127488145c9d3deecdb895',
    'app/admin_ui/admin.js': '63a464b1dbc183774159a0f6fed2586939a8ba487628eedc61d395711e13dc0c',
    'app/storefront/index.html': '3cabcc2301a8147e358205d98466bd3c2479cf6246c534159a2f9f24a8e76ef5',
    'app/storefront/account.html': 'fe44bd014fee159c7b36e5fee5f36286a0dbab1d96bea5fbda26554e028d3b7d',
    'app/storefront/assets/catalog-ui.js': 'a996e05b78569901ef61320538b0a8cfd310fa9b2c12b78f9d34998b24692aa9',
    'app/storefront/assets/basket-state.js': 'e485409e15d4d263800737ed83a211b4a343aff947ceff47a4f8ad2964dba786',
    'app/storefront/assets/basket-ui.js': 'ad177a9efaea7fb75196473a65fcae027ed3bd484a2df3768650faa3fc600b0d',
    'app/storefront/assets/account.js': '3d35e6c7952eb0a917c29b8372a08ffb2062b797e5ec8c42ab4912e110965109',
    'app/storefront/assets/notification-ui.js': '7c9eefddba7b3096f11764ca294ccab0df0024e0edbb50df85706214cd27acad',
    'app/account_runtime.py': 'f272914240232ff7b6e863b13534289626601cb10bd6cca0a6200493ebff9ec5',
    'app/mail_service.py': '3c1ed91bd7b4df8163ef83342fc2fb424462742077460846c76214163604412f',
    'app/notification_dispatch.py': '2c21c8b1e07392c4fcdf16edb0be409925a964d834c4f5de97e2021f04aab110',
    'app/notification_http.py': 'ce66fd293e0da27cdaf21c19f7f48d5e37c6b9a4c188d7692ffed7fb3fe84bcb',
    'app/store_projection_contract.py': 'f5dab6934d6cac56ea8e60e94a75fb3e9640f33819b491964b40c3432a4d8fff',
}


def once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f'Expected one patch location for {old[:45]!r}')
    return source.replace(old, new)


def replace_line(source, prefix, new):
    line, = [line for line in source.splitlines() if line.startswith(prefix)]
    return once(source, line, new)


def server(files):
    # The pinned 199 requirements omit three modules imported by the host.
    files['requirements.txt'] += '\nargon2-cffi==25.1.0\ncryptography==50.0.0\npillow==13.0.0\n'
    files['app/main.py'] += '\nfrom app.pay199.http import install\ninstall(app, engine(), rate)\n'
    files['app/account_service.py'] = once(files['app/account_service.py'],
        'SELECT 1 FROM store.shadow_bridge_orders_v1 WHERE account_id=:id LIMIT 1',
        'SELECT 1 FROM store.shadow_bridge_orders_v1 WHERE account_id=:id '
        'UNION ALL SELECT 1 FROM store.pay_orders WHERE account_id=:id LIMIT 1')
    files['app/admin_http.py'] = once(files['app/admin_http.py'], '    return app', """
    from app.pay199.http import install_admin
    install_admin(app, db, session, secure_session, payload, response, require, audit)
    return app""")
    api = files['app/basket_http.py']
    api = once(api, 'checkout_service as checkout, ', '')
    api = once(api, '        raw,csrf,aid=authorize', '''        from app.pay199.http import enabled, protect
        raw,csrf,aid=authorize''')
    api = replace_line(api, "                if kind=='orders':", """                if kind=='orders':
                    history = orders.history(c,aid,req.query_params.get('after'),20)
                    for item in history['orders']:
                        if item['can_cancel']:
                            try:
                                protect(c, item['order_id'])
                            except Reject:
                                item['can_cancel'] = False
                    return history""")
    api = once(api, "                if kind=='cart':", """                if kind=='checkout':
                    raise Reject(409, 'checkout_disabled')
                if kind=='cancel':
                    protect(c, protocol.ident(d['order_id']))
                if kind=='cart':""")
    api = replace_line(api, "                elif kind=='checkout':", '')
    files['app/basket_http.py'] = once(api, '**b.view(c,aid),**extra', "**b.view(c,aid),**extra,'pay_enabled':enabled(c)")


def catalog(files):
    # Keep one read path for catalogue, price and availability on all buyer-facing surfaces.
    for name in ('catalog', 'admin_catalog', 'admin_reports', 'basket_service',
                 'content_public', 'notification_service'):
        path = 'app/' + name + '.py'
        files[path] = (files[path].replace('store.catalog_effective_v1', 'store.pay_effective_v1')
                       .replace('store.catalog_effective_all_v1', 'store.pay_effective_all_v1')
                       .replace('store.storefront_shared_stock_v1', 'store.pay_stock_v1')
                       .replace('store.catalog_prices', 'store.pay_prices_v1'))
    cat = files['app/catalog.py']
    cat = once(cat, ' JOIN store.pay_stock_v1', ' LEFT JOIN store.pay_stock_v1')
    cat = once(cat, ' JOIN store.pay_prices_v1', ' LEFT JOIN store.pay_prices_v1')
    cat = once(cat, 'if row["status"] != "MATCH":',
               'if row["status"] != "MATCH" or type(row["amount_minor"]) is not int or row["amount_minor"] <= 0:')
    cat = cat.replace('row["quantity"] is not None and row["quantity"] > 0',
                      'price is not None and row["quantity"] is not None and row["quantity"] > 0')
    cat = once(cat, 'parts.append("s.quantity > 0")',
               '''parts.append("s.quantity > 0 AND r.status = 'MATCH' AND r.amount_minor > 0")''')
    # New Ozon editions are not yet in the host's indexed search view.
    cat = once(cat, '" JOIN " + search_relation', '" LEFT JOIN " + search_relation')
    cat = once(cat, 'predicates.append("x.search_text LIKE :" + key)',
               'predicates.append("coalesce(x.search_text," + SEARCH_TEXT + ") LIKE :" + key)')
    files['app/catalog.py'] = once(cat, 'SELECT max(imported_at) FROM store.catalog_imports',
                                    'SELECT max(generated_at) FROM store.pay_catalog_batch')
    basket = files['app/basket_service.py']
    basket = once(basket, "p['amount_minor'] is None:", "not p['amount_minor'] or p['amount_minor'] < 0:")
    basket = once(basket, "if r['price_status']=='MATCH' else None",
                  "if r['price_status']=='MATCH' and (r['amount_minor'] or 0)>0 else None")
    basket = once(basket, "elif r['stock'] is None:", "elif price is None:status='out_of_stock'\n        elif r['stock'] is None:")
    files['app/basket_service.py'] = once(basket, "        elif price is None:status='price_unavailable'\n", '')
    reports = once(files['app/admin_reports.py'], 'FROM store.catalog_products p', 'FROM store.pay_effective_all_v1 p')
    reports = replace_line(reports, '    present=one(', '')
    files['app/admin_reports.py'] = replace_line(reports, '    latest=rows(',
        '    latest=rows(c,"SELECT max(generated_at) AS applied_at FROM store.pay_catalog_batch")')


def admin(files):
    index = once(files['app/admin_ui/index.html'], '</head>',
                 '<link rel="stylesheet" href="/admin/pay.css"><script src="/admin/pay.js" defer></script></head>')
    files['app/admin_ui/index.html'] = once(index, 'Продажи отключены. Наличие по актуальным остаткам shared.',
                                            'Для проверки оформления и доставки откройте раздел «Заказы».')
    js = once(files['app/admin_ui/admin.js'],
              "['Продажи',i.sales_enabled?'Включены':'Отключены'],['Заказы Shadow','Продажи отключены'],"
              "['Ozon Pay','Не подключен (A7)'],['Ozon Delivery','Не подключен (A8)']",
              "['Ozon Pay','См. раздел «Оплата» у владельца'],['Ozon Доставка','См. раздел «Доставка» у владельца']")
    js = once(js, 'actions.append(button,edit);',
              "actions.append(button);if(v.revision!==null)actions.append(edit);else actions.append(el('span','Только просмотр','muted'));")
    js = (js.replace('Цена (Avito XML)', 'Цена из Shadow').replace('Цены Avito XML', 'Цены из Shadow')
          .replace('Остаток (shared)', 'Доступно к заказу')
          .replace('Нет совпадения в XML', 'Нет подтверждённой цены в Shadow'))
    js = once(js, "' строк; версий: '+num.format(i.price_snapshot.feed_versions)", "' строк'")
    js = once(js, "['Изменено цен при последнем применении',i.last_price_refresh?.changed_count??'—'],", '')
    files['app/admin_ui/admin.js'] = once(js, 'Оплаты, выкупы, фактические возвраты и денежные возмещения: нет данных (A7–A8).',
                                         'Сведения об онлайн-оплате и возвратах доступны владельцу в разделе «Оплата».')


def storefront(files):
    assets = '<link rel="stylesheet" href="/assets/checkout.css?v=pay1"><script src="/assets/checkout.js?v=pay1" defer></script>'
    index = once(files['app/storefront/index.html'], '<script type="module" src="/assets/catalog-ui.js?v=ui19">',
                 assets + '\n  <script type="module" src="/assets/catalog-ui.js?v=pay1">')
    files['app/storefront/index.html'] = once(index, 'disabled>Оформить заказ</button></dialog>',
        'disabled>Оформить заказ</button><button type="button" class="pay-secondary" id="cart-orders" hidden>Мои заказы</button></dialog>')
    account = once(files['app/storefront/account.html'], '/assets/account.js?v=op5', '/assets/account.js?v=pay1')
    account = once(account, '</head>', assets + '</head>')
    files['app/storefront/account.html'] = once(account, '<h2>Мои заказы</h2>',
        '<h2>Мои заказы</h2><button class="account-home-button" type="button" id="pay-history">Оплата и доставка заказов</button>')
    root = 'app/storefront/assets/'
    account_js = once(files[root+'account.js'], "  $('#orders-refresh').addEventListener",
        """  $('#pay-history').addEventListener('click',()=>window.SoyuzCheckout?.orders());
  $('#orders-refresh').addEventListener""")
    files[root+'account.js'] = once(account_js, 'Заказов пока нет.', 'Историю онлайн-оплаты смотрите в разделе «Оплата и доставка заказов».')
    catalog_js = once(files[root+'catalog-ui.js'], 'basket-ui.js?v=423a-orders', 'basket-ui.js?v=pay1')
    catalog_js = once(catalog_js, 'notification-ui.js?v=421', 'notification-ui.js?v=pay1')
    catalog_js = once(catalog_js, 'const availability = x => ',
        "const priced = x => Number.isSafeInteger(x.price_minor) && x.price_minor > 0;\n"
        "  const availability = x => !priced(x)?'Нет в наличии':")
    catalog_js = (catalog_js.replace("Number.isSafeInteger(v)&&v>=0?", "Number.isSafeInteger(v)&&v>0?")
                  .replace("Number.isSafeInteger(v) && v >= 0 ?", "Number.isSafeInteger(v) && v > 0 ?")
                  .replace("'Цена уточняется'", "'—'")
                  .replace('if(x.in_stock_at_snapshot===false)', 'if(!priced(x)||x.in_stock_at_snapshot!==true)')
                  .replace("x.in_stock_at_snapshot?", "priced(x)&&x.in_stock_at_snapshot?")
                  .replace("appendStockConfirmation(info,x,x.in_stock_at_snapshot)",
                           "appendStockConfirmation(info,x,priced(x)&&x.in_stock_at_snapshot)"))
    files[root+'catalog-ui.js'] = catalog_js
    files[root+'notification-ui.js'] = once(files[root+'notification-ui.js'], 'В наличии по shared', 'В наличии')
    state = once(files[root+'basket-state.js'], "sales_enabled:j.sales_enabled,stock_mode:'shared'",
                 "sales_enabled:false,pay_enabled:j.pay_enabled===true,stock_mode:'shared'")
    # Preserve account identity, local guest merge and cross-tab guards while preparing a quote.
    files[root+'basket-state.js'] = replace_line(state, '  function checkout(){', """  function checkout(){
    const expected=context,view=current;
    return run(async g=>{
      const a=await identity(g);
      require(a&&expected&&context===expected&&a.id===expected.id&&a.token===expected.token,'session_changed');
      const s=read(storage);
      require(!s.pending&&!s.cart.length&&!s.favorites.length,'merge_refresh_required');
      require(!readCheckout(a.id)&&view.mode==='account'&&view.pay_enabled===true&&!view.mergeBlocked,'checkout_disabled');
      await confirm(a,g);
      const lines=checkoutLines(view.cart);
      emit(view);
      return lines;
    });
  }""")
    ui = once(files[root+'basket-ui.js'], 'basket-state.js?v=423a-orders', 'basket-state.js?v=pay1')
    ui = ui.replace('В наличии по shared', 'В наличии').replace('Цена уточняется', 'Нет в наличии')
    ui = ui.replace('Сумма доступных по shared позиций', 'Сумма доступных к заказу товаров')
    ui = replace_line(ui, '  header.disabled=', """  header.disabled=!ready()||operation;
  cartButton.disabled=!ready()||operation;
  const pay=state.pay_enabled===true&&window.SoyuzCheckout?.available;
  $('#cart-orders').hidden=state.mode!=='account'||!window.SoyuzCheckout?.available;
  checkoutButton.textContent=state.mode==='guest'?'Войдите для оформления':
    state.checkoutPending?'Проверьте предыдущий заказ в кабинете':
    state.mode==='account'&&!pay?'Онлайн-оплата временно недоступна':'Оформить заказ';
  checkoutButton.disabled=!pay||!writable()||state.mode!=='account'||!!state.checkoutPending||!state.cart?.length||
    state.cart.length>100||state.cart.some(x=>x.status!=='available_at_snapshot'||!Number.isSafeInteger(x.amount_minor)||x.amount_minor<=0);""")
    files[root+'basket-ui.js'] = replace_line(ui, " checkoutButton.addEventListener(", """ $('#cart-orders').addEventListener('click',()=>window.SoyuzCheckout?.orders());
 checkoutButton.addEventListener('click',()=>{
   if(checkoutButton.disabled)return;
   void run(async()=>{
     const lines=await basket.checkout();
     window.SoyuzCheckout.open(lines);
     $('#pay-dialog').addEventListener('close',refresh,{once:true});
   });
 });""")


def foundation_tests(files):
    # This release serves an account-aware storefront instead of the old preview
    # screen. Test the actual checkout control and narrowly scoped CSP directive.
    path = 'tests/test_foundation.py'
    test = once(files[path], 'import unittest', 'import unittest\nfrom html.parser import HTMLParser')
    test = once(test, "        self.assertIn('Предварительный просмотр', page.text)", """
        class CheckoutControl(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attributes = dict(attrs)
                if attributes.get('id') == 'checkout-button':
                    controls.append((tag, attributes.get('type'), 'disabled' in attributes))

        self.assertEqual(page.status_code, 200)
        controls = []
        parser = CheckoutControl()
        parser.feed(page.text)
        parser.close()
        self.assertEqual(controls, [('button', 'button', True)])""")
    files[path] = once(test, '''        self.assertIn("connect-src 'none'", page.headers['Content-Security-Policy'])''',
        """        directives = [part.split() for part in page.headers['Content-Security-Policy'].split(';') if part.strip()]
        connections = [parts[1:] for parts in directives if parts[0].lower() == 'connect-src']
        self.assertEqual(connections, [["'self'"]])""")


def build(source, destination, origin=ORIGIN):
    if not re.fullmatch(r'https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.soyuz-music\.ru', origin):
        raise ValueError('Expected https://<subdomain>.soyuz-music.ru without a path, credentials or port')
    source = source.resolve(strict=True)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('Use a new output directory')
    destination = destination.resolve()
    if source in destination.parents:
        raise ValueError('Output must be outside of server sources')
    files = {}
    for path, digest in EXPECTED.items():
        raw = (source/path).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f'Unexpected server-199 baseline or line endings: {path}')
        files[path] = raw.decode('utf-8')
    server(files)
    catalog(files)
    admin(files)
    storefront(files)
    foundation_tests(files)
    for name in (*MODULES, 'admin.py'):
        module = PACKAGE/name
        files['app/pay199/'+name] = module.read_text(encoding='utf-8')
    for asset in ('checkout.js', 'checkout.css'):
        files['app/storefront/assets/'+asset] = (PACKAGE.parent/asset).read_text(encoding='utf-8')
    for path, text in files.items():
        if Path(path).parent == Path('app') or path in ('app/pay199/acquiring.py', 'app/storefront/assets/checkout.js'):
            text = files[path] = text.replace(ORIGIN, origin)
        if path not in EXPECTED and (source/path).exists():
            raise FileExistsError(f'Unexpected pre-existing component: {path}')
        if path.endswith('.py'):
            compile(text, path, 'exec')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)/'server'
        stage.mkdir()
        for name in ('.dockerignore', 'Dockerfile', 'alembic.ini', 'README.md'):
            shutil.copyfile(source/name, stage/name)
        for directory in ('app', 'migrations', 'tests'):
            if any(path.is_symlink() for path in (source/directory).rglob('*')):
                raise ValueError('Symlinks in server source tree')
            shutil.copytree(source/directory, stage/directory,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.env*', '.git', '*.log'))
        for path, text in files.items():
            output = stage/path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(text, encoding='utf-8', newline='\n')
        stage.rename(destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--origin', default=ORIGIN, help='HTTPS origin of the isolated Store installation')
    args = parser.parse_args()
    build(args.source, args.destination, args.origin)
    print(f'Built {args.destination}. No migrations, deployment or activation performed.')
