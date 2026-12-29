// Public Shadow snapshot is for display only. Checkout revalidates every line on the server.
(() => {
  'use strict';
  const string = x => typeof x === 'string';
  const identifier = x => string(x) && !!x && x === x.trim() && !/[\x00-\x1f\x7f]/.test(x);
  const barcode = x => string(x) && /^[0-9]{1,80}$/.test(x);
  const keys = new Set(['штрихкод', 'штрихкод (серийный номер / ean)', 'ean', 'barcode']);
  function code(product) {
    const values = [product.ean, product.barcode];
    for (const [k, v] of Object.entries(product.specs || {})) {
      if (keys.has(k.trim().toLowerCase())) values.push(v);
    }
    const codes = new Set(values.filter(x => x != null && x !== ''));
    const [value] = codes;
    return codes.size === 1 && barcode(value) ? value : null;
  }

  function timestamp(value) {
    if (!string(value) || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return NaN;
    return Date.parse(value);
  }
  function unique(map, ean, row) {
    if (ean) map.set(ean, map.has(ean) ? null : row);
  }
  function parse(data, now) {
    const start = timestamp(data?.generated_at), end = timestamp(data?.expires_at);
    if (data?.version !== 1 || data.complete !== true || data.currency !== 'RUB' || data.price_source !== 'avito'
      || !identifier(data.ozon_snapshot_id) || !(data.avito_snapshot_id === null || identifier(data.avito_snapshot_id))
      || !Array.isArray(data.items) || !data.items.length || data.items_count !== data.items.length
      || !(start <= now && now < end && end - start <= 180000)) return null;
    const offers = new Set(), byEan = new Map();
    for (const row of data.items) {
      if (!identifier(row?.offer_id) || offers.has(row.offer_id) || !(row.ean === null || barcode(row.ean))
        || ![row.title, row.sku, row.product_id, row.image].every(x => x === null || string(x))
        || !Array.isArray(row.images) || !row.images.every(string)
        || typeof row.active !== 'boolean' || !Number.isSafeInteger(row.available) || row.available < 0 || row.available >= 2 ** 31
        || !(row.observed_at === null || Number.isFinite(timestamp(row.observed_at)))
        || !(row.price_minor === null || (Number.isSafeInteger(row.price_minor) && row.price_minor >= 0 && row.price_minor <= 1e9))
        || ![null, 'avito', 'formula'].includes(row.price_source)) return null;
      offers.add(row.offer_id);
      unique(byEan, row.ean, row);
    }
    return { start, end, byEan, priced: !!data.avito_snapshot_id };
  }

  const marked = base => base.some(p => Object.hasOwn(p, 'shadowCatalogVersion') || p.source === 'shadow');
  // Unmarked Pages catalogues skip this request. A marked catalogue always fails closed.
  async function read() {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch('data/shadow-catalog-v1.json', {
        cache: 'no-store', credentials: 'omit', mode: 'same-origin', redirect: 'error', signal: controller.signal
      });
      if (response.status === 404) return undefined;
      return response.ok ? (await response.json() ?? null) : null;
    } catch { return null; }
    finally { clearTimeout(timeout); }
  }

  function unavailable(product) {
    Object.assign(product, { shadowCatalogVersion: 1, priceSource: 'missing', oldPrice: 0,
      price: null, stock: 0, available: false });
  }
  function apply(data, base, products, originals, redraw) {
    if (data === undefined && !marked(base)) return null;
    const known = new Map();
    let latest = 0;
    for (const item of base) {
      unique(known, code(item), item);
      if (Object.hasOwn(item, 'shadowCatalogVersion')) latest = Math.max(latest, timestamp(item.shadowGeneratedAt));
    }
    let timer, deadline = Infinity, next = Infinity, live = new Map(), pending = false;
    const wall = Date.now(), initial = performance.now();
    const now = () => Math.max(Date.now(), wall + performance.now() - initial);
    function schedule() {
      clearTimeout(timer);
      next = deadline;
      for (const expires of live.values()) next = Math.min(next, expires);
      if (Number.isFinite(next)) timer = setTimeout(check, Math.max(1, next - now() + 1));
    }
    function project(raw) {
      const time = now(), batch = parse(raw, time);
      live.clear();
      deadline = Infinity;
      products.forEach(unavailable);
      if (!batch?.priced || !(batch.start >= latest)) return;
      latest = batch.start;
      deadline = batch.end;
      for (const product of products) {
        const original = originals.get(product);
        if (!original || original.shadowBindingConflict || product.shadowBindingConflict || original.hidden || product.hidden) continue;
        const ean = code(original);
        if (!ean || known.get(ean) !== original || code(product) !== ean) continue;
        const row = batch.byEan.get(ean);
        // Verify the edition only AFTER a unique exact barcode match on both sides.
        if (!row || original.id !== row.offer_id || product.id !== original.id
          || (original.sku != null && String(original.sku) !== row.sku)
          || (original.ozonProductId != null && String(original.ozonProductId) !== row.product_id)) continue;
        if (Object.hasOwn(original, 'shadowCatalogVersion') &&
          (original.shadowCatalogVersion !== 1 || original.ean !== ean
            || !(timestamp(original.shadowExpiresAt) > timestamp(original.shadowGeneratedAt)))) continue;
        const source = row.price_source;
        if (!source || !(row.price_minor > 0)) continue;
        if (source === 'formula' && (!/^[0-9]{4,40}$/.test(ean) || /^(46|2000)/.test(ean) || row.price_minor % 1000)) continue;
        Object.assign(product, { ean, sku: row.sku, ozonProductId: row.product_id,
          price: row.price_minor / 100, priceSource: source, shadowGeneratedAt: raw.generated_at, shadowExpiresAt: raw.expires_at });
        const observed = timestamp(row.observed_at);
        if (!row.active || !row.title?.trim() || !row.available || !(observed <= time && time < observed + 300000)) continue;
        product.available = true;
        product.stock = row.available;
        live.set(product, observed + 300000);
      }
      schedule();
    }
    async function refresh() {
      if (pending || document.hidden) return;
      pending = true;
      const snapshot = await read();
      pending = false;
      project(snapshot);
      redraw();
    }
    function check() {
      const time = now();
      if (time < next) return;
      if (time >= deadline) {
        products.forEach(unavailable);
        live.clear();
        deadline = next = Infinity;
        redraw();
        void refresh();
        return;
      }
      for (const [product, expires] of live) {
        if (time < expires) continue;
        product.available = false;
        product.stock = 0;
        live.delete(product);
      }
      schedule();
      redraw();
    }
    project(data);
    function resume() {
      if (document.hidden) return;
      if (!Number.isFinite(deadline)) void refresh();
      else check();
    }
    window.addEventListener('pageshow', event => { if (event.persisted) resume(); });
    document.addEventListener('visibilitychange', resume);
    return check;
  }
  window.SoyuzShadow = Object.freeze({ read, apply, marked, code });
})();
