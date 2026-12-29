"""Private Store → Shadow read model. No writes, stock reservations or Seller API."""
from collections import Counter, defaultdict
from datetime import datetime
import re
from uuid import UUID

import psycopg
from psycopg.rows import dict_row


class ShadowError(RuntimeError):
    """Only these public codes may cross the adapter boundary."""


def _check(ok, code="conflict"):
    if not ok:
        raise ShadowError(code)


def _identifier(value):
    return (type(value) is str and 0 < len(value) <= 160
            and value == value.strip() and value.isprintable())


def _barcode(value):
    return type(value) is str and re.fullmatch(r"[0-9]{1,80}", value) is not None


def _uint(text):
    _check(isinstance(text, str) and re.fullmatch(r"[0-9]{1,20}", text))
    return int(text)


def _stock(row, warehouse):
    _check(_identifier(warehouse), "unavailable")
    _check(row["active"] is True and row["exact"] is True)
    _check(row["warehouse_id"] == warehouse == row["raw_warehouse"])
    _check(row["offer_id"] == row["raw_offer"])
    try:
        fetched = datetime.fromisoformat(row["fetched_at"].replace("Z", "+00:00"))
        for stamp in (fetched, row["observed_at"]):
            # Bound by Shadow's exact-FBS guard, including the actual fetch time.
            _check(-30 <= (row["db_time"] - stamp).total_seconds() <= 300, "stale_stock")
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise ShadowError("stale_stock") from None
    qty = row["available"]
    raw = (_uint(row["raw_free"]) if row["raw_free"] is not None
           else max(0, _uint(row["present"]) - _uint(row["reserved"])))
    _check(type(qty) is int and qty == raw == _uint(row["free_stock"]))
    _check(qty > 0, "insufficient_stock")
    _check(row["settled"] is True)
    return qty


def _line(line):
    ean, offer, qty = line["ean"], line["offer_id"], line["quantity"]
    _check(_barcode(ean) and _identifier(offer) and type(qty) is int and qty > 0, "unlinked")
    return (ean, offer), qty


def _match(rows, number, postings, lines, platform, warehouse):
    expected, actual = Counter(), Counter()
    skus, links, reported = {}, {}, {}
    normalized = defaultdict(Counter)
    for line in lines:
        key, qty = _line(line)
        _check(key not in expected, "unlinked")
        expected[key] = qty
        if line.get("sku") is not None:
            skus[key] = str(line["sku"])
    _check(len({k[0] for k in expected}) == len({k[1] for k in expected}) == len(lines), "unlinked")
    for row in rows:
        post = row["posting"]
        _check(row["is_external"] is True and row["platform"] == platform
               and row["order_number"] == number and row["warehouse_id"] == warehouse
               and post in postings and row["reported_posting"] == post
               and not row["splitting"], "unlinked")
        shadow_id = str(UUID(str(row["shadow_id"])))
        _check(links.setdefault(post, shadow_id) == shadow_id, "unlinked")
        key, qty = _line(row)
        _check(key in expected and _identifier(row["sku"])
               and skus.setdefault(key, row["sku"]) == row["sku"], "unlinked")
        actual[key] += qty
        normalized[post][(row["offer_id"], row["sku"])] += qty
        if post not in reported:
            items = Counter()
            for offer, sku, count in row["products"]:
                _check(type(count) is int and count > 0, "unlinked")
                items[(offer, sku)] += count
            reported[post] = items
    _check(set(links) == set(postings) and len(set(links.values())) == len(postings)
           and actual == expected and reported == normalized, "unlinked")
    return links


class Shadow:
    def __init__(self, dsn, warehouse_id, platform):
        self._dsn = dsn
        self._warehouse = warehouse_id
        self._platform = platform

    def _read(self, sql, args):
        _check(type(self._dsn) is str and self._dsn.strip(), "unavailable")
        try:
            with psycopg.connect(self._dsn, connect_timeout=3, row_factory=dict_row,
                                 options="-c default_transaction_read_only=on "
                                         "-c statement_timeout=3000 -c search_path=pg_catalog") as db:
                db.read_only = True
                return db.execute(sql, args).fetchall()
        except Exception:
            # Even connection failures can include the host, user or DSN.
            raise ShadowError("unavailable") from None

    def edition(self, ean, offer_id=None, *, seller=True):
        _check(type(seller) is bool and _barcode(ean))
        _check(offer_id is None or _identifier(offer_id))
        if seller:
            sql = """SELECT e.sku, e.active, s.*, statement_timestamp() AS db_time
                     FROM pay199_read.editions e JOIN pay199_read.stock s USING (ean,offer_id)"""
        else:
            sql = "SELECT e.ean, e.offer_id, e.sku, e.active FROM pay199_read.editions e"
        rows = self._read(sql + " WHERE e.ean=%s LIMIT 2", (ean,))
        _check(len(rows) == 1)
        row = rows[0]
        _check(row["ean"] == ean and row["active"] is True and _identifier(row["offer_id"]))
        _check(offer_id is None or offer_id == row["offer_id"])
        if row["sku"] is not None:
            _check(_uint(row["sku"]) > 0)
        return dict(ean=row["ean"], offer_id=row["offer_id"], sku=row["sku"],
                    available=_stock(row, self._warehouse) if seller else None)

    def link(self, order_number, postings, lines, *, tracking=None):
        _check(_identifier(self._platform) and _identifier(self._warehouse), "unavailable")
        _check(_identifier(order_number) and type(postings) is list and postings
               and all(_identifier(v) for v in postings) and len(postings) == len(set(postings))
               and type(lines) is list and lines, "unlinked")
        rows = self._read("""SELECT * FROM pay199_read.postings
                             WHERE order_number=%s OR posting=ANY(%s)""", (order_number, postings))
        try:
            links = _match(rows, order_number, postings, lines, self._platform, self._warehouse)
            if tracking is not None:
                tracking.update({row["posting"]: row["tracking_number"] for row in rows
                                 if row["tracking_number"]})
            return links
        except (KeyError, ValueError, TypeError, AttributeError):
            raise ShadowError("unlinked") from None
