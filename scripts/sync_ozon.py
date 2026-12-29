from collections import Counter
from tempfile import NamedTemporaryFile
import html
import json
import os
import re
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from email.message import EmailMessage
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "products.json"
AVITO_REPORT = ROOT / "avito-price-report.json"
API_ROOT = "https://api-seller.ozon.ru"
CLIENT_ID = os.environ.get("OZON_CLIENT_ID", "")
API_KEY = os.environ.get("OZON_API_KEY", "")
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
WAITLIST_FROM_EMAIL = os.environ.get("WAITLIST_FROM_EMAIL", "")
MAIL_SMTP_HOST = os.environ.get("MAIL_SMTP_HOST", "")
MAIL_SMTP_PORT = int(os.environ.get("MAIL_SMTP_PORT", "465") or 465)
MAIL_SMTP_USERNAME = os.environ.get("MAIL_SMTP_USERNAME", "")
MAIL_SMTP_PASSWORD = os.environ.get("MAIL_SMTP_PASSWORD", "")
MAIL_FROM_EMAIL = os.environ.get("MAIL_FROM_EMAIL", "")


def post(path, payload):
    request = urllib.request.Request(
        API_ROOT + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Client-Id": CLIENT_ID,
            "Api-Key": API_KEY,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Ozon API {path}: HTTP {error.code}: {body[:1000]}") from error


def json_request(url, method="GET", payload=None, headers=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {error.code} for {url}: {body[:1000]}") from error


def send_waitlist_email(recipient, subject, html_body, text_body):
    if RESEND_API_KEY and WAITLIST_FROM_EMAIL:
        json_request(
            "https://api.resend.com/emails",
            method="POST",
            headers={"Authorization": f"Bearer {RESEND_API_KEY}"},
            payload={
                "from": WAITLIST_FROM_EMAIL,
                "to": [recipient],
                "subject": subject,
                "html": html_body,
                "text": text_body,
            },
        )
        return "Resend"

    if all((MAIL_SMTP_HOST, MAIL_SMTP_USERNAME, MAIL_SMTP_PASSWORD, MAIL_FROM_EMAIL)):
        message = EmailMessage()
        message["From"] = MAIL_FROM_EMAIL
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(text_body)
        message.add_alternative(html_body, subtype="html")
        if MAIL_SMTP_PORT == 465:
            with smtplib.SMTP_SSL(MAIL_SMTP_HOST, MAIL_SMTP_PORT, timeout=60) as smtp:
                smtp.login(MAIL_SMTP_USERNAME, MAIL_SMTP_PASSWORD)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(MAIL_SMTP_HOST, MAIL_SMTP_PORT, timeout=60) as smtp:
                smtp.starttls()
                smtp.login(MAIL_SMTP_USERNAME, MAIL_SMTP_PASSWORD)
                smtp.send_message(message)
        return "SMTP"

    raise RuntimeError("Email provider is not configured")


def fresh_notification(product):
    if not product.get("shadowCatalogVersion"):
        return not product.get("ozonArchive")
    try:
        return timestamp(product["shadowExpiresAt"]) > datetime.now(timezone.utc)
    except (KeyError, ValueError):
        return False


def notify_waitlist(products_by_offer):
    email_ready = (RESEND_API_KEY and WAITLIST_FROM_EMAIL) or all(
        (MAIL_SMTP_HOST, MAIL_SMTP_USERNAME, MAIL_SMTP_PASSWORD, MAIL_FROM_EMAIL)
    )
    if not all((SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)) or not email_ready:
        print(
            "Waitlist email is not configured: add Supabase secrets and either "
            "Resend or SMTP email secrets"
        )
        return

    query = (
        "/rest/v1/waitlist?select=id,email,customer_name,product_id,product_title"
        "&notified_at=is.null"
    )
    supabase_headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
    }
    try:
        rows = json_request(SUPABASE_URL + query, headers=supabase_headers) or []
    except Exception as error:
        # A temporary or misconfigured notification service must never block
        # catalog, price and stock synchronization.
        print(f"Waitlist lookup failed; catalog sync will continue: {error}")
        return
    sent = 0
    failed = 0
    provider = "none"
    for row in rows:
        product = products_by_offer.get(str(row.get("product_id")), {})
        if not fresh_notification(product) or not product.get("available") or number(product.get("stock")) <= 0:
            continue
        product_title = row.get("product_title") or "Товар из листа ожидания"
        customer_name = row.get("customer_name") or "Здравствуйте"
        price = f"{number(product.get('price')):,}".replace(",", " ")
        subject = "Снова в наличии"
        html_body = (
            f"<p>{html.escape(customer_name)}, товар снова появился в наличии:</p>"
            f"<p><strong>{html.escape(product_title)}</strong></p>"
            f"<p>Цена: {price} ₽</p>"
            '<p><a href="https://soyuz-music-shop.github.io/soyuz-music-store/">'
            "Открыть магазин</a></p>"
            "<p>Вы получили письмо, потому что подписались на уведомление о поступлении.</p>"
        )
        text_body = (
            f"{customer_name}, товар снова появился в наличии:\n\n"
            f"{product_title}\nЦена: {price} ₽\n\n"
            "Открыть магазин: https://soyuz-music-shop.github.io/soyuz-music-store/\n\n"
            "Вы получили письмо, потому что подписались на уведомление о поступлении."
        )
        try:
            provider = send_waitlist_email(row.get("email"), subject, html_body, text_body)
            json_request(
                f"{SUPABASE_URL}/rest/v1/waitlist?id=eq.{row['id']}",
                method="PATCH",
                headers={**supabase_headers, "Prefer": "return=minimal"},
                payload={"notified_at": datetime.now(timezone.utc).isoformat()},
            )
            sent += 1
        except Exception as error:  # Keep the catalog sync running; retry this row next hour.
            failed += 1
            print(f"Waitlist email failed for row {row.get('id')}: {error}")
    print(f"Waitlist notifications sent: {sent} via {provider}; failed: {failed}")


def newsletter_matches(product, scope, artist):
    if not fresh_notification(product) or product.get("badge") != "Новинка" or not product.get("available"):
        return False
    if scope == "artist":
        return text(product.get("artist")).casefold() == text(artist).casefold()
    edition = " ".join(
        text(value) for key, value in (product.get("specs") or {}).items()
        if "издани" in text(key).casefold()
    ).casefold()
    if scope == "import":
        return "импорт" in edition
    if scope == "russian":
        return "россий" in edition
    return True


def notify_newsletter(products_by_offer):
    email_ready = (RESEND_API_KEY and WAITLIST_FROM_EMAIL) or all(
        (MAIL_SMTP_HOST, MAIL_SMTP_USERNAME, MAIL_SMTP_PASSWORD, MAIL_FROM_EMAIL)
    )
    if not all((SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)) or not email_ready:
        print("Newsletter email is not configured; catalog sync will continue")
        return

    supabase_headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
    }
    query = (
        "/rest/v1/newsletter_preferences"
        "?select=user_id,email,customer_name,scope,artist,created_at&enabled=eq.true"
    )
    try:
        preferences = json_request(SUPABASE_URL + query, headers=supabase_headers) or []
    except Exception as error:
        print(f"Newsletter lookup failed; catalog sync will continue: {error}")
        return

    sent = 0
    failed = 0
    provider = "none"
    for preference in preferences:
        user_id = text(preference.get("user_id"))
        subscribed_date = text(preference.get("created_at"))[:10]
        scope = text(preference.get("scope")) or "all"
        artist = text(preference.get("artist"))
        try:
            delivery_query = (
                "/rest/v1/newsletter_deliveries?select=product_id&user_id=eq."
                + urllib.parse.quote(user_id, safe="")
            )
            deliveries = json_request(SUPABASE_URL + delivery_query, headers=supabase_headers) or []
            delivered_ids = {text(row.get("product_id")) for row in deliveries}
            products = [
                product for product in products_by_offer.values()
                if text(product.get("id")) not in delivered_ids
                and text(product.get("publishedAt")) >= subscribed_date
                and newsletter_matches(product, scope, artist)
            ]
            products.sort(key=lambda product: text(product.get("publishedAt")), reverse=True)
            products = products[:20]
            if not products:
                continue

            customer_name = text(preference.get("customer_name")) or "Здравствуйте"
            html_items = []
            text_items = []
            for product in products:
                product_name = " — ".join(filter(None, [text(product.get("artist")), text(product.get("title"))]))
                price = f"{number(product.get('price')):,}".replace(",", " ")
                html_items.append(
                    f"<li><strong>{html.escape(product_name)}</strong> — {price} ₽</li>"
                )
                text_items.append(f"• {product_name} — {price} ₽")
            scope_labels = {
                "all": "все новинки",
                "import": "импортные издания",
                "russian": "российские издания",
                "artist": f"новинки артиста {artist}",
            }
            scope_label = scope_labels.get(scope, "выбранные новинки")
            subject = "Новые поступления Союз Мьюзик"
            html_body = (
                f"<p>{html.escape(customer_name)}, у нас появились новые поступления "
                f"по вашей подписке «{html.escape(scope_label)}»:</p>"
                f"<ul>{''.join(html_items)}</ul>"
                '<p><a href="https://soyuz-music-shop.github.io/soyuz-music-store/#catalog">'
                "Открыть каталог</a></p>"
                "<p>Настройки подписки можно изменить в личном кабинете.</p>"
            )
            text_body = (
                f"{customer_name}, у нас появились новые поступления "
                f"по вашей подписке «{scope_label}»:\n\n"
                + "\n".join(text_items)
                + "\n\nОткрыть каталог: https://soyuz-music-shop.github.io/soyuz-music-store/#catalog"
                + "\n\nНастройки подписки можно изменить в личном кабинете."
            )
            provider = send_waitlist_email(preference.get("email"), subject, html_body, text_body)
            now = datetime.now(timezone.utc).isoformat()
            json_request(
                f"{SUPABASE_URL}/rest/v1/newsletter_deliveries?on_conflict=user_id,product_id",
                method="POST",
                headers={**supabase_headers, "Prefer": "resolution=ignore-duplicates,return=minimal"},
                payload=[
                    {"user_id": user_id, "product_id": text(product.get("id")), "sent_at": now}
                    for product in products
                ],
            )
            json_request(
                f"{SUPABASE_URL}/rest/v1/newsletter_preferences?user_id=eq.{urllib.parse.quote(user_id, safe='')}",
                method="PATCH",
                headers={**supabase_headers, "Prefer": "return=minimal"},
                payload={"last_sent_at": now},
            )
            sent += 1
        except Exception as error:
            failed += 1
            print(f"Newsletter email failed for user {user_id}: {error}")
    print(f"Newsletter messages sent: {sent} via {provider}; failed: {failed}")


def batches(values, size):
    for start in range(0, len(values), size):
        yield values[start:start + size]


def text(value):
    return "" if value is None else str(value).strip()


def number(value):
    if value in (None, ""):
        return 0
    try:
        return int(round(float(str(value).replace(" ", "").replace(",", "."))))
    except ValueError:
        return 0


def exact_ean(value):
    """Barcode values stay opaque. Never coerce numbers or extract digits from other fields."""
    return value if type(value) is str and re.fullmatch(r"[0-9]{1,80}", value) else None


def barcode_fields(product):
    keys = {"штрихкод", "штрихкод (серийный номер / ean)", "ean", "barcode"}
    candidates = [product.get("ean"), product.get("barcode")]
    values = product.get("barcodes")
    if values is not None:
        candidates.extend(values if isinstance(values, list) else [False])
    candidates.extend(value for key, value in (product.get("specs") or {}).items()
                      if key.strip().casefold() in keys)
    return [v for v in candidates if v not in (None, "")]


def product_ean(product):
    found = {exact_ean(v) for v in barcode_fields(product)}
    return next(iter(found)) if len(found) == 1 else None


def by_barcode(products):
    """None at an existing key means the mapping is ambiguous."""
    result = {}
    for product in products:
        code = product_ean(product)
        if code:
            result[code] = None if code in result else product
    return result


def same_edition(product, item):
    # Only call after the unique, exact barcode lookup.
    return (product.get("id") == item["offer_id"]
            and all(not product.get(k) or str(product[k]) == str(item.get(v))
                    for k, v in (("sku", "sku"), ("ozonProductId", "product_id"))))


def require_catalog(ok):
    if not ok:
        raise ValueError("Invalid or incomplete Shadow projection; previous catalog retained")


def timestamp(value):
    require_catalog(type(value) is str)
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require_catalog(stamp.tzinfo is not None)
    return stamp


def unique_object(pairs):
    data = dict(pairs)
    require_catalog(len(data) == len(pairs))
    return data


def shadow_products(products, source, now=None):
    """Validate a complete Shadow publication before replacing a single catalog row."""
    now = now or datetime.now(timezone.utc)
    payload = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    rows = payload["items"]
    require_catalog(type(payload["version"]) is int and payload["version"] == 1
                    and payload["complete"] is True and payload["currency"] == "RUB"
                    and payload["price_source"] == "avito"
                    and type(payload["ozon_snapshot_id"]) is str and payload["ozon_snapshot_id"]
                    and type(rows) is list and type(payload["items_count"]) is int
                    and len(rows) == payload["items_count"] > 0)
    generated = timestamp(payload["generated_at"])
    expires = timestamp(payload["expires_at"])
    require_catalog(0 < (expires - generated).total_seconds() <= 180
                    and (generated - now).total_seconds() <= 30 and expires > now)
    marked = [p for p in products if p.get("shadowCatalogVersion")]
    require_catalog(all(generated >= timestamp(p["shadowGeneratedAt"]) for p in marked))
    avito_id = payload["avito_snapshot_id"]
    require_catalog(avito_id is None or (type(avito_id) is str and avito_id.strip()))
    old = by_barcode(products)
    codes = Counter(exact_ean(row["ean"]) for row in rows)
    offers = set()
    result = []
    for row in rows:
        offer, code, minor, qty = row["offer_id"], row["ean"], row["price_minor"], row["available"]
        require_catalog(type(offer) is str and offer and offer == offer.strip() and offer.isprintable()
                        and offer not in offers and (code is None or exact_ean(code))
                        and type(row["active"]) is bool and type(qty) is int and 0 <= qty < 2**31
                        and (minor is None or type(minor) is int and 0 <= minor <= 10**9)
                        and (row["title"] is None or type(row["title"]) is str)
                        and type(row["images"]) is list)
        offers.add(offer)
        for key in ("sku", "product_id"):
            require_catalog(row[key] is None or type(row[key]) is str)
        eligible = code is not None and codes[code] == 1
        previous = old.get(code) if eligible else None
        changed = eligible and code in old and (not previous or not same_edition(previous, row))
        blocked = bool(changed or previous and previous.get("shadowBindingConflict"))
        if changed or not previous:
            previous = {}
        # Keep a changed mapping blocked across subsequent identical snapshots.
        # The formula is evaluated once by the private Shadow exporter. No Ozon
        # price/discount crosses this boundary. Check the producer's price group.
        price_source = row.get("price_source")
        verified_price = (price_source == "avito" or
                          (price_source == "formula" and code and 4 <= len(code) <= 40
                           and not code.startswith(("46", "2000")) and minor and minor % 1000 == 0))
        minor = minor if eligible and not blocked and avito_id and verified_price and minor else None
        available = 0
        if (qty and minor and row["active"] and text(row["title"]) and row["observed_at"]
                and not previous.get("hidden")):
            if -30 <= (now - timestamp(row["observed_at"])).total_seconds() <= 300:
                available = qty
        name = text(row["title"])
        artist, title = split_name(name, previous.get("artist", ""))
        specs = dict(previous.get("specs") or {})
        if code:
            specs["Штрихкод"] = code
        categories = categories_for(name, specs, previous)
        category = categories[0] if categories else ""
        media = [row["image"], *row["images"]]
        require_catalog(all(v is None or type(v) is str and v.startswith("https://") for v in media))
        images = list(dict.fromkeys(v for v in media if v)) or previous.get("images") or []
        price = minor / 100 if minor else 0
        product = {
            **previous, "source": "shadow", "id": offer, "ean": code, "sku": row["sku"],
            "ozonProductId": row["product_id"], "artist": artist, "title": title or previous.get("title") or name or offer,
            "category": category, "categories": categories, "format": previous.get("format") or format_for(category, specs, name),
            "image": images[0] if images else previous.get("image", ""),
            "image2": images[1] if len(images) > 1 else "", "images": images, "specs": specs,
            "year": previous.get("year", 0), "description": previous.get("description", ""),
            "publishedAt": previous.get("publishedAt", ""), "badge": previous.get("badge", ""),
            "oldPrice": 0, "price": price, "priceSource": price_source if minor else "missing",
            "stock": available, "available": available > 0,
            "shadowCatalogVersion": 1, "shadowBindingConflict": blocked,
            "shadowGeneratedAt": payload["generated_at"],
            "shadowExpiresAt": payload["expires_at"],
        }
        for key in ("ozonPrice", "avitoPrice", "_avitoItemId", "_avitoUpdatedAt", "_ozonUpdatedAt"):
            product.pop(key, None)
        result.append(product)
    # First cutover requires a complete price source with at least one match.
    # Later outages cannot silently reactivate the old price or stock source.
    require_catalog(marked or any(p["price"] for p in result))
    return result


def load_projection(products, path):
    snapshot = path.parent / "data" / "shadow-catalog-v1.json"
    if snapshot.exists():
        return shadow_products(products, snapshot)
    if any(p.get("shadowCatalogVersion") for p in products):
        raise ValueError("Shadow catalog is active but its projection is missing")
    return None


def save_products(products, path, *, sort=True):
    if sort:
        products.sort(key=lambda product: product.get("publishedAt") or "", reverse=True)
    data = json.dumps(products, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        f.write(data)
    tmp = Path(f.name)
    try:
        tmp.chmod(0o644)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_avito_report(products):
    sources = Counter(p["priceSource"] for p in products)
    unmatched = [
        {key: p[key] for key in ("id", "ean", "artist", "title", "available")}
        for p in products if p["priceSource"] == "missing"
    ]
    report = {
        "updatedAt": products[0]["shadowGeneratedAt"],
        "status": "shadow", "total": len(products),
        "matched": sources["avito"], "calculated": sources["formula"],
        "unmatchedCount": len(unmatched), "error": "", "unmatched": unmatched,
    }
    AVITO_REPORT.write_text(
        json.dumps(report, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


def clean_html(value):
    source = text(value)
    if not source:
        return ""
    source = re.sub(r"<br\s*/?>", "\n", source, flags=re.I)
    source = re.sub(r"</(?:p|div|li)\s*>", "\n", source, flags=re.I)
    source = re.sub(r"<li[^>]*>", "", source, flags=re.I)
    source = re.sub(r"<[^>]+>", "", source)
    source = html.unescape(source).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in source.splitlines()]
    return "\n".join(line for line in lines if line)


def split_name(name, fallback_artist=""):
    name = re.sub(r"\s+", " ", text(name)).strip()
    fallback_artist = text(fallback_artist)
    if not name:
        return fallback_artist or "Союз Мьюзик", ""
    if fallback_artist and name.casefold() == fallback_artist.casefold():
        return fallback_artist, ""
    if fallback_artist and name.casefold().startswith(fallback_artist.casefold()):
        remainder = name[len(fallback_artist):].lstrip(" .:—–-")
        if remainder:
            return fallback_artist, remainder
    for pattern in (r"\s+[—–-]\s+", r"\s*:\s+", r"\.\s+"):
        match = re.search(pattern, name)
        if match and match.start() > 0:
            return name[:match.start()].strip(), name[match.end():].strip()
    return fallback_artist or "Союз Мьюзик", name


def publication_badge(created_at):
    if not created_at:
        return "", ""
    try:
        created = datetime.fromisoformat(created_at.replace("Z", "+00:00")).date()
    except ValueError:
        return "", ""
    age_days = (date.today() - created).days
    return created.isoformat(), "Новинка" if 0 <= age_days <= 7 else ""


def attribute_text(attribute):
    values = attribute.get("values") or []
    rendered = []
    for value in values:
        candidate = text(value.get("value") if isinstance(value, dict) else value)
        if candidate:
            rendered.append(candidate)
    return ", ".join(dict.fromkeys(rendered))


def attribute_map(item):
    result = {}
    for attribute in item.get("attributes") or []:
        name = text(attribute.get("name"))
        value = attribute_text(attribute)
        if name and value:
            result[name] = value
    for group in item.get("complex_attributes") or []:
        for attribute in group.get("attributes") or []:
            name = text(attribute.get("name"))
            value = attribute_text(attribute)
            if name and value and name not in result:
                result[name] = value
    return result


def find_spec(specs, *needles):
    for name, value in specs.items():
        lowered = name.casefold()
        if any(needle in lowered for needle in needles):
            return value
    return ""


# Explicit carrier evidence from Ozon; never treat an unknown product as CD.
CARRIER_MARKERS = (
    ("book", r"(?:печатн[а-яё]*\s+)?книг[а-яё]*|книжн[а-яё]*\s+издани[а-яё]*|\bbook\b"),
    ("vinyl", r"винил[а-яё]*|грампластин[а-яё]*|пластинк[а-яё]*|\b(?:\d+\s*)?lp\b|\bvinyl\b"),
    ("tape", r"аудиокассет[а-яё]*|кассет[а-яё]*|\b(?:\d+\s*)?mc\b|\bcassette\b"),
    ("cd", r"компакт[\s-]*диск[а-яё]*|\b(?:\d+\s*)?(?:sacd|cd)\b"),
    ("movie", r"(?:видео)?фильм[а-яё]*|\b(?:\d+\s*)?(?:dvd|blu[\s-]*ray|bd)\b"),
)
KNOWN_CATEGORIES = {category for category, _ in CARRIER_MARKERS}


def unique_categories(categories):
    return list(dict.fromkeys(category for category in categories if category in KNOWN_CATEGORIES))


def categories_from_carrier(value, explicit_only=False):
    source = text(value).strip()
    matches = sorted(
        ((match.start(), match.end(), category)
         for category, pattern in CARRIER_MARKERS
         for match in re.finditer(pattern, source, re.I)),
        key=lambda match: match[0],
    )
    accepted = []
    for start, end, category in matches:
        prefix = source[:start]
        previous = accepted[-1] if accepted else None
        if (explicit_only and prefix.strip() and not re.search(r"[/|+&,;]\s*$", prefix)
                and not re.search(r"\s(?:and|и)\s*$", prefix, re.I)
                and not (previous and not source[previous[1]:start].strip())):
            continue
        accepted.append((start, end, category))
    return unique_categories(match[2] for match in accepted)


def categories_from_name(value, allow_suffix=True):
    name = text(value).strip()
    groups = list(re.finditer(r"\(([^()]*)\)|\[([^\[\]]*)\]", name))
    grouped = unique_categories(category for group in groups
                                for category in categories_from_carrier(group.group(1) if group.group(1) is not None else group.group(2), True))
    if grouped:
        return grouped
    if not allow_suffix:
        return []
    token = r"(?:\d+\s*)?(?:LP|MC|SACD|CD|DVD|Blu[\s-]*Ray|Виниловая пластинка|Аудиокассета|Компакт[\s-]*диск|Печатная книга|Книга)"
    suffix = re.search(rf"(?:^|[\s/])({token}(?:\s*(?:[+&/|,;]|and|и)\s*{token})*)\s*$", name, re.I)
    return categories_from_carrier(suffix.group(1)) if suffix else []


def categories_from_specs(specs):
    fields = {text(name).strip().casefold(): value for name, value in (specs or {}).items()}
    for key in ("тип носителя", "формат носителя", "тип книги", "тип товара", "тип", "формат", "тип издания"):
        categories = categories_from_carrier(fields.get(key))
        if categories:
            return categories
    isbn = re.sub(r"[\s-]", "", text(fields.get("isbn")))
    return ["book"] if re.search(r"\d{9,}", isbn) else []


def categories_for(name, specs, existing=None):
    existing = existing or {}
    named = categories_from_name(name) or categories_from_name(existing.get("title")) or categories_from_name(existing.get("artist"), False)
    fresh_spec = categories_from_specs(specs)
    spec = fresh_spec or categories_from_specs(existing.get("specs"))
    if len(named) > 1:
        return named
    if named:
        return unique_categories([*named, *spec]) if len(spec) > 1 and named[0] in spec else named
    if spec:
        return spec
    existing_format = categories_from_carrier(existing.get("format"))
    if len(existing_format) > 1:
        return existing_format
    recorded = unique_categories(existing.get("categories") if isinstance(existing.get("categories"), list) else [])
    if len(recorded) > 1:
        return recorded
    stored = existing.get("category") if existing.get("category") in KNOWN_CATEGORIES else (recorded[0] if recorded else "")
    if stored == "cd" and existing_format and existing_format[0] != "cd":
        return existing_format
    return [stored] if stored else existing_format


def format_for(category, specs, name):
    return {"vinyl": "LP", "tape": "MC", "cd": "CD", "book": "Книга", "movie": "Видео"}.get(category, "")


def all_product_ids(visibility="ALL"):
    product_ids = []
    last_id = ""
    while True:
        payload = {"filter": {"visibility": visibility}, "limit": 1000, "last_id": last_id}
        result = post("/v3/product/list", payload).get("result") or {}
        items = result.get("items") or []
        product_ids.extend(int(item["product_id"]) for item in items if item.get("product_id"))
        next_id = text(result.get("last_id"))
        if not items or not next_id or next_id == last_id:
            break
        last_id = next_id
    return list(dict.fromkeys(product_ids))


def product_info(product_ids):
    info = {}
    for product_batch in batches(product_ids, 1000):
        result = post("/v3/product/info/list", {"product_id": product_batch})
        for item in result.get("items") or []:
            offer_id = text(item.get("offer_id"))
            if offer_id:
                if offer_id in info:
                    raise ValueError("Ambiguous Seller response; previous catalog retained")
                info[offer_id] = item
    return info


def product_attributes(product_ids, visibility="ALL"):
    attributes = {}
    for product_batch in batches(product_ids, 1000):
        last_id = ""
        while True:
            payload = {
                "filter": {"product_id": [str(value) for value in product_batch], "visibility": visibility},
                "limit": 1000,
                "last_id": last_id,
                "sort_dir": "ASC",
            }
            result = post("/v4/product/info/attributes", payload)
            items = result.get("result") or result.get("items") or []
            for item in items:
                offer_id = text(item.get("offer_id"))
                if offer_id:
                    if offer_id in attributes:
                        raise ValueError("Ambiguous Seller attributes; previous catalog retained")
                    attributes[offer_id] = item
            next_id = text(result.get("last_id"))
            if not items or not next_id or next_id == last_id:
                break
            last_id = next_id
    return attributes


def product_description(offer_id):
    try:
        result = post("/v1/product/info/description", {"offer_id": offer_id}).get("result") or {}
        return clean_html(result.get("description"))
    except RuntimeError as error:
        print(f"Description skipped for {offer_id}: {error}")
        return ""


def free_stock(rows):
    if (not isinstance(rows, list) or not rows
            or any(not isinstance(row, dict) or not re.fullmatch(r"[0-9]+", str(row.get(key)))
                   for row in rows for key in ("present", "reserved"))):
        return None
    return sum(max(int(row["present"]) - int(row["reserved"]), 0) for row in rows)


def fbs_quantity(rows, field):
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        return None
    fbs = [r for r in rows if text(r.get(field)).casefold() == "fbs"]
    if len({(text(r.get("sku")), text(r.get("shipment_type"))) for r in fbs}) != len(fbs):
        return None
    return free_stock(fbs)


def stock_map(visibility="ALL", *, fbs_only=False):
    stocks = {}
    cursor = ""
    while True:
        payload = {"filter": {"visibility": visibility}, "limit": 1000}
        if cursor:
            payload["cursor"] = cursor
        result = post("/v4/product/info/stocks", payload)
        items = result.get("items") or []
        for item in items:
            offer_id = text(item.get("offer_id"))
            if not offer_id:
                continue
            rows = item.get("stocks")
            # Missing fields and duplicate offers are not a confirmed zero.
            if offer_id in stocks:
                stocks[offer_id] = None
                continue
            stocks[offer_id] = fbs_quantity(rows, "type") if fbs_only else free_stock(rows)
        next_cursor = text(result.get("cursor"))
        if not items or not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    return stocks


def image_urls(info, attributes):
    candidates = []
    for source in (info, attributes):
        primary = source.get("primary_image")
        if isinstance(primary, list):
            candidates.extend(primary)
        elif primary:
            candidates.append(primary)
        for image in source.get("images") or []:
            if isinstance(image, dict):
                candidates.append(image.get("file_name") or image.get("url") or image.get("default"))
            else:
                candidates.append(image)
        color = source.get("color_image")
        if color:
            candidates.append(color)
    return [text(url) for url in dict.fromkeys(candidates) if text(url).startswith(("http://", "https://"))]


def upsert_product(existing, offer_id, info, attributes, stock, fresh_description=""):
    specs = attribute_map(attributes)
    name = text(info.get("name") or attributes.get("name") or existing.get("title"))
    artist_hint = find_spec(specs, "исполнитель", "автор произведения", "автор книги", "автор")
    artist, title = split_name(name, artist_hint or existing.get("artist", ""))
    categories = categories_for(name, specs, existing)
    category = categories[0] if categories else ""
    images = image_urls(info, attributes) or existing.get("images") or [existing.get("image", "")]
    images = [url for url in images if url]
    published_at, badge = publication_badge(info.get("created_at") or existing.get("publishedAt", ""))
    description = fresh_description or clean_html(info.get("description") or attributes.get("description")) or existing.get("description", "")
    year_value = find_spec(specs, "год издания", "год выпуска", "год выхода")
    year_match = re.search(r"(?:19|20)\d{2}", year_value)
    return {
        **existing,
        "id": offer_id,
        "category": category,
        "categories": categories,
        "artist": artist or existing.get("artist", "Союз Мьюзик"),
        "title": title or existing.get("title", name),
        "price": existing.get("price", 0),
        "oldPrice": existing.get("oldPrice", 0),
        "available": stock > 0,
        "stock": stock,
        "year": int(year_match.group()) if year_match else existing.get("year", 0),
        "format": format_for(category, specs, name) or existing.get("format", ""),
        "detail": find_spec(specs, "тип носителя", "тип издания", "упаковк") or existing.get("detail", ""),
        "publishedAt": published_at or existing.get("publishedAt", ""),
        "badge": badge,
        "image": images[0] if images else existing.get("image", ""),
        "image2": images[1] if len(images) > 1 else existing.get("image2", ""),
        "images": images,
        "description": description,
        "specs": specs or existing.get("specs", {}),
        "genre": find_spec(specs, "жанр") or existing.get("genre", ""),
        "publisher": find_spec(specs, "издатель", "лейбл") or existing.get("publisher", ""),
        "source": existing.get("source") or "ozon-api",
        "_ozonUpdatedAt": text(info.get("updated_at")) or existing.get("_ozonUpdatedAt", ""),
    }


def seller_barcodes(info, attributes):
    """Only explicit Seller barcode fields. Never derive a code from an offer, SKU or name."""
    codes, counts = {}, Counter()
    for offer, item in info.items():
        attrs = attributes.get(offer, {})
        values = barcode_fields(item) + barcode_fields(attrs) + barcode_fields({"specs": attribute_map(attrs)})
        distinct = {exact_ean(v) for v in values}
        counts.update(distinct - {None})
        if (len(distinct) == 1 and None not in distinct
                and (barcode_fields(item) or barcode_fields(attrs))
                and not any(item.get(k) and attrs.get(k) and str(item[k]) != str(attrs[k])
                            for k in ("id", "sku", "offer_id"))):
            codes[offer] = next(iter(distinct))
    return {offer: code for offer, code in codes.items() if counts[code] == 1}


def restore_source_fields(products, info, attributes, codes):
    """Restore a missing field of the original Seller export, never merge two listings.

    The source record's key is used only to reread its own properties. Require
    the original creation date and image as additional safeguards against reused
    offers. A supplied value, even an invalid one, is never overwritten.
    """
    existing = {exact_ean(v) for p in products for v in barcode_fields(p)}
    used = Counter(p["id"] for p in products)
    stats = Counter()
    for product in products:
        if product.get("source") != "ozon-api" or barcode_fields(product):
            continue
        key = product["id"]
        record, attrs = info.get(key), attributes.get(key)
        code = codes.get(key)
        if not record or not attrs:
            stats["missing_source"] += 1
            continue
        if not code or code in existing or used[key] != 1:
            stats["unconfirmed_or_duplicate"] += 1
            continue
        images = image_urls(record, attrs)
        if (record.get("offer_id") != key or attrs.get("offer_id") != key
                or not product.get("_ozonUpdatedAt") or not product.get("publishedAt")
                or not record.get("id") or str(record["id"]) != str(attrs.get("id"))
                or not same_edition(product, dict(offer_id=key, sku=record.get("sku"), product_id=record["id"]))
                or publication_badge(record.get("created_at"))[0] != product["publishedAt"]
                or not images or product.get("image") != images[0]):
            stats["source_changed"] += 1
            continue
        product["ean"] = code
        product["specs"] = {**(product.get("specs") or {}), "Штрихкод": code}
        existing.add(code)
        stats["restored"] += 1
    return stats


def read_barcode_sources():
    """Keep separate Seller archive states. Overlapping filters count once."""
    ids = all_product_ids()
    info, attributes = product_info(ids), product_attributes(ids)
    if not ids or not info:
        raise ValueError("Empty Seller response")
    seen = set(ids)
    general = set(all_product_ids("ARCHIVED"))
    auto = set(all_product_ids("AUTO_ARCHIVED"))
    manual = set(all_product_ids("MANUAL_ARCHIVED"))
    flagged = {r["id"] for r in info.values() if r.get("id") and (r.get("is_archived") or r.get("is_autoarchived"))}
    archive_ids = sorted((general | auto | manual) - seen)
    print("Archive counts:", {"all":len(general), "auto":len(auto), "manual":len(manual),
                             "extra_auto":len(auto - general), "extra_manual":len(manual - general)})
    archived = product_info(archive_ids) if archive_ids else {}
    other = {}
    groups = ((general, "ARCHIVED"), (auto - general, "AUTO_ARCHIVED"), (manual - general - auto, "MANUAL_ARCHIVED"))
    for members, scope in groups:
        batch = sorted(members - seen)
        if batch:
            other.update(product_attributes(batch, scope))
    reused = info.keys() & archived.keys()
    # Never choose between two products using the same address.
    combined = {**info, **archived}
    for key in reused:
        combined.pop(key)
    states = {}
    for key, row in combined.items():
        product_id = row.get("id")
        if key in archived or product_id in flagged or product_id in general or product_id in auto or product_id in manual:
            states[key] = ("manual" if product_id in manual
                           else "auto" if product_id in auto or row.get("is_autoarchived")
                           else "manual" if product_id in manual or row.get("is_archived") else "archived")
    return combined, {**attributes, **other}, states


def archive_by_ean(codes, archived):
    return {codes[k]: state for k, state in archived.items() if k in codes}


def auto_fbs_by_ean(info, codes, archived):
    """Resolve the Seller's own FBS records before joining to Pages by barcode."""
    offers = [k for k in codes if archived.get(k) == "auto"]
    if not offers:
        return {}
    try:
        stocks = stock_map("AUTO_ARCHIVED", fbs_only=True)
    except RuntimeError:
        print("Auto FBS listing unavailable, checking Seller item stock")
        stocks = {}
    result = {}
    counts = Counter()
    for offer in offers:
        details = info[offer].get("stocks")
        fallback = fbs_quantity(details.get("stocks"), "source") if isinstance(details, dict) else None
        # A confirmed zero or an ambiguous v4 row must never be replaced by a stale positive.
        qty = stocks.get(offer, fallback)
        if type(qty) is not int or qty < 0:
            counts["unconfirmed"] += 1
            continue
        counts["stock_api" if offer in stocks else "item_api"] += 1
        if fallback is not None and qty != fallback:
            counts["snapshot_difference"] += 1
        result[codes[offer]] = qty
    print("Auto FBS sources:", dict(counts))
    return result


def mark_archives(products, archive_codes, auto_stocks=None):
    # Manual archive blocks sales. Automatic archive uses the free FBS quantity.
    # Missing or ambiguous data never implies a confirmed zero.
    changes = {}
    for code, product in by_barcode(products).items():
        state = archive_codes.get(code)
        if not product or not state:
            continue
        product["ozonArchive"] = state
        if state != "auto" or code not in (auto_stocks or {}):
            continue
        quantity = auto_stocks[code]
        price = product.get("price")
        available = quantity > 0 and type(price) in (int, float) and price > 0
        changes[code] = {"stock": quantity, "available": available}
        product.update(changes[code])
    print("Auto FBS on Pages:", len(changes), "positive:", sum(v["stock"] > 0 for v in changes.values()),
          "available:", sum(v["available"] for v in changes.values()))
    return changes


def restore_only(refresh_auto=False):
    """Read Seller metadata and optionally auto-archive FBS. No prices, orders or notifications."""
    if not CLIENT_ID or not API_KEY:
        raise RuntimeError("Seller credentials unavailable")
    products = json.loads(CATALOG.read_text(encoding="utf-8"))
    if any("shadowCatalogVersion" in p or p.get("source") == "shadow" for p in products):
        raise ValueError("Expected the static Pages catalog")
    info, attributes, archived = read_barcode_sources()
    codes = seller_barcodes(info, attributes)
    stats = restore_source_fields(products, info, attributes, codes)
    archive_codes = archive_by_ean(codes, archived)
    auto_stocks = auto_fbs_by_ean(info, codes, archived) if refresh_auto else {}
    stock_changes = mark_archives(products, archive_codes, auto_stocks)
    matches = [p for p in products if product_ean(p) in archive_codes]
    print("Archive EAN matches:", dict(Counter(archive_codes[product_ean(p)] for p in matches)))
    set_codes = set(codes.values())
    print("Seller barcode statuses:", dict(Counter(
        "invalid" if not product_ean(p) else "archive" if product_ean(p) in archive_codes else
        "active_list" if product_ean(p) in set_codes else "not_unique_or_missing"
        for p in products)))
    before = json.loads(CATALOG.read_text(encoding="utf-8"))
    for old, new in zip(before, products, strict=True):
        if old == new:
            continue
        code = product_ean(new)
        expected = old.copy()
        if code and code == codes.get(old["id"]) and not barcode_fields(old):
            expected.update(ean=code, specs={**(old.get("specs") or {}), "Штрихкод": code})
        if code in archive_codes:
            expected["ozonArchive"] = archive_codes[code]
        if refresh_auto and archive_codes.get(code) == "auto" and code in stock_changes:
            expected.update(stock_changes[code])
        if new != expected:
            raise ValueError("Unexpected change outside missing barcode fields")
    print("Seller barcode check:", dict(stats), "unresolved", sum(not product_ean(p) for p in products))
    if products != before:
        save_products(products, CATALOG, sort=False)


def barcode_refresh_requested():
    # Scope the one-off request to this push, never a later scheduled or price refresh.
    if os.getenv("GITHUB_EVENT_NAME") != "push":
        return False
    marker = ROOT / ".github" / "refresh-catalog"
    if not marker.exists():
        return False
    mode, _, expected = marker.read_text(encoding="utf-8").strip().partition(" ")
    if mode not in ("barcodes-only", "barcodes-auto-fbs"):
        return False
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    return mode if event["before"] == expected else False


def before_cutover(products):
    """Existing Seller refresh only. Preserve current prices until Shadow is ready."""
    info, attributes, archived = read_barcode_sources()
    stocks = stock_map()
    codes = seller_barcodes(info, attributes)
    restore_source_fields(products, info, attributes, codes)
    mark_archives(products, archive_by_ean(codes, archived), auto_fbs_by_ean(info, codes, archived))
    known = by_barcode(products)
    used = {p["id"] for p in products}
    for offer, item in info.items():
        code = codes.get(offer)
        # Auto-archived stock is already refreshed by EAN. Never mix in FBO or ALL here.
        if not code or offer in archived:
            continue
        old = known.get(code)
        if code in known:
            if not old or not same_edition(old, {"offer_id": offer, "sku": item.get("sku"),
                                               "product_id": item.get("id") or item.get("product_id")}):
                continue
        elif offer in used:
            continue
        quantity = stocks.get(offer)
        if type(quantity) is not int or quantity < 0:
            continue
        if old and (type(old.get("price")) not in (int, float) or not old["price"] > 0):
            continue
        attrs = attributes.get(offer, {})
        previous = old or {}
        changed = text(previous.get("_ozonUpdatedAt")) != text(item.get("updated_at"))
        detail = product_description(offer) if not old or (previous.get("_ozonUpdatedAt") and changed) else ""
        updated = upsert_product(previous, offer, item, attrs, quantity, detail)
        updated["ean"] = code
        updated["specs"] = {**(previous.get("specs") or {}), **(updated["specs"] or {}), "Штрихкод": code}
        if old is not None:
            old.update(updated)
            old.pop("ozonArchive", None)
        else:
            updated.update(price=0, stock=0, available=False, priceSource="missing")
            products.append(updated)
    return products


def main():
    refresh = barcode_refresh_requested()
    if refresh:
        restore_only(refresh_auto=refresh == "barcodes-auto-fbs")
        return
    products = json.loads(CATALOG.read_text(encoding="utf-8"))
    projected = load_projection(products, CATALOG)
    if projected is None:
        if not CLIENT_ID or not API_KEY:
            print("No validated Shadow publication or existing Seller credentials. Catalog retained.")
            return
        # The old catalog does not have a verified cross-market price feed.
        # Fail before any write or notification if even one existing price changed.
        previous = [(p["id"], p.get("price"), p.get("oldPrice")) for p in products]
        products = before_cutover(products)
        current = [(p["id"], p.get("price"), p.get("oldPrice")) for p in products[:len(previous)]]
        if current != previous or len(products) < len(previous):
            raise ValueError("Unexpected pre-cutover price or membership change")
        print(f"Pre-cutover check: {len(previous)} existing price pairs unchanged")
    else:
        products = projected
        write_avito_report(products)
    save_products(products, CATALOG)
    by_offer = {p["id"]: p for p in products}
    notify_waitlist(by_offer)
    notify_newsletter(by_offer)
    print(f"Catalog: {len(products)} items, {sum(bool(p.get('available')) for p in products)} available")


if __name__ == "__main__":
    main()
